// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0
#ifndef PERFLOW_SAMPLING_WORK_COUNTER_H_
#define PERFLOW_SAMPLING_WORK_COUNTER_H_

#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <time.h>
#include <unistd.h>
#if defined(__linux__)
#include <linux/perf_event.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#endif

namespace perflow { namespace sampling {

struct WorkSnapshot {
  uint64_t instructions=0, cycles=0, cache_misses=0;
  uint64_t enabled_ns=0, running_ns=0;
  double wall_s=0, cpu_s=0;
};

struct WorkTotals {
  uint64_t instructions=0, cycles=0, cache_misses=0;
  double wall_s=0, cpu_s=0;
  void add(const WorkSnapshot& before, const WorkSnapshot& after) noexcept {
    instructions += after.instructions-before.instructions;
    cycles += after.cycles-before.cycles;
    cache_misses += after.cache_misses-before.cache_misses;
    wall_s += after.wall_s-before.wall_s;
    cpu_s += after.cpu_s-before.cpu_s;
  }
};

// Counting only: no overflow signals, unwinding, or frequency assumption.
// Counters belong to the calling thread, not all threads of an MPI process.
class WorkCounter {
 public:
  WorkCounter() = default;
  WorkCounter(const WorkCounter&) = delete;
  WorkCounter& operator=(const WorkCounter&) = delete;
  ~WorkCounter() { close_events(); }
  bool start() noexcept {
#if defined(__linux__)
    const uint64_t events[]={PERF_COUNT_HW_INSTRUCTIONS,PERF_COUNT_HW_CPU_CYCLES,PERF_COUNT_HW_CACHE_MISSES};
    for (int i=0;i<3;++i) {
      perf_event_attr attr{};
      attr.size=sizeof(attr); attr.type=PERF_TYPE_HARDWARE; attr.config=events[i];
      attr.disabled=(i==0); attr.pinned=(i==0);
      attr.exclude_kernel=1; attr.exclude_hv=1;
      attr.read_format=PERF_FORMAT_GROUP|PERF_FORMAT_TOTAL_TIME_ENABLED|PERF_FORMAT_TOTAL_TIME_RUNNING;
      fds_[i]=static_cast<int>(syscall(SYS_perf_event_open,&attr,0,-1,i==0 ? -1 : fds_[0],0));
      if (fds_[i]<0) {
        std::fprintf(stderr,"[PerFlow work] perf event %llu unavailable: %s\n",
                     static_cast<unsigned long long>(events[i]),std::strerror(errno));
        close_events(); return false;
      }
    }
    if (ioctl(fds_[0],PERF_EVENT_IOC_RESET,PERF_IOC_FLAG_GROUP)<0 ||
        ioctl(fds_[0],PERF_EVENT_IOC_ENABLE,PERF_IOC_FLAG_GROUP)<0) {
      close_events(); return false;
    }
    return true;
#else
    return false;
#endif
  }
  bool snapshot(WorkSnapshot& out) noexcept {
    struct { uint64_t nr,enabled,running,value[3]; } data{};
    if (fds_[0]<0 || read(fds_[0],&data,sizeof(data))!=sizeof(data) || data.nr!=3) return false;
    out.instructions=data.value[0]; out.cycles=data.value[1]; out.cache_misses=data.value[2];
    out.enabled_ns=data.enabled; out.running_ns=data.running;
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC,&ts); out.wall_s=ts.tv_sec+ts.tv_nsec*1e-9;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID,&ts); out.cpu_s=ts.tv_sec+ts.tv_nsec*1e-9;
    return true;
  }
 private:
  int fds_[3]={-1,-1,-1};
  void close_events() noexcept { for (int& fd:fds_) { if(fd>=0) close(fd); fd=-1; } }
};

inline void write_work_totals(FILE* file,const WorkTotals& value) {
  std::fprintf(file,"{\"instructions\":%llu,\"cycles\":%llu,\"cache_misses\":%llu,\"wall_s\":%.9f,\"cpu_s\":%.9f}",
    static_cast<unsigned long long>(value.instructions),static_cast<unsigned long long>(value.cycles),
    static_cast<unsigned long long>(value.cache_misses),value.wall_s,value.cpu_s);
}

}}  // namespace perflow::sampling
#endif
