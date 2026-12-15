// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file adaptive_timer.h
/// @brief Rate control for the timer-interrupt sampler
///
/// The communication sampler adapts per call (adaptive_sampling.h). This
/// header applies the same three ideas to time-driven sampling
/// (src/sampler/mpi_sampler_timer.cpp):
///
/// 1. Random: every timer interval is jittered around its nominal length, so
///    the sampler cannot stay in step with a periodic program.
/// 2. Adaptive: the preload sampler can use elapsed stability within a function
///    and restore the base rate on the first observed function change. Legacy
///    callers can instead group samples into windows. The distribution of calling
///    contexts in a window is compared with the one of the current phase.
///    After N consecutive similar windows the frequency is halved; when the
///    distribution changes abruptly (a new phase) it returns to the base
///    frequency. At a reduced rate a window takes long to fill, so a run of
///    samples from contexts the phase has not shown before also counts as a
///    new phase, without waiting for the window to close.
/// 3. A minimum frequency bounds adaptation. Sample cost is diagnostic only;
///    it never limits the rate or prevents a new phase restoring the base rate.
///
/// The frequency is always the base frequency divided by a power of two
/// (the "level"). A sample taken at level k stands for 2^k base intervals and
/// is recorded with that weight, so the sample counts written to disk keep
/// the meaning "number of base intervals" whatever the rate was.
///
/// Everything here is allocation-free and safe to call from a signal handler.

#ifndef PERFLOW_SAMPLING_ADAPTIVE_TIMER_H_
#define PERFLOW_SAMPLING_ADAPTIVE_TIMER_H_

#include <cstdint>
#include <cstring>

#include "sampling/adaptive_sampling.h"

namespace perflow {
namespace sampling {

/// Number of buckets of one calling-context histogram of a window.
constexpr uint32_t kPhaseBuckets = 128;

/// Contexts are counted in this many histograms, each with its own hash
/// function. Two phases whose main contexts share a bucket in one histogram
/// are still told apart by the other.
constexpr uint32_t kPhaseHashes = 2;

/// Largest level: the frequency is never below base / 2^kMaxTimerLevel.
constexpr uint32_t kMaxTimerLevel = 10;

/// Tunable parameters of the timer controller.
struct TimerAdaptiveConfig {
  uint64_t base_interval_ns = 1000000;  ///< Interval at the base frequency

  /// Each interval is drawn uniformly from nominal * [1 - jitter, 1 + jitter].
  /// 0 gives a strictly periodic timer.
  double jitter = 0.0;

  bool adaptive = false;          ///< Lower the rate in stable phases
  uint32_t window = 200;          ///< Samples per comparison window
  uint32_t stable_windows = 2;    ///< N similar windows in a row before halving
  /// Distance (total variation, 0..1) up to which a window counts as similar.
  double stable_distance = 0.25;
  /// Distance from which a window counts as a new phase.
  double change_distance = 0.50;
  uint32_t max_adaptive_level = 4;  ///< Adaptation stops at base / 2^this
  /// While the rate is reduced, this many samples in a row from contexts
  /// absent from the phase's reference restore the base rate at once.
  /// 0 leaves detection to the window comparison alone.
  uint32_t novel_samples = 8;

  /// Also react to a persistent change from the context seen when entering
  /// the reduced rate, even if the new context was seen in earlier cycles.
  /// Zero preserves window/novel-only detection for legacy callers.
  uint32_t transition_samples = 0;
  /// Recognize a locally steady context without needing two full windows.
  uint32_t stable_context_samples = 0;

  /// Optional time-based function-phase policy. With a timestamp supplied to
  /// record(), this-many nanoseconds * 2^level of unchanged observed context
  /// allows one halving. Deeper reductions require more evidence, while any
  /// observed context change restores base rate immediately.
  /// Zero retains the legacy sample-count/window policy.
  uint64_t stable_time_ns = 0;

  /// Deprecated input retained for source compatibility; ignored on reset.
  double overhead_budget = 0.0;
  /// Cost of delivering one signal that the handler cannot time itself
  /// (kernel entry/exit), added to the measured handler time.
  uint64_t signal_cost_ns = 2000;
};

/// What happened when a window was closed.
enum class WindowDecision : uint8_t {
  kNone = 0,      ///< Window still open, or nothing to compare with yet
  kStable = 1,    ///< Similar to the current phase
  kHalved = 2,    ///< Similar for N windows: adaptive level raised
  kDrift = 3,     ///< Neither similar nor a new phase
  kNewPhase = 4,  ///< Distribution changed: adaptive level reset
};

/// Total variation distance between two histograms (0 = same, 1 = disjoint).
inline double histogram_distance(const uint32_t* a, uint64_t a_total,
                                 const uint32_t* b, uint64_t b_total,
                                 uint32_t buckets) noexcept {
  if (a_total == 0 || b_total == 0) return 0.0;
  const double ia = 1.0 / static_cast<double>(a_total);
  const double ib = 1.0 / static_cast<double>(b_total);
  double sum = 0.0;
  for (uint32_t i = 0; i < buckets; ++i) {
    const double d = a[i] * ia - b[i] * ib;
    sum += d < 0 ? -d : d;
  }
  return 0.5 * sum;
}

/// Controller of the sampling interval. One instance per process, driven
/// from the timer signal handler.
class TimerController {
 public:
  TimerController() noexcept { reset(TimerAdaptiveConfig()); }
  explicit TimerController(const TimerAdaptiveConfig& cfg) noexcept {
    reset(cfg);
  }

  void reset(const TimerAdaptiveConfig& cfg) noexcept {
    cfg_ = cfg;
    cfg_.overhead_budget = 0.0;
    if (cfg_.base_interval_ns == 0) cfg_.base_interval_ns = 1;
    if (cfg_.jitter < 0.0) cfg_.jitter = 0.0;
    if (cfg_.jitter > 1.0) cfg_.jitter = 1.0;
    if (cfg_.window == 0) cfg_.window = 1;
    if (cfg_.stable_windows == 0) cfg_.stable_windows = 1;
    if (cfg_.max_adaptive_level > kMaxTimerLevel) {
      cfg_.max_adaptive_level = kMaxTimerLevel;
    }
    if (cfg_.change_distance < cfg_.stable_distance) {
      cfg_.change_distance = cfg_.stable_distance;
    }
    adaptive_level_ = budget_level_ = 0;
    stable_ = 0;
    novel_ = 0;
    transition_key_ = transition_candidate_ = 0;
    transition_count_ = 0;
    last_context_ = 0;
    same_context_samples_ = 0;
    timed_context_initialized_ = false;
    timed_stable_since_ns_ = timed_last_sample_ns_ = 0;
    window_count_ = 0;
    window_cost_ns_ = 0;
    std::memset(ref_total_, 0, sizeof(ref_total_));
    std::memset(window_hist_, 0, sizeof(window_hist_));
    std::memset(ref_hist_, 0, sizeof(ref_hist_));
    cost_ema_ns_ = 0.0;
    last_distance_ = 0.0;
    samples_ = weighted_samples_ = total_cost_ns_ = 0;
    windows_ = halvings_ = resets_ = 0;
    std::memset(samples_at_level_, 0, sizeof(samples_at_level_));
  }

  const TimerAdaptiveConfig& config() const noexcept { return cfg_; }

  /// True if the interval can differ from one sample to the next, i.e. the
  /// timer has to be re-armed after every sample.
  bool dynamic() const noexcept {
    return cfg_.jitter > 0.0 || cfg_.adaptive;
  }

  /// Current level is bounded solely by the configured minimum frequency.
  uint32_t level() const noexcept {
    return adaptive_level_;
  }
  uint32_t adaptive_level() const noexcept { return adaptive_level_; }
  uint32_t budget_level() const noexcept { return budget_level_; }

  /// Number of base intervals one sample stands for at the current level.
  uint64_t weight() const noexcept { return 1ULL << level(); }

  /// Nominal (mean) interval at the current level.
  uint64_t nominal_interval_ns() const noexcept {
    return cfg_.base_interval_ns << level();
  }

  /// Length of the next interval: the nominal one with random jitter. The
  /// mean equals the nominal interval, so weights stay unbiased.
  uint64_t next_interval_ns(Xorshift64& rng) const noexcept {
    const uint64_t nominal = nominal_interval_ns();
    if (cfg_.jitter <= 0.0) return nominal;
    const double f = 1.0 + cfg_.jitter * (2.0 * rng.uniform() - 1.0);
    const uint64_t v = static_cast<uint64_t>(static_cast<double>(nominal) * f);
    return v < 1000 ? 1000 : v;  // never arm a timer shorter than 1 us
  }

  /// Account for one sample.
  /// @param phase_key Hash of the sample's calling context
  /// @param handler_cost_ns Measured time spent taking the sample
  /// @param sample_time_ns Monotonic sample time; required for elapsed policy
  /// @return What was decided if this sample closed a window
  WindowDecision record(uint64_t phase_key, uint64_t handler_cost_ns,
                        uint64_t sample_time_ns = 0) noexcept {
    const uint32_t lvl = level();
    ++samples_;
    weighted_samples_ += 1ULL << lvl;
    ++samples_at_level_[lvl];
    const uint64_t cost = handler_cost_ns + cfg_.signal_cost_ns;
    total_cost_ns_ += cost;
    window_cost_ns_ += cost;
    if (cfg_.adaptive && cfg_.stable_time_ns > 0)
      return record_timed_phase(phase_key, sample_time_ns);
    const uint64_t h = mix(phase_key);
    const uint32_t bucket[kPhaseHashes] = {
        static_cast<uint32_t>(h % kPhaseBuckets),
        static_cast<uint32_t>((h >> 32) % kPhaseBuckets)};
    bool novel = false;
    for (uint32_t t = 0; t < kPhaseHashes; ++t) {
      ++window_hist_[t][bucket[t]];
      if (ref_hist_[t][bucket[t]] == 0) novel = true;
    }
    ++window_count_;
    same_context_samples_ = phase_key == last_context_ ? same_context_samples_ + 1 : 1;
    last_context_ = phase_key;
    if (cfg_.adaptive && cfg_.stable_context_samples > 0 &&
        same_context_samples_ >= cfg_.stable_context_samples &&
        adaptive_level_ < cfg_.max_adaptive_level) {
      ++adaptive_level_;
      ++halvings_;
      ++windows_;
      transition_key_ = phase_key;
      transition_count_ = 0;
      same_context_samples_ = 0;
      last_distance_ = 0.0;
      return WindowDecision::kHalved;
    }

    // A familiar context can still mark a new iteration or short phase.
    // Count a persistent change rather than waiting for a full histogram.
    bool transition = false;
    if (cfg_.adaptive && adaptive_level_ > 0 && cfg_.transition_samples > 0) {
      if (phase_key != transition_key_) {
        if (phase_key == transition_candidate_) ++transition_count_;
        else { transition_candidate_ = phase_key; transition_count_ = 1; }
        transition = transition_count_ >= cfg_.transition_samples;
      } else transition_count_ = 0;
    }
    if (adaptive_level_ == 0) transition_key_ = phase_key;

    // Early detection of a new phase while sampling slowly
    if (cfg_.adaptive && (cfg_.novel_samples > 0 || transition) && adaptive_level_ > 0 &&
        (ref_total_[0] > 0 || transition)) {
      novel_ = novel ? novel_ + 1 : 0;
      if (transition || (cfg_.novel_samples > 0 && novel_ >= cfg_.novel_samples)) {
        ++windows_;
        ++resets_;
        last_distance_ = 1.0;
        adaptive_level_ = 0;
        stable_ = 0;
        novel_ = 0;
        transition_count_ = 0;
        // The window so far mixes both phases: start over, and let the next
        // full window define the new phase.
        std::memset(ref_total_, 0, sizeof(ref_total_));
        std::memset(ref_hist_, 0, sizeof(ref_hist_));
        std::memset(window_hist_, 0, sizeof(window_hist_));
        window_count_ = 0;
        window_cost_ns_ = 0;
        return WindowDecision::kNewPhase;
      }
    }

    if (window_count_ < cfg_.window) return WindowDecision::kNone;
    const uint32_t previous_level = adaptive_level_;
    const WindowDecision decision = close_window();
    if (adaptive_level_ > previous_level) {
      transition_key_ = phase_key;
      transition_count_ = 0;
    }
    return decision;
  }

  // --- Statistics -----------------------------------------------------------
  uint64_t samples() const noexcept { return samples_; }
  uint64_t weighted_samples() const noexcept { return weighted_samples_; }
  uint64_t samples_at_level(uint32_t l) const noexcept {
    return l <= kMaxTimerLevel ? samples_at_level_[l] : 0;
  }
  uint64_t total_cost_ns() const noexcept { return total_cost_ns_; }
  double cost_per_sample_ns() const noexcept { return cost_ema_ns_; }
  double last_distance() const noexcept { return last_distance_; }
  uint64_t windows() const noexcept { return windows_; }
  uint64_t halvings() const noexcept { return halvings_; }
  uint64_t resets() const noexcept { return resets_; }

 private:
  WindowDecision record_timed_phase(uint64_t phase_key, uint64_t now_ns) noexcept {
    ++window_count_;
    // Update diagnostics without letting costs change the frequency.
    if (window_count_ >= cfg_.window) {
      const double mean = static_cast<double>(window_cost_ns_) / window_count_;
      cost_ema_ns_ = cost_ema_ns_ == 0.0 ? mean : 0.5 * cost_ema_ns_ + 0.5 * mean;
      window_cost_ns_ = 0;
      window_count_ = 0;
    }
    // Clock rollback (or a caller switching clock origins) invalidates the
    // stability evidence. Timestamp zero is valid for the first sample.
    const bool changed = timed_context_initialized_ && phase_key != last_context_;
    const bool rollback = timed_context_initialized_ && now_ns < timed_last_sample_ns_;
    timed_last_sample_ns_ = now_ns;
    if (!timed_context_initialized_ || changed || rollback) {
      const bool had_context = timed_context_initialized_;
      timed_context_initialized_ = true;
      last_context_ = phase_key;
      timed_stable_since_ns_ = now_ns;
      if (adaptive_level_ > 0) { adaptive_level_ = 0; ++resets_; }
      if (had_context) {
        ++windows_;
        last_distance_ = 1.0;
        return WindowDecision::kNewPhase;
      }
      return WindowDecision::kNone;
    }
    if (adaptive_level_ < cfg_.max_adaptive_level &&
        ((now_ns - timed_stable_since_ns_) >> adaptive_level_) >= cfg_.stable_time_ns) {
      ++adaptive_level_;
      ++halvings_;
      ++windows_;
      // Require new evidence at each rate. A long interval can advance only
      // one level; it never causes an immediate jump to the minimum.
      timed_stable_since_ns_ = now_ns;
      last_distance_ = 0.0;
      return WindowDecision::kHalved;
    }
    return WindowDecision::kNone;
  }

  static uint64_t mix(uint64_t x) noexcept {
    x ^= x >> 33;
    x *= 0xFF51AFD7ED558CCDULL;
    x ^= x >> 33;
    x *= 0xC4CEB9FE1A85EC53ULL;
    x ^= x >> 33;
    return x;
  }

  WindowDecision close_window() noexcept {
    ++windows_;
    WindowDecision decision = WindowDecision::kNone;

    // Track cost without using it to change sampling frequency.
    const double mean_cost =
        static_cast<double>(window_cost_ns_) / window_count_;
    cost_ema_ns_ =
        cost_ema_ns_ == 0.0 ? mean_cost : 0.5 * cost_ema_ns_ + 0.5 * mean_cost;

    if (cfg_.adaptive) {
      if (ref_total_[0] == 0) {
        adopt_window_as_reference();
      } else {
        last_distance_ = 0.0;
        for (uint32_t t = 0; t < kPhaseHashes; ++t) {
          const double d = histogram_distance(window_hist_[t], window_count_,
                                              ref_hist_[t], ref_total_[t],
                                              kPhaseBuckets);
          if (d > last_distance_) last_distance_ = d;
        }
        if (last_distance_ >= cfg_.change_distance) {
          decision = WindowDecision::kNewPhase;
          stable_ = 0;
          novel_ = 0;
          if (adaptive_level_ != 0) {
            adaptive_level_ = 0;
            ++resets_;
          }
          adopt_window_as_reference();
        } else {
          if (last_distance_ <= cfg_.stable_distance) {
            decision = WindowDecision::kStable;
            if (++stable_ >= cfg_.stable_windows) {
              stable_ = 0;
              if (adaptive_level_ < cfg_.max_adaptive_level) {
                ++adaptive_level_;
                ++halvings_;
                decision = WindowDecision::kHalved;
              }
            }
          } else {
            decision = WindowDecision::kDrift;
            stable_ = 0;
          }
          merge_window_into_reference();
        }
      }
    }

    std::memset(window_hist_, 0, sizeof(window_hist_));
    window_count_ = 0;
    window_cost_ns_ = 0;
    return decision;
  }

  void adopt_window_as_reference() noexcept {
    std::memcpy(ref_hist_, window_hist_, sizeof(ref_hist_));
    for (uint32_t t = 0; t < kPhaseHashes; ++t) ref_total_[t] = window_count_;
  }

  /// The reference follows the phase: recent windows are added and old
  /// content is aged out by halving once it outweighs four windows.
  void merge_window_into_reference() noexcept {
    for (uint32_t t = 0; t < kPhaseHashes; ++t) {
      for (uint32_t i = 0; i < kPhaseBuckets; ++i) {
        ref_hist_[t][i] += window_hist_[t][i];
      }
      ref_total_[t] += window_count_;
      if (ref_total_[t] > 4ULL * cfg_.window) {
        ref_total_[t] = 0;
        for (uint32_t i = 0; i < kPhaseBuckets; ++i) {
          ref_hist_[t][i] /= 2;
          ref_total_[t] += ref_hist_[t][i];
        }
      }
    }
  }

  TimerAdaptiveConfig cfg_;
  uint32_t adaptive_level_;
  uint32_t budget_level_;
  uint32_t stable_;
  uint32_t novel_;
  uint64_t transition_key_;
  uint64_t transition_candidate_;
  uint32_t transition_count_;
  uint64_t last_context_;
  uint32_t same_context_samples_;
  bool timed_context_initialized_;
  uint64_t timed_stable_since_ns_, timed_last_sample_ns_;
  uint32_t window_count_;
  uint64_t window_cost_ns_;
  uint64_t ref_total_[kPhaseHashes];
  uint32_t window_hist_[kPhaseHashes][kPhaseBuckets];
  uint32_t ref_hist_[kPhaseHashes][kPhaseBuckets];
  double cost_ema_ns_;
  double last_distance_;
  uint64_t samples_;
  uint64_t weighted_samples_;
  uint64_t total_cost_ns_;
  uint64_t windows_;
  uint64_t halvings_;
  uint64_t resets_;
  uint64_t samples_at_level_[kMaxTimerLevel + 1];
};

}  // namespace sampling
}  // namespace perflow

#endif  // PERFLOW_SAMPLING_ADAPTIVE_TIMER_H_
