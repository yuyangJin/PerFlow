// Measure actual nonblocking progress and batched same-node traffic.
// No application times or holdout data are inputs.
#include <mpi.h>
#include <algorithm>
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <time.h>
double clock_now(){timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9;}
void work(double seconds){double stop=clock_now()+seconds;while(clock_now()<stop){} }
double median(std::vector<double> values){std::sort(values.begin(),values.end());return values[values.size()/2];}
int main(int argc,char** argv){
  MPI_Init(&argc,&argv);int rank,size;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  if(size!=8)MPI_Abort(MPI_COMM_WORLD,2);
  if(rank==0)std::printf("{\"processes\":8,\"delay_s\":0.02,\"batch_peers\":7,\"sizes\":[");
  for(int arg=1;arg<argc;++arg){int bytes=std::atoi(argv[arg]);std::vector<char> send(bytes*8,1),recv(bytes*8,0);
    std::vector<double> delayed_recv,delayed_wait,post_send,post_recv,batch_wait,batch_total;
    for(int mode=0;mode<2;++mode)for(int i=0;i<6;++i){MPI_Barrier(MPI_COMM_WORLD);MPI_Request request;
      if(rank==1){if(mode)MPI_Irecv(recv.data(),bytes,MPI_BYTE,0,7,MPI_COMM_WORLD,&request);work(.02);
        if(mode)MPI_Wait(&request,MPI_STATUS_IGNORE);else MPI_Recv(recv.data(),bytes,MPI_BYTE,0,7,MPI_COMM_WORLD,MPI_STATUS_IGNORE);}
      if(rank==0){double t=clock_now();
        if(mode){MPI_Isend(send.data(),bytes,MPI_BYTE,1,7,MPI_COMM_WORLD,&request);MPI_Wait(&request,MPI_STATUS_IGNORE);}
        else MPI_Send(send.data(),bytes,MPI_BYTE,1,7,MPI_COMM_WORLD);
        (mode?delayed_wait:delayed_recv).push_back(clock_now()-t);}
    }
    // Warmup plus 64 independent batches, all seven peers concurrently.
    for(int i=0;i<72;++i){MPI_Barrier(MPI_COMM_WORLD);MPI_Request requests[14];int count=0;double start=clock_now(),s=0,r=0;
      for(int peer=0;peer<8;++peer)if(peer!=rank){double t=clock_now();MPI_Irecv(recv.data()+peer*bytes,bytes,MPI_BYTE,peer,9,MPI_COMM_WORLD,&requests[count++]);r+=clock_now()-t;}
      for(int peer=0;peer<8;++peer)if(peer!=rank){double t=clock_now();MPI_Isend(send.data()+peer*bytes,bytes,MPI_BYTE,peer,9,MPI_COMM_WORLD,&requests[count++]);s+=clock_now()-t;}
      double t=clock_now();MPI_Waitall(count,requests,MPI_STATUSES_IGNORE);double wait=clock_now()-t,total=clock_now()-start;
      if(i>=8){post_send.push_back(s/7);post_recv.push_back(r/7);batch_wait.push_back(wait);batch_total.push_back(total);}
    }
    // Determine finite buffering credits: blocking Send may return without a
    // matching Recv, but an arbitrarily long send stream cannot do so.
    const int burst=192;int first_blocked=burst;
    MPI_Barrier(MPI_COMM_WORLD);
    if(rank==0){work(.02);for(int peer=1;peer<8;++peer)for(int i=0;i<burst;++i)MPI_Recv(recv.data(),bytes,MPI_BYTE,peer,11,MPI_COMM_WORLD,MPI_STATUS_IGNORE);}
    else for(int i=0;i<burst;++i){double t=clock_now();MPI_Send(send.data(),bytes,MPI_BYTE,0,11,MPI_COMM_WORLD);if(clock_now()-t>.01&&first_blocked==burst)first_blocked=i;}
    int credits[8]{};MPI_Gather(&first_blocked,1,MPI_INT,credits,1,MPI_INT,0,MPI_COMM_WORLD);
    double local[4]={median(post_send),median(post_recv),median(batch_wait),median(batch_total)},all[32]{};
    MPI_Gather(local,4,MPI_DOUBLE,all,4,MPI_DOUBLE,0,MPI_COMM_WORLD);
    if(rank==0){std::printf("%s{\"bytes\":%d,\"blocking_send_delayed_receive_s\":%.17g,\"nonblocking_send_delayed_wait_s\":%.17g,\"rank_costs\":[",arg==1?"":",",bytes,median(delayed_recv),median(delayed_wait));
      for(int r=0;r<8;++r)std::printf("%s{\"rank\":%d,\"isend_s\":%.17g,\"irecv_s\":%.17g,\"waitall_s\":%.17g,\"batch_s\":%.17g}",r?",":"",r,all[4*r],all[4*r+1],all[4*r+2],all[4*r+3]);
      std::printf("],\"burst_messages\":%d,\"blocking_send_credits\":[",burst);for(int r=0;r<8;++r)std::printf("%s%d",r?",":"",credits[r]);std::printf("]}");}
  }
  if(rank==0)std::printf("]}\n");MPI_Finalize();
}
