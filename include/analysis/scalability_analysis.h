// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file scalability_analysis.h
/// @brief Scalability bottleneck detection across runs at different scales
///
/// The analysis takes the performance trees of the same program sampled at
/// several process counts and answers: how well does the program scale, and
/// which call paths are responsible for the loss?
///
/// Method:
/// 1. The trees are merged into one tree keyed by the call path of function
///    names (addresses differ between runs). Frames inside communication
///    libraries are collapsed into the outermost communication call, so a loss
///    is reported for e.g. "main -> CommSend -> MPI_Waitall" rather than for
///    library internals.
/// 2. For every node the sampled core time T(P) (all processes together) is
///    compared with what ideal scaling from the smallest run P0 predicts:
///      weak scaling   (work per process fixed): T_ideal(P) = T(P0) * P / P0
///      strong scaling (total work fixed):       T_ideal(P) = T(P0)
///    loss(P) = T(P) - T_ideal(P). With self (exclusive) time the losses of
///    all nodes add up exactly to the loss of the whole program, so every
///    node's share of the total loss is well defined.
/// 3. Nodes are ranked by their loss. A node is reported as a bottleneck only
///    if the loss exceeds both the sampling noise and a minimum share of the
///    run time.
/// 4. With three or more scales the growth exponent alpha of the per-process
///    time t(P) ~ P^alpha is fitted (ideal: 0 for weak, -1 for strong scaling).

#ifndef PERFLOW_ANALYSIS_SCALABILITY_ANALYSIS_H_
#define PERFLOW_ANALYSIS_SCALABILITY_ANALYSIS_H_

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <functional>
#include <limits>
#include <map>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "analysis/performance_tree.h"

namespace perflow {
namespace analysis {

/// How the problem size changes with the number of processes.
enum class ScalingMode {
  kWeak,    ///< Work per process is constant
  kStrong,  ///< Total work is constant
};

/// One run of the program.
struct ScaleInput {
  const PerformanceTree* tree = nullptr;
  size_t num_procs = 0;
  /// Measured wall time of the sampled region, summed over all processes
  /// (0 if unknown). When given, sample counts of this run are converted to
  /// seconds with it instead of the nominal sampling frequency. This matters
  /// for samplers that fire every N CPU cycles: at larger scales the clock
  /// frequency usually drops, so a sample stands for more time.
  double core_time_s = 0.0;
};

/// Tunable parameters of the analysis.
struct ScalabilityOptions {
  ScalingMode mode = ScalingMode::kWeak;
  /// Nominal sampling frequency; converts sample counts to seconds for runs
  /// without a measured core time (those must share the same frequency).
  double sampling_freq_hz = 1000.0;
  /// A bottleneck must lose at least this share of the largest run's time.
  double min_loss_pct = 0.1;
  /// ... and the loss must exceed this many standard deviations of the
  /// sampling noise (sample counts are treated as Poisson distributed).
  double min_z_score = 3.0;
  /// Decides whether a library belongs to the communication layer.
  /// Defaults to is_communication_library().
  std::function<bool(const std::string&)> is_comm_library;
};

/// Default classification of communication libraries (MPI and its transports).
inline bool is_communication_library(const std::string& library) {
  static const char* const kPatterns[] = {
      "libmpi",  "libmpich", "libopen-pal", "libopen-rte", "mca_",
      "libucp",  "libuct",   "libucs",      "libucm",      "libfabric",
      "libpmix", "libpsm",   "libmlx",      "libibverbs",  "libhcoll"};
  const size_t slash = library.find_last_of('/');
  const std::string base =
      slash == std::string::npos ? library : library.substr(slash + 1);
  for (const char* p : kPatterns) {
    if (base.find(p) != std::string::npos) return true;
  }
  return false;
}

/// Whole-program numbers of one run.
struct ScalePoint {
  size_t num_procs = 0;
  uint64_t total_samples = 0;
  double core_time_s = 0.0;      ///< Sampled time of all processes together
  double seconds_per_sample = 0.0;  ///< Time one sample of this run stands for
  bool time_measured = false;    ///< core_time_s is measured wall time
  double time_per_proc_s = 0.0;  ///< Mean sampled time per process
  double efficiency = 1.0;       ///< Parallel efficiency relative to the base
  double speedup = 1.0;          ///< Scaled (weak) or classic (strong) speedup
  double comm_fraction = 0.0;    ///< Share of samples in communication
  /// Samples of every process: all of them, and those inside communication
  /// calls. Empty if the tree carries no per-process counts.
  std::vector<uint64_t> proc_total_samples;
  std::vector<uint64_t> proc_comm_samples;
};

/// A node of the merged call tree with its numbers at every scale.
struct ScalabilityNode {
  std::string name;
  std::string library;
  bool is_comm = false;
  size_t depth = 0;
  std::vector<uint64_t> self_samples;   ///< Per scale
  std::vector<uint64_t> total_samples;  ///< Per scale (inclusive)

  // Base (smallest) run versus the largest run
  double self_loss_s = 0.0;    ///< Core seconds lost in this node itself
  double total_loss_s = 0.0;   ///< Core seconds lost in the whole subtree
  double loss_pct = 0.0;       ///< self_loss_s as % of the largest run's time
  double loss_share = 0.0;     ///< self_loss_s as % of the program's loss
  double z_score = 0.0;        ///< Loss relative to sampling noise
  double alpha = std::numeric_limits<double>::quiet_NaN();  ///< Fitted exponent
  bool is_bottleneck = false;

  ScalabilityNode* parent = nullptr;
  std::vector<std::unique_ptr<ScalabilityNode>> children;

  /// Function names from the root to this node.
  std::vector<const ScalabilityNode*> path() const {
    std::vector<const ScalabilityNode*> p;
    for (const ScalabilityNode* n = this; n != nullptr && n->parent != nullptr;
         n = n->parent) {
      p.push_back(n);
    }
    std::reverse(p.begin(), p.end());
    return p;
  }
};

/// Result of the scalability analysis.
struct ScalabilityResult {
  ScalingMode mode = ScalingMode::kWeak;
  double sampling_freq_hz = 1000.0;
  double ideal_alpha = 0.0;
  std::vector<ScalePoint> scales;  ///< Sorted by process count; [0] is the base

  double total_loss_s = 0.0;  ///< Core seconds lost at the largest scale
  double loss_pct = 0.0;      ///< ... as % of the largest run's time
  double comm_loss_s = 0.0;   ///< Part of the loss inside communication
  double comp_loss_s = 0.0;   ///< Part of the loss in computation

  std::unique_ptr<ScalabilityNode> root;  ///< Merged call tree
  /// Nodes that pass the significance thresholds, largest loss first.
  std::vector<const ScalabilityNode*> bottlenecks;
  /// All nodes with a positive loss, largest loss first.
  std::vector<const ScalabilityNode*> ranked;
};

/// ScalabilityAnalyzer compares performance trees of runs at different scales.
class ScalabilityAnalyzer {
 public:
  /// Analyze the given runs (at least two with different process counts).
  /// Returns a result without scales if the input is unusable.
  static ScalabilityResult analyze(std::vector<ScaleInput> inputs,
                                   ScalabilityOptions options = {}) {
    ScalabilityResult result;
    result.mode = options.mode;
    result.sampling_freq_hz =
        options.sampling_freq_hz > 0 ? options.sampling_freq_hz : 1000.0;
    result.ideal_alpha = options.mode == ScalingMode::kWeak ? 0.0 : -1.0;
    if (!options.is_comm_library) {
      options.is_comm_library = is_communication_library;
    }

    inputs.erase(std::remove_if(inputs.begin(), inputs.end(),
                                [](const ScaleInput& in) {
                                  return in.tree == nullptr || in.num_procs == 0 ||
                                         in.tree->total_samples() == 0;
                                }),
                 inputs.end());
    std::sort(inputs.begin(), inputs.end(),
              [](const ScaleInput& a, const ScaleInput& b) {
                return a.num_procs < b.num_procs;
              });
    if (inputs.size() < 2 ||
        inputs.front().num_procs == inputs.back().num_procs) {
      return result;
    }

    const size_t n = inputs.size();
    const double freq = result.sampling_freq_hz;

    // 1. Merge all trees into one, keyed by call path
    result.root = std::make_unique<ScalabilityNode>();
    result.root->name = "[root]";
    result.root->self_samples.assign(n, 0);
    result.root->total_samples.assign(n, 0);
    std::vector<std::vector<uint64_t>> proc_comm(n);
    for (size_t s = 0; s < n; ++s) {
      proc_comm[s].assign(inputs[s].num_procs, 0);
      merge_tree(inputs[s].tree->root(), *result.root, s, n,
                 options.is_comm_library, proc_comm[s]);
    }

    // 2. Whole-program numbers per scale
    std::vector<uint64_t> comm_samples(n, 0);
    for_each_node(*result.root, [&](ScalabilityNode& node) {
      if (!node.is_comm) return;
      for (size_t s = 0; s < n; ++s) comm_samples[s] += node.self_samples[s];
    });

    result.scales.resize(n);
    for (size_t s = 0; s < n; ++s) {
      ScalePoint& sp = result.scales[s];
      sp.num_procs = inputs[s].num_procs;
      sp.total_samples = result.root->total_samples[s];
      // Per-process counts are usable only if they add up to the totals
      {
        const auto& root_counts = inputs[s].tree->root()->sampling_counts();
        uint64_t sum = 0;
        for (size_t p = 0; p < root_counts.size() && p < sp.num_procs; ++p) {
          sum += root_counts[p];
        }
        if (sum == sp.total_samples && sum > 0) {
          sp.proc_total_samples.assign(sp.num_procs, 0);
          for (size_t p = 0; p < root_counts.size() && p < sp.num_procs; ++p) {
            sp.proc_total_samples[p] = root_counts[p];
          }
          sp.proc_comm_samples = proc_comm[s];
        }
      }
      sp.time_measured = inputs[s].core_time_s > 0 && sp.total_samples > 0;
      sp.core_time_s = sp.time_measured
                           ? inputs[s].core_time_s
                           : static_cast<double>(sp.total_samples) / freq;
      sp.seconds_per_sample =
          sp.total_samples ? sp.core_time_s / static_cast<double>(sp.total_samples)
                           : 1.0 / freq;
      sp.time_per_proc_s = sp.core_time_s / static_cast<double>(sp.num_procs);
      sp.comm_fraction = sp.total_samples
                             ? static_cast<double>(comm_samples[s]) /
                                   static_cast<double>(sp.total_samples)
                             : 0.0;
    }
    const ScalePoint& base = result.scales.front();
    for (ScalePoint& sp : result.scales) {
      const double scale = ideal_factor(options.mode, base.num_procs, sp.num_procs);
      // Ideal core time is base.core_time_s * scale
      sp.efficiency = sp.core_time_s > 0
                          ? base.core_time_s * scale / sp.core_time_s
                          : 0.0;
      sp.speedup = sp.efficiency * static_cast<double>(sp.num_procs) /
                   static_cast<double>(base.num_procs);
    }

    // 3. Per-node loss between the base and the largest run
    const size_t last = n - 1;
    const double k = ideal_factor(options.mode, base.num_procs,
                                  result.scales[last].num_procs);
    const double large_time = result.scales[last].core_time_s;
    result.total_loss_s = large_time - k * base.core_time_s;
    result.loss_pct = large_time > 0 ? 100.0 * result.total_loss_s / large_time : 0.0;

    std::vector<double> log_p(n);
    for (size_t s = 0; s < n; ++s) {
      log_p[s] = std::log(static_cast<double>(result.scales[s].num_procs));
    }

    for_each_node(*result.root, [&](ScalabilityNode& node) {
      if (node.parent == nullptr) return;
      const double sps0 = result.scales[0].seconds_per_sample;
      const double sps1 = result.scales[last].seconds_per_sample;
      const double self0 = static_cast<double>(node.self_samples[0]);
      const double self1 = static_cast<double>(node.self_samples[last]);
      node.self_loss_s = self1 * sps1 - k * self0 * sps0;
      node.total_loss_s = static_cast<double>(node.total_samples[last]) * sps1 -
                          k * static_cast<double>(node.total_samples[0]) * sps0;
      node.loss_pct = large_time > 0 ? 100.0 * node.self_loss_s / large_time : 0.0;
      node.loss_share = result.total_loss_s > 0
                            ? 100.0 * node.self_loss_s / result.total_loss_s
                            : 0.0;
      // Standard deviation of the loss for Poisson distributed sample counts
      const double sigma =
          std::sqrt(sps1 * sps1 * self1 + k * k * sps0 * sps0 * self0);
      node.z_score = sigma > 0 ? node.self_loss_s / sigma : 0.0;
      node.alpha = fit_alpha(node, result.scales, log_p);
      node.is_bottleneck = node.self_loss_s > 0 &&
                           node.loss_pct >= options.min_loss_pct &&
                           node.z_score >= options.min_z_score;

      if (node.is_comm) {
        result.comm_loss_s += node.self_loss_s;
      } else {
        result.comp_loss_s += node.self_loss_s;
      }
      if (node.self_loss_s > 0) result.ranked.push_back(&node);
    });

    std::sort(result.ranked.begin(), result.ranked.end(),
              [](const ScalabilityNode* a, const ScalabilityNode* b) {
                return a->self_loss_s > b->self_loss_s;
              });
    for (const ScalabilityNode* node : result.ranked) {
      if (node->is_bottleneck) result.bottlenecks.push_back(node);
    }
    return result;
  }

  /// Ideal growth of the total core time from p0 to p processes.
  static double ideal_factor(ScalingMode mode, size_t p0, size_t p) noexcept {
    if (mode == ScalingMode::kStrong || p0 == 0) return 1.0;
    return static_cast<double>(p) / static_cast<double>(p0);
  }

 private:
  using CommPredicate = std::function<bool(const std::string&)>;

  static ScalabilityNode& child_of(ScalabilityNode& parent,
                                   const std::string& name,
                                   const std::string& library, bool is_comm,
                                   size_t num_scales) {
    for (auto& c : parent.children) {
      if (c->name == name && c->library == library) return *c;
    }
    auto node = std::make_unique<ScalabilityNode>();
    node->name = name;
    node->library = library;
    node->is_comm = is_comm;
    node->depth = parent.depth + 1;
    node->parent = &parent;
    node->self_samples.assign(num_scales, 0);
    node->total_samples.assign(num_scales, 0);
    parent.children.push_back(std::move(node));
    return *parent.children.back();
  }

  /// Nodes are matched by function and library file name; the directory of
  /// the library is ignored so that runs from different paths still align.
  static std::string library_key(const std::string& library) {
    const size_t slash = library.find_last_of('/');
    return slash == std::string::npos ? library : library.substr(slash + 1);
  }

  /// Add the subtree of `source` (a node of one run's tree) below `dest`.
  static void merge_tree(const std::shared_ptr<TreeNode>& source,
                         ScalabilityNode& dest, size_t scale, size_t num_scales,
                         const CommPredicate& is_comm,
                         std::vector<uint64_t>& proc_comm) {
    if (!source) return;
    dest.total_samples[scale] += source->total_samples();
    dest.self_samples[scale] += source->self_samples();

    for (const auto& child : source->children()) {
      const auto& frame = child->frame();
      if (is_comm(frame.library_name)) {
        // Entering the communication layer: keep this call, fold what is below
        ScalabilityNode& node =
            child_of(dest, frame.function_name, library_key(frame.library_name),
                     true, num_scales);
        node.total_samples[scale] += child->total_samples();
        node.self_samples[scale] += child->total_samples();
        const auto& counts = child->sampling_counts();
        for (size_t p = 0; p < counts.size() && p < proc_comm.size(); ++p) {
          proc_comm[p] += counts[p];
        }
      } else {
        ScalabilityNode& node =
            child_of(dest, frame.function_name, library_key(frame.library_name),
                     false, num_scales);
        merge_tree(child, node, scale, num_scales, is_comm, proc_comm);
      }
    }
  }

  template <typename Fn>
  static void for_each_node(ScalabilityNode& node, Fn&& fn) {
    fn(node);
    for (auto& c : node.children) for_each_node(*c, fn);
  }

  /// Least-squares slope of log(per-process self time) against log(P).
  /// Needs the node to be sampled at every scale.
  static double fit_alpha(const ScalabilityNode& node,
                          const std::vector<ScalePoint>& scales,
                          const std::vector<double>& log_p) {
    const size_t n = scales.size();
    double sx = 0, sy = 0, sxx = 0, sxy = 0;
    for (size_t s = 0; s < n; ++s) {
      if (node.self_samples[s] == 0) {
        return std::numeric_limits<double>::quiet_NaN();
      }
      const double y = std::log(static_cast<double>(node.self_samples[s]) *
                                scales[s].seconds_per_sample /
                                static_cast<double>(scales[s].num_procs));
      sx += log_p[s];
      sy += y;
      sxx += log_p[s] * log_p[s];
      sxy += log_p[s] * y;
    }
    const double denom = static_cast<double>(n) * sxx - sx * sx;
    if (denom <= 0) return std::numeric_limits<double>::quiet_NaN();
    return (static_cast<double>(n) * sxy - sx * sy) / denom;
  }
};

}  // namespace analysis
}  // namespace perflow

#endif  // PERFLOW_ANALYSIS_SCALABILITY_ANALYSIS_H_
