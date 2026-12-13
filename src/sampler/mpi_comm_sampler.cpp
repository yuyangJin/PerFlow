// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file mpi_comm_sampler.cpp
/// @brief Adaptive random sampler for MPI communication (PMPI wrappers)
///
/// Unlike mpi_sampler.cpp / mpi_sampler_timer.cpp this sampler does not use
/// interrupts. It wraps MPI communication functions through the PMPI profiling
/// interface and decides, per call, whether to measure and record it:
///
/// - Random: a random number is drawn on every call; the call is sampled only
///   if the number falls inside [0, p).
/// - Adaptive: p starts at PERFLOW_COMM_INIT_PROB. After N consecutive samples
///   of a context with unchanged communication data p is halved; a sample with
///   new communication data resets p to the initial value.
/// - Context-aware: p and its history are kept separately for every calling
///   context of every communication function.
///
/// Every call is counted (cheap), only sampled calls are timed and recorded.
/// Each record stores the probability it was sampled with so that totals can
/// be estimated without bias (weight = 1/p).
///
/// Usage:
///   LD_PRELOAD=libperflow_mpi_comm_sampler.so mpirun -n 4 ./app
///
/// Environment variables:
///   PERFLOW_OUTPUT_DIR         output directory (default /tmp)
///   PERFLOW_COMM_INIT_PROB     initial sampling probability (default 1.0)
///   PERFLOW_COMM_MIN_PROB      probability floor (default 1/256)
///   PERFLOW_COMM_STABLE_N      N identical samples before halving (default 8)
///   PERFLOW_COMM_HISTORY       distinct signatures remembered per context,
///                              1..16 (default 8; 1 = compare with the
///                              previous sample only)
///   PERFLOW_COMM_RESET         any | all (default any: a sample with new
///                              communication data resets the probability;
///                              all: only if it also differs from the previous
///                              sample in every field)
///   PERFLOW_COMM_ADAPTIVE      0 disables adaptation (fixed probability)
///   PERFLOW_COMM_CONTEXT       fast | full (default fast: context is keyed by
///                              call site + stack position, the call stack is
///                              unwound once per context; full unwinds on
///                              every call)
///   PERFLOW_COMM_SEED          RNG seed (default: derived from rank and time)
///   PERFLOW_COMM_PROFILE       1 measures the sampler's own time per call and
///                              reports it in the context summary
///   PERFLOW_COMM_MAX_SAMPLES   max sample records kept per process
///                              (default 4000000, 0 = keep only summaries)

#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <mpi.h>

#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <time.h>
#include <unordered_map>
#include <vector>

#define UNW_LOCAL_ONLY
#include <libunwind.h>

#include "sampling/adaptive_sampling.h"
#include "sampling/data_export.h"
#include "sampling/library_map.h"
#include "sampling/mpi_init_setup.h"

using namespace perflow::sampling;

namespace {

// ============================================================================
// Wrapped functions
// ============================================================================

#define PERFLOW_COMM_FUNCS(X) \
  X(Send) X(Bsend) X(Ssend) X(Rsend) X(Recv) X(Isend) X(Irecv) X(Sendrecv) \
  X(Wait) X(Waitall) X(Waitany) \
  X(Barrier) X(Bcast) X(Reduce) X(Allreduce) \
  X(Gather) X(Scatter) X(Allgather) X(Alltoall)

enum FuncId : uint16_t {
#define X(name) k##name,
  PERFLOW_COMM_FUNCS(X)
#undef X
  kFuncCount
};

const char* const kFuncNames[] = {
#define X(name) "MPI_" #name,
    PERFLOW_COMM_FUNCS(X)
#undef X
};

// ============================================================================
// Data structures
// ============================================================================

constexpr size_t kMaxStackDepth = 64;

/// State of one calling context of one communication function.
struct Context {
  uint32_t id = 0;
  FuncId func = kFuncCount;
  AdaptiveRate rate;

  uint64_t calls = 0;         ///< Exact number of calls (counted always)
  uint64_t sampled = 0;       ///< Number of sampled calls
  double est_calls = 0.0;     ///< Sum of 1/p over samples
  double sampled_time = 0.0;  ///< Seconds spent in sampled calls
  double est_time = 0.0;      ///< Sum of duration/p over samples
  double est_bytes = 0.0;     ///< Sum of bytes/p over samples
  double min_time = 0.0;
  double max_time = 0.0;

  uint32_t depth = 0;
  uintptr_t frames[kMaxStackDepth];
};

/// One sampled communication call.
struct SampleRecord {
  uint32_t ctx;
  int32_t peer;
  int32_t tag;
  float prob;
  uint64_t bytes;
  double start;     ///< Seconds since sampler start
  double duration;  ///< Seconds
};

/// Per-call bookkeeping kept on the wrapper's stack.
struct CallState {
  Context* ctx = nullptr;
  double start = 0.0;
  double prob = 0.0;
};

// ============================================================================
// Global state
// ============================================================================

AdaptiveConfig g_config;
bool g_full_context = false;
bool g_configured = false;
bool g_finalized = false;
size_t g_max_samples = 4000000;
uint64_t g_dropped_samples = 0;

/// Optional self-profiling of the sampler (PERFLOW_COMM_PROFILE=1)
bool g_profile = false;
double g_self_begin = 0.0;  ///< Seconds spent in comm_begin (decision path)
double g_self_end = 0.0;    ///< Seconds spent in comm_end (record path)
double g_t0 = 0.0;

Xorshift64 g_rng;
bool g_rng_seeded = false;
uint64_t g_seed_override = 0;

std::unordered_map<uint64_t, Context*>* g_contexts = nullptr;
std::vector<Context*>* g_context_list = nullptr;
std::vector<SampleRecord>* g_samples = nullptr;
std::unique_ptr<LibraryMap> g_library_map;

std::atomic_flag g_lock = ATOMIC_FLAG_INIT;

struct SpinGuard {
  SpinGuard() noexcept {
    while (g_lock.test_and_set(std::memory_order_acquire)) {
    }
  }
  ~SpinGuard() noexcept { g_lock.clear(std::memory_order_release); }
};

inline double now_seconds() noexcept {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<double>(ts.tv_sec) + 1e-9 * static_cast<double>(ts.tv_nsec);
}

inline uint64_t mix64(uint64_t x) noexcept {
  x ^= x >> 33;
  x *= 0xff51afd7ed558ccdULL;
  x ^= x >> 33;
  x *= 0xc4ceb9fe1a85ec53ULL;
  x ^= x >> 33;
  return x;
}

// ============================================================================
// Configuration
// ============================================================================

double env_double(const char* name, double fallback) {
  const char* v = std::getenv(name);
  if (v == nullptr || *v == '\0') return fallback;
  char* end = nullptr;
  double d = std::strtod(v, &end);
  return end == v ? fallback : d;
}

void configure() {
  g_configured = true;
  g_t0 = now_seconds();

  double init = env_double("PERFLOW_COMM_INIT_PROB", 1.0);
  if (!(init > 0.0) || init > 1.0) init = 1.0;
  double min = env_double("PERFLOW_COMM_MIN_PROB", 1.0 / 256.0);
  if (!(min > 0.0)) min = 1.0 / 256.0;
  if (min > init) min = init;
  double n = env_double("PERFLOW_COMM_STABLE_N", 8.0);
  if (n < 1.0) n = 1.0;

  g_config.initial_prob = init;
  g_config.min_prob = min;
  g_config.stable_threshold = static_cast<uint32_t>(n);
  g_config.adaptive = env_double("PERFLOW_COMM_ADAPTIVE", 1.0) != 0.0;

  const char* reset = std::getenv("PERFLOW_COMM_RESET");
  g_config.reset_policy = (reset != nullptr && std::strcmp(reset, "all") == 0)
                              ? ResetPolicy::kCompletelyDifferent
                              : ResetPolicy::kAnyNewData;
  double history = env_double("PERFLOW_COMM_HISTORY", 8.0);
  if (history < 1.0) history = 1.0;
  if (history > kMaxSignatureHistory) history = kMaxSignatureHistory;
  g_config.history = static_cast<uint32_t>(history);

  const char* context = std::getenv("PERFLOW_COMM_CONTEXT");
  g_full_context = context != nullptr && std::strcmp(context, "full") == 0;

  g_profile = env_double("PERFLOW_COMM_PROFILE", 0.0) != 0.0;

  double max_samples = env_double("PERFLOW_COMM_MAX_SAMPLES", 4000000.0);
  g_max_samples = max_samples < 0.0 ? 0 : static_cast<size_t>(max_samples);

  g_seed_override = static_cast<uint64_t>(env_double("PERFLOW_COMM_SEED", 0.0));

  g_contexts = new std::unordered_map<uint64_t, Context*>();
  g_context_list = new std::vector<Context*>();
  g_samples = new std::vector<SampleRecord>();
  g_contexts->reserve(1024);

  g_library_map = std::make_unique<LibraryMap>();
  g_library_map->parse_current_process();
}

void seed_rng() {
  g_rng_seeded = true;
  uint64_t seed = g_seed_override;
  if (seed == 0) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    seed = static_cast<uint64_t>(ts.tv_sec) * 1000000007ULL +
           static_cast<uint64_t>(ts.tv_nsec);
  }
  // Different stream per rank, even with a fixed seed
  g_rng = Xorshift64(mix64(seed + 0x9E3779B97F4A7C15ULL *
                                      static_cast<uint64_t>(g_mpi_rank + 1)));
}

// ============================================================================
// Calling context
// ============================================================================

/// Unwind the application call stack that led to the MPI wrapper.
/// Frames belonging to the sampler itself are dropped by locating the
/// wrapper's return address. Addresses follow the convention of the other
/// PerFlow samplers (return address - 2).
uint32_t capture_stack(uintptr_t* out, void* return_address) noexcept {
  unw_cursor_t cursor;
  unw_context_t uc;
  unw_getcontext(&uc);
  unw_init_local(&cursor, &uc);

  uintptr_t raw[kMaxStackDepth + 8];
  uint32_t n = 0;
  while (n < kMaxStackDepth + 8 && unw_step(&cursor) > 0) {
    unw_word_t pc = 0;
    unw_get_reg(&cursor, UNW_REG_IP, &pc);
    if (pc == 0) break;
    raw[n++] = static_cast<uintptr_t>(pc);
  }

  uint32_t first = 0;
  const uintptr_t ra = reinterpret_cast<uintptr_t>(return_address);
  for (uint32_t i = 0; i < n; ++i) {
    if (raw[i] == ra) {
      first = i;
      break;
    }
  }

  uint32_t depth = 0;
  for (uint32_t i = first; i < n && depth < kMaxStackDepth; ++i) {
    out[depth++] = raw[i] - 2;
  }
  return depth;
}

Context* new_context(FuncId func, const uintptr_t* frames, uint32_t depth) {
  Context* ctx = new Context();
  ctx->id = static_cast<uint32_t>(g_context_list->size());
  ctx->func = func;
  ctx->rate = AdaptiveRate(g_config);
  ctx->depth = depth;
  std::memcpy(ctx->frames, frames, depth * sizeof(uintptr_t));
  g_context_list->push_back(ctx);
  return ctx;
}

Context* lookup_context(FuncId func, void* return_address, void* frame_address) {
  if (g_full_context) {
    uintptr_t frames[kMaxStackDepth];
    uint32_t depth = capture_stack(frames, return_address);
    uint64_t key = mix64(func + 1);
    for (uint32_t i = 0; i < depth; ++i) key = mix64(key ^ frames[i]);
    auto it = g_contexts->find(key);
    if (it != g_contexts->end()) return it->second;
    Context* ctx = new_context(func, frames, depth);
    g_contexts->emplace(key, ctx);
    return ctx;
  }

  // Fast path: the call site plus the stack position identify the calling
  // context without unwinding. The full stack is captured only once.
  uint64_t key = mix64(reinterpret_cast<uintptr_t>(return_address) ^
                       mix64(reinterpret_cast<uintptr_t>(frame_address) ^
                             (static_cast<uint64_t>(func + 1) << 48)));
  auto it = g_contexts->find(key);
  if (it != g_contexts->end()) return it->second;
  uintptr_t frames[kMaxStackDepth];
  uint32_t depth = capture_stack(frames, return_address);
  Context* ctx = new_context(func, frames, depth);
  g_contexts->emplace(key, ctx);
  return ctx;
}

// ============================================================================
// Sampling hooks
// ============================================================================

inline bool active() noexcept { return g_mpi_rank >= 0 && !g_finalized; }

/// Called on entry of every wrapped function. Counts the call and makes the
/// random sampling decision for its context.
inline void comm_begin(CallState& st, FuncId func, void* return_address,
                       void* frame_address) {
  if (!active()) return;
  const double self_start = g_profile ? now_seconds() : 0.0;
  bool sample;
  {
    SpinGuard guard;
    if (!g_configured) configure();
    if (!g_rng_seeded) seed_rng();
    Context* ctx = lookup_context(func, return_address, frame_address);
    ++ctx->calls;
    sample = ctx->rate.should_sample(g_rng);
    if (sample) {
      st.ctx = ctx;
      st.prob = ctx->rate.prob();
    }
    if (self_start != 0.0) g_self_begin += now_seconds() - self_start;
  }
  if (sample) st.start = now_seconds();
}

/// Called after a sampled call returned: record it and adapt the probability.
void comm_end(CallState& st, const CommSignature& sig) {
  const double end = now_seconds();
  const double duration = end - st.start;
  const double weight = 1.0 / st.prob;

  SpinGuard guard;
  Context* ctx = st.ctx;
  if (ctx->sampled == 0 || duration < ctx->min_time) ctx->min_time = duration;
  if (duration > ctx->max_time) ctx->max_time = duration;
  ++ctx->sampled;
  ctx->est_calls += weight;
  ctx->sampled_time += duration;
  ctx->est_time += duration * weight;
  ctx->est_bytes += static_cast<double>(sig.bytes) * weight;

  if (g_samples->size() < g_max_samples) {
    g_samples->push_back(SampleRecord{ctx->id, sig.peer, sig.tag,
                                      static_cast<float>(st.prob), sig.bytes,
                                      st.start - g_t0, duration});
  } else {
    ++g_dropped_samples;
  }

  ctx->rate.observe(sig, g_config);
  if (g_profile) g_self_end += now_seconds() - end;
}

inline uint64_t type_bytes(int count, MPI_Datatype datatype) noexcept {
  int size = 0;
  PMPI_Type_size(datatype, &size);
  return static_cast<uint64_t>(count < 0 ? 0 : count) *
         static_cast<uint64_t>(size < 0 ? 0 : size);
}

inline CommSignature sig_p2p(int peer, int tag, int count, MPI_Datatype dt) {
  CommSignature s;
  s.peer = peer;
  s.tag = tag;
  s.bytes = type_bytes(count, dt);
  s.valid = CommSignature::kPeer | CommSignature::kTag | CommSignature::kBytes;
  return s;
}

inline CommSignature sig_rooted(int root, int count, MPI_Datatype dt) {
  CommSignature s;
  s.peer = root;
  s.bytes = type_bytes(count, dt);
  s.valid = CommSignature::kPeer | CommSignature::kBytes;
  return s;
}

inline CommSignature sig_size(uint64_t bytes) {
  CommSignature s;
  s.bytes = bytes;
  s.valid = CommSignature::kBytes;
  return s;
}

// ============================================================================
// Output
// ============================================================================

void write_output() {
  if (!g_configured) return;

  const char* dir = std::getenv("PERFLOW_OUTPUT_DIR");
  if (dir == nullptr || *dir == '\0') dir = "/tmp";
  char base[64];
  std::snprintf(base, sizeof(base), "perflow_comm_rank_%d", g_mpi_rank);
  std::string prefix = std::string(dir) + "/" + base;

  uint64_t total_calls = 0, total_sampled = 0;
  for (const Context* c : *g_context_list) {
    total_calls += c->calls;
    total_sampled += c->sampled;
  }

  // Context summary
  if (FILE* f = std::fopen((prefix + ".ctx.txt").c_str(), "w")) {
    std::fprintf(f, "# PerFlow adaptive communication sampler - context summary\n");
    std::fprintf(f, "# rank: %d\n", g_mpi_rank);
    std::fprintf(f,
                 "# config: init_prob=%g min_prob=%g stable_n=%u history=%u "
                 "reset=%s adaptive=%d context=%s\n",
                 g_config.initial_prob, g_config.min_prob,
                 g_config.stable_threshold, g_config.history,
                 g_config.reset_policy == ResetPolicy::kAnyNewData ? "any"
                                                                   : "all",
                 g_config.adaptive ? 1 : 0, g_full_context ? "full" : "fast");
    std::fprintf(f, "# contexts: %zu  calls: %llu  sampled: %llu  dropped_records: %llu\n",
                 g_context_list->size(),
                 static_cast<unsigned long long>(total_calls),
                 static_cast<unsigned long long>(total_sampled),
                 static_cast<unsigned long long>(g_dropped_samples));
    if (g_profile) {
      std::fprintf(f,
                   "# self_profile: decision_s=%.6f (%.1f ns/call) record_s=%.6f "
                   "(%.1f ns/sample)\n",
                   g_self_begin,
                   total_calls ? 1e9 * g_self_begin / static_cast<double>(total_calls) : 0.0,
                   g_self_end,
                   total_sampled ? 1e9 * g_self_end / static_cast<double>(total_sampled) : 0.0);
    }
    std::fprintf(f,
                 "# columns: id func calls sampled est_calls final_prob halvings "
                 "resets sampled_time_s est_time_s min_time_s max_time_s "
                 "est_bytes depth frames...\n");
    for (const Context* c : *g_context_list) {
      std::fprintf(f, "%u %s %llu %llu %.2f %.6g %u %u %.9f %.9f %.9f %.9f %.0f %u",
                   c->id, kFuncNames[c->func],
                   static_cast<unsigned long long>(c->calls),
                   static_cast<unsigned long long>(c->sampled), c->est_calls,
                   c->rate.prob(), c->rate.halvings(), c->rate.resets(),
                   c->sampled_time, c->est_time, c->min_time, c->max_time,
                   c->est_bytes, c->depth);
      for (uint32_t i = 0; i < c->depth; ++i) {
        std::fprintf(f, " 0x%lx", static_cast<unsigned long>(c->frames[i]));
      }
      std::fputc('\n', f);
    }
    std::fclose(f);
  } else {
    std::fprintf(stderr, "[MPI Comm Sampler] Rank %d - cannot write %s.ctx.txt\n",
                 g_mpi_rank, prefix.c_str());
  }

  // Sample records
  if (!g_samples->empty()) {
    if (FILE* f = std::fopen((prefix + ".samples.csv").c_str(), "w")) {
      std::fprintf(f, "ctx,func,peer,tag,bytes,start_s,duration_s,prob\n");
      for (const SampleRecord& r : *g_samples) {
        std::fprintf(f, "%u,%s,%d,%d,%llu,%.9f,%.9f,%.6g\n", r.ctx,
                     kFuncNames[(*g_context_list)[r.ctx]->func], r.peer, r.tag,
                     static_cast<unsigned long long>(r.bytes), r.start,
                     r.duration, static_cast<double>(r.prob));
      }
      std::fclose(f);
    }
  }

  // Library map, so that context frames can be resolved to symbols
  if (g_library_map != nullptr && !g_library_map->empty()) {
    LibraryMapExporter exporter(dir, base);
    exporter.exportMap(*g_library_map, static_cast<uint32_t>(g_mpi_rank));
  }

  if (g_mpi_rank == 0) {
    std::fprintf(stderr,
                 "[MPI Comm Sampler] Rank 0 - %zu contexts, %llu calls, %llu "
                 "sampled (%.2f%%), output: %s.{ctx.txt,samples.csv,libmap}\n",
                 g_context_list->size(),
                 static_cast<unsigned long long>(total_calls),
                 static_cast<unsigned long long>(total_sampled),
                 total_calls ? 100.0 * static_cast<double>(total_sampled) /
                                   static_cast<double>(total_calls)
                             : 0.0,
                 prefix.c_str());
  }
}

void finalize_sampler() {
  if (g_finalized) return;
  g_finalized = true;
  write_output();
}

__attribute__((destructor)) void comm_sampler_destructor() {
  // Fallback for applications that exit without calling MPI_Finalize
  if (g_configured) finalize_sampler();
}

}  // namespace

// ============================================================================
// PMPI wrappers
// ============================================================================

#define PF_BEGIN(func)                                        \
  CallState pf_state;                                         \
  comm_begin(pf_state, func, __builtin_return_address(0),     \
             __builtin_frame_address(0))

#define PF_END(sig)                                           \
  do {                                                        \
    if (pf_state.ctx != nullptr) comm_end(pf_state, (sig));   \
  } while (0)

extern "C" {

/// Called by the MPI_Finalize wrapper in mpi_init_setup.cpp, before
/// PMPI_Finalize: the last point where the rank and MPI itself are usable.
void perflow_disarm_sampler() { finalize_sampler(); }

// ---- Point-to-point --------------------------------------------------------

int MPI_Send(const void* buf, int count, MPI_Datatype datatype, int dest,
             int tag, MPI_Comm comm) {
  PF_BEGIN(kSend);
  int rc = PMPI_Send(buf, count, datatype, dest, tag, comm);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Bsend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kBsend);
  int rc = PMPI_Bsend(buf, count, datatype, dest, tag, comm);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Ssend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kSsend);
  int rc = PMPI_Ssend(buf, count, datatype, dest, tag, comm);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Rsend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kRsend);
  int rc = PMPI_Rsend(buf, count, datatype, dest, tag, comm);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Recv(void* buf, int count, MPI_Datatype datatype, int source, int tag,
             MPI_Comm comm, MPI_Status* status) {
  PF_BEGIN(kRecv);
  int rc = PMPI_Recv(buf, count, datatype, source, tag, comm, status);
  PF_END(sig_p2p(source, tag, count, datatype));
  return rc;
}

int MPI_Isend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm, MPI_Request* request) {
  PF_BEGIN(kIsend);
  int rc = PMPI_Isend(buf, count, datatype, dest, tag, comm, request);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Irecv(void* buf, int count, MPI_Datatype datatype, int source, int tag,
              MPI_Comm comm, MPI_Request* request) {
  PF_BEGIN(kIrecv);
  int rc = PMPI_Irecv(buf, count, datatype, source, tag, comm, request);
  PF_END(sig_p2p(source, tag, count, datatype));
  return rc;
}

int MPI_Sendrecv(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                 int dest, int sendtag, void* recvbuf, int recvcount,
                 MPI_Datatype recvtype, int source, int recvtag, MPI_Comm comm,
                 MPI_Status* status) {
  PF_BEGIN(kSendrecv);
  int rc = PMPI_Sendrecv(sendbuf, sendcount, sendtype, dest, sendtag, recvbuf,
                         recvcount, recvtype, source, recvtag, comm, status);
  PF_END(sig_p2p(dest, sendtag, sendcount, sendtype));
  return rc;
}

// ---- Request completion ----------------------------------------------------

int MPI_Wait(MPI_Request* request, MPI_Status* status) {
  PF_BEGIN(kWait);
  int rc = PMPI_Wait(request, status);
  PF_END(sig_size(1));
  return rc;
}

int MPI_Waitall(int count, MPI_Request requests[], MPI_Status statuses[]) {
  PF_BEGIN(kWaitall);
  int rc = PMPI_Waitall(count, requests, statuses);
  PF_END(sig_size(static_cast<uint64_t>(count < 0 ? 0 : count)));
  return rc;
}

int MPI_Waitany(int count, MPI_Request requests[], int* index,
                MPI_Status* status) {
  PF_BEGIN(kWaitany);
  int rc = PMPI_Waitany(count, requests, index, status);
  PF_END(sig_size(static_cast<uint64_t>(count < 0 ? 0 : count)));
  return rc;
}

// ---- Collectives -----------------------------------------------------------

int MPI_Barrier(MPI_Comm comm) {
  PF_BEGIN(kBarrier);
  int rc = PMPI_Barrier(comm);
  PF_END(sig_size(0));
  return rc;
}

int MPI_Bcast(void* buffer, int count, MPI_Datatype datatype, int root,
              MPI_Comm comm) {
  PF_BEGIN(kBcast);
  int rc = PMPI_Bcast(buffer, count, datatype, root, comm);
  PF_END(sig_rooted(root, count, datatype));
  return rc;
}

int MPI_Reduce(const void* sendbuf, void* recvbuf, int count,
               MPI_Datatype datatype, MPI_Op op, int root, MPI_Comm comm) {
  PF_BEGIN(kReduce);
  int rc = PMPI_Reduce(sendbuf, recvbuf, count, datatype, op, root, comm);
  PF_END(sig_rooted(root, count, datatype));
  return rc;
}

int MPI_Allreduce(const void* sendbuf, void* recvbuf, int count,
                  MPI_Datatype datatype, MPI_Op op, MPI_Comm comm) {
  PF_BEGIN(kAllreduce);
  int rc = PMPI_Allreduce(sendbuf, recvbuf, count, datatype, op, comm);
  PF_END(sig_size(type_bytes(count, datatype)));
  return rc;
}

int MPI_Gather(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
               void* recvbuf, int recvcount, MPI_Datatype recvtype, int root,
               MPI_Comm comm) {
  PF_BEGIN(kGather);
  int rc = PMPI_Gather(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                       recvtype, root, comm);
  // sendbuf may be MPI_IN_PLACE at the root, where sendtype is ignored
  PF_END(sendbuf == MPI_IN_PLACE ? sig_rooted(root, recvcount, recvtype)
                                 : sig_rooted(root, sendcount, sendtype));
  return rc;
}

int MPI_Scatter(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                void* recvbuf, int recvcount, MPI_Datatype recvtype, int root,
                MPI_Comm comm) {
  PF_BEGIN(kScatter);
  int rc = PMPI_Scatter(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                        recvtype, root, comm);
  // recvbuf may be MPI_IN_PLACE at the root, where recvtype is ignored
  PF_END(recvbuf == MPI_IN_PLACE ? sig_rooted(root, sendcount, sendtype)
                                 : sig_rooted(root, recvcount, recvtype));
  return rc;
}

int MPI_Allgather(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                  void* recvbuf, int recvcount, MPI_Datatype recvtype,
                  MPI_Comm comm) {
  PF_BEGIN(kAllgather);
  int rc = PMPI_Allgather(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                          recvtype, comm);
  PF_END(sendbuf == MPI_IN_PLACE ? sig_size(type_bytes(recvcount, recvtype))
                                 : sig_size(type_bytes(sendcount, sendtype)));
  return rc;
}

int MPI_Alltoall(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                 void* recvbuf, int recvcount, MPI_Datatype recvtype,
                 MPI_Comm comm) {
  PF_BEGIN(kAlltoall);
  int rc = PMPI_Alltoall(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                         recvtype, comm);
  PF_END(sendbuf == MPI_IN_PLACE ? sig_size(type_bytes(recvcount, recvtype))
                                 : sig_size(type_bytes(sendcount, sendtype)));
  return rc;
}

}  // extern "C"
