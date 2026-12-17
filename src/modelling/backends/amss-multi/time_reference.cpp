// Independent fixed-array PMPI clocks. No per-call heap, strings, request
// tracking, performance counters, unwinding, event logging or I/O.
#include <mpi.h>
#include "time_warmup.h"
#include <sched.h>
#include <time.h>
#include <cstdio>
#include <cstdlib>
namespace {
double clock_now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
enum Kind{Isend,Irecv,Send,Recv,Wait,Waitall,Allreduce,Bcast,Barrier,Reduce,Count};
const char* names[]={"Isend","Irecv","Send","Recv","Wait","Waitall","Allreduce","Bcast","Barrier","Reduce"};
struct Total{unsigned long long calls=0,bytes=0;double wall=0;};Total totals[Count];
double origin=0,last=0,compute=0,observer=0,finish=0;int rank=-1,marks=0;bool active=false,valid=true,exported=false;
void begin(){origin=last=clock_now();active=true;}
void comm(MPI_Comm c){if(c!=MPI_COMM_WORLD)valid=false;}
struct Scope{
  Kind kind;bool enabled;double entry=0,start=0;
  Scope(Kind k,int n=0,MPI_Datatype type=MPI_DATATYPE_NULL):kind(k),enabled(active){if(!enabled)return;
    entry=clock_now();compute+=entry-last;++totals[k].calls;
    if(type!=MPI_DATATYPE_NULL){int bytes;PMPI_Type_size(type,&bytes);totals[k].bytes+=(unsigned long long)n*bytes;}
    start=clock_now();}
  ~Scope(){if(!enabled)return;double stop=clock_now();totals[kind].wall+=stop-start;double leave=clock_now();observer+=start-entry+leave-stop;last=leave;}
};
void output(){
  finish=clock_now();compute+=finish-last;active=false;exported=true;
  char path[4096],host[MPI_MAX_PROCESSOR_NAME]={};int length;PMPI_Get_processor_name(host,&length);
  const char* dir=std::getenv("PERFLOW_OUTPUT_DIR");std::snprintf(path,sizeof(path),"%s/rank_%d.json",dir?dir:".",rank);
  FILE* stream=std::fopen(path,"w");if(!stream){std::perror("minimal reference output");PMPI_Abort(MPI_COMM_WORLD,7);}
  cpu_set_t affinity;CPU_ZERO(&affinity);sched_getaffinity(0,sizeof(affinity),&affinity);
  double mpi=0;for(auto& t:totals)mpi+=t.wall;
  std::fprintf(stream,"{\"kind\":\"independent_fixed_array_reference\",\"scope\":\"%s\",\"rank\":%d,\"valid\":%s,\"counter_valid\":false,\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d,\"region_s\":%.17g,\"compute_s\":%.17g,\"mpi_s\":%.17g,\"observer_s\":%.17g,\"functions\":[",
#ifdef LULESH_SCOPE
    "native_evolution_wtime_markers",
#else
    "init_return_to_finalize_entry",
#endif
    rank,valid?"true":"false",host,sched_getcpu(),CPU_COUNT(&affinity),finish-origin,compute,mpi,observer);
  for(int i=0;i<Count;++i)std::fprintf(stream,"%s{\"function\":\"%s\",\"calls\":%llu,\"bytes\":%llu,\"wall_s\":%.17g}",i?",":"",names[i],totals[i].calls,totals[i].bytes,totals[i].wall);
  std::fprintf(stream,"],\"events\":[]}\n");std::fclose(stream);
}
void init(){PMPI_Comm_rank(MPI_COMM_WORLD,&rank);perflow_warmup_if_enabled();
#ifndef LULESH_SCOPE
  begin();
#endif
}
}
extern "C" {
int MPI_Init(int* a,char*** b){int result=PMPI_Init(a,b);if(result==MPI_SUCCESS)init();return result;}
int MPI_Init_thread(int* a,char*** b,int requested,int* provided){int result=PMPI_Init_thread(a,b,requested,provided);if(result==MPI_SUCCESS)init();return result;}
int MPI_Finalize(){if(!exported)output();return PMPI_Finalize();}
#ifdef LULESH_SCOPE
double MPI_Wtime(){if(++marks==1){begin();return origin;}if(marks==2){output();return finish;}return clock_now();}
#endif
int MPI_Isend(const void* b,int n,MPI_Datatype t,int peer,int tag,MPI_Comm c,MPI_Request* request){Scope s(Isend,n,t);comm(c);return PMPI_Isend(b,n,t,peer,tag,c,request);}
int MPI_Irecv(void* b,int n,MPI_Datatype t,int peer,int tag,MPI_Comm c,MPI_Request* request){Scope s(Irecv,n,t);comm(c);return PMPI_Irecv(b,n,t,peer,tag,c,request);}
int MPI_Send(const void* b,int n,MPI_Datatype t,int peer,int tag,MPI_Comm c){Scope s(Send,n,t);comm(c);return PMPI_Send(b,n,t,peer,tag,c);}
int MPI_Recv(void* b,int n,MPI_Datatype t,int peer,int tag,MPI_Comm c,MPI_Status* status){Scope s(Recv,n,t);comm(c);return PMPI_Recv(b,n,t,peer,tag,c,status);}
int MPI_Wait(MPI_Request* request,MPI_Status* status){Scope s(Wait);return PMPI_Wait(request,status);}
int MPI_Waitall(int n,MPI_Request requests[],MPI_Status statuses[]){Scope s(Waitall);return PMPI_Waitall(n,requests,statuses);}
int MPI_Allreduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,MPI_Comm c){Scope s(Allreduce,n,t);comm(c);return PMPI_Allreduce(a,b,n,t,op,c);}
int MPI_Bcast(void* b,int n,MPI_Datatype t,int root,MPI_Comm c){Scope s(Bcast,n,t);comm(c);return PMPI_Bcast(b,n,t,root,c);}
int MPI_Barrier(MPI_Comm c){Scope s(Barrier);comm(c);return PMPI_Barrier(c);}
int MPI_Reduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,int root,MPI_Comm c){Scope s(Reduce,n,t);comm(c);return PMPI_Reduce(a,b,n,t,op,root,c);}
}
