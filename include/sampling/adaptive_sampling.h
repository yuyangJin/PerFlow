// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file adaptive_sampling.h
/// @brief Adaptive random sampling policy for communication events
///
/// This header contains the MPI-independent decision logic used by the
/// communication sampler (src/sampler/mpi_comm_sampler.cpp):
///
/// 1. Random sampling: every communication call draws a random number and is
///    sampled only if the number falls inside [0, p), where p is the current
///    sampling probability. Compared with "every k-th call" this avoids
///    systematically missing periodic communication.
/// 2. Adaptive sampling: p starts high. When N consecutive samples of a
///    context carry unchanged communication data, p is halved (down to a
///    floor). When a sample carries new data, p is reset to the initial value.
/// 3. Context awareness: one AdaptiveRate instance is kept per calling context
///    of each communication function, so every context adapts independently.

#ifndef PERFLOW_SAMPLING_ADAPTIVE_SAMPLING_H_
#define PERFLOW_SAMPLING_ADAPTIVE_SAMPLING_H_

#include <cmath>
#include <cstdint>

namespace perflow {
namespace sampling {

/// Communication data compared between consecutive samples of one context.
/// Only the fields flagged in `valid` are meaningful for a given MPI function
/// (e.g. MPI_Wait has no peer or tag).
struct CommSignature {
  enum Field : uint8_t { kPeer = 1, kTag = 2, kBytes = 4 };

  int32_t peer = -1;   ///< Destination / source / root rank
  int32_t tag = -1;    ///< Message tag
  uint64_t bytes = 0;  ///< Message size in bytes (or request count for waits)
  uint8_t valid = 0;   ///< Bitmask of Field values that are meaningful

  /// True if every meaningful field is equal.
  bool same_as(const CommSignature& o) const noexcept {
    if (valid != o.valid) return false;
    if ((valid & kPeer) && peer != o.peer) return false;
    if ((valid & kTag) && tag != o.tag) return false;
    if ((valid & kBytes) && bytes != o.bytes) return false;
    return true;
  }

  /// True if every meaningful field differs (and there is at least one).
  bool completely_different_from(const CommSignature& o) const noexcept {
    if (valid != o.valid) return true;
    if (valid == 0) return false;
    if ((valid & kPeer) && peer == o.peer) return false;
    if ((valid & kTag) && tag == o.tag) return false;
    if ((valid & kBytes) && bytes == o.bytes) return false;
    return true;
  }
};

/// When the sampling probability is reset to its initial value.
enum class ResetPolicy : uint8_t {
  /// A sample whose communication data is not among the recently seen ones
  /// resets the probability (any new data counts as a change).
  kAnyNewData = 0,
  /// Only a sample that is new *and* differs from the previous sample in
  /// every field resets the probability; other new data just ends the run of
  /// unchanged samples.
  kCompletelyDifferent = 1,
};

/// Maximum number of distinct signatures remembered per context.
constexpr uint32_t kMaxSignatureHistory = 16;

/// Tunable parameters of the adaptive policy.
struct AdaptiveConfig {
  double initial_prob = 1.0;      ///< Starting (high) sampling probability
  double min_prob = 1.0 / 256.0;  ///< Floor, so changes stay detectable
  uint32_t stable_threshold = 8;  ///< N consecutive unchanged samples before halving
  /// Number of recent distinct signatures a sample is compared against.
  /// 1 compares with the previous sample only; larger values let a context
  /// that cycles through a few peers (e.g. a loop over neighbours) still be
  /// recognised as unchanged.
  uint32_t history = 8;
  ResetPolicy reset_policy = ResetPolicy::kAnyNewData;
  bool adaptive = true;           ///< false: keep initial_prob forever
};

/// Small, fast PRNG (xorshift64*). Not signal- or thread-safe by itself.
class Xorshift64 {
 public:
  explicit Xorshift64(uint64_t seed = 0x9E3779B97F4A7C15ULL) noexcept
      : state_(seed ? seed : 0x9E3779B97F4A7C15ULL) {}

  uint64_t next() noexcept {
    state_ ^= state_ >> 12;
    state_ ^= state_ << 25;
    state_ ^= state_ >> 27;
    return state_ * 0x2545F4914F6CDD1DULL;
  }

  /// Uniform double in [0, 1).
  double uniform() noexcept {
    return static_cast<double>(next() >> 11) * (1.0 / 9007199254740992.0);
  }

 private:
  uint64_t state_;
};

/// Per-context adaptive sampling state.
///
/// The random decision "sample iff u < p" is made for every call, but instead
/// of drawing u each time the number of calls to skip before the next sample
/// is drawn once from the equivalent geometric distribution. The per-call
/// cost on the non-sampled path is then a single decrement.
class AdaptiveRate {
 public:
  AdaptiveRate() noexcept = default;
  explicit AdaptiveRate(const AdaptiveConfig& cfg) noexcept
      : prob_(cfg.initial_prob) {}

  /// Current sampling probability.
  double prob() const noexcept { return prob_; }
  uint32_t halvings() const noexcept { return halvings_; }
  uint32_t resets() const noexcept { return resets_; }
  uint32_t stable_count() const noexcept { return stable_; }

  /// Random decision for the next call of this context.
  bool should_sample(Xorshift64& rng) noexcept {
    if (need_draw_) draw_gap(rng);
    if (skip_ > 0) {
      --skip_;
      return false;
    }
    need_draw_ = true;
    return true;
  }

  /// Feed the communication data of a sample that was just taken and adapt
  /// the probability used for the following calls of this context.
  void observe(const CommSignature& sig, const AdaptiveConfig& cfg) noexcept {
    if (!cfg.adaptive) return;

    bool known = false;
    for (uint32_t i = 0; i < history_size_; ++i) {
      if (sig.same_as(history_[i])) {
        known = true;
        break;
      }
    }

    if (known) {
      if (++stable_ >= cfg.stable_threshold) {
        stable_ = 0;
        if (prob_ > cfg.min_prob) {
          prob_ *= 0.5;
          if (prob_ < cfg.min_prob) prob_ = cfg.min_prob;
          ++halvings_;
        }
      }
    } else {
      bool reset = history_size_ > 0 &&
                   (cfg.reset_policy == ResetPolicy::kAnyNewData ||
                    sig.completely_different_from(last_));
      stable_ = 1;  // this sample starts a new run
      if (reset && prob_ != cfg.initial_prob) {
        prob_ = cfg.initial_prob;
        ++resets_;
      }
      remember(sig, cfg);
    }
    last_ = sig;
    need_draw_ = true;  // the probability may have changed
  }

 private:
  void remember(const CommSignature& sig, const AdaptiveConfig& cfg) noexcept {
    uint32_t cap = cfg.history;
    if (cap < 1) cap = 1;
    if (cap > kMaxSignatureHistory) cap = kMaxSignatureHistory;
    if (history_size_ > cap) history_size_ = cap;
    if (history_next_ >= cap) history_next_ = 0;
    history_[history_next_] = sig;
    history_next_ = (history_next_ + 1) % cap;
    if (history_size_ < cap) ++history_size_;
  }

  /// Number of calls to skip so that each call is sampled with prob_.
  void draw_gap(Xorshift64& rng) noexcept {
    need_draw_ = false;
    if (prob_ >= 1.0) {
      skip_ = 0;
      return;
    }
    const double u = 1.0 - rng.uniform();  // (0, 1]
    const double gap = std::floor(std::log(u) / std::log1p(-prob_));
    skip_ = gap >= 4294967295.0 ? 4294967295u : static_cast<uint32_t>(gap);
  }

  double prob_ = 1.0;
  uint32_t skip_ = 0;
  uint32_t stable_ = 0;
  uint32_t halvings_ = 0;
  uint32_t resets_ = 0;
  uint32_t history_size_ = 0;
  uint32_t history_next_ = 0;
  bool need_draw_ = true;
  CommSignature last_;
  CommSignature history_[kMaxSignatureHistory];
};

}  // namespace sampling
}  // namespace perflow

#endif  // PERFLOW_SAMPLING_ADAPTIVE_SAMPLING_H_
