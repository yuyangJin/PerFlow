// Intrinsic service after the last arrival, not whole-call waiting time.
#include <mpi.h>
#include <time.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>
static double now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
int main(int argc,char**argv){
  MPI_Init(&argc,&argv);int rank,size;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  int repetition=argc>1?std::atoi(argv[1]):1;constexpr int count=101;
  char host[MPI_MAX_PROCESSOR_NAME];int length;MPI_Get_processor_name(host,&length);
  if(rank==0)std::printf("{\"kind\":\"header\",\"host\":\"%s\",\"processes\":%d}\n",host,size);
  for(int pattern=0;pattern<3;++pattern){
    std::vector<double> times(count*2),all(size*count*2);
    for(int step=0;step<count;++step){
      double input=rank+.5+step*.000001,output=0;
      MPI_Barrier(MPI_COMM_WORLD);
      if((pattern==1&&rank==0)||(pattern==2&&rank==size-1)){
        double begin=now();while(now()-begin<.001)asm volatile("" ::: "memory");
      }
      times[step*2]=now();MPI_Allreduce(&input,&output,1,MPI_DOUBLE,MPI_MIN,MPI_COMM_WORLD);times[step*2+1]=now();
      if(std::fabs(output-(.5+step*.000001))>1e-12)MPI_Abort(MPI_COMM_WORLD,3);
    }
    MPI_Gather(times.data(),count*2,MPI_DOUBLE,all.data(),count*2,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0)for(int r=0;r<size;++r)for(int step=0;step<count;++step)std::printf(
        "{\"kind\":\"measurement\",\"pattern\":%d,\"repetition\":%d,\"rank\":%d,\"step\":%d,\"start\":%.9f,\"end\":%.9f}\n",
        pattern,repetition,r,step,all[r*count*2+step*2],all[r*count*2+step*2+1]);
  }
  MPI_Finalize();return 0;
}
