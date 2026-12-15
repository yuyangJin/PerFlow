#include <gtest/gtest.h>
#include <csignal>
#include <cstring>
#include <dlfcn.h>
#include "sampling/stack_snapshot.h"
namespace {
perflow::sampling::StackSnapshotStore* store = nullptr;
uintptr_t expected_pc = 0;
void snapshot_handler(int, siginfo_t*, void* context) {
  auto* saved = store->capture(context, 123, 1);
#if defined(__aarch64__)
  expected_pc = static_cast<ucontext_t*>(context)->uc_mcontext.pc;
#else
  expected_pc = static_cast<ucontext_t*>(context)->uc_mcontext.gregs[REG_RIP];
#endif
  if (saved) saved->cost_ns = 1;
}
}
extern "C" __attribute__((noinline)) void perflow_snapshot_test_outer() {
  raise(SIGUSR2);
  asm volatile("" ::: "memory");
}
TEST(StackSnapshotTest, DistinctFunctionsDoNotCancelTheirOwnCallerRegion) {
  using perflow::sampling::snapshot_phase_key;
  EXPECT_NE(snapshot_phase_key(0x10000, 0x10010), snapshot_phase_key(0x20000, 0x20010));
  EXPECT_EQ(snapshot_phase_key(0x10000, 0x20000), snapshot_phase_key(0x10010, 0x20010));
}
TEST(StackSnapshotTest, ReconstructsInterruptedCallerAfterTheSignalReturns) {
  perflow::sampling::StackSnapshotStore snapshots;
  ASSERT_TRUE(snapshots.initialize(1));
  store = &snapshots;
  struct sigaction action{}, previous{};
  action.sa_sigaction = snapshot_handler; action.sa_flags = SA_SIGINFO;
  sigemptyset(&action.sa_mask);
  ASSERT_EQ(sigaction(SIGUSR2, &action, &previous), 0);
  perflow_snapshot_test_outer();
  perflow_snapshot_test_outer(); // capacity must be reported, never overwritten
  ASSERT_EQ(sigaction(SIGUSR2, &previous, nullptr), 0);
  ASSERT_EQ(snapshots.size(), 1u);
  EXPECT_EQ(snapshots.dropped(), 1u);
  snapshots.prepare_unwind();
  perflow::sampling::CallStack<100> stack;
  ASSERT_TRUE(snapshots.unwind(snapshots[0], stack));
  EXPECT_EQ(stack.frame(0), expected_pc);
  bool found = false;
  for (size_t i=0; i<stack.depth(); ++i) {
    Dl_info info{};
    if (dladdr(reinterpret_cast<void*>(stack.frame(i)), &info) && info.dli_sname &&
        std::strcmp(info.dli_sname, "perflow_snapshot_test_outer") == 0) found = true;
  }
  EXPECT_TRUE(found);
  EXPECT_EQ(snapshots.truncated(), 0u);
  EXPECT_EQ(snapshots.unwind_errors(), 0u);
}
