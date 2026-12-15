// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file mpi_sampler_adaptive.cpp
/// @brief Online LD_PRELOAD sampler using adaptive POSIX timer interrupts
///
/// This file implements a timer-based performance sampler for MPI programs
/// as an alternative to the PAPI hardware interrupt-based sampler.
/// It uses POSIX high-precision timers (timer_create) for software-based
/// sampling, making it compatible with platforms that don't support
/// hardware interrupts.
///
/// Key differences from mpi_sampler.cpp:
/// - Uses POSIX timers (timer_create/timer_settime) instead of PAPI overflow
/// - Software-based sampling instead of hardware PMU interrupts
/// - No dependency on PMU hardware support
/// - Maintains identical call stack capture and data export formats
///
/// Rate control (see sampling/adaptive_timer.h) is enabled by default here:
/// - PERFLOW_TIMER_JITTER=<0..1>       random jitter of every interval
/// - PERFLOW_TIMER_ADAPTIVE=1          halve the rate in stable phases, return
///                                     to PERFLOW_SAMPLING_FREQ on a new phase
///   PERFLOW_TIMER_WINDOW=<samples>    samples per comparison window (64)
///   PERFLOW_TIMER_STABLE_N=<windows>  similar windows before halving (1)
///   PERFLOW_TIMER_STABLE_DIST=<0..1>  distance counted as similar (0.35)
///   PERFLOW_TIMER_CHANGE_DIST=<0..1>  distance counted as a new phase (0.65)
///   PERFLOW_TIMER_MIN_FREQ=<Hz>       lowest rate adaptation may reach
///                                     (default: PERFLOW_SAMPLING_FREQ / 8)
///   PERFLOW_TIMER_NOVEL_N=<samples>   at a reduced rate, this many samples
///                                     in a row from contexts new to the phase
///                                     restore the full rate at once (4, 0=off)
/// - PERFLOW_TIMER_OVERHEAD_BUDGET=<percent>  cap the rate so the measured
///                                     sampling cost stays below this share
///   PERFLOW_TIMER_SIGNAL_COST_NS=<ns> per-signal cost outside the handler
/// - PERFLOW_TIMER_SEED=<n>, PERFLOW_TIMER_LOG=1 (write the window log)
/// - PERFLOW_TIMER_TIMELINE=1 diagnostic timestamp/hash log (default off).
///   Bounded to 65536 interrupts per rank; overflow is reported. This adds
///   diagnostic overhead and is not enabled for ordinary acquisition.
/// Defaults: adaptive=1, jitter=0.1, overhead budget=2 percent, log=1.
/// The budget is a controller target, not a measured-overhead guarantee.
///
/// With any of these the rate is PERFLOW_SAMPLING_FREQ / 2^k and a sample is
/// stored with weight 2^k, so counts in the output keep their meaning.

#define _GNU_SOURCE

#include <mpi.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <memory>
#include <signal.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <ucontext.h>

// libunwind for safe call stack capture
#define UNW_LOCAL_ONLY
#include <libunwind.h>

#include "sampling/call_stack.h"
#include "sampling/static_hash_map.h"
#include "sampling/library_map.h"
#include "sampling/data_export.h"
#include "sampling/mpi_init_setup.h"
#include "sampling/adaptive_timer.h"
#if defined(__linux__)
#include <sys/syscall.h>
#endif

using namespace perflow::sampling;

// ============================================================================
// Configuration Constants
// ============================================================================

/// Default sampling frequency in Hz
constexpr int kDefaultSamplingFreq = 1000;

/// Maximum call stack depth to capture
constexpr size_t kMaxCallStackDepth = 100;

/// Hash map capacity for storing samples
constexpr size_t kSampleMapCapacity = 10000;

/// Signal to use for timer (SIGRTMIN is recommended for POSIX timers)
#define SAMPLING_SIGNAL SIGRTMIN

// ============================================================================
// Global State
// ============================================================================

/// MPI rank is defined in mpi_init_setup.cpp and set during MPI_Init interception
extern int g_mpi_rank;

/// Module initialization flag
static bool g_module_initialized = false;

/// Sampling frequency (samples per second)
static int g_sampling_frequency = kDefaultSamplingFreq;

/// POSIX timer ID
static timer_t g_timer_id;

/// Timer created flag
static bool g_timer_created = false;

/// Type aliases for sampling data structures
using SampleCallStack = CallStack<kMaxCallStackDepth>;
using SampleHashMap = StaticHashMap<SampleCallStack, uint64_t, kSampleMapCapacity>;

/// Sample storage
static std::unique_ptr<SampleHashMap> g_samples = nullptr;

/// Library map for address resolution
static std::unique_ptr<LibraryMap> g_library_map = nullptr;

// --- Rate control (jitter / adaptive / overhead budget) ---------------------

/// Interval controller; only touched from the signal handler once armed.
/// Created after MPI initialization; only the sampling thread uses it while
/// the timer is armed.
static TimerController* g_controller = nullptr;

/// True if the timer is re-armed after every sample
static bool g_dynamic = false;

/// Random numbers for the jitter (created together with the controller)
static Xorshift64* g_rng = nullptr;

/// Absolute time (CLOCK_MONOTONIC) the timer is armed for
static uint64_t g_next_deadline_ns = 0;

/// Time the timer was started, and duration of the last re-arm
static uint64_t g_start_ns = 0;
static uint64_t g_last_rearm_ns = 0;

/// One line of the window log
struct WindowRecord {
    uint64_t time_ns;      ///< Time since start
    uint64_t sample_pc;    ///< Interrupted instruction at this decision
    float distance;        ///< Distance to the phase's reference histogram
    float cost_ns;         ///< Smoothed cost per sample
    uint8_t decision;      ///< WindowDecision
    uint8_t level;         ///< Level in force after the window
    uint8_t adaptive_level;
    uint8_t budget_level;
};
constexpr size_t kMaxWindowRecords = 16384;
static WindowRecord g_window_log[kMaxWindowRecords];
static size_t g_window_log_size = 0;
static bool g_window_log_enabled = false;

struct TimelineRecord {
    uint64_t time_ns, phase_key, cost_ns, stack_hash, pc, level;
};
constexpr size_t kMaxTimelineRecords = 65536;
static std::unique_ptr<TimelineRecord[]> g_timeline;
static size_t g_timeline_size = 0;
static uint64_t g_timeline_dropped = 0;

static inline void record_timeline(uint64_t now, uint64_t phase_key,
                                   uint64_t cost, const SampleCallStack& stack,
                                   uintptr_t pc, uint64_t level) {
    if (!g_timeline) return;
    if (g_timeline_size == kMaxTimelineRecords) {
        ++g_timeline_dropped;
        return;
    }
    g_timeline[g_timeline_size++] = {now - g_start_ns, phase_key, cost,
                                    static_cast<uint64_t>(stack.hash()), pc, level};
}

static inline uint64_t monotonic_ns() {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
           static_cast<uint64_t>(ts.tv_nsec);
}

/// Program counter the signal interrupted (0 if the platform is not handled)
static inline uintptr_t interrupted_ip(void* context) {
    if (context == nullptr) return 0;
    const ucontext_t* uc = static_cast<const ucontext_t*>(context);
#if defined(__x86_64__)
    return static_cast<uintptr_t>(uc->uc_mcontext.gregs[REG_RIP]);
#elif defined(__aarch64__)
    return static_cast<uintptr_t>(uc->uc_mcontext.pc);
#else
    (void)uc;
    return 0;
#endif
}

/// Arm the one-shot timer for the next sample. Deadlines advance from the
/// previous deadline, not from "now", so handler time does not stretch the
/// mean interval.
static void arm_next_sample(uint64_t now_ns) {
    const uint64_t interval = g_controller->next_interval_ns(*g_rng);
    g_next_deadline_ns += interval;
    if (g_next_deadline_ns <= now_ns) {
        g_next_deadline_ns = now_ns + interval;
    }
    struct itimerspec its;
    std::memset(&its, 0, sizeof(its));
    its.it_value.tv_sec = static_cast<time_t>(g_next_deadline_ns / 1000000000ULL);
    its.it_value.tv_nsec = static_cast<long>(g_next_deadline_ns % 1000000000ULL);
    timer_settime(g_timer_id, TIMER_ABSTIME, &its, nullptr);
}

// ============================================================================
// Call Stack Capture
// ============================================================================

/// Capture current call stack using libunwind
/// This is signal-safe and based on the implementation in mpi_sampler.cpp
/// @param stack Output call stack
/// @param max_depth Maximum stack depth to capture
/// @param interrupted_pc Program counter the signal interrupted (0: unknown)
/// @param phase_key If not null, receives a hash of the calling context used
///        to compare windows: the callers of the interrupted function plus
///        the 1 KiB code region being executed. The exact program counter is
///        left out, otherwise every instruction of a loop would count as a
///        different context.
/// @return Number of frames captured
static size_t capture_call_stack(SampleCallStack& stack, size_t max_depth,
                                 uintptr_t interrupted_pc = 0,
                                 uint64_t* phase_key = nullptr) {
    stack.clear();

    unw_cursor_t cursor;
    unw_context_t context;

    // Initialize cursor to current frame for local unwinding
    unw_getcontext(&context);
    unw_init_local(&cursor, &context);

    // Unwind frames one by one, going up the frame stack
    size_t depth = 0;
    uintptr_t addresses[kMaxCallStackDepth];

    while (unw_step(&cursor) > 0 && depth < max_depth && depth < kMaxCallStackDepth) {
        unw_word_t pc;
        unw_get_reg(&cursor, UNW_REG_IP, &pc);
        if (pc == 0) {
            break;
        }
        // Store address (subtract 2 for return address adjustment)
        // This aligns with the behavior in the original mpi_sampler.cpp and demo/sampling/sampler.cpp
        // The adjustment accounts for the fact that the PC points after the call instruction
        addresses[depth] = (uintptr_t)pc - 2;
        depth++;
    }

    // Push captured frames onto stack (skip first frame which is this function)
    for (size_t i = 1; i < depth; ++i) {
        if (addresses[i] != 0) {
            stack.push(addresses[i]);
        }
    }

    if (phase_key != nullptr) {
        // Callers start after the interrupted frame; if it cannot be located
        // assume handler, signal trampoline, interrupted frame.
        size_t first_caller = depth > 3 ? 3 : depth;
        if (interrupted_pc != 0) {
            for (size_t i = 0; i < depth; ++i) {
                if (addresses[i] + 2 == interrupted_pc) {
                    first_caller = i + 1;
                    break;
                }
            }
        }
        uint64_t h = 0xCBF29CE484222325ULL ^ (interrupted_pc >> 10);
        for (size_t i = first_caller; i < depth; ++i) {
            h = (h ^ addresses[i]) * 0x100000001B3ULL;
        }
        *phase_key = h;
    }

    return depth > 0 ? depth - 1 : 0;
}

// ============================================================================
// Timer Signal Handler
// ============================================================================

/// Timer signal handler - called when the timer expires
/// This function must be signal-safe (no dynamic allocation, no stdio, etc.)
///
/// This is functionally equivalent to papi_overflow_handler() in mpi_sampler.cpp
/// but is triggered by timer signals instead of hardware PMU overflow interrupts.
///
/// @param signum Signal number
/// @param info Signal information
/// @param context Signal context
static void timer_signal_handler(int signum, siginfo_t* info, void* context) {
    if (!g_module_initialized) return;
    (void)signum;  // Unused
    (void)info;    // Unused

    if (!g_dynamic) {
        // Fixed-rate mode: periodic timer, every sample counts once
        SampleCallStack stack;
        const uint64_t t0 = g_timeline ? monotonic_ns() : 0;
        uint64_t phase_key = 0;
        capture_call_stack(stack, kMaxCallStackDepth,
                           g_timeline ? interrupted_ip(context) : 0,
                           g_timeline ? &phase_key : nullptr);
        if (g_samples != nullptr) {
            g_samples->increment(stack);
        }
        if (g_timeline) record_timeline(t0, phase_key, monotonic_ns() - t0,
                                       stack, interrupted_ip(context), 0);
        return;
    }

    const int saved_errno = errno;
    const uint64_t t0 = monotonic_ns();

    // Capture the call stack and the key used to compare windows
    SampleCallStack stack;
    uint64_t phase_key = 0;
    capture_call_stack(stack, kMaxCallStackDepth, interrupted_ip(context), &phase_key);

    // Record the sample with the weight of the rate it was taken at
    if (g_samples != nullptr) {
        uint64_t* count = g_samples->insert_or_get(stack);
        if (count != nullptr) {
            *count += g_controller->weight();
        }
    }

    // Let the controller see the sample; this may change the rate
    const uint64_t t1 = monotonic_ns();
    if (g_timeline) record_timeline(t0, phase_key, (t1 - t0) + g_last_rearm_ns,
                                   stack, interrupted_ip(context), g_controller->level());
    const uint64_t windows_before = g_controller->windows();
    const WindowDecision decision =
        g_controller->record(phase_key, (t1 - t0) + g_last_rearm_ns);
    if (g_window_log_enabled && g_controller->windows() != windows_before &&
        g_window_log_size < kMaxWindowRecords) {
        WindowRecord& r = g_window_log[g_window_log_size++];
        r.time_ns = t1 - g_start_ns;
        r.sample_pc = interrupted_ip(context);
        r.distance = static_cast<float>(g_controller->last_distance());
        r.cost_ns = static_cast<float>(g_controller->cost_per_sample_ns());
        r.decision = static_cast<uint8_t>(decision);
        r.level = static_cast<uint8_t>(g_controller->level());
        r.adaptive_level = static_cast<uint8_t>(g_controller->adaptive_level());
        r.budget_level = static_cast<uint8_t>(g_controller->budget_level());
    }

    arm_next_sample(t1);
    g_last_rearm_ns = monotonic_ns() - t1;
    errno = saved_errno;
}

/// Read a floating point environment variable; `fallback` if unset or invalid
static double env_double(const char* name, double fallback) {
    const char* v = std::getenv(name);
    if (v == nullptr || *v == '\0') return fallback;
    char* end = nullptr;
    const double d = std::strtod(v, &end);
    return end == v ? fallback : d;
}

/// Read the rate control settings from the environment
static TimerAdaptiveConfig read_timer_config(int base_freq) {
    TimerAdaptiveConfig cfg;
    cfg.window = 64;
    cfg.stable_windows = 1;
    cfg.stable_distance = 0.35;
    cfg.change_distance = 0.65;
    cfg.novel_samples = 4;
    cfg.base_interval_ns = static_cast<uint64_t>(1000000000LL / base_freq);
    cfg.jitter = env_double("PERFLOW_TIMER_JITTER", 0.1);
    cfg.adaptive = env_double("PERFLOW_TIMER_ADAPTIVE", 1.0) != 0.0;

    double v = env_double("PERFLOW_TIMER_WINDOW", cfg.window);
    if (v >= 1.0) cfg.window = static_cast<uint32_t>(v);
    v = env_double("PERFLOW_TIMER_STABLE_N", cfg.stable_windows);
    if (v >= 1.0) cfg.stable_windows = static_cast<uint32_t>(v);
    v = env_double("PERFLOW_TIMER_STABLE_DIST", cfg.stable_distance);
    if (v >= 0.0 && v <= 1.0) cfg.stable_distance = v;
    v = env_double("PERFLOW_TIMER_CHANGE_DIST", cfg.change_distance);
    if (v >= 0.0 && v <= 1.0) cfg.change_distance = v;
    v = env_double("PERFLOW_TIMER_NOVEL_N", cfg.novel_samples);
    if (v >= 0.0) cfg.novel_samples = static_cast<uint32_t>(v);

    // Lowest rate adaptation may reach -> largest adaptive level
    const double min_freq = env_double("PERFLOW_TIMER_MIN_FREQ", base_freq / 8.0);
    if (min_freq > 0.0) {
        uint32_t k = 0;
        while (k < kMaxTimerLevel && base_freq / static_cast<double>(2u << k) >= min_freq) {
            ++k;
        }
        cfg.max_adaptive_level = k;
    }

    const double budget_pct = env_double("PERFLOW_TIMER_OVERHEAD_BUDGET", 2.0);
    if (budget_pct > 0.0) cfg.overhead_budget = budget_pct / 100.0;
    v = env_double("PERFLOW_TIMER_SIGNAL_COST_NS", static_cast<double>(cfg.signal_cost_ns));
    if (v >= 0.0) cfg.signal_cost_ns = static_cast<uint64_t>(v);
    return cfg;
}

/// Write what the rate control did to <dir>/<name>.sampling.txt
static void write_sampling_stats(const char* output_dir, const char* output_filename,
                                 uint64_t elapsed_ns) {
    char path[600];
    std::snprintf(path, sizeof(path), "%s/%s.sampling.txt", output_dir, output_filename);
    FILE* f = std::fopen(path, "w");
    if (f == nullptr) return;

    const TimerAdaptiveConfig& cfg = g_controller->config();
    const double elapsed_s = elapsed_ns / 1e9;
    const uint64_t n = g_controller->samples();
    std::fprintf(f, "base_freq_hz=%d\n", g_sampling_frequency);
    std::fprintf(f, "jitter=%.3f\n", cfg.jitter);
    std::fprintf(f, "adaptive=%d\n", cfg.adaptive ? 1 : 0);
    std::fprintf(f, "window=%u\nstable_windows=%u\n", cfg.window, cfg.stable_windows);
    std::fprintf(f, "stable_distance=%.3f\nchange_distance=%.3f\n",
                 cfg.stable_distance, cfg.change_distance);
    std::fprintf(f, "max_adaptive_level=%u\nnovel_samples=%u\n",
                 cfg.max_adaptive_level, cfg.novel_samples);
    std::fprintf(f, "overhead_budget_pct=%.4f\n", cfg.overhead_budget * 100.0);
    std::fprintf(f, "signal_cost_ns=%llu\n", (unsigned long long)cfg.signal_cost_ns);
    std::fprintf(f, "elapsed_s=%.6f\n", elapsed_s);
    std::fprintf(f, "timer_start_monotonic_ns=%llu\n", (unsigned long long)g_start_ns);
    std::fprintf(f, "samples=%llu\n", (unsigned long long)n);
    std::fprintf(f, "weighted_samples=%llu\n",
                 (unsigned long long)g_controller->weighted_samples());
    std::fprintf(f, "fixed_rate_samples=%.0f\n", elapsed_s * g_sampling_frequency);
    std::fprintf(f, "mean_rate_hz=%.2f\n", elapsed_s > 0 ? n / elapsed_s : 0.0);
    std::fprintf(f, "cost_per_sample_ns=%.0f\n",
                 n > 0 ? static_cast<double>(g_controller->total_cost_ns()) / n : 0.0);
    std::fprintf(f, "estimated_overhead_pct=%.4f\n",
                 elapsed_ns > 0 ? 100.0 * g_controller->total_cost_ns() / elapsed_ns : 0.0);
    std::fprintf(f, "windows=%llu\nhalvings=%llu\nresets=%llu\n",
                 (unsigned long long)g_controller->windows(),
                 (unsigned long long)g_controller->halvings(),
                 (unsigned long long)g_controller->resets());
    std::fprintf(f, "final_level=%u\n", g_controller->level());
    for (uint32_t l = 0; l <= kMaxTimerLevel; ++l) {
        if (g_controller->samples_at_level(l) > 0) {
            std::fprintf(f, "samples_at_level_%u=%llu\n", l,
                         (unsigned long long)g_controller->samples_at_level(l));
        }
    }

    if (g_window_log_enabled) {
        static const char* const kDecision[] = {"none", "stable", "halved", "drift", "new_phase"};
        std::fprintf(f, "# window log: time_s distance decision level adaptive_level budget_level cost_ns sample_pc\n");
        for (size_t i = 0; i < g_window_log_size; ++i) {
            const WindowRecord& r = g_window_log[i];
            std::fprintf(f, "W %.4f %.3f %s %u %u %u %.0f 0x%llx\n", r.time_ns / 1e9, r.distance,
                         kDecision[r.decision <= 4 ? r.decision : 0], r.level,
                         r.adaptive_level, r.budget_level, r.cost_ns, (unsigned long long)r.sample_pc);
        }
    }
    std::fclose(f);
}

// ============================================================================
// Initialization and Cleanup
// ============================================================================

/// Initialize timer-based sampler
/// Called by the intercepted MPI initialization, after the rank is known.
static void initialize_sampler();

/// Cleanup timer and export data
/// Called automatically via destructor attribute
static void finalize_sampler() __attribute__((destructor));

/// Initialize the sampler
static void initialize_sampler() {
    if (g_module_initialized) {
        return;  // Already initialized
    }

    // Mark as initialized early to prevent re-entry
    g_module_initialized = true;

    // MPI_Init has already captured our identity. Never reset it here: all
    // ranks would otherwise overwrite the same rank_-1 output files.
    if (g_mpi_rank < 0) {
        std::fprintf(stderr, "[PerFlow adaptive] MPI rank missing at initialization\n");
        g_module_initialized = false;
        return;
    }

    // Check for environment variable to override sampling frequency
    const char* freq_env = std::getenv("PERFLOW_SAMPLING_FREQ");
    if (freq_env != nullptr) {
        g_sampling_frequency = std::atoi(freq_env);
        if (g_sampling_frequency <= 0) {
            g_sampling_frequency = kDefaultSamplingFreq;
        }
    }

    // MPI initialization interception has already captured the rank.
    fprintf(stderr, "[MPI Sampler Timer] Initializing with frequency %d Hz\n",
            g_sampling_frequency);

    // Set up signal handler for timer
    struct sigaction sa;
    std::memset(&sa, 0, sizeof(sa));
    sa.sa_flags = SA_SIGINFO | SA_RESTART;
    sa.sa_sigaction = timer_signal_handler;
    sigemptyset(&sa.sa_mask);

    if (sigaction(SAMPLING_SIGNAL, &sa, nullptr) == -1) {
        fprintf(stderr, "[MPI Sampler Timer] Failed to set up signal handler: %s\n",
                strerror(errno));
        g_module_initialized = false;
        return;
    }

    // Create POSIX timer
    struct sigevent sev;
    std::memset(&sev, 0, sizeof(sev));
    sev.sigev_notify = SIGEV_SIGNAL;
#if defined(__linux__)
    // Sample the MPI-init thread, not an arbitrary MPI progress thread.
    sev.sigev_notify = SIGEV_THREAD_ID;
    sev._sigev_un._tid = static_cast<pid_t>(syscall(SYS_gettid));
#endif
    sev.sigev_signo = SAMPLING_SIGNAL;
    sev.sigev_value.sival_ptr = &g_timer_id;

    if (timer_create(CLOCK_MONOTONIC, &sev, &g_timer_id) == -1) {
        fprintf(stderr, "[MPI Sampler Timer] Failed to create timer: %s\n",
                strerror(errno));
        g_module_initialized = false;
        return;
    }

    g_timer_created = true;

    // Calculate timer interval from sampling frequency
    // interval_ns = 1,000,000,000 / frequency
    long long interval_ns = 1000000000LL / g_sampling_frequency;

    // Rate control: jitter, adaptive rate, overhead budget
    g_controller = new TimerController(read_timer_config(g_sampling_frequency));
    g_rng = new Xorshift64();
    g_dynamic = g_controller->dynamic();
    g_window_log_enabled = env_double("PERFLOW_TIMER_LOG", 1.0) != 0.0;
    g_start_ns = monotonic_ns();

    // Storage must exist before the first signal can arrive
    g_samples = std::make_unique<SampleHashMap>();
    if (env_double("PERFLOW_TIMER_TIMELINE", 0.0) != 0.0) {
        g_timeline.reset(new TimelineRecord[kMaxTimelineRecords]);
    }

    if (g_dynamic) {
        const double seed = env_double("PERFLOW_TIMER_SEED", 0.0);
        *g_rng = Xorshift64(seed != 0.0
                               ? static_cast<uint64_t>(seed) + static_cast<uint64_t>(g_mpi_rank)
                               : g_start_ns ^ (static_cast<uint64_t>(getpid()) << 32));
        const TimerAdaptiveConfig& cfg = g_controller->config();
        fprintf(stderr, "[MPI Sampler Timer] Rate control: jitter=%.2f adaptive=%d "
                "(window=%u, N=%u, min %.1f Hz) budget=%.2f%%\n",
                cfg.jitter, cfg.adaptive ? 1 : 0, cfg.window, cfg.stable_windows,
                g_sampling_frequency / static_cast<double>(1u << cfg.max_adaptive_level),
                cfg.overhead_budget * 100.0);
        // One-shot timer, re-armed by the handler after every sample
        g_next_deadline_ns = g_start_ns;
        arm_next_sample(g_start_ns);
    } else {

    // Set up timer to fire periodically
    struct itimerspec its;
    std::memset(&its, 0, sizeof(its));

    // Initial expiration
    its.it_value.tv_sec = interval_ns / 1000000000LL;
    its.it_value.tv_nsec = interval_ns % 1000000000LL;

    // Interval for periodic timer
    its.it_interval.tv_sec = interval_ns / 1000000000LL;
    its.it_interval.tv_nsec = interval_ns % 1000000000LL;

    if (timer_settime(g_timer_id, 0, &its, nullptr) == -1) {
        fprintf(stderr, "[MPI Sampler Timer] Failed to start timer: %s\n",
                strerror(errno));
        timer_delete(g_timer_id);
        g_timer_created = false;
        g_module_initialized = false;
        g_samples.reset();
        return;
    }
    }  // fixed-rate mode

    // Capture library map snapshot
    g_library_map = std::make_unique<LibraryMap>();
    if (!g_library_map->parse_current_process()) {
        fprintf(stderr, "[MPI Sampler Timer] Warning: Failed to parse library map\n");
    } else {
        fprintf(stderr, "[MPI Sampler Timer] Captured %zu library mappings\n",
                g_library_map->size());
    }

    fprintf(stderr, "[MPI Sampler Timer] Initialization successful\n");
    fprintf(stderr, "[MPI Sampler Timer] Timer started with interval: %lld ns (%.2f Hz)\n",
            interval_ns, 1000000000.0 / interval_ns);
}

/// Finalize the sampler and export data
static void finalize_sampler() {
    if (!g_module_initialized) {
        return;  // Not initialized
    }
    g_module_initialized = false;

    fprintf(stderr, "[MPI Sampler Timer] Finalizing sampler\n");

    // Stop the timer
    if (g_timer_created) {
        struct itimerspec its;
        std::memset(&its, 0, sizeof(its));
        timer_settime(g_timer_id, 0, &its, nullptr);
        timer_delete(g_timer_id);
        g_timer_created = false;
    }
    const uint64_t elapsed_ns = monotonic_ns() - g_start_ns;

    // Use the rank captured during MPI_Init
    // Note: MPI_Finalize() may have been called already, so we can't call MPI_Comm_rank here
    if (g_mpi_rank < 0) {
        fprintf(stderr, "[MPI Sampler Timer] Warning: MPI rank was not captured, using rank -1\n");
    }

    // Print sample statistics
    if (g_samples != nullptr) {
        if (g_mpi_rank == 0) {
            fprintf(stderr, "[MPI Sampler Timer] Rank %d - Collected %zu unique call stacks\n",
                    g_mpi_rank, g_samples->size());
        }

        // Export data to file
        char output_dir[256];
        const char* dir_env = std::getenv("PERFLOW_OUTPUT_DIR");
        if (dir_env != nullptr) {
            std::strncpy(output_dir, dir_env, sizeof(output_dir) - 1);
            output_dir[sizeof(output_dir) - 1] = '\0';
        } else {
            std::strcpy(output_dir, "/tmp");
        }

        // Build output filename
        char output_filename[256];
        std::snprintf(output_filename, sizeof(output_filename),
                      "perflow_mpi_rank_%d", g_mpi_rank);

        if (g_timeline) {
            const std::string timeline_path = std::string(output_dir) + "/" +
                                              output_filename + ".timeline.csv";
            if (FILE* file = std::fopen(timeline_path.c_str(), "w")) {
                std::fprintf(file, "# start_monotonic_ns=%llu elapsed_ns=%llu recorded=%zu dropped=%llu\n",
                             (unsigned long long)g_start_ns, (unsigned long long)elapsed_ns,
                             g_timeline_size, (unsigned long long)g_timeline_dropped);
                std::fprintf(file, "time_ns,phase_key,cost_ns,stack_hash,interrupted_pc,level\n");
                for (size_t i = 0; i < g_timeline_size; ++i) {
                    const auto& row = g_timeline[i];
                    std::fprintf(file, "%llu,%llu,%llu,%llu,%llu,%llu\n",
                        (unsigned long long)row.time_ns, (unsigned long long)row.phase_key,
                        (unsigned long long)row.cost_ns, (unsigned long long)row.stack_hash,
                        (unsigned long long)row.pc, (unsigned long long)row.level);
                }
                std::fclose(file);
            } else {
                std::fprintf(stderr, "[PerFlow adaptive] Cannot write timeline: %s\n", timeline_path.c_str());
            }
        }

        // What the rate control did (only when it was active)
        if (g_dynamic) {
            write_sampling_stats(output_dir, output_filename, elapsed_ns);
        }

        // Export data
        DataExporter exporter(output_dir, output_filename, false);
        DataResult result = exporter.exportData(*g_samples);

        if (result == DataResult::kSuccess) {
            if (g_mpi_rank == 0) {
                fprintf(stderr, "[MPI Sampler Timer] Rank %d - Data exported to %s\n",
                        g_mpi_rank, exporter.filepath());
            }
        } else {
            fprintf(stderr, "[MPI Sampler Timer] Rank %d - Failed to export data\n",
                    g_mpi_rank);
        }

        if (g_mpi_rank == 0) {
            // Also export in human-readable text format
            DataResult text_result = exporter.exportDataText(*g_samples);

            if (text_result == DataResult::kSuccess) {
                fprintf(stderr, "[MPI Sampler Timer] Rank %d - Human-readable data exported to text file\n",
                        g_mpi_rank);
            } else {
                fprintf(stderr, "[MPI Sampler Timer] Rank %d - Failed to export human-readable data\n",
                        g_mpi_rank);
            }
        }

        // Export library map if available
        if (g_library_map != nullptr && !g_library_map->empty()) {
            LibraryMapExporter map_exporter(output_dir, output_filename);
            DataResult map_result = map_exporter.exportMap(*g_library_map,
                                                           static_cast<uint32_t>(g_mpi_rank));

            if (map_result == DataResult::kSuccess) {
                if (g_mpi_rank == 0) {
                    fprintf(stderr, "[MPI Sampler Timer] Rank %d - Library map exported to %s\n",
                            g_mpi_rank, map_exporter.filepath());
                }
            } else {
                fprintf(stderr, "[MPI Sampler Timer] Rank %d - Failed to export library map\n",
                        g_mpi_rank);
            }

            if (g_mpi_rank == 0) {
                // Also export in human-readable text format
                DataResult text_map_result = map_exporter.exportMapText(*g_library_map,
                                                                        static_cast<uint32_t>(g_mpi_rank));

                if (text_map_result == DataResult::kSuccess) {
                    fprintf(stderr, "[MPI Sampler Timer] Rank %d - Human-readable library map exported to text file\n",
                            g_mpi_rank);
                } else {
                    fprintf(stderr, "[MPI Sampler Timer] Rank %d - Failed to export human-readable library map\n",
                            g_mpi_rank);
                }
            }
        }
    }

    // Clean up sample storage
    g_samples.reset();
    g_timeline.reset();

    // Clean up library map
    g_library_map.reset();

    if (g_mpi_rank == 0) {
        fprintf(stderr, "[MPI Sampler Timer] Finalization complete\n");
    }
}

extern "C" void perflow_arm_timer() { initialize_sampler(); }
extern "C" void perflow_finish_timer() { finalize_sampler(); }
extern "C" void perflow_disarm_sampler() { perflow_finish_timer(); }
extern "C" int MPI_Finalize() {
    // Stop signals and export while MPI and its loaded libraries still exist.
    // The destructor is an idempotent fallback for abnormal application exit.
    perflow_finish_timer();
    return PMPI_Finalize();
}
extern "C" void MPI_FINALIZE(MPI_Fint* ierr) { *ierr = MPI_Finalize(); }
extern "C" void mpi_finalize(MPI_Fint* ierr) { *ierr = MPI_Finalize(); }
extern "C" void mpi_finalize_(MPI_Fint* ierr) { *ierr = MPI_Finalize(); }
extern "C" void mpi_finalize__(MPI_Fint* ierr) { *ierr = MPI_Finalize(); }
