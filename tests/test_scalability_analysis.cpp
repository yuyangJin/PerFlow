// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <string>
#include <vector>

#include "analysis/scalability_analysis.h"

using namespace perflow::analysis;
using namespace perflow::sampling;

namespace {

ResolvedFrame frame(const std::string& func, const std::string& lib = "/bin/app") {
  ResolvedFrame f;
  f.function_name = func;
  f.library_name = lib;
  return f;
}

const char* const kMpi = "/opt/mpi/lib/libmpi.so.40";

/// Build a tree for `procs` processes: every process gets the given number of
/// samples in each of the listed call stacks.
struct Stack {
  std::vector<ResolvedFrame> frames;
  uint64_t samples_per_proc;
};

std::unique_ptr<PerformanceTree> make_tree(size_t procs,
                                           const std::vector<Stack>& stacks) {
  auto tree = std::make_unique<PerformanceTree>(
      TreeBuildMode::kContextFree, SampleCountMode::kBoth);
  tree->set_process_count(procs);
  for (size_t p = 0; p < procs; ++p) {
    for (const Stack& s : stacks) {
      if (s.samples_per_proc == 0) continue;
      tree->insert_call_stack(s.frames, p, s.samples_per_proc,
                              static_cast<double>(s.samples_per_proc) * 1000.0);
    }
  }
  return tree;
}

const ScalabilityNode* find(const ScalabilityNode& node, const std::string& name) {
  if (node.name == name) return &node;
  for (const auto& c : node.children) {
    if (const ScalabilityNode* hit = find(*c, name)) return hit;
  }
  return nullptr;
}

}  // namespace

TEST(ScalabilityAnalysisTest, RejectsUnusableInput) {
  auto t = make_tree(4, {{{frame("main")}, 100}});
  EXPECT_TRUE(ScalabilityAnalyzer::analyze({}).scales.empty());
  EXPECT_TRUE(ScalabilityAnalyzer::analyze({{t.get(), 4}}).scales.empty());
  // Two runs at the same scale say nothing about scalability
  EXPECT_TRUE(ScalabilityAnalyzer::analyze({{t.get(), 4}, {t.get(), 4}}).scales.empty());
}

TEST(ScalabilityAnalysisTest, PerfectWeakScalingHasNoLoss) {
  std::vector<Stack> stacks = {{{frame("main"), frame("compute")}, 1000},
                               {{frame("main"), frame("MPI_Send", kMpi)}, 100}};
  auto small = make_tree(4, stacks);
  auto large = make_tree(16, stacks);

  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{large.get(), 16}, {small.get(), 4}});
  ASSERT_EQ(r.scales.size(), 2u);
  EXPECT_EQ(r.scales[0].num_procs, 4u);  // sorted, smallest is the base
  EXPECT_DOUBLE_EQ(r.scales[1].efficiency, 1.0);
  EXPECT_NEAR(r.total_loss_s, 0.0, 1e-12);
  EXPECT_TRUE(r.bottlenecks.empty());
  EXPECT_NEAR(r.scales[0].comm_fraction, 100.0 / 1100.0, 1e-12);
}

TEST(ScalabilityAnalysisTest, WeakScalingLossIsAttributedToTheGrowingNode) {
  // compute stays at 1000 samples per process, the wait grows from 100 to 600
  auto small = make_tree(4, {{{frame("main"), frame("compute")}, 1000},
                             {{frame("main"), frame("MPI_Waitall", kMpi)}, 100}});
  auto large = make_tree(16, {{{frame("main"), frame("compute")}, 1000},
                              {{frame("main"), frame("MPI_Waitall", kMpi)}, 600}});

  ScalabilityOptions opt;
  opt.sampling_freq_hz = 1000.0;
  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{small.get(), 4}, {large.get(), 16}}, opt);

  // Per process: 1.1 s -> 1.6 s
  EXPECT_NEAR(r.scales[0].time_per_proc_s, 1.1, 1e-12);
  EXPECT_NEAR(r.scales[1].time_per_proc_s, 1.6, 1e-12);
  EXPECT_NEAR(r.scales[1].efficiency, 1.1 / 1.6, 1e-12);
  // 16 processes lose 0.5 s each
  EXPECT_NEAR(r.total_loss_s, 8.0, 1e-9);
  EXPECT_NEAR(r.comm_loss_s, 8.0, 1e-9);
  EXPECT_NEAR(r.comp_loss_s, 0.0, 1e-9);

  ASSERT_EQ(r.bottlenecks.size(), 1u);
  const ScalabilityNode* top = r.bottlenecks[0];
  EXPECT_EQ(top->name, "MPI_Waitall");
  EXPECT_TRUE(top->is_comm);
  EXPECT_NEAR(top->loss_share, 100.0, 1e-9);
  EXPECT_NEAR(top->loss_pct, 100.0 * 8.0 / 25.6, 1e-9);

  auto path = top->path();
  ASSERT_EQ(path.size(), 2u);
  EXPECT_EQ(path[0]->name, "main");

  const ScalabilityNode* compute = find(*r.root, "compute");
  ASSERT_NE(compute, nullptr);
  EXPECT_NEAR(compute->self_loss_s, 0.0, 1e-12);
  EXPECT_FALSE(compute->is_bottleneck);
}

TEST(ScalabilityAnalysisTest, NodeLossesAddUpToProgramLoss) {
  auto small = make_tree(2, {{{frame("main"), frame("a")}, 500},
                             {{frame("main"), frame("b")}, 300},
                             {{frame("main")}, 50}});
  auto large = make_tree(8, {{{frame("main"), frame("a")}, 650},
                             {{frame("main"), frame("b")}, 280},
                             {{frame("main"), frame("c")}, 40},
                             {{frame("main")}, 60}});
  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{small.get(), 2}, {large.get(), 8}});

  double sum = 0.0;
  std::function<void(const ScalabilityNode&)> add = [&](const ScalabilityNode& n) {
    sum += n.self_loss_s;
    for (const auto& c : n.children) add(*c);
  };
  add(*r.root);
  EXPECT_NEAR(sum, r.total_loss_s, 1e-9);
  EXPECT_NEAR(r.comm_loss_s + r.comp_loss_s, r.total_loss_s, 1e-9);

  // A node that only exists at the larger scale is a pure loss
  const ScalabilityNode* c = find(*r.root, "c");
  ASSERT_NE(c, nullptr);
  EXPECT_EQ(c->self_samples[0], 0u);
  EXPECT_NEAR(c->self_loss_s, 8 * 40 / 1000.0, 1e-12);
  // A node that got cheaper has a negative loss and is not ranked
  const ScalabilityNode* b = find(*r.root, "b");
  ASSERT_NE(b, nullptr);
  EXPECT_LT(b->self_loss_s, 0.0);
  for (const ScalabilityNode* n : r.ranked) EXPECT_NE(n, b);
}

TEST(ScalabilityAnalysisTest, StrongScalingComparesTotalCoreTime) {
  // Total work fixed: 8000 samples of compute in both runs, plus a
  // communication cost that does not shrink per process
  auto small = make_tree(4, {{{frame("main"), frame("compute")}, 2000},
                             {{frame("main"), frame("MPI_Allreduce", kMpi)}, 100}});
  auto large = make_tree(16, {{{frame("main"), frame("compute")}, 500},
                              {{frame("main"), frame("MPI_Allreduce", kMpi)}, 100}});
  ScalabilityOptions opt;
  opt.mode = ScalingMode::kStrong;
  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{small.get(), 4}, {large.get(), 16}}, opt);

  EXPECT_DOUBLE_EQ(r.ideal_alpha, -1.0);
  // Core time 8.4 s -> 9.6 s
  EXPECT_NEAR(r.scales[1].efficiency, 8.4 / 9.6, 1e-12);
  EXPECT_NEAR(r.scales[1].speedup, 4.0 * 8.4 / 9.6, 1e-12);
  EXPECT_NEAR(r.total_loss_s, 1.2, 1e-9);
  ASSERT_FALSE(r.bottlenecks.empty());
  EXPECT_EQ(r.bottlenecks[0]->name, "MPI_Allreduce");

  const ScalabilityNode* compute = find(*r.root, "compute");
  ASSERT_NE(compute, nullptr);
  EXPECT_NEAR(compute->alpha, -1.0, 1e-9);            // ideal strong scaling
  EXPECT_NEAR(r.bottlenecks[0]->alpha, 0.0, 1e-9);    // does not scale at all
}

TEST(ScalabilityAnalysisTest, CommunicationInternalsAreFoldedIntoTheCall) {
  const char* const kPlugin = "/opt/mpi/lib/openmpi/mca_pml_ucx.so";
  std::vector<Stack> stacks = {
      {{frame("main"), frame("exchange"), frame("MPI_Waitall", kMpi),
        frame("opal_progress", "/opt/mpi/lib/libopen-pal.so.40")}, 70},
      {{frame("main"), frame("exchange"), frame("MPI_Waitall", kMpi),
        frame("mca_pml_ucx_progress", kPlugin)}, 30},
      {{frame("main"), frame("exchange")}, 10}};
  auto small = make_tree(2, stacks);
  auto large = make_tree(4, stacks);
  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{small.get(), 2}, {large.get(), 4}});

  const ScalabilityNode* wait = find(*r.root, "MPI_Waitall");
  ASSERT_NE(wait, nullptr);
  EXPECT_TRUE(wait->children.empty());
  EXPECT_EQ(wait->self_samples[0], 2u * 100u);
  EXPECT_EQ(wait->library, "libmpi.so.40");
  EXPECT_EQ(find(*r.root, "opal_progress"), nullptr);
}

TEST(ScalabilityAnalysisTest, SmallNoisyDifferencesAreNotBottlenecks) {
  // 3 extra samples out of ~100000 per process: far below both thresholds
  auto small = make_tree(4, {{{frame("main"), frame("compute")}, 100000},
                             {{frame("main"), frame("tiny")}, 2}});
  auto large = make_tree(8, {{{frame("main"), frame("compute")}, 100000},
                             {{frame("main"), frame("tiny")}, 5}});
  ScalabilityResult r =
      ScalabilityAnalyzer::analyze({{small.get(), 4}, {large.get(), 8}});
  EXPECT_TRUE(r.bottlenecks.empty());
  EXPECT_FALSE(r.ranked.empty());  // still listed as a (non-significant) loss
}

TEST(ScalabilityAnalysisTest, FitsGrowthExponentOverThreeScales) {
  // Per-process time of "grow" is proportional to sqrt(P): 100, 200, 400
  auto t4 = make_tree(4, {{{frame("main"), frame("grow")}, 100}});
  auto t16 = make_tree(16, {{{frame("main"), frame("grow")}, 200}});
  auto t64 = make_tree(64, {{{frame("main"), frame("grow")}, 400}});
  ScalabilityResult r = ScalabilityAnalyzer::analyze(
      {{t4.get(), 4}, {t16.get(), 16}, {t64.get(), 64}});
  ASSERT_EQ(r.scales.size(), 3u);
  const ScalabilityNode* grow = find(*r.root, "grow");
  ASSERT_NE(grow, nullptr);
  EXPECT_NEAR(grow->alpha, 0.5, 1e-9);
  EXPECT_DOUBLE_EQ(r.ideal_alpha, 0.0);
  // The loss is measured between the smallest and the largest run
  EXPECT_NEAR(grow->self_loss_s, 64 * (400 - 100) / 1000.0, 1e-9);
}

TEST(ScalabilityAnalysisTest, MeasuredCoreTimeCalibratesSamples) {
  // Same sample counts per process at both scales, but the larger run really
  // took 25% longer (e.g. cycle-based sampling at a lower clock frequency)
  std::vector<Stack> stacks = {{{frame("main"), frame("compute")}, 800},
                               {{frame("main"), frame("MPI_Recv", kMpi)}, 200}};
  auto small = make_tree(4, stacks);
  auto large = make_tree(8, stacks);

  ScalabilityResult nominal =
      ScalabilityAnalyzer::analyze({{small.get(), 4}, {large.get(), 8}});
  EXPECT_DOUBLE_EQ(nominal.scales[1].efficiency, 1.0);
  EXPECT_FALSE(nominal.scales[1].time_measured);

  ScaleInput in_small{small.get(), 4, 4 * 1.0};
  ScaleInput in_large{large.get(), 8, 8 * 1.25};
  ScalabilityResult r = ScalabilityAnalyzer::analyze({in_small, in_large});
  EXPECT_TRUE(r.scales[1].time_measured);
  EXPECT_NEAR(r.scales[0].time_per_proc_s, 1.0, 1e-12);
  EXPECT_NEAR(r.scales[1].time_per_proc_s, 1.25, 1e-12);
  EXPECT_NEAR(r.scales[1].efficiency, 0.8, 1e-12);
  EXPECT_NEAR(r.total_loss_s, 8 * 0.25, 1e-9);
  // The loss is spread over the nodes in proportion to their samples
  const ScalabilityNode* compute = find(*r.root, "compute");
  ASSERT_NE(compute, nullptr);
  EXPECT_NEAR(compute->self_loss_s, 0.8 * 2.0, 1e-9);
  EXPECT_NEAR(r.comm_loss_s, 0.2 * 2.0, 1e-9);
}
