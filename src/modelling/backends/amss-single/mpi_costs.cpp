// Independent same-NUMA MPI service calibration, not application-time fitting.
#include <mpi.h>
#include <algorithm>
#include <vector>
#include <cstdio>
#include <cstdlib>
int main(int argc,char** argv){
  MPI_Init(&argc,&argv);int rank,size;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  if(size!=8)MPI_Abort(MPI_COMM_WORLD,2);
  if(rank==0)std::printf("{\"processes\":8,\"placement\":\"single_node_same_NUMA\",\"repetitions\":64,\"costs\":[");
  for(int a=1;a<argc;++a){int n=std::atoi(argv[a]);std::vector<char> b(std::max(n,1));std::vector<double> times;
    for(int i=0;i<72;++i){MPI_Barrier(MPI_COMM_WORLD);double t=MPI_Wtime();
      if(rank==0){MPI_Send(b.data(),n,MPI_BYTE,1,13,MPI_COMM_WORLD);MPI_Recv(b.data(),n,MPI_BYTE,1,13,MPI_COMM_WORLD,MPI_STATUS_IGNORE);}
      if(rank==1){MPI_Recv(b.data(),n,MPI_BYTE,0,13,MPI_COMM_WORLD,MPI_STATUS_IGNORE);MPI_Send(b.data(),n,MPI_BYTE,0,13,MPI_COMM_WORLD);}
      double elapsed=(MPI_Wtime()-t)/2;if(rank==0&&i>=8)times.push_back(elapsed);}
    if(rank==0){std::sort(times.begin(),times.end());std::printf("%s{\"bytes\":%d,\"one_way_s\":%.17g}",a==1?"":",",n,times[times.size()/2]);}
  }
  if(rank==0)std::printf("],\"collectives\":[");
  const int counts[]={1,6,12,24,48};bool first=true;
  for(int n:counts)for(int kind=0;kind<2;++kind){std::vector<double> b(n,1),out(n);std::vector<double> times;
    for(int i=0;i<72;++i){MPI_Barrier(MPI_COMM_WORLD);double t=MPI_Wtime();
      if(kind==0)MPI_Allreduce(b.data(),out.data(),n,MPI_DOUBLE,MPI_SUM,MPI_COMM_WORLD);
      else MPI_Bcast(b.data(),n,MPI_DOUBLE,0,MPI_COMM_WORLD);
      double elapsed=MPI_Wtime()-t;if(i>=8)times.push_back(elapsed);}
    double local;std::sort(times.begin(),times.end());local=times[times.size()/2];double maximum;MPI_Reduce(&local,&maximum,1,MPI_DOUBLE,MPI_MAX,0,MPI_COMM_WORLD);
    if(rank==0){std::printf("%s{\"function\":\"%s\",\"bytes\":%d,\"service_s\":%.17g}",first?"":",",kind==0?"Allreduce":"Bcast",n*8,maximum);first=false;}
  }
  if(rank==0)std::printf("]}\n");MPI_Finalize();
}
