// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#include <gtest/gtest.h>

#include <cmath>
#include <string>
#include <vector>

#include "analysis/comm_volume_model.h"

using namespace perflow::analysis;

namespace {

/// A 3D stencil code on k^3 processes: every process exchanges one message
/// per neighbour and step with Isend, and calls Allreduce once per step.
CommVolumeInput stencil_run(int k, int steps) {
  CommVolumeInput in;
  const int procs = k * k * k;
  in.num_procs = static_cast<size_t>(procs);
  // Mean number of neighbours of a process in a k^3 grid
  const double neighbours = std::pow(3.0 - 2.0 / k, 3) - 1.0;

  CommContextRecord send;
  send.function = "MPI_Isend";
  send.path = {"main", "exchange"};
  send.calls = neighbours * steps * procs;
  send.bytes = send.calls * 8000.0;
  send.time_s = 0.001 * procs;
  send.procs = static_cast<size_t>(procs);
  in.records.push_back(send);

  CommContextRecord reduce;
  reduce.function = "MPI_Allreduce";
  reduce.path = {"main", "timestep"};
  reduce.calls = static_cast<double>(steps) * procs;
  reduce.bytes = reduce.calls * 8.0;
  reduce.time_s = 0.01 * procs * std::log2(static_cast<double>(procs));
  reduce.procs = static_cast<size_t>(procs);
  in.records.push_back(reduce);

  // A context only half of the processes run
  CommContextRecord wait;
  wait.function = "MPI_Wait";
  wait.path = {"main", "boundary"};
  wait.calls = 10.0 * (procs / 2);
  wait.procs = static_cast<size_t>(procs / 2);
  in.records.push_back(wait);
  return in;
}

const CommVolumeEntry* find(const std::vector<CommVolumeEntry>& entries,
                            const std::string& function) {
  for (const CommVolumeEntry& e : entries) {
    if (e.function == function) return &e;
  }
  return nullptr;
}

}  // namespace

TEST(CommVolumeModelTest, ModelsCallsAndBytesPerProcess) {
  std::vector<CommVolumeInput> inputs;
  for (int k : {6, 2, 4, 3, 5}) inputs.push_back(stencil_run(k, 300));  // unsorted
  CommVolumeOptions options;
  options.modelling.predict_procs = {1000};
  CommVolumeResult r = CommVolumeModeller::build(inputs, options);
  ASSERT_TRUE(r.valid());
  EXPECT_EQ(r.frame.procs, (std::vector<double>{8, 27, 64, 125, 216}));
  ASSERT_EQ(r.contexts.size(), 3u);
  ASSERT_EQ(r.functions.size(), 3u);

  // Allreduce: 300 calls per process at every scale
  const CommVolumeEntry* reduce = find(r.contexts, "MPI_Allreduce");
  ASSERT_NE(reduce, nullptr);
  EXPECT_EQ(reduce->path, (std::vector<std::string>{"main", "timestep"}));
  EXPECT_TRUE(reduce->calls.fit.best.is_constant());
  EXPECT_NEAR(reduce->calls.fit.best.c0, 300.0, 1e-6);
  EXPECT_NEAR(reduce->bytes.predictions[0].value, 2400.0, 1e-3);
  EXPECT_NEAR(reduce->time_s[0], 0.03, 1e-9);

  // Isend: bounded by 26 neighbours; at 10^3 processes 21.95 on average.
  // The exact law has three terms (1/k, 1/k^2, 1/k^3); the one-term
  // saturating model gets within 6% at 4.6 times the largest measured scale.
  const CommVolumeEntry* send = find(r.contexts, "MPI_Isend");
  ASSERT_NE(send, nullptr);
  EXPECT_NEAR(send->calls.measured[0], 7.0 * 300, 1e-6);
  EXPECT_TRUE(send->calls.fit.best.is_saturating()) << send->calls.formula;
  const double expected = (std::pow(2.8, 3) - 1.0) * 300;
  EXPECT_NEAR(send->calls.predictions[0].value, expected, 0.06 * expected);
  EXPECT_LT(send->calls.predictions[0].value, 26.0 * 300);  // below the bound
  EXPECT_NEAR(send->bytes.predictions[0].value, expected * 8000, 0.06 * expected * 8000);
  EXPECT_TRUE(send->has_bytes);

  // Wait: 5 calls per process on average, in half of the processes
  const CommVolumeEntry* wait = find(r.contexts, "MPI_Wait");
  ASSERT_NE(wait, nullptr);
  EXPECT_NEAR(wait->calls.measured[0], 5.0, 1e-9);
  EXPECT_NEAR(wait->proc_share[0], 0.5, 1e-9);
  EXPECT_FALSE(wait->has_bytes);

  // Totals and ordering
  EXPECT_NEAR(r.total.calls.measured[0], 2100.0 + 300.0 + 5.0, 1e-6);
  EXPECT_EQ(r.contexts[0].function, "MPI_Isend");   // most bytes
  EXPECT_EQ(r.functions[0].function, "MPI_Isend");  // most calls
}

TEST(CommVolumeModelTest, HoldoutPredictsLargestScale) {
  std::vector<CommVolumeInput> inputs;
  for (int k : {2, 3, 4, 5, 6}) inputs.push_back(stencil_run(k, 300));
  CommVolumeOptions options;
  options.modelling.holdout = 1;
  CommVolumeResult r = CommVolumeModeller::build(inputs, options);
  EXPECT_EQ(r.frame.fit_points, 4u);
  const CommVolumeEntry* send = find(r.contexts, "MPI_Isend");
  ASSERT_NE(send, nullptr);
  ASSERT_EQ(send->calls.holdout.size(), 1u);
  EXPECT_DOUBLE_EQ(send->calls.holdout[0].procs, 216.0);
  EXPECT_LT(std::fabs(send->calls.holdout[0].error_pct), 5.0);
}

TEST(CommVolumeModelTest, RejectsUnusableInput) {
  EXPECT_FALSE(CommVolumeModeller::build({}).valid());
  EXPECT_FALSE(CommVolumeModeller::build({stencil_run(2, 10)}).valid());
}

TEST(CommTimingTest, SummarizesOverlapWindows) {
  // Irecv, Isend, 0.5 s of computation, Waitall(2) blocking 0.2 s; later an
  // Allreduce outside any window.
  std::vector<CommEvent> events;
  auto add = [&](const char* f, double start, double dur, double req) {
    CommEvent e;
    e.kind = CommEvent::classify(f);
    e.start_s = start;
    e.duration_s = dur;
    e.requests = req;
    events.push_back(e);
  };
  add("MPI_Irecv", 1.0, 0.01, 0);
  add("MPI_Isend", 1.01, 0.01, 0);
  add("MPI_Waitall", 1.52, 0.2, 2);
  add("MPI_Allreduce", 2.0, 0.3, 0);
  add("MPI_Irecv", 3.0, 0.0, 0);
  add("MPI_Barrier", 3.1, 0.1, 0);
  add("MPI_Wait", 3.4, 0.1, 1);
  CommRankTiming t = CommRankTiming::summarize(events);
  EXPECT_EQ(t.windows, 2u);
  EXPECT_NEAR(t.span_s, 2.5, 1e-12);
  EXPECT_NEAR(t.mpi_s, 0.72, 1e-12);
  EXPECT_NEAR(t.computation_s(), 1.78, 1e-12);
  EXPECT_NEAR(t.window_s, 0.72 + 0.5, 1e-12);
  EXPECT_NEAR(t.window_post_s, 0.02, 1e-12);
  EXPECT_NEAR(t.window_blocked_s, 0.3, 1e-12);
  EXPECT_NEAR(t.window_other_s, 0.1, 1e-12);
  EXPECT_NEAR(t.overlap_s(), 0.5 + 0.3, 1e-12);
  EXPECT_EQ(CommEvent::classify("MPI_Allreduce"), CommEvent::kOther);
}

TEST(CommTimingTest, DependencyAndVolumeToTime) {
  // Process 0 computes 5 s, the others 4 s and wait 1 s. Besides waiting,
  // every process spends 2 us per call and 1 ns per byte in MPI.
  std::vector<CommVolumeInput> volumes;
  std::vector<CommTimingInput> timings;
  for (int k : {2, 3, 4, 5, 6}) {
    CommVolumeInput v = stencil_run(k, 300);
    double calls = 0, bytes = 0;
    for (const CommContextRecord& rec : v.records) {
      calls += rec.calls;
      bytes += rec.bytes;
    }
    const double comm = (2e-6 * calls + 1e-9 * bytes) / v.num_procs;
    CommTimingInput t;
    t.num_procs = v.num_procs;
    for (size_t p = 0; p < v.num_procs; ++p) {
      CommRankTiming rank;
      const double comp = p == 0 ? 5.0 : 4.0;
      rank.mpi_s = comm + (5.0 - comp);
      rank.span_s = comp + rank.mpi_s;
      rank.window_s = 2.0;
      rank.window_blocked_s = 0.5;
      rank.windows = 300;
      t.ranks.push_back(rank);
    }
    volumes.push_back(v);
    timings.push_back(t);
  }
  CommVolumeOptions options;
  options.modelling.holdout = 1;
  CommVolumeResult volume = CommVolumeModeller::build(volumes, options);
  CommTimingResult r = CommVolumeModeller::build_timing(timings, volume, options);
  ASSERT_TRUE(r.available);
  for (size_t s = 0; s < 5; ++s) {
    const double procs = volume.frame.procs[s];
    EXPECT_NEAR(r.critical_computation.measured[s], 5.0, 1e-9);
    EXPECT_NEAR(r.waiting.measured[s], 1.0 - 1.0 / procs, 1e-9);
    EXPECT_NEAR(r.waiting_max[s], 1.0, 1e-9);
    EXPECT_EQ(r.critical_rank[s], 0u);
    EXPECT_NEAR(r.overlap_share[s], 0.75, 1e-9);
  }
  EXPECT_NEAR(r.seconds_per_call, 2e-6, 2e-7);
  EXPECT_NEAR(r.seconds_per_byte, 1e-9, 1e-10);
  ASSERT_EQ(r.communication_from_volume.holdout.size(), 1u);
  EXPECT_LT(std::fabs(r.communication_from_volume.holdout[0].error_pct), 5.0);
  ASSERT_EQ(r.program_from_volume.holdout.size(), 1u);
  EXPECT_LT(std::fabs(r.program_from_volume.holdout[0].error_pct), 1.0);

  // Runs that do not match the volume result are refused
  timings.pop_back();
  EXPECT_FALSE(CommVolumeModeller::build_timing(timings, volume, options).available);
}
