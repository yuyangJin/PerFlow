// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file performance_model.h
/// @brief Automatic performance models of computation and communication
///
/// From runs of the same program at several process counts, a model of the
/// per-process time as a function of the process count P is fitted for every
/// component of the program, without any annotation by the user.
///
/// - A component is a node of the merged call tree built by the scalability
///   analysis: a function reached through one call path (computation), or an
///   outermost communication call in one calling context (communication).
/// - Models have the form used by Extra-P (performance model normal form with
///   one term):   t(P) = c0 + c1 * P^i * log2(P)^j
///   The exponents (i, j) are searched over a fixed set; c0 and c1 come from
///   weighted least squares. c1 is positive, except for the saturating form
///   t(P) = c0 - |c1| * P^i with i < 0, which rises towards the plateau c0
///   (e.g. contention for a shared resource that is exhausted at some scale). The hypothesis with the smallest leave-one-out
///   cross-validation error wins, and the constant model is kept whenever it
///   explains the data within the noise.
/// - Noise: a time measured from k samples has Poisson noise, to which a
///   relative run-to-run variation is added.
/// - Besides the best model, every hypothesis that fits about as well is used
///   to give a range for each prediction. With few measured scales several
///   growth laws fit equally well, and the range shows how far they disagree
///   at the predicted scale. The range is widened by the relative error the
///   best model made on left-out points, so a model that fits poorly cannot
///   show a narrow range just because nothing else fits either.
///
/// Models are also fitted for the sum of all computation, the sum of all
/// communication, and the whole program.
///
/// Dependencies between processes. Time inside communication calls is mostly
/// not the cost of communicating: a process that finishes its computation
/// early waits in MPI_Wait/MPI_Allreduce until its slower peers are ready,
/// and non-blocking transfers overlap with computation. For a program whose
/// processes synchronise regularly this gives
///     program time     = computation of the slowest process
///                        + communication that is not waiting
///     waiting (mean)   = slowest computation - mean computation
/// The three terms are measured per run from the per-process sample counts
/// and modelled separately (DependencyModel). The program is then predicted
/// as the sum of the first two, instead of extrapolating a single curve
/// through a time that mixes computation, imbalance and communication.

#ifndef PERFLOW_ANALYSIS_PERFORMANCE_MODEL_H_
#define PERFLOW_ANALYSIS_PERFORMANCE_MODEL_H_

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <string>
#include <utility>
#include <vector>

#include "analysis/scalability_analysis.h"

namespace perflow {
namespace analysis {

/// A fitted model t(P) = c0 + c1 * P^exponent * log2(P)^log_exponent.
struct PerformanceModel {
  double c0 = 0.0;
  double c1 = 0.0;
  double exponent = 0.0;
  int log_exponent = 0;

  size_t points = 0;      ///< Number of scales the model was fitted to
  double r2 = 0.0;        ///< Coefficient of determination on the fitted points
  double smape = 0.0;     ///< Mean relative error on the fitted points (%)
  double cv_error = 0.0;  ///< Leave-one-out error in units of the noise variance
  double cv_rel_error = 0.0;  ///< Leave-one-out RMS relative error (fraction)
  double chi2 = 0.0;      ///< Mean squared residual in units of the noise variance

  bool is_constant() const noexcept { return c1 == 0.0; }

  static double term(double p, double exponent, int log_exponent) noexcept {
    double v = std::pow(p, exponent);
    if (log_exponent > 0) v *= std::pow(std::log2(p), log_exponent);
    return v;
  }

  double evaluate(double p) const noexcept {
    if (is_constant()) return c0;
    return c0 + c1 * term(p, exponent, log_exponent);
  }

  /// True for the form c0 - |c1| * P^i (i < 0): rising towards c0.
  bool is_saturating() const noexcept { return c1 < 0.0; }

  /// Growth of the model for large P, e.g. "P^0.5 * log2(P)", "constant",
  /// "saturating".
  std::string growth() const {
    if (is_constant()) return "constant";
    if (is_saturating()) return "saturating";
    return term_text();
  }

  /// The term next to c1, e.g. "P^0.5 * log2(P)".
  std::string term_text() const {
    std::string s;
    if (exponent != 0.0) {
      s = "P^" + format_number(exponent);
    }
    if (log_exponent > 0) {
      if (!s.empty()) s += " * ";
      s += log_exponent == 1 ? "log2(P)"
                             : "log2(P)^" + std::to_string(log_exponent);
    }
    return s;
  }

  /// The model as text, e.g. "1.12 + 0.0231 * P^0.5".
  std::string formula() const {
    if (is_constant()) return format_number(c0);
    if (is_saturating()) {
      return format_number(c0) + " - " + format_number(-c1) + " * " + term_text();
    }
    std::string s;
    if (c0 != 0.0) s = format_number(c0) + " + ";
    return s + format_number(c1) + " * " + term_text();
  }

  static std::string format_number(double v) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.4g", v);
    return buf;
  }
};

/// Tunable parameters of the model search.
struct ModelFitOptions {
  /// Relative run-to-run variation of a measurement, on top of sampling noise.
  double relative_noise = 0.02;
  /// The constant model is kept if its cross-validation error is at most this
  /// (in units of the noise variance; 1 means "as large as the noise")...
  double constant_cv_limit = 1.5;
  /// ... or at most this factor above the best hypothesis.
  double constant_cv_factor = 1.25;
  /// Hypotheses up to this factor above the best one (or within the noise)
  /// count as alternatives when the range of a prediction is computed.
  double alternative_cv_factor = 2.0;
  /// Fewer fitted points than this give a constant model only.
  size_t min_points = 3;
  /// Leave out terms with a negative exponent and a logarithm, such as
  /// P^-0.25 * log2(P)^2. They rise and fall again, which a time may do but
  /// a quantity that approaches a bound (neighbours per process) does not.
  bool monotonic_terms_only = false;
};

/// Result of fitting one series.
struct ModelFit {
  PerformanceModel best;
  /// Hypotheses that fit about as well as the best one (including it).
  std::vector<PerformanceModel> alternatives;

  /// Smallest and largest prediction of the alternatives at p, widened by
  /// the relative error of the best model on left-out points.
  std::pair<double, double> range(double p) const {
    double lo = best.evaluate(p), hi = lo;
    for (const PerformanceModel& m : alternatives) {
      const double v = m.evaluate(p);
      lo = std::min(lo, v);
      hi = std::max(hi, v);
    }
    const double e = std::min(best.cv_rel_error, 1.0);
    return {std::max(lo * (1.0 - e), 0.0), hi * (1.0 + e)};
  }
};

/// Searches the model of one series of measurements.
class ModelFitter {
 public:
  /// Exponents i of P^i that are tried. Negative ones describe times that
  /// shrink with P (strong scaling).
  static const std::vector<double>& exponents() {
    static const std::vector<double> kExponents = {
        -2.0,      -1.5,      -1.0,      -0.75,    -2.0 / 3, -0.5,
        -1.0 / 3,  -0.25,     0.0,       0.25,     1.0 / 3,  0.5,
        2.0 / 3,   0.75,      1.0,       1.25,     4.0 / 3,  1.5,
        2.0,       2.5,       3.0};
    return kExponents;
  }
  static constexpr int kMaxLogExponent = 2;

  /// @param p Process counts
  /// @param y Measured value at each process count
  /// @param sigma Standard deviation of each measurement (> 0)
  static ModelFit fit(const std::vector<double>& p, const std::vector<double>& y,
                      const std::vector<double>& sigma,
                      const ModelFitOptions& options = {}) {
    ModelFit result;
    const size_t n = p.size();
    if (n == 0 || y.size() != n || sigma.size() != n) return result;

    std::vector<double> w(n);
    for (size_t k = 0; k < n; ++k) {
      w[k] = sigma[k] > 0 ? 1.0 / (sigma[k] * sigma[k]) : 1.0;
    }

    // Constant model
    PerformanceModel constant;
    fit_constant(y, w, n, constant);
    if (n >= 2) {
      constant.cv_error =
          cross_validate(p, y, w, 0.0, 0, true, &constant.cv_rel_error);
    }
    describe(p, y, w, constant);
    result.best = constant;
    if (n < std::max<size_t>(options.min_points, 3)) {
      result.alternatives.push_back(constant);
      return result;
    }

    // One-term hypotheses
    std::vector<PerformanceModel> candidates;
    for (double e : exponents()) {
      for (int j = 0; j <= kMaxLogExponent; ++j) {
        if (e == 0.0 && j == 0) continue;
        if (options.monotonic_terms_only && e < 0.0 && j > 0) continue;
        std::vector<double> x(n);
        bool usable = true;
        for (size_t k = 0; k < n; ++k) {
          x[k] = PerformanceModel::term(p[k], e, j);
          usable = usable && std::isfinite(x[k]);
        }
        if (!usable) continue;
        PerformanceModel m;
        m.exponent = e;
        m.log_exponent = j;
        if (!fit_term(x, y, w, n, std::numeric_limits<size_t>::max(), m)) {
          continue;
        }
        // Past the largest fitted scale a saturating model can only rise by
        // what is left to its plateau. If that is more than it rose over the
        // whole fitted range, the plateau is not in the data and the form is
        // an extrapolation of a bend, not a description of one.
        if (m.is_saturating()) {
          const double first = m.evaluate(p.front()), last = m.evaluate(p.back());
          if (m.c0 - last > last - first) continue;
        }
        m.cv_error = cross_validate(p, y, w, e, j, false, &m.cv_rel_error);
        if (!std::isfinite(m.cv_error)) continue;
        describe(p, y, w, m);
        candidates.push_back(m);
      }
    }
    // Smallest cross-validation error first; simpler terms win ties
    std::sort(candidates.begin(), candidates.end(),
              [](const PerformanceModel& a, const PerformanceModel& b) {
                if (a.cv_error != b.cv_error) return a.cv_error < b.cv_error;
                if (a.log_exponent != b.log_exponent) {
                  return a.log_exponent < b.log_exponent;
                }
                return std::fabs(a.exponent) < std::fabs(b.exponent);
              });

    const bool keep_constant =
        candidates.empty() ||
        constant.cv_error <= options.constant_cv_limit ||
        constant.cv_error <=
            options.constant_cv_factor * candidates.front().cv_error;
    result.best = keep_constant ? constant : candidates.front();

    const double limit =
        std::max(options.alternative_cv_factor * result.best.cv_error,
                 options.constant_cv_limit);
    if (constant.cv_error <= limit) result.alternatives.push_back(constant);
    for (const PerformanceModel& m : candidates) {
      if (m.cv_error <= limit) result.alternatives.push_back(m);
    }
    if (result.alternatives.empty()) result.alternatives.push_back(result.best);
    return result;
  }

 private:
  static void fit_constant(const std::vector<double>& y,
                           const std::vector<double>& w, size_t n,
                           PerformanceModel& m, size_t skip = SIZE_MAX) {
    double sw = 0, swy = 0;
    for (size_t k = 0; k < n; ++k) {
      if (k == skip) continue;
      sw += w[k];
      swy += w[k] * y[k];
    }
    m.c0 = sw > 0 ? std::max(swy / sw, 0.0) : 0.0;
    m.c1 = 0.0;
  }

  /// Weighted least squares of y = c0 + c1 * x with c0 >= 0 and c1 > 0.
  /// A time cannot be negative, and a growing term with a negative
  /// coefficient would become negative when extrapolated, so such fits are
  /// rejected. The exception is a term that vanishes for large P (negative
  /// exponent, no logarithm): there c1 < 0 gives a curve rising to c0, which
  /// is accepted as long as it is positive at every fitted point.
  static bool fit_term(const std::vector<double>& x, const std::vector<double>& y,
                       const std::vector<double>& w, size_t n, size_t skip,
                       PerformanceModel& m) {
    double sw = 0, sx = 0, sy = 0, sxx = 0, sxy = 0;
    for (size_t k = 0; k < n; ++k) {
      if (k == skip) continue;
      sw += w[k];
      sx += w[k] * x[k];
      sy += w[k] * y[k];
      sxx += w[k] * x[k] * x[k];
      sxy += w[k] * x[k] * y[k];
    }
    const double det = sw * sxx - sx * sx;
    if (!(det > 1e-12 * sw * sxx)) return false;
    double c1 = (sw * sxy - sx * sy) / det;
    double c0 = (sy - c1 * sx) / sw;
    if (!std::isfinite(c0) || !std::isfinite(c1)) return false;
    if (c1 < 0) {
      if (!(m.exponent < 0.0 && m.log_exponent == 0 && c0 > 0)) return false;
      for (size_t k = 0; k < n; ++k) {
        if (k != skip && c0 + c1 * x[k] <= 0) return false;
      }
      m.c0 = c0;
      m.c1 = c1;
      return true;
    }
    if (c0 < 0) {
      // Best fit on the boundary c0 = 0
      c0 = 0;
      c1 = sxx > 0 ? sxy / sxx : 0;
    }
    if (!(c1 > 0) || !std::isfinite(c1)) return false;
    m.c0 = c0;
    m.c1 = c1;
    return true;
  }

  /// Mean squared prediction error of the left-out point, in units of its
  /// noise variance.
  static double cross_validate(const std::vector<double>& p,
                               const std::vector<double>& y,
                               const std::vector<double>& w, double exponent,
                               int log_exponent, bool constant,
                               double* rel_error) {
    const size_t n = p.size();
    std::vector<double> x(n, 1.0);
    if (!constant) {
      for (size_t k = 0; k < n; ++k) {
        x[k] = PerformanceModel::term(p[k], exponent, log_exponent);
      }
    }
    double sum = 0, rel = 0;
    for (size_t k = 0; k < n; ++k) {
      PerformanceModel m;
      m.exponent = exponent;
      m.log_exponent = log_exponent;
      if (constant) {
        fit_constant(y, w, n, m, k);
      } else if (!fit_term(x, y, w, n, k, m)) {
        return std::numeric_limits<double>::infinity();
      }
      const double f = m.evaluate(p[k]);
      const double d = f - y[k];
      sum += w[k] * d * d;
      // Symmetric relative error, so a point measured as zero stays finite
      const double denom = 0.5 * (std::fabs(f) + std::fabs(y[k]));
      if (denom > 0) rel += (d / denom) * (d / denom);
    }
    if (rel_error) *rel_error = std::sqrt(rel / static_cast<double>(n));
    return sum / static_cast<double>(n);
  }

  /// Fill in the quality numbers of a fitted model.
  static void describe(const std::vector<double>& p, const std::vector<double>& y,
                       const std::vector<double>& w, PerformanceModel& m) {
    const size_t n = p.size();
    m.points = n;
    double mean = 0;
    for (double v : y) mean += v;
    mean /= static_cast<double>(n);
    double ss_res = 0, ss_tot = 0, smape = 0, chi2 = 0;
    for (size_t k = 0; k < n; ++k) {
      const double f = m.evaluate(p[k]);
      ss_res += (y[k] - f) * (y[k] - f);
      ss_tot += (y[k] - mean) * (y[k] - mean);
      chi2 += w[k] * (y[k] - f) * (y[k] - f);
      const double denom = std::fabs(y[k]) + std::fabs(f);
      if (denom > 0) smape += 2.0 * std::fabs(y[k] - f) / denom;
    }
    m.r2 = ss_tot > 0 ? 1.0 - ss_res / ss_tot : 1.0;
    m.smape = 100.0 * smape / static_cast<double>(n);
    m.chi2 = chi2 / static_cast<double>(n);
  }
};

/// Tunable parameters of the modelling.
struct ModellingOptions {
  ModelFitOptions fit;
  /// Process counts to predict. Empty: twice and four times the largest
  /// measured one.
  std::vector<double> predict_procs;
  /// The largest N scales are not used for fitting but predicted and compared
  /// with the measurement (validation of the method on this program).
  size_t holdout = 0;
  /// Components below this share of the per-process time at every scale are
  /// not modelled on their own (they still count in the aggregates).
  double min_share_pct = 0.1;
};

/// One predicted (or held-out) scale.
struct ModelPrediction {
  double procs = 0.0;
  double value = 0.0;     ///< Per-process time predicted by the best model
  double low = 0.0;       ///< Smallest prediction among equally good models
  double high = 0.0;      ///< Largest prediction among equally good models
  bool measured = false;  ///< A measurement exists (held-out scale)
  double actual = 0.0;    ///< Measured value, if any
  double error_pct = 0.0; ///< (value - actual) / actual, if measured
};

/// How far a model can be trusted at the largest predicted scale.
enum class ModelConfidence {
  kHigh,    ///< Equally good models agree within 25%
  kMedium,  ///< ... within a factor of two
  kLow,     ///< The data does not determine the growth
};

/// Model of one component (or of an aggregate).
struct ComponentModel {
  const ScalabilityNode* node = nullptr;  ///< nullptr for aggregates
  std::string name;
  bool is_comm = false;
  std::vector<double> measured;  ///< Per-process time at every measured scale
  std::vector<double> sigma;     ///< Noise of each measurement
  ModelFit fit;
  std::vector<ModelPrediction> holdout;      ///< Scales kept out of the fit
  std::vector<ModelPrediction> predictions;  ///< Requested scales
  ModelConfidence confidence = ModelConfidence::kLow;
  /// Set for a series that is the sum of other models rather than one fitted
  /// formula; `formula` then describes it and `fitted` holds its values.
  bool composite = false;
  std::string formula;
  std::vector<double> fitted;  ///< Model value at every measured scale
};

/// Decomposition of the run time by the dependency between processes.
struct DependencyModel {
  bool available = false;  ///< Per-process counts were present at every scale
  ComponentModel mean_computation;      ///< Mean over processes
  ComponentModel critical_computation;  ///< The slowest process
  ComponentModel waiting;        ///< Mean time spent waiting for slower peers
  ComponentModel communication;  ///< Communication time that is not waiting
  ComponentModel program;        ///< critical_computation + communication
};

/// Result of the modelling.
struct ModellingResult {
  ScalingMode mode = ScalingMode::kWeak;
  std::vector<double> procs;  ///< All measured process counts
  size_t fit_points = 0;      ///< The first fit_points scales were fitted
  std::vector<double> predict_procs;

  ComponentModel total;          ///< Whole program
  ComponentModel computation;    ///< Sum of all computation components
  ComponentModel communication;  ///< Sum of all communication components
  /// Modelled components, largest predicted time at the last predicted scale
  /// first.
  std::vector<ComponentModel> components;
  size_t unmodelled = 0;  ///< Components below min_share_pct
  DependencyModel dependency;

  bool valid() const noexcept { return fit_points > 0; }
};

/// Builds models of every component from the merged tree of the scalability
/// analysis.
class PerformanceModeller {
 public:
  static ModellingResult build(const ScalabilityResult& scal,
                               ModellingOptions options = {}) {
    ModellingResult result;
    const size_t n = scal.scales.size();
    if (n < 2 || !scal.root) return result;
    result.mode = scal.mode;
    for (const ScalePoint& sp : scal.scales) {
      result.procs.push_back(static_cast<double>(sp.num_procs));
    }
    const size_t holdout = std::min(options.holdout, n - 1);
    result.fit_points = n - holdout;

    result.predict_procs = options.predict_procs;
    if (result.predict_procs.empty()) {
      result.predict_procs = {2.0 * result.procs.back(), 4.0 * result.procs.back()};
    }
    std::sort(result.predict_procs.begin(), result.predict_procs.end());

    // Aggregates: sample counts of all nodes of a category
    std::vector<double> comm(n, 0.0), comp(n, 0.0), all(n, 0.0);
    std::vector<const ScalabilityNode*> nodes;
    collect(*scal.root, nodes);
    for (const ScalabilityNode* node : nodes) {
      for (size_t s = 0; s < n; ++s) {
        const double k = static_cast<double>(node->self_samples[s]);
        (node->is_comm ? comm : comp)[s] += k;
        all[s] += k;
      }
    }
    result.total = model_series("[program]", false, nullptr, all, scal, result,
                                options);
    result.computation = model_series("[computation]", false, nullptr, comp,
                                      scal, result, options);
    result.communication = model_series("[communication]", true, nullptr, comm,
                                        scal, result, options);

    for (const ScalabilityNode* node : nodes) {
      if (node->parent == nullptr) continue;
      double share = 0.0;
      for (size_t s = 0; s < n; ++s) {
        if (all[s] > 0) {
          share = std::max(share,
                           100.0 * static_cast<double>(node->self_samples[s]) / all[s]);
        }
      }
      if (share < options.min_share_pct) {
        if (share > 0) ++result.unmodelled;
        continue;
      }
      std::vector<double> samples(n);
      for (size_t s = 0; s < n; ++s) {
        samples[s] = static_cast<double>(node->self_samples[s]);
      }
      result.components.push_back(model_series(node->name, node->is_comm, node,
                                               samples, scal, result, options));
    }

    build_dependency(scal, result, options);

    std::sort(result.components.begin(), result.components.end(),
              [](const ComponentModel& a, const ComponentModel& b) {
                const double va = a.predictions.empty() ? 0 : a.predictions.back().value;
                const double vb = b.predictions.empty() ? 0 : b.predictions.back().value;
                return va > vb;
              });
    return result;
  }

  /// Fit a series given directly as values: cm.measured and cm.sigma hold one
  /// entry per process count in frame.procs; the first frame.fit_points are
  /// fitted, the rest are predicted and compared, and frame.predict_procs are
  /// predicted. Used for quantities other than sampled time.
  static void fit_values(ComponentModel& cm, const ModellingResult& frame,
                         const ModellingOptions& options) {
    fit_component(cm, frame, options);
  }

 private:
  static void collect(const ScalabilityNode& node,
                      std::vector<const ScalabilityNode*>& out) {
    out.push_back(&node);
    for (const auto& c : node.children) collect(*c, out);
  }

  /// Model the per-process time of a series of sample counts (one per scale).
  static ComponentModel model_series(const std::string& name, bool is_comm,
                                     const ScalabilityNode* node,
                                     const std::vector<double>& samples,
                                     const ScalabilityResult& scal,
                                     const ModellingResult& result,
                                     const ModellingOptions& options) {
    ComponentModel cm;
    cm.node = node;
    cm.name = name;
    cm.is_comm = is_comm;
    const size_t n = samples.size();
    cm.measured.resize(n);
    cm.sigma.resize(n);
    for (size_t s = 0; s < n; ++s) {
      // Time per process that one sample of this run stands for
      const double unit = scal.scales[s].seconds_per_sample /
                          static_cast<double>(scal.scales[s].num_procs);
      cm.measured[s] = samples[s] * unit;
      // Poisson noise of the count (at least one sample) plus run-to-run noise
      const double poisson = std::sqrt(samples[s] + 1.0) * unit;
      const double relative = options.fit.relative_noise * cm.measured[s];
      cm.sigma[s] = std::sqrt(poisson * poisson + relative * relative);
    }
    fit_component(cm, result, options);
    return cm;
  }

  /// Fit cm.measured (with cm.sigma) and fill in predictions and confidence.
  static void fit_component(ComponentModel& cm, const ModellingResult& result,
                            const ModellingOptions& options) {
    const size_t n = cm.measured.size();
    const size_t m = result.fit_points;
    cm.fit = ModelFitter::fit(
        std::vector<double>(result.procs.begin(), result.procs.begin() + m),
        std::vector<double>(cm.measured.begin(), cm.measured.begin() + m),
        std::vector<double>(cm.sigma.begin(), cm.sigma.begin() + m),
        options.fit);

    for (size_t s = m; s < n; ++s) {
      ModelPrediction pr = predict(cm.fit, result.procs[s]);
      pr.measured = true;
      pr.actual = cm.measured[s];
      pr.error_pct = pr.actual > 0 ? 100.0 * (pr.value - pr.actual) / pr.actual
                                   : 0.0;
      cm.holdout.push_back(pr);
    }
    for (double p : result.predict_procs) {
      cm.predictions.push_back(predict(cm.fit, p));
    }
    if (!cm.predictions.empty() && m >= 3) {
      const ModelPrediction& far = cm.predictions.back();
      const double spread =
          far.value > 0 ? (far.high - far.low) / far.value
                        : (far.high > 0 ? std::numeric_limits<double>::infinity() : 0.0);
      cm.confidence = spread <= 0.25  ? ModelConfidence::kHigh
                      : spread <= 1.0 ? ModelConfidence::kMedium
                                      : ModelConfidence::kLow;
    }
    cm.formula = cm.fit.best.formula();
    cm.fitted.clear();
    for (double p : result.procs) cm.fitted.push_back(cm.fit.best.evaluate(p));
  }

  /// Split the run time into slowest computation, waiting and communication
  /// (see the file comment) and model each part.
  static void build_dependency(const ScalabilityResult& scal,
                               ModellingResult& result,
                               const ModellingOptions& options) {
    const size_t n = scal.scales.size();
    DependencyModel& dep = result.dependency;
    auto init = [&](ComponentModel& cm, const char* name, bool is_comm) {
      cm.name = name;
      cm.is_comm = is_comm;
      cm.measured.assign(n, 0.0);
      cm.sigma.assign(n, 0.0);
    };
    init(dep.mean_computation, "[mean computation]", false);
    init(dep.critical_computation, "[computation of the slowest process]", false);
    init(dep.waiting, "[waiting for slower processes]", true);
    init(dep.communication, "[communication without waiting]", true);

    for (size_t s = 0; s < n; ++s) {
      const ScalePoint& sp = scal.scales[s];
      if (sp.proc_total_samples.size() != sp.num_procs ||
          sp.proc_comm_samples.size() != sp.num_procs || sp.num_procs == 0) {
        return;
      }
      const double sps = sp.seconds_per_sample;
      double comp_sum = 0, comp_max = 0, comm_sum = 0;
      for (size_t p = 0; p < sp.num_procs; ++p) {
        const double total = static_cast<double>(sp.proc_total_samples[p]);
        const double comm = std::min(static_cast<double>(sp.proc_comm_samples[p]), total);
        comp_sum += total - comm;
        comp_max = std::max(comp_max, total - comm);
        comm_sum += comm;
      }
      const double procs = static_cast<double>(sp.num_procs);
      const double mean_comp = comp_sum / procs * sps;
      const double max_comp = comp_max * sps;
      const double mean_comm = comm_sum / procs * sps;
      const double waiting = std::min(max_comp - mean_comp, mean_comm);
      const double rel = options.fit.relative_noise;
      auto set = [&](ComponentModel& cm, double value, double samples) {
        cm.measured[s] = value;
        // Poisson noise of the samples behind the value, plus run-to-run noise
        const double poisson = samples > 0 ? value / std::sqrt(samples) : sps;
        cm.sigma[s] = std::sqrt(poisson * poisson + rel * rel * value * value) +
                      1e-12;
      };
      set(dep.mean_computation, mean_comp, comp_sum);
      set(dep.critical_computation, max_comp, comp_max);
      // Differences of the above: their noise is that of the single slowest
      // process, which is the larger one
      set(dep.waiting, waiting, comp_max);
      dep.waiting.sigma[s] = std::max(dep.waiting.sigma[s],
                                      dep.critical_computation.sigma[s]);
      set(dep.communication, mean_comm - waiting, comm_sum);
      dep.communication.sigma[s] = std::max(dep.communication.sigma[s],
                                            dep.critical_computation.sigma[s]);
    }

    fit_component(dep.mean_computation, result, options);
    fit_component(dep.critical_computation, result, options);
    fit_component(dep.waiting, result, options);
    fit_component(dep.communication, result, options);

    // Program = slowest computation + communication without waiting
    ComponentModel& prog = dep.program;
    const ComponentModel& a = dep.critical_computation;
    const ComponentModel& b = dep.communication;
    prog.name = "[program: slowest computation + communication]";
    prog.composite = true;
    prog.formula = "(" + a.formula + ") + (" + b.formula + ")";
    prog.fit.best.points = a.fit.best.points;
    for (size_t s = 0; s < n; ++s) {
      prog.measured.push_back(a.measured[s] + b.measured[s]);
      prog.sigma.push_back(std::sqrt(a.sigma[s] * a.sigma[s] + b.sigma[s] * b.sigma[s]));
      prog.fitted.push_back(a.fitted[s] + b.fitted[s]);
    }
    auto add = [](const ModelPrediction& x, const ModelPrediction& y,
                  double actual, bool measured) {
      ModelPrediction pr;
      pr.procs = x.procs;
      pr.value = x.value + y.value;
      pr.low = x.low + y.low;
      pr.high = x.high + y.high;
      pr.measured = measured;
      pr.actual = actual;
      pr.error_pct = measured && actual > 0 ? 100.0 * (pr.value - actual) / actual : 0.0;
      return pr;
    };
    for (size_t i = 0; i < a.holdout.size(); ++i) {
      prog.holdout.push_back(add(a.holdout[i], b.holdout[i],
                                 a.holdout[i].actual + b.holdout[i].actual, true));
    }
    for (size_t i = 0; i < a.predictions.size(); ++i) {
      prog.predictions.push_back(add(a.predictions[i], b.predictions[i], 0.0, false));
    }
    double smape = 0;
    const size_t m = result.fit_points;
    for (size_t s = 0; s < m; ++s) {
      const double denom = std::fabs(prog.measured[s]) + std::fabs(prog.fitted[s]);
      if (denom > 0) smape += 2.0 * std::fabs(prog.measured[s] - prog.fitted[s]) / denom;
    }
    prog.fit.best.smape = m ? 100.0 * smape / static_cast<double>(m) : 0.0;
    prog.fit.best.cv_rel_error =
        std::max(a.fit.best.cv_rel_error, b.fit.best.cv_rel_error);
    prog.confidence = std::max(a.confidence, b.confidence);
    dep.available = true;
  }

  static ModelPrediction predict(const ModelFit& fit, double p) {
    ModelPrediction pr;
    pr.procs = p;
    pr.value = std::max(fit.best.evaluate(p), 0.0);
    const auto range = fit.range(p);
    pr.low = range.first;
    pr.high = range.second;
    return pr;
  }
};

}  // namespace analysis
}  // namespace perflow

#endif  // PERFLOW_ANALYSIS_PERFORMANCE_MODEL_H_
