// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#include <gtest/gtest.h>

#include <cmath>

#include "sampling/adaptive_timer.h"

using namespace perflow::sampling;

namespace {

TimerAdaptiveConfig adaptive_config() {
  TimerAdaptiveConfig cfg;
  cfg.base_interval_ns = 1000000;  // 1000 Hz
  cfg.adaptive = true;
  cfg.window = 100;
  cfg.stable_windows = 2;
  cfg.max_adaptive_level = 3;
  cfg.novel_samples = 0;  // window comparison only, unless a test enables it
  cfg.signal_cost_ns = 0;
  return cfg;
}

/// Feed one window of samples spread evenly over `contexts` contexts,
/// starting at context id `first`.
WindowDecision feed_window(TimerController& c, uint64_t first,
                           uint32_t contexts, uint64_t cost_ns = 0) {
  WindowDecision d = WindowDecision::kNone;
  const uint32_t n = c.config().window;
  for (uint32_t i = 0; i < n; ++i) {
    d = c.record(first + i % contexts, cost_ns);
  }
  return d;
}

}  // namespace

TEST(HistogramDistanceTest, IdenticalDisjointAndScaled) {
  uint32_t a[4] = {10, 20, 0, 0};
  uint32_t b[4] = {0, 0, 5, 5};
  uint32_t c[4] = {1, 2, 0, 0};  // same shape as a, fewer samples
  EXPECT_DOUBLE_EQ(histogram_distance(a, 30, a, 30, 4), 0.0);
  EXPECT_DOUBLE_EQ(histogram_distance(a, 30, b, 10, 4), 1.0);
  EXPECT_NEAR(histogram_distance(a, 30, c, 3, 4), 0.0, 1e-12);
  EXPECT_DOUBLE_EQ(histogram_distance(a, 30, b, 0, 4), 0.0);
}

TEST(TimerControllerTest, FixedRateByDefault) {
  TimerAdaptiveConfig cfg;
  cfg.base_interval_ns = 1000000;
  TimerController c(cfg);
  Xorshift64 rng(1);
  EXPECT_FALSE(c.dynamic());
  for (int i = 0; i < 1000; ++i) c.record(i % 3, 100);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(c.weight(), 1u);
  EXPECT_EQ(c.next_interval_ns(rng), 1000000u);
  EXPECT_EQ(c.weighted_samples(), 1000u);
}

TEST(TimerControllerTest, JitterStaysInRangeAndKeepsTheMean) {
  TimerAdaptiveConfig cfg;
  cfg.base_interval_ns = 1000000;
  cfg.jitter = 0.5;
  TimerController c(cfg);
  EXPECT_TRUE(c.dynamic());
  Xorshift64 rng(42);
  double sum = 0;
  bool varied = false;
  uint64_t first = c.next_interval_ns(rng);
  const int n = 200000;
  for (int i = 0; i < n; ++i) {
    uint64_t v = c.next_interval_ns(rng);
    EXPECT_GE(v, 500000u);
    EXPECT_LE(v, 1500000u);
    if (v != first) varied = true;
    sum += static_cast<double>(v);
  }
  EXPECT_TRUE(varied);
  EXPECT_NEAR(sum / n, 1e6, 1e6 * 0.005);
}

TEST(TimerControllerTest, HalvesAfterNStableWindows) {
  TimerController c(adaptive_config());
  // The first window only becomes the reference
  EXPECT_EQ(feed_window(c, 0, 4), WindowDecision::kNone);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(feed_window(c, 0, 4), WindowDecision::kStable);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(feed_window(c, 0, 4), WindowDecision::kHalved);
  EXPECT_EQ(c.level(), 1u);
  EXPECT_EQ(c.weight(), 2u);
  EXPECT_EQ(c.nominal_interval_ns(), 2000000u);
  EXPECT_EQ(c.halvings(), 1u);
}

TEST(TimerControllerTest, StopsAtTheMinimumRate) {
  TimerController c(adaptive_config());
  for (int i = 0; i < 40; ++i) feed_window(c, 0, 4);
  EXPECT_EQ(c.level(), 3u);
  EXPECT_EQ(c.halvings(), 3u);
}

TEST(TimerControllerTest, NewPhaseRestoresTheBaseRate) {
  TimerController c(adaptive_config());
  for (int i = 0; i < 40; ++i) feed_window(c, 0, 4);
  ASSERT_EQ(c.level(), 3u);
  // Completely different contexts
  EXPECT_EQ(feed_window(c, 1000, 4), WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(c.resets(), 1u);
  // The new phase is the reference now: it is stable, the old one is new
  EXPECT_EQ(feed_window(c, 1000, 4), WindowDecision::kStable);
  EXPECT_EQ(feed_window(c, 1000, 4), WindowDecision::kHalved);
  EXPECT_EQ(feed_window(c, 0, 4), WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u);
}

TEST(TimerControllerTest, ModerateChangeEndsTheStableRunWithoutReset) {
  TimerAdaptiveConfig cfg = adaptive_config();
  cfg.stable_windows = 3;
  TimerController c(cfg);
  feed_window(c, 0, 4);
  feed_window(c, 0, 4);
  feed_window(c, 0, 4);
  feed_window(c, 0, 4);  // third similar window: halved
  ASSERT_EQ(c.level(), 1u);
  feed_window(c, 0, 4);  // one stable window of the next run
  // 40% of the samples in a context not seen before: between the thresholds
  WindowDecision d = WindowDecision::kNone;
  for (uint32_t i = 0; i < 100; ++i) {
    d = c.record(i % 5 < 2 ? 5000 : i % 4, 0);
  }
  EXPECT_EQ(d, WindowDecision::kDrift);
  EXPECT_GT(c.last_distance(), cfg.stable_distance);
  EXPECT_LT(c.last_distance(), cfg.change_distance);
  EXPECT_EQ(c.level(), 1u);
  EXPECT_EQ(c.resets(), 0u);
  // The run of stable windows starts again from zero
  EXPECT_EQ(feed_window(c, 0, 4), WindowDecision::kStable);
  EXPECT_EQ(c.level(), 1u);
}

TEST(TimerControllerTest, WeightsKeepTheCountOfBaseIntervals) {
  TimerController c(adaptive_config());
  uint64_t expected = 0;
  for (int w = 0; w < 12; ++w) {
    expected += c.weight() * c.config().window;
    feed_window(c, 0, 4);
  }
  EXPECT_GT(c.level(), 0u);
  EXPECT_EQ(c.weighted_samples(), expected);
  EXPECT_EQ(c.samples(), 1200u);
  uint64_t by_level = 0;
  for (uint32_t l = 0; l <= kMaxTimerLevel; ++l) {
    by_level += c.samples_at_level(l) << l;
  }
  EXPECT_EQ(by_level, expected);
}

TEST(TimerControllerTest, CostIsRecordedWithoutLimitingFrequency) {
  TimerAdaptiveConfig cfg;
  cfg.base_interval_ns = 1000000;  // 1000 Hz
  cfg.overhead_budget = 0.01;      // 1%
  cfg.signal_cost_ns = 2000;
  cfg.window = 50;
  TimerController c(cfg);
  EXPECT_FALSE(c.dynamic());
  // 38 us + 2 us per sample: 4% at 1000 Hz, so the rate must drop to 250 Hz
  feed_window(c, 0, 4, 38000);
  EXPECT_EQ(c.budget_level(), 0u);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_DOUBLE_EQ(c.cost_per_sample_ns(), 40000.0);
  EXPECT_DOUBLE_EQ(c.config().overhead_budget, 0.0);
  // Cheap samples: 5 us is 0.5% at 1000 Hz, the cap goes away again
  for (int i = 0; i < 12; ++i) feed_window(c, 0, 4, 3000);
  EXPECT_EQ(c.level(), 0u);
}

TEST(TimerControllerTest, NewPhaseRestoresRateEvenWithExpensiveSamples) {
  TimerAdaptiveConfig cfg = adaptive_config();
  cfg.overhead_budget = 0.01;
  TimerController c(cfg);
  // 20 us per sample: the budget alone asks for level 1 (500 Hz)
  feed_window(c, 0, 4, 20000);
  EXPECT_EQ(c.budget_level(), 0u);
  EXPECT_EQ(c.level(), 0u);
  for (int i = 0; i < 40; ++i) feed_window(c, 0, 4, 20000);
  EXPECT_EQ(c.adaptive_level(), 3u);
  EXPECT_EQ(c.level(), 3u);
  // A new phase resets adaptation, but the budget still holds
  feed_window(c, 1000, 4, 20000);
  EXPECT_EQ(c.adaptive_level(), 0u);
  EXPECT_EQ(c.level(), 0u);
}

TEST(TimerControllerTest, HighCostCannotViolateMinimumFrequency) {
  TimerAdaptiveConfig cfg;
  cfg.base_interval_ns = 1000;  // 1 MHz
  cfg.overhead_budget = 1e-9;
  TimerController c(cfg);
  feed_window(c, 0, 4, 1000000);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_GT(c.total_cost_ns(), 0u);
}

TEST(TimerControllerTest, FamiliarContextRestoresRateBeforeWindowCloses) {
  auto cfg = adaptive_config();
  cfg.window = 8;
  cfg.stable_windows = 1;
  cfg.max_adaptive_level = 1;  // 500Hz floor
  cfg.transition_samples = 2;
  TimerController c(cfg);
  // Both contexts are already known: novelty alone cannot detect this change.
  for (int w = 0; w < 2; ++w)
    for (int i = 0; i < 8; ++i) c.record(i < 4 ? 100 : 200, 0);
  ASSERT_EQ(c.level(), 1u);
  EXPECT_EQ(c.record(100, 1000000), WindowDecision::kNone);
  EXPECT_EQ(c.record(100, 1000000), WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(c.resets(), 1u);
  EXPECT_EQ(c.weighted_samples(), 20u); // 16 at base + two at level one
}

TEST(TimerControllerTest, StablePhaseCannotFallBelow500Hz) {
  auto cfg = adaptive_config();
  cfg.max_adaptive_level = 1;
  cfg.transition_samples = 2;
  cfg.overhead_budget = 1e-9; // deprecated input must not override the floor
  TimerController c(cfg);
  for (int i = 0; i < 50; ++i) {
    feed_window(c, 100, 1, 1000000);
    EXPECT_GE(1000000000.0 / c.nominal_interval_ns(), 500.0);
  }
  EXPECT_EQ(c.level(), 1u);
  EXPECT_EQ(c.budget_level(), 0u);
}

TEST(TimerControllerTest, StablePhaseReaches125HzAndKnownTransitionRestores1000Hz) {
  auto cfg = adaptive_config();
  cfg.base_interval_ns = 1000000;
  cfg.window = 16;
  cfg.stable_context_samples = 8;
  cfg.transition_samples = 2;
  cfg.max_adaptive_level = 3;
  cfg.overhead_budget = 1e-9;
  TimerController c(cfg);
  for (int i = 0; i < 128; ++i) {
    c.record(100, 1000000);
    ASSERT_LE(c.nominal_interval_ns(), 8000000u);
  }
  ASSERT_EQ(c.nominal_interval_ns(), 8000000u);
  c.record(200, 1000000);
  c.record(200, 1000000);
  EXPECT_EQ(c.nominal_interval_ns(), 1000000u);
  EXPECT_EQ(c.budget_level(), 0u);
}

TEST(TimerControllerTest, LocalSteadyContextSlowsThenFamiliarTransitionRecovers) {
  auto cfg = adaptive_config();
  cfg.window = 16;
  cfg.max_adaptive_level = 1;
  cfg.stable_context_samples = 8;
  cfg.transition_samples = 2;
  TimerController c(cfg);
  for (int i=0; i<7; ++i) c.record(100, 1000000);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(c.record(100, 1000000), WindowDecision::kHalved);
  ASSERT_EQ(c.level(), 1u);
  EXPECT_EQ(c.record(200, 1000000), WindowDecision::kNone);
  EXPECT_EQ(c.record(200, 1000000), WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u);
}

TEST(TimerControllerTest, RunOfNewContextsRestoresTheBaseRateEarly) {
  TimerAdaptiveConfig cfg = adaptive_config();
  cfg.novel_samples = 8;
  TimerController c(cfg);
  for (int i = 0; i < 40; ++i) feed_window(c, 0, 4);
  ASSERT_EQ(c.level(), 3u);
  // Seven new samples then a known one: not enough
  for (int i = 0; i < 7; ++i) EXPECT_EQ(c.record(7777, 0), WindowDecision::kNone);
  EXPECT_EQ(c.record(0, 0), WindowDecision::kNone);
  EXPECT_EQ(c.level(), 3u);
  // Eight in a row: base rate again, long before the window is full
  WindowDecision d = WindowDecision::kNone;
  for (int i = 0; i < 8; ++i) d = c.record(7777, 0);
  EXPECT_EQ(d, WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u);
  EXPECT_EQ(c.resets(), 1u);
  // The next full window defines the new phase, which then counts as stable
  EXPECT_EQ(feed_window(c, 7777, 1), WindowDecision::kNone);
  EXPECT_EQ(feed_window(c, 7777, 1), WindowDecision::kStable);
  EXPECT_EQ(feed_window(c, 7777, 1), WindowDecision::kHalved);
}

TEST(TimerControllerTest, EarlyDetectionIsOffAtTheBaseRate) {
  TimerAdaptiveConfig cfg = adaptive_config();
  cfg.novel_samples = 8;
  TimerController c(cfg);
  feed_window(c, 0, 4);  // reference
  for (int i = 0; i < 50; ++i) EXPECT_EQ(c.record(7777, 0), WindowDecision::kNone);
  EXPECT_EQ(c.resets(), 0u);
}

TEST(TimerControllerTest, ElapsedPolicyNeedsTimeRatherThanEightSamplesAtEachRate) {
  auto cfg = adaptive_config();
  cfg.stable_time_ns = 4000000;
  cfg.overhead_budget = 1e-9;
  TimerController c(cfg);
  c.record(100, 1000000, 0);
  for (uint64_t t = 1000; t < 4000000; t += 1000) {
    c.record(100, 1000000, t);
    ASSERT_EQ(c.level(), 0u);  // many samples do not fake elapsed stability
  }
  EXPECT_EQ(c.record(100, 1000000, 4000000), WindowDecision::kHalved);
  EXPECT_EQ(c.nominal_interval_ns(), 2000000u);
  c.record(100, 1000000, 6000000);
  EXPECT_EQ(c.level(), 1u);
  c.record(100, 1000000, 8000000);
  EXPECT_EQ(c.level(), 1u); // deeper reductions need fresh, longer evidence
  c.record(100, 1000000, 12000000);
  EXPECT_EQ(c.level(), 2u);
  c.record(100, 1000000, 16000000);
  EXPECT_EQ(c.level(), 2u);
  c.record(100, 1000000, 28000000);
  EXPECT_EQ(c.nominal_interval_ns(), 8000000u); // 28ms evidence, not 56ms
  c.record(100, 1000000, 100000000);
  EXPECT_EQ(c.nominal_interval_ns(), 8000000u);
  EXPECT_EQ(c.budget_level(), 0u);
}

TEST(TimerControllerTest, ElapsedPolicyFirstObservedFamiliarChangeRestoresAndRestartsEvidence) {
  auto cfg = adaptive_config();
  cfg.stable_time_ns = 4000000;
  TimerController c(cfg);
  c.record(200, 0, 0); // make 200 familiar before the stable phase
  c.record(100, 0, 1000000);
  c.record(100, 0, 5000000);
  c.record(100, 0, 13000000);
  c.record(100, 0, 29000000);
  ASSERT_EQ(c.level(), 3u);
  const auto weight = c.weighted_samples();
  EXPECT_EQ(c.record(200, 0, 37000000), WindowDecision::kNewPhase);
  EXPECT_EQ(c.level(), 0u); // no second low-frequency observation required
  EXPECT_EQ(c.weighted_samples() - weight, 8u); // recorded at the old rate
  c.record(200, 0, 38000000);
  c.record(200, 0, 40999999);
  EXPECT_EQ(c.level(), 0u);
  c.record(200, 0, 41000000);
  EXPECT_EQ(c.level(), 1u);
}

TEST(TimerControllerTest, ElapsedPolicyDoesNotCarryStabilityAcrossRapidChangesOrClockRollback) {
  auto cfg = adaptive_config();
  cfg.stable_time_ns = 4000000;
  TimerController c(cfg);
  for (uint64_t i = 0; i < 100; ++i) {
    c.record(i % 2, 0, i * 1000000);
    ASSERT_EQ(c.level(), 0u);
  }
  c.record(1, 0, 103000000);
  ASSERT_EQ(c.level(), 1u);
  c.record(1, 0, 1);
  EXPECT_EQ(c.level(), 0u);
  c.record(1, 0, 2);
  EXPECT_EQ(c.level(), 0u);
  c.reset(cfg);
  c.record(1, 0, 0);
  c.record(1, 0, 100000000);
  EXPECT_EQ(c.level(), 1u); // a gap is at most one step, never three at once
}
