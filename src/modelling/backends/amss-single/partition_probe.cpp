// AMSS-specific PMPI observer. Scope: MPI_Init return to MPI_Finalize entry.
// Compile twice: full instruction/request trace; -DAMSS_REFERENCE for an
// independent low-work timing partition. No application source instrumentation.
#include <mpi.h>
#include <linux/perf_event.h>
#include <sys/syscall.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include <sched.h>
#include <time.h>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <map>
#include <vector>
#include <string>
#include <cstring>

namespace {
double now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
struct Event{std::string f;double work=0,wall=0;uint64_t instructions=0,bytes=0,site=0,request=0;int peer=-1,tag=0,root=-1;std::vector<uint64_t> done;};
struct Total{uint64_t calls=0,bytes=0;double wall=0;};
std::vector<Event> events;std::map<std::string,Total> totals;
struct PendingRequest { const MPI_Request* slot; MPI_Fint handle; };
std::map<uint64_t,PendingRequest> pending;uint64_t next_id=0,last_count=0;
int rank=-1,fd=-1;bool active=false,valid=true,counter_valid=false;
double origin=0,last=0,compute=0,observer=0;
uint64_t count(){
  if(fd<0)return 0;
  struct{uint64_t value,enabled,running;} value{};
  if(read(fd,&value,sizeof(value))!=sizeof(value)||value.running!=value.enabled){counter_valid=false;return last_count;}
  return value.value;
}
void init(){
  PMPI_Comm_rank(MPI_COMM_WORLD,&rank);
#ifndef AMSS_REFERENCE
  events.reserve(65536);
  perf_event_attr a{};a.type=PERF_TYPE_HARDWARE;a.size=sizeof(a);a.config=PERF_COUNT_HW_INSTRUCTIONS;
  a.exclude_kernel=1;a.exclude_hv=1;a.read_format=PERF_FORMAT_TOTAL_TIME_ENABLED|PERF_FORMAT_TOTAL_TIME_RUNNING;
  fd=syscall(__NR_perf_event_open,&a,0,-1,-1,0);counter_valid=fd>=0;
  if(fd<0)std::perror("AMSS instruction counter");
#endif
  last_count=count();origin=last=now();active=true;
}
void comm(MPI_Comm c){if(c!=MPI_COMM_WORLD)valid=false;}
struct Scope{
  Event e;bool enabled;double entry=0,start=0;
  Scope(const char* f,void* site,int n=0,MPI_Datatype type=MPI_DATATYPE_NULL):enabled(active){
    if(!enabled)return;
    entry=now();e.work=entry-last;compute+=e.work;e.f=f;e.site=(uint64_t)site;
    auto value=count();e.instructions=value>=last_count?value-last_count:0;
    if(type!=MPI_DATATYPE_NULL){int size=0;PMPI_Type_size(type,&size);e.bytes=uint64_t(n)*size;}
  }
  void begin(){if(enabled)start=now();}
  void end(){
    if(!enabled)return;
    double stop=now();e.wall=stop-start;
    auto& total=totals[e.f];++total.calls;total.bytes+=e.bytes;total.wall+=e.wall;
#ifndef AMSS_REFERENCE
    events.push_back(e);
#endif
    last_count=count();double leave=now();observer+=start-entry+leave-stop;last=leave;enabled=false;
  }
  ~Scope(){end();}
};
// Some MPI implementations reuse a completed eager-send handle before Waitall.
// Match its original request slot; copied requests require an unambiguous handle.
uint64_t identity(const MPI_Request* slot){
  const MPI_Fint handle=PMPI_Request_c2f(*slot);
  uint64_t candidate=0;
  int matches=0;
  for(const auto& item:pending){
    if(item.second.handle!=handle)continue;
    if(item.second.slot==slot)return item.first;
    candidate=item.first;
    ++matches;
  }
  if(matches==1)return candidate;
  valid=false;
  return 0;
}
void completed(uint64_t id){if(!pending.erase(id))valid=false;}
void output(){
  double finish=now();auto value=count();Event tail;tail.f="TAIL";tail.work=finish-last;tail.instructions=value>=last_count?value-last_count:0;
  compute+=tail.work;active=false;
#ifndef AMSS_REFERENCE
  events.push_back(tail);
#endif
  if(!pending.empty())valid=false;
  const char* dir=std::getenv("PERFLOW_OUTPUT_DIR");if(!dir)dir=".";
  char path[4096],host[MPI_MAX_PROCESSOR_NAME]{};int length=0;PMPI_Get_processor_name(host,&length);
  std::snprintf(path,sizeof(path),"%s/rank_%d.json",dir,rank);FILE* f=std::fopen(path,"w");
  if(!f){std::perror("AMSS probe output");PMPI_Abort(MPI_COMM_WORLD,7);}
  double mpi=0;for(auto& t:totals)mpi+=t.second.wall;
  cpu_set_t affinity;CPU_ZERO(&affinity);sched_getaffinity(0,sizeof(affinity),&affinity);
  std::fprintf(f,"{\"scope\":\"init_return_to_finalize_entry\",\"rank\":%d,\"valid\":%s,\"counter_valid\":%s,\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d,\"region_s\":%.17g,\"compute_s\":%.17g,\"mpi_s\":%.17g,\"observer_s\":%.17g,\"functions\":[",rank,valid?"true":"false",counter_valid?"true":"false",host,sched_getcpu(),CPU_COUNT(&affinity),finish-origin,compute,mpi,observer);
  bool first=true;for(auto& t:totals){std::fprintf(f,"%s{\"function\":\"%s\",\"calls\":%llu,\"bytes\":%llu,\"wall_s\":%.17g}",first?"":",",t.first.c_str(),(unsigned long long)t.second.calls,(unsigned long long)t.second.bytes,t.second.wall);first=false;}
  std::fprintf(f,"],\"events\":[");
  for(size_t i=0;i<events.size();++i){auto& e=events[i];std::fprintf(f,"%s{\"function\":\"%s\",\"event\":%zu,\"compute_s\":%.17g,\"instructions\":%llu,\"wall_s\":%.17g,\"bytes\":%llu,\"site\":%llu,\"peer\":%d,\"tag\":%d,\"root\":%d,\"request\":%llu,\"completed\":[",i?",":"",e.f.c_str(),i,e.work,(unsigned long long)e.instructions,e.wall,(unsigned long long)e.bytes,(unsigned long long)e.site,e.peer,e.tag,e.root,(unsigned long long)e.request);
    for(size_t j=0;j<e.done.size();++j)std::fprintf(f,"%s%llu",j?",":"",(unsigned long long)e.done[j]);std::fprintf(f,"]}");}
  std::fprintf(f,"]}\n");std::fclose(f);if(fd>=0)close(fd);
}
}
#define S(f) Scope s(f,__builtin_return_address(0))
#define D(f,n,t) Scope s(f,__builtin_return_address(0),n,t)
extern "C" {
int MPI_Init(int* a,char*** b){int rc=PMPI_Init(a,b);if(rc==MPI_SUCCESS)init();return rc;}
int MPI_Init_thread(int* a,char*** b,int r,int* p){int rc=PMPI_Init_thread(a,b,r,p);if(rc==MPI_SUCCESS)init();return rc;}
int MPI_Finalize(){output();return PMPI_Finalize();}
int MPI_Comm_split(MPI_Comm c,int color,int key,MPI_Comm* n){valid=false;return PMPI_Comm_split(c,color,key,n);}
int MPI_Isend(const void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Request* r){D("Isend",n,t);comm(c);s.e.peer=p;s.e.tag=tag;s.begin();int rc=PMPI_Isend(b,n,t,p,tag,c,r);s.end();
#ifndef AMSS_REFERENCE
  if(*r!=MPI_REQUEST_NULL){auto id=++next_id;pending[id]={r,PMPI_Request_c2f(*r)};events.back().request=id;}else valid=false;
#endif
  // Request bookkeeping is observer work, not the application's next gap.
  double leave=now();observer+=leave-last;last_count=count();last=leave;return rc;}
int MPI_Irecv(void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Request* r){D("Irecv",n,t);comm(c);if(p<0)valid=false;s.e.peer=p;s.e.tag=tag;s.begin();int rc=PMPI_Irecv(b,n,t,p,tag,c,r);s.end();
#ifndef AMSS_REFERENCE
  if(*r!=MPI_REQUEST_NULL){auto id=++next_id;pending[id]={r,PMPI_Request_c2f(*r)};events.back().request=id;}else valid=false;
#endif
  double leave=now();observer+=leave-last;last_count=count();last=leave;return rc;}
int MPI_Waitall(int n,MPI_Request r[],MPI_Status st[]){S("Waitall");
#ifndef AMSS_REFERENCE
  for(int i=0;i<n;++i)if(r[i]!=MPI_REQUEST_NULL)s.e.done.push_back(identity(&r[i]));
#endif
  s.begin();int rc=PMPI_Waitall(n,r,st);s.end();
#ifndef AMSS_REFERENCE
  for(auto id:events.back().done)completed(id);
#endif
  double leave=now();observer+=leave-last;last_count=count();last=leave;return rc;}
int MPI_Send(const void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c){D("Send",n,t);comm(c);s.e.peer=p;s.e.tag=tag;s.begin();return PMPI_Send(b,n,t,p,tag,c);}
int MPI_Recv(void* b,int n,MPI_Datatype t,int p,int tag,MPI_Comm c,MPI_Status* st){D("Recv",n,t);comm(c);if(p<0||tag<0)valid=false;s.e.peer=p;s.e.tag=tag;s.begin();return PMPI_Recv(b,n,t,p,tag,c,st);}
int MPI_Allreduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,MPI_Comm c){D("Allreduce",n,t);comm(c);s.begin();return PMPI_Allreduce(a,b,n,t,op,c);}
int MPI_Bcast(void* b,int n,MPI_Datatype t,int root,MPI_Comm c){D("Bcast",n,t);comm(c);s.e.root=root;s.begin();return PMPI_Bcast(b,n,t,root,c);}
int MPI_Barrier(MPI_Comm c){S("Barrier");comm(c);s.begin();return PMPI_Barrier(c);}
}
