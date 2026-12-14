// Independent MPI progress calibration. No application times or sampler.
#include <mpi.h>
#include <sched.h>
#include <time.h>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

static double now() {
  timespec t{}; clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec + t.tv_nsec * 1e-9;
}

int main(int argc, char** argv) {
  MPI_Init(&argc, &argv);
  int rank=0, size=0; MPI_Comm_rank(MPI_COMM_WORLD,&rank); MPI_Comm_size(MPI_COMM_WORLD,&size);
  int side=std::lround(std::cbrt(size));
  if(side*side*side!=size) MPI_Abort(MPI_COMM_WORLD,2);
  char host[MPI_MAX_PROCESSOR_NAME]{}; int length=0; MPI_Get_processor_name(host,&length);
  std::vector<char> hosts(size*MPI_MAX_PROCESSOR_NAME);
  MPI_Allgather(host,MPI_MAX_PROCESSOR_NAME,MPI_CHAR,hosts.data(),MPI_MAX_PROCESSOR_NAME,MPI_CHAR,MPI_COMM_WORLD);
  for(int r=0;r<size;++r) if(std::strcmp(host,hosts.data()+r*MPI_MAX_PROCESSOR_NAME)) MPI_Abort(MPI_COMM_WORLD,4);
  int cpu=sched_getcpu(); std::vector<int> cpus(size);
  MPI_Allgather(&cpu,1,MPI_INT,cpus.data(),1,MPI_INT,MPI_COMM_WORLD);
  for(int r=0;r<size;++r) for(int q=0;q<r;++q) if(cpus[r]==cpus[q]) MPI_Abort(MPI_COMM_WORLD,5);
  if(rank==0) {
    std::printf("{\"kind\":\"header\",\"host\":\"%s\",\"processes\":%d,\"rank_cpus\":[",host,size);
    for(int r=0;r<size;++r) std::printf("%s%d",r?",":"",cpus[r]);
    std::printf("]}\n");
  }
  int x=rank%side,y=rank/side%side,z=rank/(side*side);
  for(const std::string pattern:{"full26","face6","directed26"}) {
    std::vector<int> incoming,outgoing;
    for(int dz=-1;dz<=1;++dz) for(int dy=-1;dy<=1;++dy) for(int dx=-1;dx<=1;++dx) {
      int a=x+dx,b=y+dy,c=z+dz;
      if(!(dx||dy||dz)||a<0||a>=side||b<0||b>=side||c<0||c>=side) continue;
      if(pattern=="face6" && std::abs(dx)+std::abs(dy)+std::abs(dz)!=1) continue;
      int peer=a+side*b+side*side*c;
      if(pattern!="directed26" || peer<rank) outgoing.push_back(peer);
      if(pattern!="directed26" || peer>rank) incoming.push_back(peer);
    }
    for(int bytes:{24,48,744,1488,21600,23064,46128,65536}) for(int mode:{0,1}) for(int rep=1;rep<=3;++rep) {
      std::vector<unsigned char> send(outgoing.size()*bytes,rank%251),receive(incoming.size()*bytes,255);
      std::vector<MPI_Request> recv_requests(incoming.size()),send_requests(outgoing.size());
      MPI_Barrier(MPI_COMM_WORLD);
      for(size_t i=0;i<incoming.size();++i)
        MPI_Irecv(receive.data()+i*bytes,bytes,MPI_BYTE,incoming[i],91,MPI_COMM_WORLD,&recv_requests[i]);
      MPI_Barrier(MPI_COMM_WORLD);
      double begin=now(), delay=.003+(mode?.008*(rank%4):0);
      while(now()-begin<delay) asm volatile("" ::: "memory");
      double times[5]; times[0]=now();
      for(size_t i=0;i<outgoing.size();++i)
        MPI_Isend(send.data()+i*bytes,bytes,MPI_BYTE,outgoing[i],91,MPI_COMM_WORLD,&send_requests[i]);
      times[1]=now(); MPI_Waitall(send_requests.size(),send_requests.data(),MPI_STATUSES_IGNORE); times[2]=now();
      times[3]=now(); MPI_Waitall(recv_requests.size(),recv_requests.data(),MPI_STATUSES_IGNORE); times[4]=now();
      for(size_t i=0;i<incoming.size();++i) for(int j=0;j<bytes;++j)
        if(receive[i*bytes+j]!=incoming[i]%251) MPI_Abort(MPI_COMM_WORLD,3);
      std::vector<double> gathered(size*5);
      MPI_Gather(times,5,MPI_DOUBLE,gathered.data(),5,MPI_DOUBLE,0,MPI_COMM_WORLD);
      if(rank==0) for(int r=0;r<size;++r)
        std::printf("{\"kind\":\"measurement\",\"pattern\":\"%s\",\"bytes\":%d,\"mode\":%d,\"repetition\":%d,\"rank\":%d,"
          "\"send_entry\":%.9f,\"post_end\":%.9f,\"send_wait_end\":%.9f,\"receive_wait_entry\":%.9f,\"receive_wait_end\":%.9f}\n",
          pattern.c_str(),bytes,mode,rep,r,gathered[5*r],gathered[5*r+1],gathered[5*r+2],gathered[5*r+3],gathered[5*r+4]);
    }
  }
  MPI_Finalize();
  return 0;
}
