// Self messages isolate sampler request bookkeeping from legitimate peer waits.
#include <mpi.h>
#include <cstdio>
int main(int argc,char** argv){
  MPI_Init(&argc,&argv);int rank=0;MPI_Comm_rank(MPI_COMM_WORLD,&rank);
  int sent=73,received=0;MPI_Request requests[2];
  double start=MPI_Wtime();
  MPI_Irecv(&received,1,MPI_INT,rank,51,MPI_COMM_WORLD,&requests[0]);
  MPI_Isend(&sent,1,MPI_INT,rank,51,MPI_COMM_WORLD,&requests[1]);
  MPI_Waitall(2,requests,MPI_STATUSES_IGNORE);
  double elapsed=MPI_Wtime()-start;
  if(received!=sent)MPI_Abort(MPI_COMM_WORLD,3);
  std::printf("NATIVE_WINDOW=%.9f\n",elapsed);
  MPI_Finalize();return 0;
}
