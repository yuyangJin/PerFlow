#include <mpi.h>
#include <sched.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <string>
#include <vector>
int main(int argc,char** argv){
  MPI_Init(&argc,&argv);int rank,size;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  char host[MPI_MAX_PROCESSOR_NAME]{};int length;MPI_Get_processor_name(host,&length);
  cpu_set_t cpus;CPU_ZERO(&cpus);sched_getaffinity(0,sizeof(cpus),&cpus);int info[2]={sched_getcpu(),CPU_COUNT(&cpus)};
  std::vector<char> names(size*MPI_MAX_PROCESSOR_NAME);std::vector<int> placement(size*2);
  MPI_Gather(host,MPI_MAX_PROCESSOR_NAME,MPI_CHAR,names.data(),MPI_MAX_PROCESSOR_NAME,MPI_CHAR,0,MPI_COMM_WORLD);
  MPI_Gather(info,2,MPI_INT,placement.data(),2,MPI_INT,0,MPI_COMM_WORLD);
  std::vector<unsigned char> send(1024*1024,rank),recv(send.size());int previous=(rank+size-1)%size,next=(rank+1)%size;
  MPI_Sendrecv(send.data(),send.size(),MPI_BYTE,next,7,recv.data(),recv.size(),MPI_BYTE,previous,7,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
  int valid=info[1]==1;for(size_t i=0;i<recv.size();++i)valid=valid&&(recv[i]==previous);
  int good;MPI_Allreduce(&valid,&good,1,MPI_INT,MPI_MIN,MPI_COMM_WORLD);
  if(rank==0){std::set<std::string> hosts;std::set<std::pair<std::string,int>> cores;
    for(int r=0;r<size;++r){std::string h(names.data()+r*MPI_MAX_PROCESSOR_NAME);hosts.insert(h);cores.emplace(h,placement[2*r]);}
    good=good&&hosts.size()==4&&cores.size()==size;
    std::printf("{\"passed\":%s,\"nodes\":%zu,\"processes\":%d,\"ring_payload_bytes\":1048576,\"ranks\":[",good?"true":"false",hosts.size(),size);
    for(int r=0;r<size;++r)std::printf("%s{\"rank\":%d,\"host\":\"%s\",\"cpu\":%d,\"affinity_count\":%d}",r?",":"",r,names.data()+r*MPI_MAX_PROCESSOR_NAME,placement[2*r],placement[2*r+1]);
    std::printf("]}\n");}
  MPI_Bcast(&good,1,MPI_INT,0,MPI_COMM_WORLD);MPI_Finalize();return good?0:1;
}
