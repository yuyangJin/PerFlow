// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file comm_volume_model.h
/// @brief Models of the communication volume of every calling context
///
/// The time a process spends inside MPI calls depends on the machine and on
/// the other processes (see performance_model.h). The amount of communication
/// does not: how often a call is made and how many bytes it moves follow from
/// the algorithm and the decomposition of the problem. These quantities are
/// recorded exactly by the communication sampler (mpi_comm_sampler.cpp) and
/// change smoothly with the number of processes, so they can be modelled and
/// extrapolated with far less data than time.
///
/// For every calling context of every communication function, and for every
/// function and the whole program, two models of the form used in
/// performance_model.h are fitted against the process count P:
///   calls per process, bytes per process.
/// The measured time per call is reported next to them, so that a time that
/// grows faster than the volume (waiting, contention) is visible at a glance.
///
/// Timing. When every call was recorded (no sampling, no dropped records) the
/// time line of each process is known, and three more things are derived:
///
///  - Dependency. computation of a process = its run time - its time in MPI.
///    Processes that finish computing early wait for the slowest one, so
///        waiting       = computation of the slowest - mean computation
///        communication = mean time in MPI - waiting
///    and the program takes (slowest computation + communication).
///  - Overlap. A window opens when a process posts a non-blocking operation
///    while none is outstanding and closes when the last outstanding request
///    is completed by MPI_Wait/MPI_Waitall. Inside a window the process is
///    posting, blocked in a completion call, in another MPI call, or
///    computing; the last is computation that overlaps with the transfers.
///    Transfers that fit into it cost no run time; the blocked part is what
///    could not be hidden.
///  - Volume to time. communication is explained by the volume,
///        communication = a * calls + b * bytes       (a, b >= 0),
///    with the two machine coefficients fitted over the measured scales. The
///    prediction for a new scale then uses the volume models, which
///    extrapolate far more reliably than a curve through the time itself.

#ifndef PERFLOW_ANALYSIS_COMM_VOLUME_MODEL_H_
#define PERFLOW_ANALYSIS_COMM_VOLUME_MODEL_H_

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <string>
#include <utility>
#include <vector>

#include "analysis/performance_model.h"

namespace perflow {
namespace analysis {

/// What the communication sampler recorded for one calling context, summed
/// over the processes of one run.
struct CommContextRecord {
  std::string function;           ///< e.g. "MPI_Isend"
  std::vector<std::string> path;  ///< Callers, outermost first
  double calls = 0.0;
  double bytes = 0.0;
  double time_s = 0.0;
  size_t procs = 0;  ///< Processes in which the context occurred
};

/// One run of the program.
struct CommVolumeInput {
  size_t num_procs = 0;
  std::vector<CommContextRecord> records;
};

/// Models of one context, of one function, or of everything.
struct CommVolumeEntry {
  std::string function;           ///< Empty for the totals
  std::vector<std::string> path;  ///< Empty for per-function and total entries
  ComponentModel calls;           ///< Calls per process
  ComponentModel bytes;           ///< Bytes per process
  std::vector<double> time_s;     ///< Measured time per process at every scale
  std::vector<double> proc_share; ///< Share of processes with this context
  bool has_bytes = false;         ///< The function moves data it can size
};

/// Result of the communication volume modelling.
struct CommVolumeResult {
  ModellingResult frame;  ///< procs, fit_points and predict_procs
  CommVolumeEntry total;
  std::vector<CommVolumeEntry> functions;  ///< Most calls first
  std::vector<CommVolumeEntry> contexts;   ///< Most bytes, then calls, first

  bool valid() const noexcept { return frame.fit_points > 0; }
};

/// One MPI call on the time line of a process.
struct CommEvent {
  enum Kind { kPost, kComplete, kOther };
  Kind kind = kOther;
  double start_s = 0.0;
  double duration_s = 0.0;
  double requests = 0.0;  ///< Requests completed (kComplete only)

  /// Kind of a communication function, by name.
  static Kind classify(const std::string& function) {
    if (function == "MPI_Isend" || function == "MPI_Irecv" ||
        function == "MPI_Issend" || function == "MPI_Ibsend" ||
        function == "MPI_Irsend") {
      return kPost;
    }
    if (function == "MPI_Wait" || function == "MPI_Waitall" ||
        function == "MPI_Waitany") {
      return kComplete;
    }
    return kOther;
  }
};

/// Time line of one process, summarised.
struct CommRankTiming {
  double span_s = 0.0;  ///< First call start to last call end
  double mpi_s = 0.0;   ///< Time inside MPI calls
  double window_s = 0.0;          ///< With non-blocking requests outstanding
  double window_post_s = 0.0;     ///< ... posting them
  double window_blocked_s = 0.0;  ///< ... blocked in MPI_Wait/MPI_Waitall
  double window_other_s = 0.0;    ///< ... in other MPI calls
  size_t windows = 0;

  double computation_s() const noexcept { return std::max(0.0, span_s - mpi_s); }
  /// Computation while requests were outstanding
  double overlap_s() const noexcept {
    return std::max(0.0, window_s - window_post_s - window_blocked_s - window_other_s);
  }

  /// Summarise the calls of one process, given in the order they were made.
  static CommRankTiming summarize(const std::vector<CommEvent>& events) {
    CommRankTiming t;
    if (events.empty()) return t;
    double outstanding = 0.0, window_start = 0.0, last_end = events.front().start_s;
    for (const CommEvent& e : events) {
      const double end = e.start_s + e.duration_s;
      t.mpi_s += e.duration_s;
      last_end = std::max(last_end, end);
      const bool open = outstanding > 0.0;
      if (e.kind == CommEvent::kPost) {
        if (!open) {
          window_start = e.start_s;
          ++t.windows;
        }
        t.window_post_s += e.duration_s;
        outstanding += 1.0;
      } else if (e.kind == CommEvent::kComplete) {
        if (open) {
          t.window_blocked_s += e.duration_s;
          outstanding = std::max(0.0, outstanding - std::max(1.0, e.requests));
          if (outstanding <= 0.0) t.window_s += end - window_start;
        }
      } else if (open) {
        t.window_other_s += e.duration_s;
      }
    }
    if (outstanding > 0.0) t.window_s += last_end - window_start;  // never completed
    t.span_s = last_end - events.front().start_s;
    return t;
  }
};

/// Time lines of all processes of one run.
struct CommTimingInput {
  size_t num_procs = 0;
  std::vector<CommRankTiming> ranks;
};

/// Dependency, overlap and volume-to-time models (see the file comment). All
/// series are seconds per process against the frame of the volume result.
struct CommTimingResult {
  bool available = false;
  // Dependency
  ComponentModel critical_computation;  ///< Slowest process
  ComponentModel mean_computation;
  ComponentModel waiting;        ///< Mean wait for slower processes
  ComponentModel communication;  ///< Time in MPI that is not waiting
  ComponentModel program;        ///< critical_computation + communication
  std::vector<size_t> critical_rank;       ///< Slowest process at every scale
  std::vector<double> waiting_max;         ///< Longest wait of a process
  // Overlap
  ComponentModel window;      ///< Time with requests outstanding
  ComponentModel overlapped;  ///< Computation inside the windows
  ComponentModel blocked;     ///< Blocked in completion calls inside them
  std::vector<double> overlap_share;  ///< overlapped / window at every scale
  // Volume to time
  double seconds_per_call = 0.0;
  double seconds_per_byte = 0.0;
  ComponentModel communication_from_volume;  ///< a * calls(P) + b * bytes(P)
  ComponentModel program_from_volume;  ///< critical_computation + the above
};

/// Tunable parameters.
struct CommVolumeOptions {
  ModellingOptions modelling;
  /// Relative uncertainty of a volume. Counts are exact; this covers what an
  /// adaptive sampling run estimates and keeps the weights finite.
  double relative_noise = 0.01;
  /// Relative run-to-run variation of a time, and the resolution of one.
  double time_relative_noise = 0.02;
  double time_absolute_noise = 1e-3;
};

class CommVolumeModeller {
 public:
  static CommVolumeResult build(std::vector<CommVolumeInput> inputs,
                                CommVolumeOptions options = {}) {
    CommVolumeResult result;
    inputs.erase(std::remove_if(inputs.begin(), inputs.end(),
                                [](const CommVolumeInput& in) {
                                  return in.num_procs == 0;
                                }),
                 inputs.end());
    std::sort(inputs.begin(), inputs.end(),
              [](const CommVolumeInput& a, const CommVolumeInput& b) {
                return a.num_procs < b.num_procs;
              });
    const size_t n = inputs.size();
    if (n < 2) return result;
    // Volumes are constant, bounded or growing, never a hump
    options.modelling.fit.monotonic_terms_only = true;

    ModellingResult& frame = result.frame;
    for (const CommVolumeInput& in : inputs) {
      frame.procs.push_back(static_cast<double>(in.num_procs));
    }
    const size_t holdout = std::min(options.modelling.holdout, n - 1);
    frame.fit_points = n - holdout;
    frame.predict_procs = options.modelling.predict_procs;
    if (frame.predict_procs.empty()) {
      frame.predict_procs = {2.0 * frame.procs.back(), 4.0 * frame.procs.back()};
    }
    std::sort(frame.predict_procs.begin(), frame.predict_procs.end());

    // Per-process means of every context, function and of everything
    struct Series {
      std::vector<double> calls, bytes, time, share;
      explicit Series(size_t n = 0)
          : calls(n, 0.0), bytes(n, 0.0), time(n, 0.0), share(n, 0.0) {}
    };
    std::map<std::pair<std::string, std::vector<std::string>>, Series> by_context;
    std::map<std::string, Series> by_function;
    Series total(n);
    for (size_t s = 0; s < n; ++s) {
      const double procs = static_cast<double>(inputs[s].num_procs);
      for (const CommContextRecord& rec : inputs[s].records) {
        auto ctx = by_context.emplace(std::make_pair(rec.function, rec.path), Series(n));
        auto fn = by_function.emplace(rec.function, Series(n));
        for (Series* series : {&ctx.first->second, &fn.first->second, &total}) {
          series->calls[s] += rec.calls / procs;
          series->bytes[s] += rec.bytes / procs;
          series->time[s] += rec.time_s / procs;
        }
        ctx.first->second.share[s] += static_cast<double>(rec.procs) / procs;
      }
    }

    auto make = [&](const std::string& function,
                    const std::vector<std::string>& path, const Series& series) {
      CommVolumeEntry e;
      e.function = function;
      e.path = path;
      e.time_s = series.time;
      e.proc_share = series.share;
      const std::string label = function.empty() ? "[all communication]" : function;
      fit(e.calls, label + " calls", series.calls, 0.5, frame, options);
      fit(e.bytes, label + " bytes", series.bytes, 1.0, frame, options);
      for (double b : series.bytes) e.has_bytes = e.has_bytes || b > 0;
      return e;
    };
    result.total = make("", {}, total);
    for (const auto& kv : by_function) {
      result.functions.push_back(make(kv.first, {}, kv.second));
    }
    for (const auto& kv : by_context) {
      result.contexts.push_back(make(kv.first.first, kv.first.second, kv.second));
    }
    std::sort(result.functions.begin(), result.functions.end(),
              [](const CommVolumeEntry& a, const CommVolumeEntry& b) {
                return a.calls.measured.back() > b.calls.measured.back();
              });
    std::sort(result.contexts.begin(), result.contexts.end(),
              [](const CommVolumeEntry& a, const CommVolumeEntry& b) {
                if (a.bytes.measured.back() != b.bytes.measured.back()) {
                  return a.bytes.measured.back() > b.bytes.measured.back();
                }
                return a.calls.measured.back() > b.calls.measured.back();
              });
    return result;
  }

  /// Dependency, overlap and volume-to-time models from complete time lines.
  /// `inputs` must be the runs `volume` was built from (any order).
  static CommTimingResult build_timing(std::vector<CommTimingInput> inputs,
                                       const CommVolumeResult& volume,
                                       const CommVolumeOptions& options = {}) {
    CommTimingResult r;
    const ModellingResult& frame = volume.frame;
    std::sort(inputs.begin(), inputs.end(),
              [](const CommTimingInput& a, const CommTimingInput& b) {
                return a.num_procs < b.num_procs;
              });
    const size_t n = frame.procs.size();
    if (!volume.valid() || inputs.size() != n) return r;
    for (size_t s = 0; s < n; ++s) {
      if (static_cast<double>(inputs[s].num_procs) != frame.procs[s] ||
          inputs[s].ranks.size() != inputs[s].num_procs) {
        return r;
      }
    }

    std::vector<double> crit(n), mean(n), wait(n), comm(n), win(n), over(n), block(n);
    r.critical_rank.assign(n, 0);
    r.waiting_max.assign(n, 0.0);
    r.overlap_share.assign(n, 0.0);
    for (size_t s = 0; s < n; ++s) {
      const double procs = static_cast<double>(inputs[s].num_procs);
      double comp_sum = 0, comp_max = -1, comp_min = 0, mpi_sum = 0;
      for (size_t p = 0; p < inputs[s].ranks.size(); ++p) {
        const CommRankTiming& t = inputs[s].ranks[p];
        const double comp = t.computation_s();
        comp_sum += comp;
        mpi_sum += t.mpi_s;
        if (comp > comp_max) {
          comp_max = comp;
          r.critical_rank[s] = p;
        }
        comp_min = p == 0 ? comp : std::min(comp_min, comp);
        win[s] += t.window_s / procs;
        over[s] += t.overlap_s() / procs;
        block[s] += t.window_blocked_s / procs;
      }
      crit[s] = comp_max;
      mean[s] = comp_sum / procs;
      const double mean_mpi = mpi_sum / procs;
      wait[s] = std::min(comp_max - mean[s], mean_mpi);
      comm[s] = mean_mpi - wait[s];
      r.waiting_max[s] = comp_max - comp_min;
      r.overlap_share[s] = win[s] > 0 ? over[s] / win[s] : 0.0;
    }

    ModellingOptions time_options = options.modelling;
    auto fit_time = [&](ComponentModel& cm, const char* name, bool is_comm,
                        const std::vector<double>& values) {
      cm.name = name;
      cm.is_comm = is_comm;
      cm.measured = values;
      cm.sigma.clear();
      for (double v : values) {
        cm.sigma.push_back(options.time_relative_noise * v + options.time_absolute_noise);
      }
      PerformanceModeller::fit_values(cm, frame, time_options);
    };
    fit_time(r.critical_computation, "[computation of the slowest process]", false, crit);
    fit_time(r.mean_computation, "[mean computation]", false, mean);
    fit_time(r.waiting, "[waiting for slower processes]", true, wait);
    fit_time(r.communication, "[communication without waiting]", true, comm);
    fit_time(r.window, "[non-blocking requests outstanding]", true, win);
    fit_time(r.overlapped, "[computation overlapping with transfers]", false, over);
    fit_time(r.blocked, "[blocked completing requests]", true, block);

    r.program = sum("[program: slowest computation + communication]",
                    r.critical_computation, r.communication, frame);

    // communication = a * calls + b * bytes over the fitted scales, a, b >= 0
    const std::vector<double>& calls = volume.total.calls.measured;
    const std::vector<double>& bytes = volume.total.bytes.measured;
    const size_t m = frame.fit_points;
    double scc = 0, scb = 0, sbb = 0, scy = 0, sby = 0;
    for (size_t s = 0; s < m; ++s) {
      const double w = 1.0 / (r.communication.sigma[s] * r.communication.sigma[s]);
      scc += w * calls[s] * calls[s];
      scb += w * calls[s] * bytes[s];
      sbb += w * bytes[s] * bytes[s];
      scy += w * calls[s] * comm[s];
      sby += w * bytes[s] * comm[s];
    }
    double a = 0, b = 0;
    const double det = scc * sbb - scb * scb;
    if (det > 1e-12 * scc * sbb) {
      a = (scy * sbb - sby * scb) / det;
      b = (sby * scc - scy * scb) / det;
    }
    if (!(a >= 0.0) || !(b >= 0.0) || !(det > 1e-12 * scc * sbb)) {
      // One coefficient only: the one that leaves the smaller residual
      const double a1 = scc > 0 ? std::max(0.0, scy / scc) : 0.0;
      const double b1 = sbb > 0 ? std::max(0.0, sby / sbb) : 0.0;
      double ra = 0, rb = 0;
      for (size_t s = 0; s < m; ++s) {
        const double w = 1.0 / (r.communication.sigma[s] * r.communication.sigma[s]);
        ra += w * (comm[s] - a1 * calls[s]) * (comm[s] - a1 * calls[s]);
        rb += w * (comm[s] - b1 * bytes[s]) * (comm[s] - b1 * bytes[s]);
      }
      if (ra <= rb) {
        a = a1;
        b = 0.0;
      } else {
        a = 0.0;
        b = b1;
      }
    }
    r.seconds_per_call = a;
    r.seconds_per_byte = b;

    ComponentModel& cv = r.communication_from_volume;
    cv.name = "[communication from volume]";
    cv.is_comm = true;
    cv.composite = true;
    cv.measured = comm;
    cv.sigma = r.communication.sigma;
    {
      char text[160];
      std::snprintf(text, sizeof(text), "%.4g s * calls(P) + %.4g s * bytes(P)", a, b);
      cv.formula = text;
    }
    const ComponentModel& vc = volume.total.calls;
    const ComponentModel& vb = volume.total.bytes;
    for (size_t s = 0; s < n; ++s) cv.fitted.push_back(a * vc.fitted[s] + b * vb.fitted[s]);
    auto combine = [&](const ModelPrediction& pc, const ModelPrediction& pb) {
      ModelPrediction pr;
      pr.procs = pc.procs;
      pr.value = a * pc.value + b * pb.value;
      pr.low = a * pc.low + b * pb.low;
      pr.high = a * pc.high + b * pb.high;
      return pr;
    };
    for (size_t i = 0; i < vc.holdout.size() && i < vb.holdout.size(); ++i) {
      ModelPrediction pr = combine(vc.holdout[i], vb.holdout[i]);
      pr.measured = true;
      pr.actual = comm[m + i];
      pr.error_pct = pr.actual > 0 ? 100.0 * (pr.value - pr.actual) / pr.actual : 0.0;
      cv.holdout.push_back(pr);
    }
    for (size_t i = 0; i < vc.predictions.size() && i < vb.predictions.size(); ++i) {
      cv.predictions.push_back(combine(vc.predictions[i], vb.predictions[i]));
    }
    finish_composite(cv, frame);
    cv.fit.best.cv_rel_error =
        std::max(vc.fit.best.cv_rel_error, vb.fit.best.cv_rel_error);
    cv.confidence = std::max(vc.confidence, vb.confidence);

    r.program_from_volume =
        sum("[program: slowest computation + communication from volume]",
            r.critical_computation, cv, frame);
    r.available = true;
    return r;
  }

 private:
  /// Fit error of a composite over the fitted scales.
  static void finish_composite(ComponentModel& cm, const ModellingResult& frame) {
    double smape = 0;
    const size_t m = frame.fit_points;
    for (size_t s = 0; s < m; ++s) {
      const double denom = std::fabs(cm.measured[s]) + std::fabs(cm.fitted[s]);
      if (denom > 0) smape += 2.0 * std::fabs(cm.measured[s] - cm.fitted[s]) / denom;
    }
    cm.fit.best.smape = m ? 100.0 * smape / static_cast<double>(m) : 0.0;
    cm.fit.best.points = m;
  }

  /// The sum of two modelled series.
  static ComponentModel sum(const char* name, const ComponentModel& a,
                            const ComponentModel& b, const ModellingResult& frame) {
    ComponentModel cm;
    cm.name = name;
    cm.composite = true;
    cm.formula = "(" + a.formula + ") + (" + b.formula + ")";
    for (size_t s = 0; s < a.measured.size(); ++s) {
      cm.measured.push_back(a.measured[s] + b.measured[s]);
      cm.sigma.push_back(std::sqrt(a.sigma[s] * a.sigma[s] + b.sigma[s] * b.sigma[s]));
      cm.fitted.push_back(a.fitted[s] + b.fitted[s]);
    }
    auto add = [](const ModelPrediction& x, const ModelPrediction& y, bool measured) {
      ModelPrediction pr;
      pr.procs = x.procs;
      pr.value = x.value + y.value;
      pr.low = x.low + y.low;
      pr.high = x.high + y.high;
      pr.measured = measured;
      pr.actual = measured ? x.actual + y.actual : 0.0;
      pr.error_pct = measured && pr.actual > 0
                         ? 100.0 * (pr.value - pr.actual) / pr.actual
                         : 0.0;
      return pr;
    };
    for (size_t i = 0; i < a.holdout.size() && i < b.holdout.size(); ++i) {
      cm.holdout.push_back(add(a.holdout[i], b.holdout[i], true));
    }
    for (size_t i = 0; i < a.predictions.size() && i < b.predictions.size(); ++i) {
      cm.predictions.push_back(add(a.predictions[i], b.predictions[i], false));
    }
    finish_composite(cm, frame);
    cm.fit.best.cv_rel_error = std::max(a.fit.best.cv_rel_error, b.fit.best.cv_rel_error);
    cm.confidence = std::max(a.confidence, b.confidence);
    return cm;
  }

  static void fit(ComponentModel& cm, const std::string& name,
                  const std::vector<double>& values, double absolute_noise,
                  const ModellingResult& frame, const CommVolumeOptions& options) {
    cm.name = name;
    cm.is_comm = true;
    cm.measured = values;
    cm.sigma.clear();
    for (double v : values) {
      cm.sigma.push_back(options.relative_noise * v + absolute_noise);
    }
    PerformanceModeller::fit_values(cm, frame, options.modelling);
  }
};

}  // namespace analysis
}  // namespace perflow

#endif  // PERFLOW_ANALYSIS_COMM_VOLUME_MODEL_H_
