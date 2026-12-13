// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#include <gtest/gtest.h>

#include "sampling/adaptive_sampling.h"

using namespace perflow::sampling;

namespace {

CommSignature p2p(int peer, int tag, uint64_t bytes) {
  CommSignature s;
  s.peer = peer;
  s.tag = tag;
  s.bytes = bytes;
  s.valid = CommSignature::kPeer | CommSignature::kTag | CommSignature::kBytes;
  return s;
}

CommSignature size_only(uint64_t bytes) {
  CommSignature s;
  s.bytes = bytes;
  s.valid = CommSignature::kBytes;
  return s;
}

}  // namespace

TEST(CommSignatureTest, SameAndCompletelyDifferent) {
  CommSignature a = p2p(1, 10, 800);
  EXPECT_TRUE(a.same_as(p2p(1, 10, 800)));
  EXPECT_FALSE(a.same_as(p2p(2, 10, 800)));
  // Partially different: neither same nor completely different
  EXPECT_FALSE(a.completely_different_from(p2p(2, 10, 800)));
  EXPECT_TRUE(a.completely_different_from(p2p(2, 11, 801)));
}

TEST(CommSignatureTest, IgnoresFieldsThatAreNotValid) {
  CommSignature a = size_only(4);
  CommSignature b = size_only(4);
  b.peer = 7;  // not meaningful for this function
  b.tag = 9;
  EXPECT_TRUE(a.same_as(b));
  EXPECT_TRUE(a.completely_different_from(size_only(5)));
}

TEST(AdaptiveRateTest, HalvesAfterNUnchangedSamples) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 4;
  AdaptiveRate rate(cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 1.0);

  for (int i = 0; i < 3; ++i) rate.observe(p2p(1, 0, 8), cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 1.0);
  rate.observe(p2p(1, 0, 8), cfg);  // 4th identical sample
  EXPECT_DOUBLE_EQ(rate.prob(), 0.5);
  EXPECT_EQ(rate.halvings(), 1u);

  for (int i = 0; i < 4; ++i) rate.observe(p2p(1, 0, 8), cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 0.25);
}

TEST(AdaptiveRateTest, NeverDropsBelowFloor) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 1;
  cfg.min_prob = 0.1;
  AdaptiveRate rate(cfg);
  for (int i = 0; i < 100; ++i) rate.observe(p2p(1, 0, 8), cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 0.1);
}

TEST(AdaptiveRateTest, NewDataResetsToInitialProbability) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 2;
  cfg.initial_prob = 0.8;
  AdaptiveRate rate(cfg);
  for (int i = 0; i < 6; ++i) rate.observe(p2p(1, 0, 8), cfg);
  EXPECT_LT(rate.prob(), 0.8);

  rate.observe(p2p(1, 0, 16), cfg);  // only the size changed
  EXPECT_DOUBLE_EQ(rate.prob(), 0.8);
  EXPECT_EQ(rate.resets(), 1u);
}

TEST(AdaptiveRateTest, CompletelyDifferentPolicyIgnoresPartialChanges) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 2;
  cfg.reset_policy = ResetPolicy::kCompletelyDifferent;
  AdaptiveRate rate(cfg);
  for (int i = 0; i < 4; ++i) rate.observe(p2p(1, 0, 8), cfg);
  const double lowered = rate.prob();
  ASSERT_LT(lowered, 1.0);

  rate.observe(p2p(1, 0, 16), cfg);  // partial change: no reset
  EXPECT_DOUBLE_EQ(rate.prob(), lowered);
  EXPECT_EQ(rate.resets(), 0u);

  rate.observe(p2p(2, 1, 32), cfg);  // every field changed: reset
  EXPECT_DOUBLE_EQ(rate.prob(), 1.0);
  EXPECT_EQ(rate.resets(), 1u);
}

TEST(AdaptiveRateTest, CyclingPeersAreRecognisedAsUnchanged) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 8;
  cfg.history = 8;
  AdaptiveRate rate(cfg);
  // A loop over four neighbours from one call site
  for (int i = 0; i < 64; ++i) rate.observe(p2p(i % 4, 0, 8), cfg);
  EXPECT_LT(rate.prob(), 1.0);
  EXPECT_EQ(rate.resets(), 0u);
}

TEST(AdaptiveRateTest, HistoryOfOneComparesWithPreviousSampleOnly) {
  AdaptiveConfig cfg;
  cfg.stable_threshold = 8;
  cfg.history = 1;
  AdaptiveRate rate(cfg);
  for (int i = 0; i < 64; ++i) rate.observe(p2p(i % 4, 0, 8), cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 1.0);
}

TEST(AdaptiveRateTest, DisabledAdaptationKeepsProbability) {
  AdaptiveConfig cfg;
  cfg.adaptive = false;
  cfg.initial_prob = 0.25;
  AdaptiveRate rate(cfg);
  for (int i = 0; i < 100; ++i) rate.observe(p2p(1, 0, 8), cfg);
  EXPECT_DOUBLE_EQ(rate.prob(), 0.25);
}

TEST(AdaptiveRateTest, ProbabilityOneSamplesEveryCall) {
  AdaptiveConfig cfg;
  cfg.adaptive = false;
  AdaptiveRate rate(cfg);
  Xorshift64 rng(42);
  for (int i = 0; i < 1000; ++i) EXPECT_TRUE(rate.should_sample(rng));
}

TEST(AdaptiveRateTest, RandomSamplingMatchesProbability) {
  AdaptiveConfig cfg;
  cfg.adaptive = false;
  cfg.initial_prob = 0.1;
  AdaptiveRate rate(cfg);
  Xorshift64 rng(12345);

  const int calls = 200000;
  int sampled = 0;
  int longest_gap = 0, gap = 0;
  bool regular = true;
  int last_gap = -1;
  for (int i = 0; i < calls; ++i) {
    if (rate.should_sample(rng)) {
      ++sampled;
      if (last_gap >= 0 && gap != last_gap) regular = false;
      last_gap = gap;
      gap = 0;
    } else {
      ++gap;
      if (gap > longest_gap) longest_gap = gap;
    }
  }
  // Expected 20000 samples, standard deviation about 134
  EXPECT_NEAR(sampled, calls / 10, 700);
  // Gaps are random, not a fixed stride
  EXPECT_FALSE(regular);
  EXPECT_GT(longest_gap, 20);
}

TEST(Xorshift64Test, UniformIsInUnitInterval) {
  Xorshift64 rng(7);
  double sum = 0.0;
  for (int i = 0; i < 100000; ++i) {
    double u = rng.uniform();
    ASSERT_GE(u, 0.0);
    ASSERT_LT(u, 1.0);
    sum += u;
  }
  EXPECT_NEAR(sum / 100000.0, 0.5, 0.01);
}
