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
#include <unordered_set>
#include <vector>
#include <pthread.h>
#if defined(__linux__)
#include <sched.h>
#endif

#define UNW_LOCAL_ONLY
#include <libunwind.h>

#include "sampling/adaptive_sampling.h"
#include "sampling/data_export.h"
#include "sampling/library_map.h"
#include "sampling/mpi_init_setup.h"
#include "sampling/work_counter.h"
#include "sampling/frame_context.h"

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
  WorkTotals compute_before, communication_work;
  uint64_t work_calls=0, work_bytes=0;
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
  double mpi_start_s=0.0, mpi_finish_s=0.0;
  Context* work_ctx = nullptr;
  WorkSnapshot work_start;
  WorkTotals work_before;
  uint64_t event_id=0, request_id=0;
  std::vector<uintptr_t> request_slots;
  std::vector<uint64_t> completed;
};

struct WorkRecord {
  uint64_t event_id=0, request_id=0;
  uint32_t context=0;
  FuncId func=kFuncCount;
  int peer=-1,tag=0;
  uint64_t bytes=0;
  double start_s=0,duration_s=0;
  WorkTotals compute;
  std::vector<uint64_t> completed;
};

// ============================================================================
// Global state
// ============================================================================

AdaptiveConfig g_config;
bool g_full_context = false;
bool g_fp_cache_enabled=false, g_fp_verify=false;
uint64_t g_fp_hits=0,g_fp_misses=0,g_fp_fallbacks=0,g_fp_mismatches=0;
std::unordered_map<uint64_t,Context*>* g_fp_contexts=nullptr;
std::unordered_set<uint64_t>* g_fp_rejected=nullptr;
thread_local uintptr_t g_stack_low=0,g_stack_high=0;
bool g_configured = false;
bool g_finalized = false;
size_t g_max_samples = 4000000;
uint64_t g_dropped_samples = 0;

/// Optional self-profiling of the sampler (PERFLOW_COMM_PROFILE=1)
bool g_profile = false;
double g_self_begin = 0.0;  ///< Seconds spent in comm_begin (decision path)
double g_self_end = 0.0;    ///< Seconds spent in comm_end (record path)
double g_t0 = 0.0;
// Optional exact main-thread instruction/cycle counting at PMPI boundaries.
// Work estimates do not use the time-sampling backend or an assumed clock rate.
WorkCounter* g_work = nullptr;
WorkSnapshot g_work_first, g_work_last, g_work_finish;
WorkTotals g_compute_work, g_mpi_work;
bool g_work_started = false;
bool g_work_pair_region=false, g_work_region_started=false, g_work_region_finished=false;
uint32_t g_work_marks=0;
double g_work_native_start=0, g_work_native_end=0;
char g_work_host[256]="unknown";
int g_work_cpu=-1,g_work_socket=-1,g_work_numa=-1,g_work_affinity_count=0;
std::atomic<bool> g_work_valid{true};
thread_local bool g_work_owner = false;
bool g_work_trace=false, g_work_trace_valid=true;
uint64_t g_work_sequence=0;
std::vector<WorkRecord>* g_work_records=nullptr;
// Slots disambiguate implementations that alias already-completed handles.
// A copied handle can still be followed when exactly one live request matches.
std::unordered_map<uintptr_t,std::pair<MPI_Fint,uint64_t>>* g_work_requests=nullptr;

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

void capture_work_placement() {
  gethostname(g_work_host,sizeof(g_work_host)-1);
#if defined(__linux__)
  g_work_cpu=sched_getcpu();cpu_set_t cpus;CPU_ZERO(&cpus);
  if(sched_getaffinity(0,sizeof(cpus),&cpus)==0) g_work_affinity_count=CPU_COUNT(&cpus);
  char path[256];std::snprintf(path,sizeof(path),"/sys/devices/system/cpu/cpu%d/topology/physical_package_id",g_work_cpu);
  if(FILE* file=std::fopen(path,"r")) {std::fscanf(file,"%d",&g_work_socket);std::fclose(file);}
  for(int node=0;node<64;++node) {
    std::snprintf(path,sizeof(path),"/sys/devices/system/cpu/cpu%d/node%d",g_work_cpu,node);
    if(access(path,F_OK)==0) {g_work_numa=node;break;}
  }
#endif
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
  g_fp_cache_enabled=g_full_context && env_double("PERFLOW_COMM_FP_CACHE",0)!=0;
  g_fp_verify=env_double("PERFLOW_COMM_FP_VERIFY",0)!=0;
  if(g_fp_cache_enabled) {
    g_fp_contexts=new std::unordered_map<uint64_t,Context*>();
    g_fp_rejected=new std::unordered_set<uint64_t>();
  }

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

Context* lookup_full_context(FuncId func,void* return_address) {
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

bool get_frame_key(FuncId func,void* return_address,void* frame_address,uint64_t& key) {
#if defined(__linux__)
  if(!g_stack_high) {
    pthread_attr_t attributes;
    if(pthread_getattr_np(pthread_self(),&attributes)!=0) return false;
    void* low=nullptr;size_t size=0;
    int result=pthread_attr_getstack(&attributes,&low,&size);pthread_attr_destroy(&attributes);
    if(result!=0) return false;
    g_stack_low=reinterpret_cast<uintptr_t>(low);g_stack_high=g_stack_low+size;
  }
  return frame_context_key(reinterpret_cast<uintptr_t>(frame_address),g_stack_low,g_stack_high,
                           reinterpret_cast<uintptr_t>(return_address),mix64(func+1),key);
#else
  return false;
#endif
}

Context* lookup_context(FuncId func, void* return_address, void* frame_address) {
  if(g_full_context) {
    if(!g_fp_cache_enabled) return lookup_full_context(func,return_address);
    uint64_t key=0;
    if(!get_frame_key(func,return_address,frame_address,key) || g_fp_rejected->count(key)) {
      ++g_fp_fallbacks;return lookup_full_context(func,return_address);
    }
    auto cached=g_fp_contexts->find(key);
    if(cached!=g_fp_contexts->end()) {
      ++g_fp_hits;
      if(!g_fp_verify) return cached->second;
      Context* canonical=lookup_full_context(func,return_address);
      if(canonical!=cached->second) {
        ++g_fp_mismatches;g_fp_contexts->erase(key);g_fp_rejected->insert(key);
        g_work_valid.store(false);g_work_trace_valid=false;
      }
      return canonical;
    }
    ++g_fp_misses;Context* canonical=lookup_full_context(func,return_address);
    g_fp_contexts->emplace(key,canonical);return canonical;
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

// Optional counting/trace mode: PERFLOW_COMM_WORK=1 enables main-thread
// instruction/cycle/cache-event accounting; PERFLOW_COMM_WORK_TRACE=1 adds
// exact nonblocking request identities for the dependency graph. Full traces
// are not adaptively sampled. Consumers must check valid/trace_valid/coverage.

inline bool active() noexcept { return g_mpi_rank >= 0 && !g_finalized; }

/// Called on entry of every wrapped function. Counts the call and makes the
/// random sampling decision for its context.
inline void comm_begin(CallState& st, FuncId func, void* return_address,
                       void* frame_address) {
  if (!active()) return;
  bool record_work = g_work_started && g_work_owner && g_work_region_started && !g_work_region_finished;
  if(g_work_trace && record_work && func!=kSend && func!=kRecv && func!=kIsend && func!=kIrecv &&
     func!=kWait && func!=kWaitall && func!=kWaitany && func!=kBarrier && func!=kAllreduce && func!=kReduce)
    g_work_trace_valid=false;
  WorkSnapshot entry;
  if (g_work_started && !g_work_owner) g_work_valid.store(false);
  if (record_work && !g_work->snapshot(entry)) { g_work_valid.store(false); record_work=false; }
  const double self_start = g_profile ? now_seconds() : 0.0;
  bool sample;
  {
    SpinGuard guard;
    if (!g_configured) configure();
    if (!g_rng_seeded) seed_rng();
    Context* ctx = lookup_context(func, return_address, frame_address);
    if (record_work) {
      g_compute_work.add(g_work_last,entry);
      ctx->compute_before.add(g_work_last,entry);
      st.work_ctx=ctx;
      st.work_before.add(g_work_last,entry);
      if(g_work_trace) st.event_id=++g_work_sequence;
    }
    ++ctx->calls;
    sample = ctx->rate.should_sample(g_rng);
    if (sample) {
      st.ctx = ctx;
      st.prob = ctx->rate.prob();
    }
    if (self_start != 0.0) g_self_begin += now_seconds() - self_start;
  }
  if (sample) st.start = now_seconds();
  if (record_work && !g_work->snapshot(st.work_start)) {
    g_work_valid.store(false); st.work_ctx=nullptr;
  }
}

// Request identities are captured before PMPI overwrites completed handles.
// Unsupported request lifecycles are rejected, never guessed from Wait order.
void work_capture_requests(CallState& st, const MPI_Request* requests,int count) {
  if(!g_work_trace || !st.work_ctx) return;
  for(int i=0;i<count;++i) {
    if(requests[i]==MPI_REQUEST_NULL) { st.request_slots.push_back(0); st.completed.push_back(0); continue; }
    MPI_Fint handle=PMPI_Request_c2f(requests[i]);
    uintptr_t slot=reinterpret_cast<uintptr_t>(&requests[i]);
    auto it=g_work_requests->find(slot);
    if(it==g_work_requests->end() || it->second.first!=handle) {
      auto match=g_work_requests->end(); size_t matches=0;
      for(auto candidate=g_work_requests->begin();candidate!=g_work_requests->end();++candidate)
        if(candidate->second.first==handle) { match=candidate; ++matches; }
      it=matches==1?match:g_work_requests->end();
    }
    if(it==g_work_requests->end()) g_work_trace_valid=false;
    st.request_slots.push_back(it==g_work_requests->end()?0:it->first);
    st.completed.push_back(it==g_work_requests->end()?0:it->second.second);
  }
}

void work_complete_requests(CallState& st,int selected=-1) {
  if(!g_work_trace || !st.work_ctx) return;
  if(selected>=0) {
    if(static_cast<size_t>(selected)>=st.completed.size()) { g_work_trace_valid=false; return; }
    auto id=st.completed[selected]; auto slot=st.request_slots[selected];
    if(id) g_work_requests->erase(slot);
    st.completed.assign(1,id);
  } else {
    for(size_t i=0;i<st.completed.size();++i) if(st.completed[i]) g_work_requests->erase(st.request_slots[i]);
  }
}

void work_new_request(CallState& st,MPI_Request* request) {
  if(!g_work_trace || !st.work_ctx || *request==MPI_REQUEST_NULL) return;
  MPI_Fint handle=PMPI_Request_c2f(*request);
  uintptr_t slot=reinterpret_cast<uintptr_t>(request);
  if(g_work_requests->count(slot)) g_work_trace_valid=false;
  (*g_work_requests)[slot]=std::make_pair(handle,st.event_id);
  st.request_id=st.event_id;
}

void work_check_communicator(MPI_Comm comm) {
  if(g_work_trace && g_work_region_started && !g_work_region_finished && comm!=MPI_COMM_WORLD) g_work_trace_valid=false;
}

/// Called after a sampled call returned: record it and adapt the probability.
void comm_end(CallState& st, const CommSignature& sig) {
  const double end = st.work_ctx ? st.mpi_finish_s : now_seconds();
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
  if (g_work) {
    if (FILE* f=std::fopen((prefix+".work.json").c_str(),"w")) {
      bool complete=g_work_region_started && g_work_region_finished;
      double enabled=complete ? static_cast<double>(g_work_finish.enabled_ns-g_work_first.enabled_ns) : 0;
      double running=complete ? static_cast<double>(g_work_finish.running_ns-g_work_first.running_ns) : 0;
      double coverage=enabled>0 ? running/enabled : 0;
      double region=complete ? g_work_finish.wall_s-g_work_first.wall_s : 0;
      bool valid=g_work_started && complete && g_work_valid.load() && coverage>=0.99 && (!g_work_pair_region || g_work_marks==2);
      std::fprintf(f,"{\"mpi_wall_definition\":\"pmpi_call_only\",\"counter_span_definition\":\"work snapshots include request bookkeeping\",\"region_definition\":\"%s\",\"region_complete\":%s,\"wtime_marks\":%u,\"application_region_s\":%.9f,",
          g_work_pair_region?"mpi_wtime_pair":"mpi_init_finalize",complete?"true":"false",g_work_marks,
          g_work_pair_region && complete ? g_work_native_end-g_work_native_start : region);
      std::fprintf(f,"\"placement\":{\"host\":\"%s\",\"cpu\":%d,\"socket\":%d,\"numa\":%d,\"affinity_count\":%d},",
                   g_work_host,g_work_cpu,g_work_socket,g_work_numa,g_work_affinity_count);
      std::fprintf(f,"\"fp_cache\":%s,\"fp_verify\":%s,\"fp_hits\":%llu,\"fp_misses\":%llu,\"fp_fallbacks\":%llu,\"fp_mismatches\":%llu,",
          g_fp_cache_enabled?"true":"false",g_fp_verify?"true":"false",static_cast<unsigned long long>(g_fp_hits),
          static_cast<unsigned long long>(g_fp_misses),static_cast<unsigned long long>(g_fp_fallbacks),static_cast<unsigned long long>(g_fp_mismatches));
      std::fprintf(f,"\"rank\":%d,\"valid\":%s,\"trace_enabled\":%s,\"trace_valid\":%s,\"clock_origin_s\":%.9f,\"communicator_scope\":\"MPI_COMM_WORLD\",\"thread_scope\":\"MPI-init thread\",\"coverage\":%.9f,\"region_s\":%.9f,\"observer_s\":%.9f,\"compute\":",
        g_mpi_rank,valid?"true":"false",g_work_trace?"true":"false",g_work_trace_valid?"true":"false",g_work_first.wall_s,coverage,region,region-g_compute_work.wall_s-g_mpi_work.wall_s);
      write_work_totals(f,g_compute_work);
      std::fprintf(f,",\"communication\":"); write_work_totals(f,g_mpi_work);
      std::fprintf(f,",\"components\":[");
      size_t work_components=0;
      for(size_t i=0;i<g_context_list->size();++i) {
        const Context* c=(*g_context_list)[i];
        if(!c->work_calls) continue;
        std::fprintf(f,"%s{\"context\":%u,\"function\":\"%s\",\"calls\":%llu,\"bytes\":%llu,\"compute_before\":",
          work_components++?",":"",c->id,kFuncNames[c->func],static_cast<unsigned long long>(c->work_calls),
          static_cast<unsigned long long>(c->work_bytes));
        write_work_totals(f,c->compute_before);
        std::fprintf(f,",\"communication\":"); write_work_totals(f,c->communication_work);
        std::fprintf(f,"}");
      }
      std::fprintf(f,"]}\n"); std::fclose(f);
    } else std::fprintf(stderr,"[PerFlow work] Cannot write work counters for rank %d\n",g_mpi_rank);
  }
  if(g_work_trace && g_work_records) {
    if(FILE* f=std::fopen((prefix+".work.events.csv").c_str(),"w")) {
      std::fprintf(f,"event,context,function,peer,tag,bytes,start_s,duration_s,compute_instructions,compute_cycles,compute_cache_misses,compute_s,compute_cpu_s,request_id,completed_requests\n");
      for(const auto& e:*g_work_records) {
        std::fprintf(f,"%llu,%u,%s,%d,%d,%llu,%.9f,%.9f,%llu,%llu,%llu,%.9f,%.9f,%llu,",
          static_cast<unsigned long long>(e.event_id),e.context,e.func==kFuncCount?"COMPUTE_TAIL":kFuncNames[e.func],e.peer,e.tag,
          static_cast<unsigned long long>(e.bytes),e.start_s,e.duration_s,
          static_cast<unsigned long long>(e.compute.instructions),static_cast<unsigned long long>(e.compute.cycles),
          static_cast<unsigned long long>(e.compute.cache_misses),e.compute.wall_s,e.compute.cpu_s,static_cast<unsigned long long>(e.request_id));
        for(size_t i=0;i<e.completed.size();++i) if(e.completed[i]) std::fprintf(f,"%llu;",static_cast<unsigned long long>(e.completed[i]));
        std::fprintf(f,"\n");
      }
      std::fclose(f);
    } else std::fprintf(stderr,"[PerFlow work] Cannot write dependency trace for rank %d\n",g_mpi_rank);
  }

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

void finish_work_region() {
  if(g_work_started && g_work_region_started && !g_work_region_finished) {
    if(g_work_owner && g_work->snapshot(g_work_finish)) {
      g_compute_work.add(g_work_last,g_work_finish);
      if(g_work_trace) {
        WorkRecord tail; tail.event_id=++g_work_sequence; tail.start_s=g_work_finish.wall_s;
        tail.compute.add(g_work_last,g_work_finish); g_work_records->push_back(std::move(tail));
        if(!g_work_requests->empty()) g_work_trace_valid=false;
      }
    }
    else { g_work_valid.store(false); g_work_finish=g_work_last; }
    g_work_region_finished=true;
  }
}

void finalize_sampler() {
  if (g_finalized) return;
  if(g_work_started) {
    if(g_work_pair_region && (!g_work_region_finished || g_work_marks!=2)) {
      std::fprintf(stderr,"[PerFlow work] wtime_pair requires exactly 2 application MPI_Wtime calls; observed %u (closed=%d)\n",
                   g_work_marks,static_cast<int>(g_work_region_finished));
      g_work_valid.store(false);
    }
    else finish_work_region();
  }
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

// Request identities, counter reads and record allocation belong to the
// observer. Only time inside the actual PMPI call is communication wall time.
template<class Call> inline int invoke_pmpi(CallState& state, Call&& call) {
  if(!state.work_ctx) return call();
  state.mpi_start_s=now_seconds();
  if(state.ctx) state.start=state.mpi_start_s;
  int result=call();
  state.mpi_finish_s=now_seconds();
  return result;
}
#define PF_CALL(...) int rc=invoke_pmpi(pf_state,[&] { return __VA_ARGS__; })

#define PF_END(sig)                                           \
  do {                                                        \
    WorkSnapshot pf_finish;                                   \
    bool pf_work=pf_state.work_ctx != nullptr;                 \
    if(pf_work && !g_work->snapshot(pf_finish)) { g_work_valid.store(false); pf_work=false; } \
    if(pf_state.ctx != nullptr || pf_work) {                   \
      const CommSignature pf_sig=(sig);                       \
      if(pf_work) {                                           \
        const double pf_native_wall=pf_state.mpi_finish_s-pf_state.mpi_start_s; \
        const double pf_wall_correction=pf_native_wall-(pf_finish.wall_s-pf_state.work_start.wall_s); \
        if(pf_native_wall<0 || pf_state.mpi_start_s<pf_state.work_start.wall_s || pf_state.mpi_finish_s>pf_finish.wall_s) g_work_valid.store(false); \
        g_mpi_work.add(pf_state.work_start,pf_finish);          \
        g_mpi_work.wall_s+=pf_wall_correction;                 \
        pf_state.work_ctx->communication_work.add(pf_state.work_start,pf_finish); \
        pf_state.work_ctx->communication_work.wall_s+=pf_wall_correction; \
        ++pf_state.work_ctx->work_calls;                      \
        pf_state.work_ctx->work_bytes+=pf_sig.bytes;           \
        if(g_work_trace) {                                    \
          WorkRecord e; e.event_id=pf_state.event_id; e.request_id=pf_state.request_id; \
          e.context=pf_state.work_ctx->id; e.func=pf_state.work_ctx->func; \
          e.peer=pf_sig.peer; e.tag=pf_sig.tag; e.bytes=pf_sig.bytes; \
          e.start_s=pf_state.mpi_start_s; e.duration_s=pf_native_wall; \
          e.compute=pf_state.work_before; e.completed=std::move(pf_state.completed); \
          g_work_records->push_back(std::move(e));               \
        }                                                     \
      }                                                      \
      if(pf_state.ctx != nullptr) comm_end(pf_state,pf_sig);    \
    }                                                        \
    if(pf_work && !g_work->snapshot(g_work_last)) g_work_valid.store(false); \
  } while (0)

extern "C" {

// Shared initialization hook runs only after MPI_Init has returned.
void perflow_arm_timer() {
  if(env_double("PERFLOW_COMM_WORK",0)==0 || g_work) return;
  if(!g_configured) configure();
  capture_work_placement();
  g_work=new WorkCounter();
  g_work_trace=env_double("PERFLOW_COMM_WORK_TRACE",0)!=0;
  if(g_work_trace) {
    g_work_records=new std::vector<WorkRecord>(); g_work_records->reserve(32768);
    g_work_requests=new std::unordered_map<uintptr_t,std::pair<MPI_Fint,uint64_t>>(); g_work_requests->reserve(256);
  }
  g_work_owner=true;
  const char* region=std::getenv("PERFLOW_COMM_WORK_REGION");
  g_work_pair_region=region && std::strcmp(region,"wtime_pair")==0;
  if(region && !g_work_pair_region && std::strcmp(region,"mpi_init_finalize")!=0) {
    std::fprintf(stderr,"[PerFlow work] Unknown region: %s\n",region);
    g_work_valid.store(false);
  }
  g_work_region_started=!g_work_pair_region;
  g_work_started=g_work->start() && g_work->snapshot(g_work_first);
  g_work_last=g_work_first;
  if(!g_work_started) g_work_valid.store(false);
}

/// Called by the MPI_Finalize wrapper in mpi_init_setup.cpp, before
/// PMPI_Finalize: the last point where the rank and MPI itself are usable.
void perflow_disarm_sampler() { finalize_sampler(); }

// Explicit application adapter: exactly two application MPI_Wtime calls.
// LULESH uses this pair around its iteration loop, before the final Reduce.
// General programs must opt in only when this two-marker contract holds.
double MPI_Wtime() {
  double value=PMPI_Wtime();
  if(!g_work || !g_work_pair_region || !g_work_started) return value;
  if(!g_work_owner) { g_work_valid.store(false); return value; }
  ++g_work_marks;
  if(g_work_marks==1) {
    g_work_native_start=value;
    if(!g_work->snapshot(g_work_first)) g_work_valid.store(false);
    g_work_last=g_work_first; g_work_region_started=true;
  } else if(g_work_marks==2) {
    g_work_native_end=value; finish_work_region();
    if(value<g_work_native_start) g_work_valid.store(false);
  } else g_work_valid.store(false);
  return value;
}

// ---- Point-to-point --------------------------------------------------------

int MPI_Send(const void* buf, int count, MPI_Datatype datatype, int dest,
             int tag, MPI_Comm comm) {
  PF_BEGIN(kSend);
  work_check_communicator(comm);
  PF_CALL(PMPI_Send(buf, count, datatype, dest, tag, comm));
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Bsend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kBsend);
  PF_CALL(PMPI_Bsend(buf, count, datatype, dest, tag, comm));
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Ssend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kSsend);
  PF_CALL(PMPI_Ssend(buf, count, datatype, dest, tag, comm));
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Rsend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm) {
  PF_BEGIN(kRsend);
  PF_CALL(PMPI_Rsend(buf, count, datatype, dest, tag, comm));
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Recv(void* buf, int count, MPI_Datatype datatype, int source, int tag,
             MPI_Comm comm, MPI_Status* status) {
  PF_BEGIN(kRecv);
  work_check_communicator(comm);
  if(g_work_trace && (source==MPI_ANY_SOURCE || tag==MPI_ANY_TAG)) g_work_trace_valid=false;
  PF_CALL(PMPI_Recv(buf, count, datatype, source, tag, comm, status));
  PF_END(sig_p2p(source, tag, count, datatype));
  return rc;
}

int MPI_Isend(const void* buf, int count, MPI_Datatype datatype, int dest,
              int tag, MPI_Comm comm, MPI_Request* request) {
  PF_BEGIN(kIsend);
  work_check_communicator(comm);
  PF_CALL(PMPI_Isend(buf, count, datatype, dest, tag, comm, request));
  if(rc==MPI_SUCCESS) work_new_request(pf_state,request);
  PF_END(sig_p2p(dest, tag, count, datatype));
  return rc;
}

int MPI_Irecv(void* buf, int count, MPI_Datatype datatype, int source, int tag,
              MPI_Comm comm, MPI_Request* request) {
  PF_BEGIN(kIrecv);
  work_check_communicator(comm);
  if(g_work_trace && (source==MPI_ANY_SOURCE || tag==MPI_ANY_TAG)) g_work_trace_valid=false;
  PF_CALL(PMPI_Irecv(buf, count, datatype, source, tag, comm, request));
  if(rc==MPI_SUCCESS) work_new_request(pf_state,request);
  PF_END(sig_p2p(source, tag, count, datatype));
  return rc;
}

int MPI_Sendrecv(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                 int dest, int sendtag, void* recvbuf, int recvcount,
                 MPI_Datatype recvtype, int source, int recvtag, MPI_Comm comm,
                 MPI_Status* status) {
  PF_BEGIN(kSendrecv);
  PF_CALL(PMPI_Sendrecv(sendbuf, sendcount, sendtype, dest, sendtag, recvbuf,
                         recvcount, recvtype, source, recvtag, comm, status));
  PF_END(sig_p2p(dest, sendtag, sendcount, sendtype));
  return rc;
}

// ---- Request completion ----------------------------------------------------

int MPI_Wait(MPI_Request* request, MPI_Status* status) {
  PF_BEGIN(kWait);
  work_capture_requests(pf_state,request,1);
  PF_CALL(PMPI_Wait(request, status));
  if(rc==MPI_SUCCESS) work_complete_requests(pf_state);
  PF_END(sig_size(1));
  return rc;
}

int MPI_Waitall(int count, MPI_Request requests[], MPI_Status statuses[]) {
  PF_BEGIN(kWaitall);
  work_capture_requests(pf_state,requests,count);
  PF_CALL(PMPI_Waitall(count, requests, statuses));
  if(rc==MPI_SUCCESS) work_complete_requests(pf_state);
  PF_END(sig_size(static_cast<uint64_t>(count < 0 ? 0 : count)));
  return rc;
}

int MPI_Waitany(int count, MPI_Request requests[], int* index,
                MPI_Status* status) {
  PF_BEGIN(kWaitany);
  work_capture_requests(pf_state,requests,count);
  PF_CALL(PMPI_Waitany(count, requests, index, status));
  if(rc==MPI_SUCCESS && *index!=MPI_UNDEFINED) work_complete_requests(pf_state,*index);
  PF_END(sig_size(static_cast<uint64_t>(count < 0 ? 0 : count)));
  return rc;
}

// ---- Collectives -----------------------------------------------------------

int MPI_Barrier(MPI_Comm comm) {
  PF_BEGIN(kBarrier);
  work_check_communicator(comm);
  PF_CALL(PMPI_Barrier(comm));
  PF_END(sig_size(0));
  return rc;
}

int MPI_Bcast(void* buffer, int count, MPI_Datatype datatype, int root,
              MPI_Comm comm) {
  PF_BEGIN(kBcast);
  PF_CALL(PMPI_Bcast(buffer, count, datatype, root, comm));
  PF_END(sig_rooted(root, count, datatype));
  return rc;
}

int MPI_Reduce(const void* sendbuf, void* recvbuf, int count,
               MPI_Datatype datatype, MPI_Op op, int root, MPI_Comm comm) {
  PF_BEGIN(kReduce);
  work_check_communicator(comm);
  PF_CALL(PMPI_Reduce(sendbuf, recvbuf, count, datatype, op, root, comm));
  PF_END(sig_rooted(root, count, datatype));
  return rc;
}

int MPI_Allreduce(const void* sendbuf, void* recvbuf, int count,
                  MPI_Datatype datatype, MPI_Op op, MPI_Comm comm) {
  PF_BEGIN(kAllreduce);
  work_check_communicator(comm);
  PF_CALL(PMPI_Allreduce(sendbuf, recvbuf, count, datatype, op, comm));
  PF_END(sig_size(type_bytes(count, datatype)));
  return rc;
}

int MPI_Gather(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
               void* recvbuf, int recvcount, MPI_Datatype recvtype, int root,
               MPI_Comm comm) {
  PF_BEGIN(kGather);
  PF_CALL(PMPI_Gather(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                       recvtype, root, comm));
  // sendbuf may be MPI_IN_PLACE at the root, where sendtype is ignored
  PF_END(sendbuf == MPI_IN_PLACE ? sig_rooted(root, recvcount, recvtype)
                                 : sig_rooted(root, sendcount, sendtype));
  return rc;
}

int MPI_Scatter(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                void* recvbuf, int recvcount, MPI_Datatype recvtype, int root,
                MPI_Comm comm) {
  PF_BEGIN(kScatter);
  PF_CALL(PMPI_Scatter(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                        recvtype, root, comm));
  // recvbuf may be MPI_IN_PLACE at the root, where recvtype is ignored
  PF_END(recvbuf == MPI_IN_PLACE ? sig_rooted(root, sendcount, sendtype)
                                 : sig_rooted(root, recvcount, recvtype));
  return rc;
}

int MPI_Allgather(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                  void* recvbuf, int recvcount, MPI_Datatype recvtype,
                  MPI_Comm comm) {
  PF_BEGIN(kAllgather);
  PF_CALL(PMPI_Allgather(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                          recvtype, comm));
  PF_END(sendbuf == MPI_IN_PLACE ? sig_size(type_bytes(recvcount, recvtype))
                                 : sig_size(type_bytes(sendcount, sendtype)));
  return rc;
}

int MPI_Alltoall(const void* sendbuf, int sendcount, MPI_Datatype sendtype,
                 void* recvbuf, int recvcount, MPI_Datatype recvtype,
                 MPI_Comm comm) {
  PF_BEGIN(kAlltoall);
  PF_CALL(PMPI_Alltoall(sendbuf, sendcount, sendtype, recvbuf, recvcount,
                         recvtype, comm));
  PF_END(sendbuf == MPI_IN_PLACE ? sig_size(type_bytes(recvcount, recvtype))
                                 : sig_size(type_bytes(sendcount, sendtype)));
  return rc;
}

}  // extern "C"
