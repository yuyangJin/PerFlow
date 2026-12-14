// Unprofiled service/progress probe; application sources are never modified.
#include <mpi.h>
#include <sched.h>
#include <time.h>
#include <cstdio>
#include <vector>

static double now() {
  timespec t{}; clock_gettime(CLOCK_MONOTONIC,&t);
  return t.tv_sec+t.tv_nsec*1e-9;
}

int main(int argc,char** argv) {
  MPI_Init(&argc,&argv);
  int rank=0,size=0;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  if(size!=2)MPI_Abort(MPI_COMM_WORLD,2);
  char host[MPI_MAX_PROCESSOR_NAME];int length=0;MPI_Get_processor_name(host,&length);
  int cpu=sched_getcpu(),cpus[2];MPI_Gather(&cpu,1,MPI_INT,cpus,1,MPI_INT,0,MPI_COMM_WORLD);
  if(rank==0)std::printf("{\"kind\":\"placement\",\"host\":\"%s\",\"cpu\":[%d,%d]}\n",host,cpus[0],cpus[1]);
  for(int bytes:{8,64,512,4096,8192,16384,32768,65536})for(double delay:{0.0,0.05})for(int rep=1;rep<=3;++rep) {
    std::vector<unsigned char> buffer(bytes,rank==1?42:0);MPI_Request request;double record[5]={};int ready=1;
    MPI_Barrier(MPI_COMM_WORLD);
    if(rank==0) {
      MPI_Irecv(buffer.data(),bytes,MPI_BYTE,1,31,MPI_COMM_WORLD,&request);
      MPI_Send(&ready,1,MPI_INT,1,32,MPI_COMM_WORLD);
      const double begin=now();while(now()-begin<delay)asm volatile("" ::: "memory");
      record[0]=now();record[1]=record[0]-begin;
      MPI_Wait(&request,MPI_STATUS_IGNORE);
      for(unsigned char value:buffer)if(value!=42)MPI_Abort(MPI_COMM_WORLD,3);
    } else {
      MPI_Recv(&ready,1,MPI_INT,0,32,MPI_COMM_WORLD,MPI_STATUS_IGNORE);
      const double begin=now();MPI_Isend(buffer.data(),bytes,MPI_BYTE,0,31,MPI_COMM_WORLD,&request);
      const double posted=now();MPI_Wait(&request,MPI_STATUS_IGNORE);const double end=now();
      record[2]=posted-begin;record[3]=end-posted;record[4]=end;
    }
    double records[10];MPI_Gather(record,5,MPI_DOUBLE,records,5,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0)std::printf("{\"kind\":\"measurement\",\"bytes\":%d,\"delay_s\":%.3f,\"repetition\":%d,"
        "\"receiver_busy_s\":%.9f,\"sender_post_s\":%.9f,\"sender_wait_s\":%.9f,"
        "\"completion_before_receive_wait_s\":%.9f}\n",bytes,delay,rep,records[1],records[7],records[8],records[0]-records[9]);
  }
  MPI_Finalize();return 0;
}
