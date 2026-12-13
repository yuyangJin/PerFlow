// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#include <gtest/gtest.h>

#include <cmath>
#include <memory>
#include <string>
#include <vector>

#include "analysis/performance_model.h"

using namespace perflow::analysis;
using namespace perflow::sampling;

namespace {

const std::vector<double> kProcs = {1, 8, 27, 64, 125, 216};

/// Values of f at the given process counts, with 1% noise sigma.
template <typename F>
void series(const std::vector<double>& p, F f, std::vector<double>& y,
            std::vector<double>& sigma) {
  y.clear();
  sigma.clear();
  for (double v : p) {
    y.push_back(f(v));
    sigma.push_back(0.01 * f(v));
  }
}

ResolvedFrame frame(const std::string& func, const std::string& lib = "/bin/app") {
  ResolvedFrame f;
  f.function_name = func;
  f.library_name = lib;
  return f;
}

const char* const kMpi = "/opt/mpi/lib/libmpi.so.40";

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

const ComponentModel* find(const ModellingResult& r, const std::string& name) {
  for (const ComponentModel& c : r.components) {
    if (c.name == name) return &c;
  }
  return nullptr;
}

/// Runs at kProcs where compute is constant and MPI_Allreduce grows as
/// 100 + 60 * log2(P) samples per process (1000 Hz sampling).
struct SyntheticRuns {
  std::vector<std::unique_ptr<PerformanceTree>> trees;
  ScalabilityResult scal;

  explicit SyntheticRuns(const std::vector<double>& procs) {
    std::vector<ScaleInput> inputs;
    for (double p : procs) {
      const uint64_t comm =
          static_cast<uint64_t>(std::llround(100.0 + 60.0 * std::log2(p)));
      trees.push_back(make_tree(
          static_cast<size_t>(p),
          {{{frame("main"), frame("compute")}, 4000},
           {{frame("main"), frame("tiny")}, 1},
           {{frame("main"), frame("MPI_Allreduce", kMpi)}, comm}}));
      inputs.push_back({trees.back().get(), static_cast<size_t>(p), 0.0});
    }
    scal = ScalabilityAnalyzer::analyze(inputs);
  }
};

}  // namespace

TEST(PerformanceModelTest, EvaluateAndFormula) {
  PerformanceModel m;
  m.c0 = 2.0;
  EXPECT_TRUE(m.is_constant());
  EXPECT_DOUBLE_EQ(m.evaluate(64), 2.0);
  EXPECT_EQ(m.formula(), "2");
  EXPECT_EQ(m.growth(), "constant");

  m.c1 = 0.5;
  m.exponent = 0.5;
  m.log_exponent = 1;
  EXPECT_DOUBLE_EQ(m.evaluate(64), 2.0 + 0.5 * 8.0 * 6.0);
  EXPECT_EQ(m.formula(), "2 + 0.5 * P^0.5 * log2(P)");

  m.c0 = 0.0;
  m.exponent = 0.0;
  m.log_exponent = 2;
  EXPECT_DOUBLE_EQ(m.evaluate(8), 0.5 * 9.0);
  EXPECT_EQ(m.formula(), "0.5 * log2(P)^2");
}

TEST(ModelFitterTest, ConstantDataGivesConstantModel) {
  // Scatter of about 1% around 5.0, noise sigma 2%
  std::vector<double> y = {5.02, 4.97, 5.04, 4.99, 5.01, 4.96};
  std::vector<double> sigma(6, 0.1);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  EXPECT_TRUE(fit.best.is_constant());
  EXPECT_NEAR(fit.best.c0, 5.0, 0.02);
  EXPECT_NEAR(fit.best.evaluate(1000), 5.0, 0.02);
}

TEST(ModelFitterTest, RecoversSquareRootGrowth) {
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 1.0 + 0.2 * std::sqrt(p); }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  ASSERT_FALSE(fit.best.is_constant());
  EXPECT_DOUBLE_EQ(fit.best.exponent, 0.5);
  EXPECT_EQ(fit.best.log_exponent, 0);
  EXPECT_NEAR(fit.best.c0, 1.0, 1e-6);
  EXPECT_NEAR(fit.best.c1, 0.2, 1e-6);
  EXPECT_NEAR(fit.best.evaluate(1000), 1.0 + 0.2 * std::sqrt(1000.0), 1e-4);
  EXPECT_NEAR(fit.best.r2, 1.0, 1e-9);
  EXPECT_LT(fit.best.smape, 1e-6);
}

TEST(ModelFitterTest, RecoversLogarithmicGrowth) {
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 0.3 + 0.05 * std::log2(p); }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  ASSERT_FALSE(fit.best.is_constant());
  EXPECT_DOUBLE_EQ(fit.best.exponent, 0.0);
  EXPECT_EQ(fit.best.log_exponent, 1);
  EXPECT_NEAR(fit.best.c1, 0.05, 1e-6);
}

TEST(ModelFitterTest, RecoversLinearGrowthWithLog) {
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 2.0 + 0.001 * p * std::log2(p); }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  EXPECT_DOUBLE_EQ(fit.best.exponent, 1.0);
  EXPECT_EQ(fit.best.log_exponent, 1);
}

TEST(ModelFitterTest, StrongScalingTimeShrinks) {
  // Amdahl-like: serial part plus work divided among the processes
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 0.5 + 100.0 / p; }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  ASSERT_FALSE(fit.best.is_constant());
  EXPECT_DOUBLE_EQ(fit.best.exponent, -1.0);
  EXPECT_EQ(fit.best.log_exponent, 0);
  EXPECT_NEAR(fit.best.c0, 0.5, 1e-6);
  EXPECT_NEAR(fit.best.c1, 100.0, 1e-4);
  // Extrapolation approaches the serial part and never goes negative
  EXPECT_NEAR(fit.best.evaluate(1e6), 0.5, 1e-3);
}

TEST(ModelFitterTest, CoefficientsAreNeverNegative) {
  // Decreasing data: no growing term may be fitted with a negative factor
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 10.0 / std::sqrt(p); }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  for (const PerformanceModel& m : fit.alternatives) {
    EXPECT_GE(m.c0, 0.0);
    EXPECT_GE(m.evaluate(1e6), 0.0);
    // Only the saturating form has a negative factor, and it stays positive
    if (m.c1 < 0) {
      EXPECT_TRUE(m.is_saturating());
      EXPECT_LT(m.exponent, 0.0);
      EXPECT_GT(m.evaluate(1.0), 0.0);
    }
  }
  EXPECT_DOUBLE_EQ(fit.best.exponent, -0.5);
}

TEST(ModelFitterTest, TooFewPointsGiveConstant) {
  ModelFit fit = ModelFitter::fit({8, 64}, {1.0, 2.0}, {0.01, 0.01});
  EXPECT_TRUE(fit.best.is_constant());
  EXPECT_NEAR(fit.best.c0, 1.5, 0.5);
  EXPECT_TRUE(ModelFitter::fit({}, {}, {}).best.is_constant());
}

TEST(ModelFitterTest, NoisyDataKeepsSeveralAlternatives) {
  // Three points with 5% noise cannot tell growth laws apart
  std::vector<double> p = {8, 27, 64};
  std::vector<double> y = {1.10, 1.24, 1.57};
  std::vector<double> sigma = {0.055, 0.062, 0.078};
  ModelFit fit = ModelFitter::fit(p, y, sigma);
  EXPECT_GT(fit.alternatives.size(), 1u);
  auto range = fit.range(512);
  EXPECT_LE(range.first, fit.best.evaluate(512));
  EXPECT_GE(range.second, fit.best.evaluate(512));
  EXPECT_GT(range.second, range.first);
  // Inside the measured range the alternatives agree closely
  auto inner = fit.range(27);
  EXPECT_LT(inner.second - inner.first, 0.35);
}

TEST(PerformanceModellerTest, ModelsComputationAndCommunication) {
  SyntheticRuns runs(kProcs);
  ModellingOptions options;
  options.predict_procs = {512, 1000};
  ModellingResult r = PerformanceModeller::build(runs.scal, options);
  ASSERT_TRUE(r.valid());
  EXPECT_EQ(r.fit_points, 6u);
  EXPECT_EQ(r.procs, kProcs);

  const ComponentModel* compute = find(r, "compute");
  const ComponentModel* comm = find(r, "MPI_Allreduce");
  ASSERT_NE(compute, nullptr);
  ASSERT_NE(comm, nullptr);
  EXPECT_FALSE(compute->is_comm);
  EXPECT_TRUE(comm->is_comm);

  // 4000 samples at 1000 Hz: 4 s per process, at every scale
  EXPECT_TRUE(compute->fit.best.is_constant());
  EXPECT_NEAR(compute->fit.best.c0, 4.0, 1e-6);

  // 0.1 s + 0.06 s * log2(P)
  ASSERT_FALSE(comm->fit.best.is_constant());
  EXPECT_DOUBLE_EQ(comm->fit.best.exponent, 0.0);
  EXPECT_EQ(comm->fit.best.log_exponent, 1);
  ASSERT_EQ(comm->predictions.size(), 2u);
  EXPECT_NEAR(comm->predictions[0].value, 0.1 + 0.06 * 9.0, 0.01);
  EXPECT_LE(comm->predictions[0].low, comm->predictions[0].value);
  EXPECT_GE(comm->predictions[0].high, comm->predictions[0].value);

  // Aggregates
  EXPECT_NEAR(r.computation.measured[0], 4.001, 1e-6);
  EXPECT_NEAR(r.communication.measured[1], 0.1 + 0.06 * 3.0, 1e-6);
  EXPECT_NEAR(r.total.measured[1], 4.001 + 0.28, 1e-6);
  EXPECT_NEAR(r.total.predictions[1].value,
              4.001 + 0.1 + 0.06 * std::log2(1000.0), 0.03);

  // The component with 1 of ~4200 samples is below the 0.1% threshold
  EXPECT_EQ(find(r, "tiny"), nullptr);
  EXPECT_EQ(r.unmodelled, 1u);

  // Sorted by predicted time at the largest predicted scale
  ASSERT_GE(r.components.size(), 2u);
  EXPECT_EQ(r.components[0].name, "compute");
}

TEST(PerformanceModellerTest, HoldoutPredictsTheLargestScale) {
  SyntheticRuns runs(kProcs);
  ModellingOptions options;
  options.holdout = 1;
  ModellingResult r = PerformanceModeller::build(runs.scal, options);
  ASSERT_TRUE(r.valid());
  EXPECT_EQ(r.fit_points, 5u);
  const ComponentModel* comm = find(r, "MPI_Allreduce");
  ASSERT_NE(comm, nullptr);
  EXPECT_EQ(comm->fit.best.points, 5u);
  ASSERT_EQ(comm->holdout.size(), 1u);
  EXPECT_DOUBLE_EQ(comm->holdout[0].procs, 216.0);
  EXPECT_TRUE(comm->holdout[0].measured);
  EXPECT_NEAR(comm->holdout[0].actual, 0.1 + 0.06 * std::log2(216.0), 1e-3);
  EXPECT_LT(std::fabs(comm->holdout[0].error_pct), 2.0);
  // Default predictions: twice and four times the largest measured scale
  ASSERT_EQ(r.predict_procs.size(), 2u);
  EXPECT_DOUBLE_EQ(r.predict_procs[0], 432.0);
  EXPECT_DOUBLE_EQ(r.predict_procs[1], 864.0);
}

TEST(PerformanceModellerTest, MeasuredTimeCalibratesSamples) {
  // Two samples stand for the same time when the measured core time says so
  auto small = make_tree(2, {{{frame("main"), frame("compute")}, 1000}});
  auto mid = make_tree(4, {{{frame("main"), frame("compute")}, 800}});
  auto large = make_tree(8, {{{frame("main"), frame("compute")}, 500}});
  // 1 s per process in every run
  ScalabilityResult scal = ScalabilityAnalyzer::analyze(
      {{small.get(), 2, 2.0}, {mid.get(), 4, 4.0}, {large.get(), 8, 8.0}});
  ModellingResult r = PerformanceModeller::build(scal);
  const ComponentModel* compute = find(r, "compute");
  ASSERT_NE(compute, nullptr);
  for (double t : compute->measured) EXPECT_NEAR(t, 1.0, 1e-9);
  EXPECT_TRUE(compute->fit.best.is_constant());
}

TEST(PerformanceModellerTest, RejectsUnusableInput) {
  ScalabilityResult empty;
  EXPECT_FALSE(PerformanceModeller::build(empty).valid());
}

TEST(ModelFitterTest, PoorFitWidensTheRange) {
  // Not monotonic: no hypothesis fits, the constant is all that is left
  std::vector<double> y = {7.4, 6.4, 6.3, 7.1, 6.2, 7.3};
  std::vector<double> sigma(6, 0.05);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  EXPECT_GT(fit.best.cv_rel_error, 0.05);
  auto range = fit.range(1000);
  const double v = fit.best.evaluate(1000);
  EXPECT_LT(range.first, v * 0.96);
  EXPECT_GT(range.second, v * 1.04);
}

TEST(PerformanceModellerTest, ConfidenceReflectsAgreementOfModels) {
  SyntheticRuns runs(kProcs);
  ModellingOptions options;
  options.predict_procs = {432};
  ModellingResult r = PerformanceModeller::build(runs.scal, options);
  const ComponentModel* compute = find(r, "compute");
  ASSERT_NE(compute, nullptr);
  // Constant at six scales: nothing else is plausible
  EXPECT_EQ(compute->confidence, ModelConfidence::kHigh);
  // With too few points nothing can be said
  SyntheticRuns few({8, 64});
  ModellingResult r2 = PerformanceModeller::build(few.scal, options);
  const ComponentModel* c2 = find(r2, "compute");
  ASSERT_NE(c2, nullptr);
  EXPECT_EQ(c2->confidence, ModelConfidence::kLow);
}

TEST(ModelFitterTest, RecoversSaturation) {
  // Rises from 8 s and levels off at 22 s
  std::vector<double> y, sigma;
  const std::vector<double> procs = {8, 27, 64, 125, 216, 343};
  series(procs, [](double p) { return 22.0 - 112.0 / p; }, y, sigma);
  ModelFit fit = ModelFitter::fit(procs, y, sigma);
  ASSERT_TRUE(fit.best.is_saturating());
  EXPECT_DOUBLE_EQ(fit.best.exponent, -1.0);
  EXPECT_NEAR(fit.best.c0, 22.0, 1e-6);
  EXPECT_EQ(fit.best.growth(), "saturating");
  EXPECT_EQ(fit.best.formula(), "22 - 112 * P^-1");
  // Extrapolation is bounded by the plateau
  EXPECT_LT(fit.best.evaluate(1e6), 22.0 + 1e-9);
  EXPECT_NEAR(fit.best.evaluate(1000), 21.888, 1e-3);
}

TEST(ModelFitterTest, SaturationNeedsAVisiblePlateau) {
  // Steady growth without any levelling off must not be modelled as bounded
  std::vector<double> y, sigma;
  series(kProcs, [](double p) { return 1.0 + 0.2 * std::sqrt(p); }, y, sigma);
  ModelFit fit = ModelFitter::fit(kProcs, y, sigma);
  for (const PerformanceModel& m : fit.alternatives) {
    EXPECT_FALSE(m.is_saturating());
  }
}

TEST(PerformanceModellerTest, DependencySplitsWaitingFromCommunication) {
  // Process 0 computes for 5 s, all others for 4 s and then wait 1 s for it;
  // every process also spends 0.2 s communicating.
  std::vector<std::unique_ptr<PerformanceTree>> trees;
  std::vector<ScaleInput> inputs;
  for (size_t procs : {4u, 8u, 16u, 32u}) {
    auto tree = std::make_unique<PerformanceTree>(
        TreeBuildMode::kContextFree, SampleCountMode::kBoth);
    tree->set_process_count(procs);
    for (size_t p = 0; p < procs; ++p) {
      const uint64_t comp = p == 0 ? 5000 : 4000;
      const uint64_t comm = p == 0 ? 200 : 1200;
      tree->insert_call_stack({frame("main"), frame("compute")}, p, comp, comp * 1000.0);
      tree->insert_call_stack({frame("main"), frame("MPI_Waitall", kMpi)}, p, comm,
                              comm * 1000.0);
    }
    inputs.push_back({tree.get(), procs, 0.0});
    trees.push_back(std::move(tree));
  }
  ScalabilityResult scal = ScalabilityAnalyzer::analyze(inputs);
  ASSERT_EQ(scal.scales.size(), 4u);
  ASSERT_EQ(scal.scales[0].proc_total_samples.size(), 4u);
  EXPECT_EQ(scal.scales[0].proc_total_samples[0], 5200u);
  EXPECT_EQ(scal.scales[0].proc_comm_samples[1], 1200u);

  ModellingOptions options;
  options.predict_procs = {64};
  ModellingResult r = PerformanceModeller::build(scal, options);
  ASSERT_TRUE(r.dependency.available);
  const DependencyModel& dep = r.dependency;
  for (size_t s = 0; s < 4; ++s) {
    const double procs = static_cast<double>(scal.scales[s].num_procs);
    EXPECT_NEAR(dep.critical_computation.measured[s], 5.0, 1e-9);
    EXPECT_NEAR(dep.mean_computation.measured[s], 4.0 + 1.0 / procs, 1e-9);
    EXPECT_NEAR(dep.waiting.measured[s], 1.0 - 1.0 / procs, 1e-9);
    EXPECT_NEAR(dep.communication.measured[s], 0.2, 1e-9);
    EXPECT_NEAR(dep.program.measured[s], 5.2, 1e-9);
  }
  EXPECT_TRUE(dep.program.composite);
  ASSERT_EQ(dep.program.predictions.size(), 1u);
  EXPECT_NEAR(dep.program.predictions[0].value, 5.2, 0.05);
  // The plain communication aggregate mixes waiting in: about 1.2 s
  EXPECT_GT(r.communication.measured[3], 1.1);
}
