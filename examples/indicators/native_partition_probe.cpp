// Independent low-work PMPI timing reference for the unchanged LULESH loop.
// No counters, unwinding, request tracking, allocation or I/O in that loop.
#include <mpi.h>
#include <sched.h>
#include <time.h>
#include <cstdio>
#include <cstdlib>

namespace {
double now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
enum Kind {Isend,Irecv,Wait,Waitall,Waitany,Barrier,Allreduce,Reduce,Count};
const char* names[]={"MPI_Isend","MPI_Irecv","MPI_Wait","MPI_Waitall","MPI_Waitany","MPI_Barrier","MPI_Allreduce","MPI_Reduce"};
struct Totals {unsigned long long calls=0,bytes=0;double wall=0,compute_before=0;};
Totals totals[Count];
int rank=-1,marks=0;bool active=false;double origin=0,last=0,finish=0,native_begin=0,native_end=0,compute=0,observer=0;
struct Scope {
  Kind kind;bool enabled;double entry=0,start=0;
  Scope(Kind k,int count=0,MPI_Datatype type=MPI_DATATYPE_NULL):kind(k),enabled(active){
    if(!enabled)return;
    entry=now();compute+=entry-last;totals[kind].compute_before+=entry-last;++totals[kind].calls;
    if(type!=MPI_DATATYPE_NULL){int size=0;PMPI_Type_size(type,&size);totals[kind].bytes+=static_cast<unsigned long long>(count)*size;}
    start=now();
  }
  ~Scope(){
    if(!enabled)return;
    double end=now();totals[kind].wall+=end-start;
    double leave=now();observer+=start-entry+leave-end;last=leave;
  }
};
void output(){
  const char* directory=std::getenv("PERFLOW_OUTPUT_DIR");if(!directory)directory="/tmp";
  char path[4096],host[MPI_MAX_PROCESSOR_NAME]{};int length=0;
  PMPI_Get_processor_name(host,&length);
  std::snprintf(path,sizeof(path),"%s/native_rank_%d.partition.json",directory,rank);
  FILE* file=std::fopen(path,"w");if(!file){std::perror("native partition output");PMPI_Abort(MPI_COMM_WORLD,7);}
  double mpi=0;for(const auto& item:totals)mpi+=item.wall;
  double grouped_compute=0;for(const auto& item:totals)grouped_compute+=item.compute_before;
  cpu_set_t affinity;CPU_ZERO(&affinity);sched_getaffinity(0,sizeof(affinity),&affinity);
  std::fprintf(file,"{\"kind\":\"minimal_pmpi_partition_reference\",\"clock_definition\":\"single_monotonic_wtime_markers\",\"mpi_wall_definition\":\"pmpi_call_only\",\"rank\":%d,\"valid\":%s,\"wtime_marks\":%d,"
    "\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d,\"native_region_s\":%.17g,\"region_s\":%.17g,"
    "\"compute_s\":%.17g,\"mpi_s\":%.17g,\"observer_s\":%.17g,\"compute_tail_s\":%.17g,\"functions\":[",
    rank,marks==2&&finish>=origin?"true":"false",marks,host,sched_getcpu(),CPU_COUNT(&affinity),native_end-native_begin,
    finish-origin,compute,mpi,observer,compute-grouped_compute);
  for(int i=0;i<Count;++i)std::fprintf(file,"%s{\"function\":\"%s\",\"calls\":%llu,\"bytes\":%llu,\"wall_s\":%.17g,\"compute_before_s\":%.17g}",
    i?",":"",names[i],totals[i].calls,totals[i].bytes,totals[i].wall,totals[i].compute_before);
  std::fprintf(file,"]}\n");std::fclose(file);
}
}
extern "C" {
int MPI_Init(int* argc,char*** argv){int rc=PMPI_Init(argc,argv);if(rc==MPI_SUCCESS)PMPI_Comm_rank(MPI_COMM_WORLD,&rank);return rc;}
int MPI_Init_thread(int* argc,char*** argv,int required,int* provided){int rc=PMPI_Init_thread(argc,argv,required,provided);if(rc==MPI_SUCCESS)PMPI_Comm_rank(MPI_COMM_WORLD,&rank);return rc;}
int MPI_Finalize(){output();return PMPI_Finalize();}
double MPI_Wtime(){
  // MPI_Wtime has a local arbitrary epoch. Return the same monotonic stamp
  // used by the partition boundaries, rather than taking a second clock
  // reading that can be separated by a scheduling interruption.
  double value=now();++marks;
  if(marks==1){native_begin=origin=last=value;active=true;}
  else if(marks==2){finish=native_end=value;compute+=finish-last;active=false;}
  return value;
}
int MPI_Isend(const void* b,int c,MPI_Datatype t,int p,int tag,MPI_Comm comm,MPI_Request* r){Scope s(Isend,c,t);return PMPI_Isend(b,c,t,p,tag,comm,r);}
int MPI_Irecv(void* b,int c,MPI_Datatype t,int p,int tag,MPI_Comm comm,MPI_Request* r){Scope s(Irecv,c,t);return PMPI_Irecv(b,c,t,p,tag,comm,r);}
int MPI_Wait(MPI_Request* r,MPI_Status* s){Scope scope(Wait);return PMPI_Wait(r,s);}
int MPI_Waitall(int c,MPI_Request r[],MPI_Status s[]){Scope scope(Waitall);return PMPI_Waitall(c,r,s);}
int MPI_Waitany(int c,MPI_Request r[],int* i,MPI_Status* s){Scope scope(Waitany);return PMPI_Waitany(c,r,i,s);}
int MPI_Barrier(MPI_Comm comm){Scope scope(Barrier);return PMPI_Barrier(comm);}
int MPI_Allreduce(const void* s,void* r,int c,MPI_Datatype t,MPI_Op op,MPI_Comm comm){Scope scope(Allreduce,c,t);return PMPI_Allreduce(s,r,c,t,op,comm);}
int MPI_Reduce(const void* s,void* r,int c,MPI_Datatype t,MPI_Op op,int root,MPI_Comm comm){Scope scope(Reduce,c,t);return PMPI_Reduce(s,r,c,t,op,root,comm);}
}
