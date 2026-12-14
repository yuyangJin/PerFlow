#include <mpi.h>
#include <cstdio>
#include <cstring>
static volatile double sink;
__attribute__((noinline)) void work(long n) {
  volatile double x=0.2;
  for(long i=0;i<n;++i) x=x*0.9999999+0.0000003;
  sink=x;
}
int main(int argc,char** argv) {
  MPI_Init(&argc,&argv);
  const char* mode=argc>1?argv[1]:"two";
  int rank;MPI_Comm_rank(MPI_COMM_WORLD,&rank);
  int value=rank,total=0;
  work(10000000);
  MPI_Allreduce(&value,&total,1,MPI_INT,MPI_SUM,MPI_COMM_WORLD);
  bool marked=std::strcmp(mode,"none")!=0;
  double start=marked?MPI_Wtime():0;
  work(1000000);
  MPI_Allreduce(&value,&total,1,MPI_INT,MPI_SUM,MPI_COMM_WORLD);
  double end=0;
  if(std::strcmp(mode,"two")==0 || std::strcmp(mode,"three")==0) end=MPI_Wtime();
  work(10000000);
  MPI_Allreduce(&value,&total,1,MPI_INT,MPI_SUM,MPI_COMM_WORLD);
  if(std::strcmp(mode,"three")==0) MPI_Wtime();
  if(rank==0) std::printf("REGION_ELAPSED=%.9f MODE=%s\n",end-start,mode);
  MPI_Finalize();
}
