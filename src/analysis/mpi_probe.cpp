// Copyright 2026 PerFlow Authors. SPDX-License-Identifier: Apache-2.0
// Main-thread counters and MPI service-call timings. No asynchronous sampling.
#define _GNU_SOURCE
#include <mpi.h>
#include <sched.h>
#include <unistd.h>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <map>
#include <string>
#include <vector>
#include <dlfcn.h>
#include "sampling/work_counter.h"
using perflow::sampling::WorkCounter;
using perflow::sampling::WorkSnapshot;
using perflow::sampling::WorkTotals;
namespace {
WorkCounter counter;
WorkSnapshot last, origin;
WorkTotals compute, communication;
bool active=false, valid=true;
int rank=-1;
double observer=0, start_time=0;
struct Entry { uint64_t calls=0, bytes=0; double seconds=0; WorkTotals before; uintptr_t site=0; };
std::map<std::pair<std::string,uintptr_t>, Entry> entries;
double now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
WorkSnapshot snapshot(){WorkSnapshot v{};if(!counter.snapshot(v)){valid=false;v=last;v.wall_s=now();}return v;}
void init(){
 PMPI_Comm_rank(MPI_COMM_WORLD,&rank);valid=counter.start();
 if(!valid)std::fprintf(stderr,"[analysis] rank %d: hardware counter group unavailable\n",rank);
 origin=last=snapshot();start_time=origin.wall_s;active=true;
}
struct Scope {
 bool enabled=false; Entry* entry=nullptr; WorkSnapshot call_start;
 Scope(const char* name,void* site,int count=0,MPI_Datatype type=MPI_DATATYPE_NULL){
  enabled=active;if(!enabled)return;
  auto before=snapshot();compute.add(last,before);
  auto& e=entries[{name,(uintptr_t)site}];entry=&e;e.site=(uintptr_t)site;
  e.before.add(last,before);++e.calls;
  if(count>=0&&type!=MPI_DATATYPE_NULL){int size=0;PMPI_Type_size(type,&size);e.bytes+=uint64_t(count)*size;}
  call_start=snapshot();observer+=call_start.wall_s-before.wall_s;
 }
 ~Scope(){if(!enabled)return;auto finish=snapshot();communication.add(call_start,finish);entry->seconds+=finish.wall_s-call_start.wall_s;last=snapshot();observer+=last.wall_s-finish.wall_s;}
};
void output(){
 auto finish=snapshot();compute.add(last,finish);active=false;
 double coverage=(finish.enabled_ns>origin.enabled_ns)?double(finish.running_ns-origin.running_ns)/(finish.enabled_ns-origin.enabled_ns):0;
 valid=valid&&coverage>=.99;
 cpu_set_t affinity;CPU_ZERO(&affinity);sched_getaffinity(0,sizeof(affinity),&affinity);
 char host[MPI_MAX_PROCESSOR_NAME]{};int length=0;PMPI_Get_processor_name(host,&length);
 const char* directory=std::getenv("PERFLOW_OUTPUT_DIR");if(!directory)directory=".";
 char path[4096];std::snprintf(path,sizeof(path),"%s/rank_%d.json",directory,rank);
 FILE* f=std::fopen(path,"w");if(!f){std::perror(path);PMPI_Abort(MPI_COMM_WORLD,9);}
 std::fprintf(f,"{\"schema\":1,\"scope\":\"MPI_Init return to MPI_Finalize entry; main thread; user-space counters\",\"rank\":%d,\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d,\"valid\":%s,\"coverage\":%.12g,\"region_s\":%.12g,\"observer_s\":%.12g,\"compute\":",rank,host,sched_getcpu(),CPU_COUNT(&affinity),valid?"true":"false",coverage,finish.wall_s-start_time,observer);
 perflow::sampling::write_work_totals(f,compute);std::fprintf(f,",\"mpi\":");perflow::sampling::write_work_totals(f,communication);
 std::fprintf(f,",\"contexts\":[");bool first=true;
 for(auto& item:entries){auto& e=item.second;Dl_info info{};dladdr((void*)e.site,&info);
  // Paths and symbol strings are resolved safely in Python using /proc maps.
  std::fprintf(f,"%s{\"function\":\"%s\",\"site\":%llu,\"module_offset\":%llu,\"module_base\":%llu,\"calls\":%llu,\"bytes\":%llu,\"mpi_s\":%.12g,\"compute_before\":",first?"":",",item.first.first.c_str(),(unsigned long long)e.site,(unsigned long long)(e.site-(uintptr_t)info.dli_fbase),(unsigned long long)(uintptr_t)info.dli_fbase,(unsigned long long)e.calls,(unsigned long long)e.bytes,e.seconds);
  perflow::sampling::write_work_totals(f,e.before);std::fprintf(f,"}");first=false;
 }
 std::fprintf(f,"]}\n");std::fclose(f);
 std::snprintf(path,sizeof(path),"%s/rank_%d.maps",directory,rank);FILE* maps=std::fopen("/proc/self/maps","r");FILE* copy=std::fopen(path,"w");
 if(maps&&copy){char buffer[8192];while(std::fgets(buffer,sizeof(buffer),maps))std::fputs(buffer,copy);}if(maps)std::fclose(maps);if(copy)std::fclose(copy);
}
}
#define S(n) Scope scope("MPI_" #n,__builtin_return_address(0))
#define D(n,c,t) Scope scope("MPI_" #n,__builtin_return_address(0),c,t)
extern "C" {
int MPI_Init(int* a,char*** b){int rc=PMPI_Init(a,b);if(!rc)init();return rc;}
int MPI_Init_thread(int* a,char*** b,int required,int* provided){int rc=PMPI_Init_thread(a,b,required,provided);if(!rc)init();return rc;}
int MPI_Finalize(){if(active)output();return PMPI_Finalize();}
int MPI_Send(const void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c){D(Send,n,t);return PMPI_Send(b,n,t,p,tag,c);}
int MPI_Ssend(const void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c){D(Ssend,n,t);return PMPI_Ssend(b,n,t,p,tag,c);}
int MPI_Recv(void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Status* st){D(Recv,n,t);return PMPI_Recv(b,n,t,p,tag,c,st);}
int MPI_Isend(const void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Request* r){D(Isend,n,t);return PMPI_Isend(b,n,t,p,tag,c,r);}
int MPI_Irecv(void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Request* r){D(Irecv,n,t);return PMPI_Irecv(b,n,t,p,tag,c,r);}
int MPI_Sendrecv(const void* a,int an,MPI_Datatype at,int dest,int stag,void* b,int bn,MPI_Datatype bt,int src,int rtag,MPI_Comm c,MPI_Status* st){D(Sendrecv,an,at);return PMPI_Sendrecv(a,an,at,dest,stag,b,bn,bt,src,rtag,c,st);}
int MPI_Wait(MPI_Request* r,MPI_Status* st){S(Wait);return PMPI_Wait(r,st);}
int MPI_Waitall(int n,MPI_Request r[],MPI_Status st[]){S(Waitall);return PMPI_Waitall(n,r,st);}
int MPI_Waitany(int n,MPI_Request r[],int* index,MPI_Status* st){S(Waitany);return PMPI_Waitany(n,r,index,st);}
int MPI_Test(MPI_Request* r,int* flag,MPI_Status* st){S(Test);return PMPI_Test(r,flag,st);}
int MPI_Testall(int n,MPI_Request r[],int* flag,MPI_Status st[]){S(Testall);return PMPI_Testall(n,r,flag,st);}
int MPI_Barrier(MPI_Comm c){S(Barrier);return PMPI_Barrier(c);}
int MPI_Bcast(void* b,int n,MPI_Datatype t,int root,MPI_Comm c){D(Bcast,n,t);return PMPI_Bcast(b,n,t,root,c);}
int MPI_Allreduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,MPI_Comm c){D(Allreduce,n,t);return PMPI_Allreduce(a,b,n,t,op,c);}
int MPI_Reduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,int root,MPI_Comm c){D(Reduce,n,t);return PMPI_Reduce(a,b,n,t,op,root,c);}
int MPI_Allgather(const void* a,int an,MPI_Datatype at,void* b,int bn,MPI_Datatype bt,MPI_Comm c){D(Allgather,an,at);return PMPI_Allgather(a,an,at,b,bn,bt,c);}
int MPI_Allgatherv(const void* a,int an,MPI_Datatype at,void* b,const int bn[],const int ds[],MPI_Datatype bt,MPI_Comm c){D(Allgatherv,an,at);return PMPI_Allgatherv(a,an,at,b,bn,ds,bt,c);}
int MPI_Alltoall(const void* a,int an,MPI_Datatype at,void* b,int bn,MPI_Datatype bt,MPI_Comm c){D(Alltoall,an,at);return PMPI_Alltoall(a,an,at,b,bn,bt,c);}
int MPI_Alltoallv(const void* a,const int an[],const int ad[],MPI_Datatype at,void* b,const int bn[],const int bd[],MPI_Datatype bt,MPI_Comm c){S(Alltoallv);return PMPI_Alltoallv(a,an,ad,at,b,bn,bd,bt,c);}
int MPI_Gather(const void* a,int an,MPI_Datatype at,void* b,int bn,MPI_Datatype bt,int root,MPI_Comm c){D(Gather,an,at);return PMPI_Gather(a,an,at,b,bn,bt,root,c);}
int MPI_Scatter(const void* a,int an,MPI_Datatype at,void* b,int bn,MPI_Datatype bt,int root,MPI_Comm c){D(Scatter,an,at);return PMPI_Scatter(a,an,at,b,bn,bt,root,c);}
int MPI_Comm_dup(MPI_Comm a,MPI_Comm* b){S(Comm_dup);return PMPI_Comm_dup(a,b);}
int MPI_Comm_split(MPI_Comm a,int color,int key,MPI_Comm* b){S(Comm_split);return PMPI_Comm_split(a,color,key,b);}
int MPI_Comm_free(MPI_Comm* c){S(Comm_free);return PMPI_Comm_free(c);}
int MPI_Cart_create(MPI_Comm c,int n,const int dims[],const int periods[],int reorder,MPI_Comm* out){S(Cart_create);return PMPI_Cart_create(c,n,dims,periods,reorder,out);}
// Traditional Fortran bindings used by the original ASCI Sweep3D kernels.
void mpi_init_(MPI_Fint* ierr){*ierr=MPI_Init(nullptr,nullptr);}
void mpi_finalize_(MPI_Fint* ierr){*ierr=MPI_Finalize();}
void mpi_send_(void* b,MPI_Fint* n,MPI_Fint* t,MPI_Fint* p,MPI_Fint* tag,MPI_Fint* c,MPI_Fint* ierr){*ierr=MPI_Send(b,*n,PMPI_Type_f2c(*t),*p,*tag,PMPI_Comm_f2c(*c));}
void mpi_recv_(void* b,MPI_Fint* n,MPI_Fint* t,MPI_Fint* p,MPI_Fint* tag,MPI_Fint* c,MPI_Fint* st,MPI_Fint* ierr){MPI_Status status;*ierr=MPI_Recv(b,*n,PMPI_Type_f2c(*t),*p,*tag,PMPI_Comm_f2c(*c),&status);if(st!=MPI_F_STATUS_IGNORE)PMPI_Status_c2f(&status,st);}
void mpi_bcast_(void* b,MPI_Fint* n,MPI_Fint* t,MPI_Fint* root,MPI_Fint* c,MPI_Fint* ierr){*ierr=MPI_Bcast(b,*n,PMPI_Type_f2c(*t),*root,PMPI_Comm_f2c(*c));}
void mpi_allreduce_(void* a,void* b,MPI_Fint* n,MPI_Fint* t,MPI_Fint* op,MPI_Fint* c,MPI_Fint* ierr){*ierr=MPI_Allreduce(a,b,*n,PMPI_Type_f2c(*t),PMPI_Op_f2c(*op),PMPI_Comm_f2c(*c));}
void mpi_barrier_(MPI_Fint* c,MPI_Fint* ierr){*ierr=MPI_Barrier(PMPI_Comm_f2c(*c));}
}
