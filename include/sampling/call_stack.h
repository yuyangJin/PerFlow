// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#ifndef PERFLOW_SAMPLING_CALL_STACK_H_
#define PERFLOW_SAMPLING_CALL_STACK_H_

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>

#if defined(PERFLOW_ENABLE_SIGNAL_STACK_HELPERS)
#if defined(__APPLE__) && !defined(_XOPEN_SOURCE)
#define PERFLOW_CALL_STACK_UCONTEXT_XOPEN 1
#define _XOPEN_SOURCE 700
#endif

// System headers must stay at global scope. On ARM64, signal.h also defines
// Linux integer types needed by headers such as linux/perf_event.h.
#include <signal.h>
#include <ucontext.h>
#if defined(__linux__) && defined(__x86_64__)
#include <sys/ucontext.h>
#endif

#define UNW_LOCAL_ONLY
#include <libunwind.h>

#if defined(PERFLOW_CALL_STACK_UCONTEXT_XOPEN)
#undef _XOPEN_SOURCE
#undef PERFLOW_CALL_STACK_UCONTEXT_XOPEN
#endif
#endif  // PERFLOW_ENABLE_SIGNAL_STACK_HELPERS

namespace perflow {
namespace sampling {

/// Default maximum call stack depth
constexpr size_t kDefaultMaxStackDepth = 128;

/// ResolvedFrame represents a single resolved stack frame with symbol information
/// This is used in post-processing to convert raw addresses to symbolic information
struct ResolvedFrame {
  uintptr_t raw_address;        // Original raw address
  uintptr_t offset;             // Offset within the library/binary
  std::string library_name;     // Library or binary name (e.g., "/lib/libc.so.6")
  std::string function_name;    // Function name (if available, empty otherwise)
  std::string filename;         // Source file name (if available, empty otherwise)
  uint32_t line_number;         // Line number (if available, 0 otherwise)
  
  ResolvedFrame() noexcept
      : raw_address(0), offset(0), library_name(), function_name(),
        filename(), line_number(0) {}
  
  ResolvedFrame(uintptr_t raw_addr, uintptr_t off, const std::string& lib) noexcept
      : raw_address(raw_addr), offset(off), library_name(lib), function_name(),
        filename(), line_number(0) {}
};

/// CallStack represents a function call stack as a sequence of return addresses.
/// The structure is designed for cache locality and efficient hashing.
///
/// Memory Layout:
/// - depth_: Current stack depth (number of valid frames)
/// - frames_: Fixed-size array of return addresses
///
/// The hash is computed lazily and cached for efficiency.
template <size_t MaxDepth = kDefaultMaxStackDepth>
class CallStack {
 public:
  using AddressType = uintptr_t;

  /// Default constructor creates an empty call stack
  CallStack() noexcept : depth_(0), hash_cached_(false), cached_hash_(0) {
    // Zero-initialize frames for deterministic behavior
    std::memset(frames_, 0, sizeof(frames_));
  }

  /// Constructor from an array of addresses
  /// @param addresses Array of return addresses (bottom to top)
  /// @param count Number of addresses in the array
  CallStack(const AddressType* addresses, size_t count) noexcept
      : depth_(count > MaxDepth ? MaxDepth : count),
        hash_cached_(false),
        cached_hash_(0) {
    std::memset(frames_, 0, sizeof(frames_));
    if (addresses != nullptr && depth_ > 0) {
      std::memcpy(frames_, addresses, depth_ * sizeof(AddressType));
    }
  }

  /// Copy constructor
  CallStack(const CallStack& other) noexcept
      : depth_(other.depth_),
        hash_cached_(other.hash_cached_),
        cached_hash_(other.cached_hash_) {
    std::memcpy(frames_, other.frames_, sizeof(frames_));
  }

  /// Copy assignment operator
  CallStack& operator=(const CallStack& other) noexcept {
    if (this != &other) {
      depth_ = other.depth_;
      hash_cached_ = other.hash_cached_;
      cached_hash_ = other.cached_hash_;
      std::memcpy(frames_, other.frames_, sizeof(frames_));
    }
    return *this;
  }

  /// Get current stack depth
  size_t depth() const noexcept { return depth_; }

  /// Get maximum stack depth
  static constexpr size_t max_depth() noexcept { return MaxDepth; }

  /// Check if the stack is empty
  bool empty() const noexcept { return depth_ == 0; }

  /// Check if the stack is full
  bool full() const noexcept { return depth_ >= MaxDepth; }

  /// Get the frame at a specific index
  /// @param index Frame index (0 = bottom of stack, depth-1 = top)
  /// @return Address at the specified index, or 0 if out of bounds
  AddressType frame(size_t index) const noexcept {
    if (index >= depth_) {
      return 0;
    }
    return frames_[index];
  }

  /// Get pointer to frame array for direct access
  const AddressType* frames() const noexcept { return frames_; }

  /// Push a new frame onto the stack
  /// @param address Return address to push
  /// @return true if successful, false if stack is full
  bool push(AddressType address) noexcept {
    if (depth_ >= MaxDepth) {
      return false;
    }
    frames_[depth_++] = address;
    hash_cached_ = false;
    return true;
  }

  /// Pop the top frame from the stack
  /// @return The popped address, or 0 if stack is empty
  AddressType pop() noexcept {
    if (depth_ == 0) {
      return 0;
    }
    hash_cached_ = false;
    return frames_[--depth_];
  }

  /// Clear the stack
  void clear() noexcept {
    depth_ = 0;
    hash_cached_ = false;
    std::memset(frames_, 0, sizeof(frames_));
  }

  /// Set the stack from an array of addresses
  /// @param addresses Array of return addresses
  /// @param count Number of addresses
  void set(const AddressType* addresses, size_t count) noexcept {
    depth_ = count > MaxDepth ? MaxDepth : count;
    hash_cached_ = false;
    std::memset(frames_, 0, sizeof(frames_));
    if (addresses != nullptr && depth_ > 0) {
      std::memcpy(frames_, addresses, depth_ * sizeof(AddressType));
    }
  }

  /// Compute hash value for the call stack
  /// Uses FNV-1a hash algorithm for good distribution
  size_t hash() const noexcept {
    if (hash_cached_) {
      return cached_hash_;
    }

    // FNV-1a hash parameters
    constexpr size_t kFnvOffsetBasis =
        sizeof(size_t) == 8 ? 14695981039346656037ULL : 2166136261U;
    constexpr size_t kFnvPrime =
        sizeof(size_t) == 8 ? 1099511628211ULL : 16777619U;

    size_t hash_value = kFnvOffsetBasis;

    // Hash the depth first
    hash_value ^= depth_;
    hash_value *= kFnvPrime;

    // Hash each frame address
    const uint8_t* data = reinterpret_cast<const uint8_t*>(frames_);
    size_t bytes = depth_ * sizeof(AddressType);
    for (size_t i = 0; i < bytes; ++i) {
      hash_value ^= data[i];
      hash_value *= kFnvPrime;
    }

    cached_hash_ = hash_value;
    hash_cached_ = true;
    return hash_value;
  }

  /// Equality comparison
  /// Uses hash comparison for efficiency - hash collisions are extremely rare
  /// with FNV-1a on call stack data
  bool operator==(const CallStack& other) const noexcept {
    if (depth_ != other.depth_) {
      return false;
    }
    return hash() == other.hash();
  }

  /// Inequality comparison
  bool operator!=(const CallStack& other) const noexcept {
    return !(*this == other);
  }

 private:
  // Current stack depth
  size_t depth_;

  // Cached hash value for efficiency
  mutable bool hash_cached_;
  mutable size_t cached_hash_;

  // Fixed-size array of frame addresses
  // Aligned for optimal cache line access
  alignas(64) AddressType frames_[MaxDepth];
};

/// Hash functor for CallStack (compatible with hash map implementations)
template <size_t MaxDepth = kDefaultMaxStackDepth>
struct CallStackHash {
  size_t operator()(const CallStack<MaxDepth>& stack) const noexcept {
    return stack.hash();
  }
};

/// Equality functor for CallStack
template <size_t MaxDepth = kDefaultMaxStackDepth>
struct CallStackEqual {
  bool operator()(const CallStack<MaxDepth>& lhs,
                  const CallStack<MaxDepth>& rhs) const noexcept {
    return lhs == rhs;
  }
};

// ---------------------------------------------------------------------------
// Signal / interrupt context helpers (libunwind + ucontext)
//
// Used by MPI timer sampler and similar signal-based collectors.  Enable only
// for targets that link libunwind (see CMake: PERFLOW_ENABLE_SIGNAL_STACK_HELPERS).
// ---------------------------------------------------------------------------
#if defined(PERFLOW_ENABLE_SIGNAL_STACK_HELPERS)

/// Extract instruction pointer from a ucontext passed to a signal handler.
inline uintptr_t get_ip_from_ucontext(void* context) noexcept {
  if (!context) return 0;
  ucontext_t* uc = static_cast<ucontext_t*>(context);
#if defined(__APPLE__) && defined(__aarch64__)
  return static_cast<uintptr_t>(uc->uc_mcontext->__ss.__pc);
#elif defined(__APPLE__) && defined(__x86_64__)
  return static_cast<uintptr_t>(uc->uc_mcontext->__ss.__rip);
#elif defined(__linux__) && defined(__aarch64__)
  return static_cast<uintptr_t>(uc->uc_mcontext.pc);
#elif defined(__linux__) && defined(__x86_64__)
  return static_cast<uintptr_t>(uc->uc_mcontext.gregs[REG_RIP]);
#else
  (void)uc;
  return 0;
#endif
}

/// Capture the interrupted call stack from a signal handler using libunwind
/// (async-signal-safe path).
///
/// The frames above the interrupted code (this helper, the handler(s) and the
/// kernel's signal trampoline) are dropped by locating the interrupted frame;
/// how many handler frames there are depends on inlining, so a fixed skip
/// count would either keep handler frames or drop the interrupted frame.
/// The interrupted frame is the one whose address equals @p interrupted_ip
/// (the instruction pointer from the handler's ucontext); without it, the
/// frame libunwind reports as the signal frame is used.
/// The first stored frame is the interrupted instruction itself; the others
/// are return addresses, moved back into the calling instruction.
template <size_t MaxDepth>
inline size_t capture_call_stack_in_signal(CallStack<MaxDepth>& stack,
                                           size_t max_depth,
                                           uintptr_t interrupted_ip = 0) noexcept {
  stack.clear();
  unw_cursor_t cur;
  unw_context_t ctx;
  unw_getcontext(&ctx);
  unw_init_local(&cur, &ctx);

  // Sampler frames come on top of the application stack
  constexpr size_t kMaxSamplerFrames = 8;
  constexpr size_t kNotFound = static_cast<size_t>(-1);

  size_t depth = 0;
  size_t first_app_frame = kNotFound;
  size_t signal_frame = kNotFound;
  uintptr_t addrs[MaxDepth + kMaxSamplerFrames];
  while (depth < MaxDepth + kMaxSamplerFrames && unw_step(&cur) > 0) {
    unw_word_t pc = 0;
    unw_get_reg(&cur, UNW_REG_IP, &pc);
    if (pc == 0) break;
    if (first_app_frame == kNotFound && interrupted_ip != 0 &&
        static_cast<uintptr_t>(pc) == interrupted_ip) {
      first_app_frame = depth;
    }
    // libunwind flags the frame that was interrupted by the signal (the one
    // restored from the signal context), not the trampoline above it.
    if (signal_frame == kNotFound && unw_is_signal_frame(&cur) > 0) {
      signal_frame = depth;
    }
    addrs[depth++] = static_cast<uintptr_t>(pc);
  }

  if (first_app_frame == kNotFound) first_app_frame = signal_frame;
  if (first_app_frame == kNotFound) {
    // Not called from a signal handler, or the platform cannot identify the
    // signal frame: assume this function, the handler and a trampoline.
    first_app_frame = 3;
  }

  size_t stored = 0;
  for (size_t i = first_app_frame; i < depth && stored < max_depth; ++i) {
    const uintptr_t addr = (i == first_app_frame) ? addrs[i] : addrs[i] - 2;
    if (addr && stack.push(addr)) ++stored;
  }
  return stored;
}

#endif  // PERFLOW_ENABLE_SIGNAL_STACK_HELPERS

}  // namespace sampling
}  // namespace perflow

#endif  // PERFLOW_SAMPLING_CALL_STACK_H_
