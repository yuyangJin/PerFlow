// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0
#ifndef PERFLOW_STACK_SNAPSHOT_H_
#define PERFLOW_STACK_SNAPSHOT_H_

#include <algorithm>
#include <cstdio>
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
  ucontext_t context;
  uintptr_t sp;
  size_t bytes;
  uint64_t time_ns, phase_key, cost_ns, level;
  unsigned char memory[kSnapshotBytes];
};

/// Copy bounded stack bytes in the interrupt; unwind only after disarming.
/// Unwinding reads the captured stack, never the application's live old stack.
class StackSnapshotStore {
 public:
  ~StackSnapshotStore() {
    if (data_) munmap(data_, capacity_ * sizeof(StackSnapshot));
    if (space_) unw_destroy_addr_space(space_);
  }
  bool initialize(size_t capacity = 32768) {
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
    std::memcpy(&item.context, saved, sizeof(item.context));
    // Retain a small area below SP too (red-zone / prologue boundary reads).
    item.sp = sp - std::min(static_cast<size_t>(256), static_cast<size_t>(sp - low_));
    item.bytes = std::min(kSnapshotBytes, high_ - item.sp);
    std::memcpy(item.memory, reinterpret_cast<const void*>(item.sp), item.bytes);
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
    Access state{this, &snapshot, false};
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
    return !stack.empty();
  }
  size_t size() const { return used_; }
  const StackSnapshot& operator[](size_t i) const { return data_[i]; }
  uint64_t dropped() const { return dropped_; }
  uint64_t truncated() const { return truncated_; }
  uint64_t unwind_errors() const { return unwind_errors_; }
 private:
  struct Range { uintptr_t low, high; };
  struct Access { StackSnapshotStore* store; const StackSnapshot* snapshot; bool outside_snapshot; };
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
      std::memcpy(value, item.memory + address - item.sp, sizeof(*value)); return 0;
    }
    for (const auto& range : state.store->readonly_)
      if (address >= range.low && address <= range.high - sizeof(*value)) {
        std::memcpy(value, reinterpret_cast<const void*>(address), sizeof(*value)); return 0;
      }
    iovec local{value, sizeof(*value)}, remote{reinterpret_cast<void*>(address), sizeof(*value)};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == sizeof(*value) ? 0 : -UNW_EINVAL;
  }
  static int read_register(unw_addr_space_t, unw_regnum_t reg, unw_word_t* value, int write, void* arg) {
    if (write) return -UNW_EREADONLYREG;
    const auto& ctx = static_cast<Access*>(arg)->snapshot->context;
#if defined(__aarch64__)
    if (reg >= 0 && reg <= 30) *value = ctx.uc_mcontext.regs[reg];
    else if (reg == UNW_AARCH64_SP) *value = ctx.uc_mcontext.sp;
    else if (reg == UNW_AARCH64_PC) *value = ctx.uc_mcontext.pc;
    else if (reg == UNW_AARCH64_PSTATE) *value = ctx.uc_mcontext.pstate;
    else return -UNW_EBADREG;
#elif defined(__x86_64__)
    const int regs[] = {REG_RAX, REG_RDX, REG_RCX, REG_RBX, REG_RSI, REG_RDI, REG_RBP,
                       REG_RSP, REG_R8, REG_R9, REG_R10, REG_R11, REG_R12, REG_R13, REG_R14, REG_R15, REG_RIP};
    if (reg < 0 || reg >= 17) return -UNW_EBADREG;
    *value = ctx.uc_mcontext.gregs[regs[reg]];
#else
    return -UNW_EBADREG;
#endif
    return 0;
  }
  static int read_fp_register(unw_addr_space_t, unw_regnum_t, unw_fpreg_t*, int, void*) { return -UNW_EBADREG; }
  StackSnapshot* data_ = nullptr;
  uintptr_t low_ = 0, high_ = 0;
  size_t used_ = 0, capacity_ = 0;
  uint64_t dropped_ = 0, truncated_ = 0, unwind_errors_ = 0;
  unw_accessors_t local_{};
  unw_addr_space_t space_ = nullptr;
  std::vector<Range> readonly_;
};
}}
#endif
