// Execute a predicted compute/MPI recipe, without application numerical work.
// Communication waiting follows the actual MPI dependency/progress behavior.
#include <mpi.h>
#include "time_warmup.h"
#include <time.h>
#include <sched.h>
#include <fstream>
#include <vector>
#include <map>
#include <string>
#include <cstdio>
#include <cstdlib>
double clock_now(){timespec ts{};clock_gettime(CLOCK_MONOTONIC,&ts);return ts.tv_sec+ts.tv_nsec*1e-9;}
struct Event{std::string f;double compute;int bytes,peer,tag,root;unsigned long long request;std::vector<unsigned long long>done;};
int main(int argc,char**argv){
  MPI_Init(&argc,&argv);perflow_warmup_if_enabled();int rank,p;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&p);
  if(argc!=3)MPI_Abort(MPI_COMM_WORLD,2);std::ifstream input(std::string(argv[1])+"/rank_"+std::to_string(rank)+".txt");
  int count;input>>count;if(!input||count<1)MPI_Abort(MPI_COMM_WORLD,3);std::vector<Event>events(count);int maximum=8;
  for(auto&e:events){int n;input>>e.f>>e.compute>>e.bytes>>e.peer>>e.tag>>e.root>>e.request>>n;e.done.resize(n);for(auto&identity:e.done)input>>identity;maximum=std::max(maximum,e.bytes);}
  if(!input)MPI_Abort(MPI_COMM_WORLD,4);
  std::vector<unsigned char>send(maximum,1),recv(maximum);std::map<unsigned long long,MPI_Request>pending;
  std::map<unsigned long long,std::vector<unsigned char>> receive_buffers;
  for(auto&e:events)if(e.f=="Irecv")receive_buffers[e.request].resize(e.bytes);
  double compute=0,mpi=0;std::map<std::string,double>functions;unsigned long long calls=0,bytes=0;
  MPI_Barrier(MPI_COMM_WORLD);double begin=clock_now();
  for(auto&e:events){
    double t=clock_now(),stop=t+e.compute;while(clock_now()<stop){}compute+=clock_now()-t;
    if(e.f=="TAIL")continue;
    t=clock_now();
    if(e.f=="Isend")MPI_Isend(send.data(),e.bytes,MPI_BYTE,e.peer,e.tag,MPI_COMM_WORLD,&pending[e.request]);
    else if(e.f=="Irecv")MPI_Irecv(receive_buffers.at(e.request).data(),e.bytes,MPI_BYTE,e.peer,e.tag,MPI_COMM_WORLD,&pending[e.request]);
    else if(e.f=="Send")MPI_Send(send.data(),e.bytes,MPI_BYTE,e.peer,e.tag,MPI_COMM_WORLD);
    else if(e.f=="Recv")MPI_Recv(recv.data(),e.bytes,MPI_BYTE,e.peer,e.tag,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
    else if(e.f=="Wait"||e.f=="Waitall"){
      std::vector<MPI_Request> requests;for(auto id:e.done){auto it=pending.find(id);if(it==pending.end())MPI_Abort(MPI_COMM_WORLD,5);requests.push_back(it->second);pending.erase(it);}
      MPI_Waitall(requests.size(),requests.data(),MPI_STATUSES_IGNORE);
    }
    else if(e.f=="Allreduce")MPI_Allreduce(send.data(),recv.data(),e.bytes,MPI_UNSIGNED_CHAR,MPI_BOR,MPI_COMM_WORLD);
    else if(e.f=="Bcast")MPI_Bcast(send.data(),e.bytes,MPI_BYTE,e.root,MPI_COMM_WORLD);
    else if(e.f=="Barrier")MPI_Barrier(MPI_COMM_WORLD);
    else if(e.f=="Reduce")MPI_Reduce(send.data(),recv.data(),e.bytes,MPI_UNSIGNED_CHAR,MPI_BOR,e.root,MPI_COMM_WORLD);
    else MPI_Abort(MPI_COMM_WORLD,6);
    double elapsed=clock_now()-t;mpi+=elapsed;functions[e.f]+=elapsed;++calls;if(e.f!="Wait"&&e.f!="Waitall")bytes+=e.bytes;
  }
  double region=clock_now()-begin;if(!pending.empty())MPI_Abort(MPI_COMM_WORLD,7);
  char path[4096],host[MPI_MAX_PROCESSOR_NAME]={};int len;MPI_Get_processor_name(host,&len);cpu_set_t cpus;CPU_ZERO(&cpus);sched_getaffinity(0,sizeof(cpus),&cpus);
  std::snprintf(path,sizeof(path),"%s/rank_%d.json",argv[2],rank);FILE*file=std::fopen(path,"w");if(!file)MPI_Abort(MPI_COMM_WORLD,8);
  std::fprintf(file,"{\"rank\":%d,\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d,\"compute_s\":%.17g,\"mpi_s\":%.17g,\"region_s\":%.17g,\"calls\":%llu,\"bytes\":%llu,\"functions\":{",rank,host,sched_getcpu(),CPU_COUNT(&cpus),compute,mpi,region,calls,bytes);
  bool first=true;for(auto& f:functions){std::fprintf(file,"%s\"%s\":%.17g",first?"":",",f.first.c_str(),f.second);first=false;}std::fprintf(file,"}}\n");std::fclose(file);MPI_Finalize();
}
