// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0
#ifndef PERFLOW_STACK_SNAPSHOT_H_
#define PERFLOW_STACK_SNAPSHOT_H_

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <pthread.h>
#include <sys/mman.h>
#include <sys/uio.h>
#include <ucontext.h>
#include <unistd.h>
#include <vector>
#include <libunwind.h>
#include "sampling/call_stack.h"

namespace perflow { namespace sampling {
constexpr size_t kSnapshotBytes = 32768;
inline uint64_t snapshot_phase_key(uint64_t pc, uint64_t caller) {
  const uint64_t key = (0xCBF29CE484222325ULL ^ (pc >> 10)) * 0x100000001B3ULL;
  return (key ^ (caller >> 10)) * 0x100000001B3ULL;
}
struct StackSnapshot {
#if defined(__aarch64__)
  struct { uint64_t regs[31], sp, pc, pstate; } registers;
#else
  ucontext_t context;
#endif
  uintptr_t sp;
  size_t bytes;
  uint64_t time_ns, phase_key, cost_ns, level;
  const unsigned char* memory;
};

/// Copy bounded stack bytes in the interrupt; unwind only after disarming.
/// Unwinding reads the captured stack, never the application's live old stack.
class StackSnapshotStore {
 public:
  ~StackSnapshotStore() {
    if (arena_) munmap(arena_, capacity_ * kSnapshotBytes);
    if (data_) munmap(data_, capacity_ * sizeof(StackSnapshot));
    if (space_) unw_destroy_addr_space(space_);
  }
  bool initialize(size_t capacity = 327680) {
    pthread_attr_t attr;
    void* bottom = nullptr;
    size_t size = 0;
    if (pthread_getattr_np(pthread_self(), &attr) != 0) return false;
    const int result = pthread_attr_getstack(&attr, &bottom, &size);
    pthread_attr_destroy(&attr);
    if (result != 0) return false;
    low_ = reinterpret_cast<uintptr_t>(bottom); high_ = low_ + size;
    capacity_ = capacity;
    void* mapped = mmap(nullptr, capacity_ * sizeof(StackSnapshot), PROT_READ | PROT_WRITE,
                         MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mapped == MAP_FAILED) return false;
    data_ = static_cast<StackSnapshot*>(mapped);
    // Keep captured bytes contiguous even when the stack is shallow.
    // capacity_ * kSnapshotBytes covers the worst case without allocations
    // in the signal handler. Pages are committed on first touch.
    void* bytes = mmap(nullptr, capacity_ * kSnapshotBytes, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (bytes == MAP_FAILED) return false;
    arena_ = static_cast<unsigned char*>(bytes);
#ifdef MADV_HUGEPAGE
    madvise(arena_, capacity_ * kSnapshotBytes, MADV_HUGEPAGE);
#endif
    unw_context_t warm;
    unw_cursor_t cursor;
    unw_getcontext(&warm);
    if (unw_init_local(&cursor, &warm) < 0) return false;
    local_ = *unw_get_accessors(unw_local_addr_space);
    unw_accessors_t access = local_;
    access.find_proc_info = find_proc;
    access.put_unwind_info = put_proc;
    access.get_dyn_info_list_addr = dynamic_info;
    access.access_mem = read_memory;
    access.access_reg = read_register;
    access.access_fpreg = read_fp_register;
    access.resume = nullptr;
    access.get_proc_name = nullptr;
    space_ = unw_create_addr_space(&access, 0);
    if (!space_) return false;
    unw_set_caching_policy(space_, UNW_CACHE_GLOBAL);
    return true;
  }
  StackSnapshot* capture(void* context, uint64_t time, uint64_t level) noexcept {
    if (!context || used_ == capacity_) { ++dropped_; return nullptr; }
    const auto* saved = static_cast<const ucontext_t*>(context);
    uintptr_t sp = 0;
#if defined(__aarch64__)
    sp = saved->uc_mcontext.sp;
#elif defined(__x86_64__)
    sp = saved->uc_mcontext.gregs[REG_RSP];
#endif
    if (sp < low_ || sp >= high_) { ++dropped_; return nullptr; }
    StackSnapshot& item = data_[used_++];
#if defined(__aarch64__)
    std::memcpy(item.registers.regs, saved->uc_mcontext.regs, sizeof(item.registers.regs));
    item.registers.pc = saved->uc_mcontext.pc;
    item.registers.sp = sp;
    item.registers.pstate = saved->uc_mcontext.pstate;
#else
    std::memcpy(&item.context, saved, sizeof(item.context));
#endif
    // Retain a small area below SP too (red-zone / prologue boundary reads).
    item.sp = sp - std::min(static_cast<size_t>(256), static_cast<size_t>(sp - low_));
    item.bytes = std::min(kSnapshotBytes, high_ - item.sp);
    auto* destination = arena_ + arena_used_;
    std::memcpy(destination, reinterpret_cast<const void*>(item.sp), item.bytes);
    item.memory = destination;
    arena_used_ += item.bytes;
    item.time_ns = time; item.level = level; item.cost_ns = 0;
    uint64_t pc = 0, caller = 0;
#if defined(__aarch64__)
    pc = saved->uc_mcontext.pc; caller = saved->uc_mcontext.regs[30];
#elif defined(__x86_64__)
    pc = saved->uc_mcontext.gregs[REG_RIP];
#endif
    item.phase_key = snapshot_phase_key(pc, caller);
    return &item;
  }
  void prepare_unwind() {
    verify_hits_ = std::getenv("PERFLOW_VERIFY_UNWIND") &&
                   std::strcmp(std::getenv("PERFLOW_VERIFY_UNWIND"), "1") == 0;
    // Read-only ELF/code mappings remain live until MPI teardown. Other
    // non-stack accesses use process_vm_readv so invalid addresses fail safely.
    FILE* file = std::fopen("/proc/self/maps", "r");
    if (!file) return;
    char line[4096];
    while (std::fgets(line, sizeof(line), file)) {
      unsigned long low, high;
      char permissions[5] = {};
      if (std::sscanf(line, "%lx-%lx %4s", &low, &high, permissions) == 3 &&
          permissions[0] == 'r' && permissions[1] != 'w') readonly_.push_back({low, high});
    }
    std::fclose(file);
  }
  template<size_t Depth>
  bool unwind(const StackSnapshot& snapshot, CallStack<Depth>& stack) {
    // Cache only complete successful walks. Replay requires identical values
    // for every register and captured stack word consulted by libunwind.
#if defined(__aarch64__)
    if (cache_.empty()) cache_.resize(8192);
    const auto pc = snapshot.registers.pc;
    const auto sp = snapshot.registers.sp;
    auto& entry = cache_[((pc >> 2) ^ (sp >> 4)) % cache_.size()];
    if (entry.valid && entry.pc == pc && entry.depth_limit == Depth &&
        entry.sp == snapshot.sp && entry.bytes == snapshot.bytes &&
        matches(entry, snapshot)) {
      stack = CallStack<Depth>(entry.frames.data(), entry.frames.size());
      if (verify_hits_) {
        Access reference{this, &snapshot, false, nullptr};
        CallStack<Depth> expected;
        if (!walk(reference, expected) || !(stack == expected)) {
          std::fprintf(stderr, "Cached unwind differs from reference at PC %lx\n",
                       static_cast<unsigned long>(pc));
          std::abort();
        }
      }
      ++hits_;
      return true;
    }
    entry.valid = false;
    entry.regs.clear();
    entry.words.clear();
    entry.pc = pc;
    entry.depth_limit = Depth;
    entry.sp = snapshot.sp;
    entry.bytes = snapshot.bytes;
    Access state{this, &snapshot, false, &entry};
#else
    Access state{this, &snapshot, false, nullptr};
#endif
    int result = 0;
    const bool success = walk(state, stack, &result);
#if defined(__aarch64__)
    if (state.record && result == 0 && success && !state.outside_snapshot) {
      entry.frames.assign(stack.frames(), stack.frames() + stack.depth());
      entry.valid = true;
    }
#endif
    return success;
  }
  uint64_t cache_hits() const { return hits_; }
  size_t size() const { return used_; }
  const StackSnapshot& operator[](size_t i) const { return data_[i]; }
  uint64_t dropped() const { return dropped_; }
  uint64_t truncated() const { return truncated_; }
  uint64_t unwind_errors() const { return unwind_errors_; }
 private:
  struct Range { uintptr_t low, high; };
  struct Read { uintptr_t key; unw_word_t value; };
  struct Entry {
    bool valid = false;
    uintptr_t pc = 0, sp = 0;
    size_t bytes = 0, depth_limit = 0;
    std::vector<Read> words, regs;
    std::vector<uintptr_t> frames;
  };
  std::vector<Entry> cache_;
  bool verify_hits_ = false;
  uint64_t hits_ = 0;
  struct Access { StackSnapshotStore* store; const StackSnapshot* snapshot; bool outside_snapshot; Entry* record; };
  template<size_t Depth>
  bool walk(Access& state, CallStack<Depth>& stack, int* end = nullptr) {
    unw_cursor_t cursor;
    stack.clear();
    int result = unw_init_remote(&cursor, space_, &state);
    if (result < 0) return false;
    do {
      unw_word_t pc = 0;
      if (unw_get_reg(&cursor, UNW_REG_IP, &pc) < 0 || pc == 0) break;
      stack.push(stack.empty() ? pc : pc - 1);
      result = unw_step(&cursor);
    } while (result > 0 && stack.depth() < Depth);
    if (state.outside_snapshot) ++truncated_;
    if (result < 0 && !state.outside_snapshot) ++unwind_errors_;
    if (end) *end = result;
    return !stack.empty();
  }
  static bool matches(const Entry& entry, const StackSnapshot& snap) {
    Access access{nullptr, &snap, false, nullptr};
    for (const auto& reg : entry.regs) {
      unw_word_t value;
      if (read_register(nullptr, reg.key, &value, 0, &access) || value != reg.value) return false;
    }
    for (const auto& word : entry.words) {
      unw_word_t value;
      std::memcpy(&value, snap.memory + word.key, sizeof(value));
      if (value != word.value) return false;
    }
    return true;
  }
  static int find_proc(unw_addr_space_t, unw_word_t pc, unw_proc_info_t* info, int need, void* arg) {
    return static_cast<Access*>(arg)->store->local_.find_proc_info(unw_local_addr_space, pc, info, need, nullptr);
  }
  static void put_proc(unw_addr_space_t, unw_proc_info_t* info, void* arg) {
    auto fn = static_cast<Access*>(arg)->store->local_.put_unwind_info;
    if (fn) fn(unw_local_addr_space, info, nullptr);
  }
  static int dynamic_info(unw_addr_space_t, unw_word_t* address, void* arg) {
    return static_cast<Access*>(arg)->store->local_.get_dyn_info_list_addr(unw_local_addr_space, address, nullptr);
  }
  static int read_memory(unw_addr_space_t, unw_word_t address, unw_word_t* value, int write, void* arg) {
    if (write) return -UNW_EREADONLYREG;
    auto& state = *static_cast<Access*>(arg);
    const auto& item = *state.snapshot;
    if (address >= state.store->low_ && address < state.store->high_) {
      if (address < item.sp || address - item.sp > item.bytes ||
          sizeof(*value) > item.bytes - (address - item.sp)) {
        state.outside_snapshot = true; return -UNW_EINVAL;
      }
      std::memcpy(value, item.memory + (address - item.sp), sizeof(*value));
      if (state.record) state.record->words.push_back({address - item.sp, *value});
      return 0;
    }
    // /proc/self/maps is address ordered. Most CFI reads revisit one mapping.
    auto& range = state.store->last_readonly_;
    if (!(address >= range.low && address < range.high && range.high - address >= sizeof(*value))) {
      const auto& ranges = state.store->readonly_;
      const auto it = std::lower_bound(ranges.begin(), ranges.end(), address,
          [](const Range& r, uintptr_t addr) { return r.high <= addr; });
      if (it != ranges.end()) range = *it;
    }
    if (address >= range.low && address < range.high && range.high - address >= sizeof(*value)) {
        std::memcpy(value, reinterpret_cast<const void*>(address), sizeof(*value)); return 0;
      }
    state.record = nullptr;  // Mutable external memory cannot be replayed.
    iovec local{value, sizeof(*value)}, remote{reinterpret_cast<void*>(address), sizeof(*value)};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == sizeof(*value) ? 0 : -UNW_EINVAL;
  }
  static int read_register(unw_addr_space_t, unw_regnum_t reg, unw_word_t* value, int write, void* arg) {
    if (write) return -UNW_EREADONLYREG;
    const auto* snapshot = static_cast<Access*>(arg)->snapshot;
#if defined(__aarch64__)
    const auto& regs = snapshot->registers;
    if (reg >= 0 && reg <= 30) *value = regs.regs[reg];
    else if (reg == UNW_AARCH64_SP) *value = regs.sp;
    else if (reg == UNW_AARCH64_PC) *value = regs.pc;
    else if (reg == UNW_AARCH64_PSTATE) *value = regs.pstate;
    else return -UNW_EBADREG;
#elif defined(__x86_64__)
    const int regs[] = {REG_RAX, REG_RDX, REG_RCX, REG_RBX, REG_RSI, REG_RDI, REG_RBP,
                       REG_RSP, REG_R8, REG_R9, REG_R10, REG_R11, REG_R12, REG_R13, REG_R14, REG_R15, REG_RIP};
    if (reg < 0 || reg >= 17) return -UNW_EBADREG;
    *value = snapshot->context.uc_mcontext.gregs[regs[reg]];
#else
    return -UNW_EBADREG;
#endif
    auto* entry = static_cast<Access*>(arg)->record;
    if (entry) entry->regs.push_back({static_cast<uintptr_t>(reg), *value});
    return 0;
  }
  static int read_fp_register(unw_addr_space_t, unw_regnum_t, unw_fpreg_t*, int, void*) { return -UNW_EBADREG; }
  unsigned char* arena_ = nullptr;
  size_t arena_used_ = 0;
  StackSnapshot* data_ = nullptr;
  uintptr_t low_ = 0, high_ = 0;
  size_t used_ = 0, capacity_ = 0;
  uint64_t dropped_ = 0, truncated_ = 0, unwind_errors_ = 0;
  unw_accessors_t local_{};
  unw_addr_space_t space_ = nullptr;
  Range last_readonly_{0, 0};
  std::vector<Range> readonly_;
};
}}
#endif
