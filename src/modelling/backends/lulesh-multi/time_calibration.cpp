// Independent service costs under the actual four-node placement.
#include <mpi.h>
#include <algorithm>
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cstring>
double median(std::vector<double> a){std::sort(a.begin(),a.end());return a[a.size()/2];}
int main(int argc,char**argv){
  MPI_Init(&argc,&argv);int rank,p;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&p);
  char hostname[MPI_MAX_PROCESSOR_NAME]={};int length;MPI_Get_processor_name(hostname,&length);
  std::vector<char> hosts(p*MPI_MAX_PROCESSOR_NAME);MPI_Allgather(hostname,MPI_MAX_PROCESSOR_NAME,MPI_CHAR,hosts.data(),MPI_MAX_PROCESSOR_NAME,MPI_CHAR,MPI_COMM_WORLD);
  if(rank==0)std::printf("{\"processes\":%d,\"pairs\":[",p);bool first=true;
  for(int distance:{1,4,128})for(int bytes:{8,64,512,4096,32768,262144,2097152}){
    int base=rank/(2*distance)*(2*distance);int peer=rank-base<distance?rank+distance:rank-distance;
    bool paired=peer<p,leader=rank<peer;std::vector<char>b(bytes,1);std::vector<double> samples;
    for(int i=0;i<40;++i){MPI_Barrier(MPI_COMM_WORLD);double t=MPI_Wtime();
      if(paired){if(leader){MPI_Send(b.data(),bytes,MPI_BYTE,peer,17,MPI_COMM_WORLD);MPI_Recv(b.data(),bytes,MPI_BYTE,peer,17,MPI_COMM_WORLD,MPI_STATUS_IGNORE);}
        else{MPI_Recv(b.data(),bytes,MPI_BYTE,peer,17,MPI_COMM_WORLD,MPI_STATUS_IGNORE);MPI_Send(b.data(),bytes,MPI_BYTE,peer,17,MPI_COMM_WORLD);}}
      if(i>=8)samples.push_back((MPI_Wtime()-t)/2);}
    double value=paired&&leader?median(samples):0;std::vector<double>all(p);MPI_Gather(&value,1,MPI_DOUBLE,all.data(),1,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0){std::vector<double> keep;for(double v:all)if(v>0)keep.push_back(v);
      std::printf("%s{\"rank_distance\":%d,\"cross_node\":%s,\"bytes\":%d,\"one_way_s\":%.17g}",first?"":",",distance,std::strcmp(hosts.data(),hosts.data()+distance*MPI_MAX_PROCESSOR_NAME)?"true":"false",bytes,median(keep));first=false;}
  }
  if(rank==0)std::printf("],\"collectives\":[");first=true;
  for(int bytes:{4,8,48,96,192,384})for(int kind=0;kind<4;++kind){
    std::vector<unsigned char>a(bytes,1),b(bytes);std::vector<double>samples;
    for(int i=0;i<72;++i){MPI_Barrier(MPI_COMM_WORLD);double start=MPI_Wtime();
      if(kind==0)MPI_Allreduce(a.data(),b.data(),bytes,MPI_UNSIGNED_CHAR,MPI_BOR,MPI_COMM_WORLD);
      if(kind==1)MPI_Bcast(a.data(),bytes,MPI_BYTE,0,MPI_COMM_WORLD);
      if(kind==2)MPI_Reduce(a.data(),b.data(),bytes,MPI_UNSIGNED_CHAR,MPI_BOR,0,MPI_COMM_WORLD);
      if(kind==3)MPI_Barrier(MPI_COMM_WORLD);
      if(i>=8)samples.push_back(MPI_Wtime()-start);}
    double local=median(samples);std::vector<double>all(p);MPI_Gather(&local,1,MPI_DOUBLE,all.data(),1,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0){const char*names[]={"Allreduce","Bcast","Reduce","Barrier"};std::printf("%s{\"function\":\"%s\",\"bytes\":%d,\"service_s\":%.17g}",first?"":",",names[kind],kind==3?0:bytes,median(all));first=false;}
  }
  if(rank==0)std::printf("]}\n");MPI_Finalize();
}
