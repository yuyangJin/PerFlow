#include <gtest/gtest.h>
#include "sampling/phase_function_map.h"
#include "sampling/adaptive_timer.h"
using perflow::sampling::PhaseFunctionMap;
extern "C" __attribute__((noinline)) int perflow_phase_map_first(int x) {
  asm volatile("" : "+r"(x)); return x + 1;
}
extern "C" __attribute__((noinline)) int perflow_phase_map_second(int x) {
  asm volatile("" : "+r"(x)); return x + 2;
}
TEST(PhaseFunctionMapTest, LargeFunctionIsOnePhaseAndAdjacentFunctionsStayDistinct) {
  PhaseFunctionMap map({{0x1000,0x9000}, {0x9000,0xa000}, {0x1000,0x9000},
                        {0x2000,0x3000}, {0xb000,0xc000}});
  EXPECT_EQ(map.size(), 3u);
  EXPECT_EQ(map.key(0x1000), map.key(0x8ffc));
  EXPECT_NE(map.key(0x8ffc), map.key(0x9000));
  EXPECT_EQ(map.function(0xa000), 0u);
  EXPECT_EQ(map.function(0xc000), 0u);
  EXPECT_EQ(map.key(0xa004) & 1, 0u);
  EXPECT_EQ(map.key(0x1004) & 1, 1u);
}
TEST(PhaseFunctionMapTest, ResolvesLoadedExecutableWithoutInstructionLookupInHandler) {
  PhaseFunctionMap map;
  map.initialize();
  const auto first = reinterpret_cast<uintptr_t>(&perflow_phase_map_first);
  const auto second = reinterpret_cast<uintptr_t>(&perflow_phase_map_second);
  EXPECT_NE(map.function(first), 0u);
  EXPECT_EQ(map.key(first), map.key(first + 1));
  EXPECT_NE(map.key(first), map.key(second));
}
TEST(PhaseFunctionMapTest, InstructionMotionSlowsButPeriodicFunctionTransitionRestores) {
  using namespace perflow::sampling;
  PhaseFunctionMap map({{0x1000, 0x9000}, {0x9000, 0xa000}});
  TimerAdaptiveConfig cfg;
  cfg.adaptive = true;
  cfg.window = 16;
  cfg.max_adaptive_level = 1;
  cfg.stable_context_samples = 8;
  cfg.transition_samples = 2;
  cfg.novel_samples = 1;
  TimerController controller(cfg);
  for (int cycle = 0; cycle < 5; ++cycle) {
    for (int i = 0; i < 12; ++i)
      controller.record(map.key(0x1000 + (i * 0x1100) % 0x8000), 10000);
    ASSERT_EQ(controller.level(), 1u);
    controller.record(map.key(0x9004), 10000);
    controller.record(map.key(0x9010), 10000);
    ASSERT_EQ(controller.level(), 0u);
  }
  EXPECT_GE(controller.halvings(), 5u);
  EXPECT_GE(controller.resets(), 5u);
  EXPECT_GT(controller.samples_at_level(1), 0u);
}
