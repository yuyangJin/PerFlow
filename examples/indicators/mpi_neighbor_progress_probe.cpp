// Independent full-duplex neighbor exchange; no application timing is used.
#include <mpi.h>
#include <sched.h>
#include <time.h>
#include <cmath>
#include <cstdio>
#include <vector>
static double now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
int main(int argc,char**argv) {
  MPI_Init(&argc,&argv);int rank=0,size=0;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  int side=std::lround(std::cbrt(size));if(side*side*side!=size)MPI_Abort(MPI_COMM_WORLD,2);
  int x=rank%side,y=rank/side%side,z=rank/(side*side);std::vector<int> peers;
  for(int dz=-1;dz<=1;++dz)for(int dy=-1;dy<=1;++dy)for(int dx=-1;dx<=1;++dx){
    int a=x+dx,b=y+dy,c=z+dz;
    if((dx||dy||dz)&&a>=0&&a<side&&b>=0&&b<side&&c>=0&&c<side)peers.push_back(a+side*b+side*side*c);
  }
  char host[MPI_MAX_PROCESSOR_NAME];int length;MPI_Get_processor_name(host,&length);
  if(rank==0)std::printf("{\"kind\":\"header\",\"host\":\"%s\",\"processes\":%d}\n",host,size);
  for(int bytes:{24,744,23064,46128,65536})for(int mode:{0,1})for(int rep=1;rep<=3;++rep){
    std::vector<unsigned char> send(peers.size()*bytes,rank%251),receive(peers.size()*bytes);
    std::vector<MPI_Request> incoming(peers.size()),outgoing(peers.size());
    MPI_Barrier(MPI_COMM_WORLD);
    for(size_t i=0;i<peers.size();++i)MPI_Irecv(receive.data()+i*bytes,bytes,MPI_BYTE,peers[i],71,MPI_COMM_WORLD,&incoming[i]);
    MPI_Barrier(MPI_COMM_WORLD);
    double begin=now();double delay=.003+(mode?.008*(rank%4):0);
    while(now()-begin<delay)asm volatile("" ::: "memory");
    double times[5];times[0]=now();
    for(size_t i=0;i<peers.size();++i)MPI_Isend(send.data()+i*bytes,bytes,MPI_BYTE,peers[i],71,MPI_COMM_WORLD,&outgoing[i]);
    times[1]=now();MPI_Waitall(outgoing.size(),outgoing.data(),MPI_STATUSES_IGNORE);times[2]=now();
    times[3]=now();MPI_Waitall(incoming.size(),incoming.data(),MPI_STATUSES_IGNORE);times[4]=now();
    for(size_t i=0;i<peers.size();++i)for(int j=0;j<bytes;++j)if(receive[i*bytes+j]!=peers[i]%251)MPI_Abort(MPI_COMM_WORLD,3);
    std::vector<double> gathered(size*5);MPI_Gather(times,5,MPI_DOUBLE,gathered.data(),5,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0)for(int r=0;r<size;++r)std::printf("{\"kind\":\"measurement\",\"bytes\":%d,\"mode\":%d,\"repetition\":%d,\"rank\":%d,"
        "\"send_entry\":%.9f,\"post_end\":%.9f,\"send_wait_end\":%.9f,\"receive_wait_entry\":%.9f,\"receive_wait_end\":%.9f}\n",
        bytes,mode,rep,r,gathered[5*r],gathered[5*r+1],gathered[5*r+2],gathered[5*r+3],gathered[5*r+4]);
  }
  MPI_Finalize();return 0;
}
