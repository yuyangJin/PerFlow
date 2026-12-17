// Source-geometry-driven root collection microbenchmark, no AMSS evolution.
#include <mpi.h>
#include <vector>
#include <fstream>
#include <algorithm>
#include <cstdio>
#include <cstring>
int main(int argc,char**argv){
  MPI_Init(&argc,&argv);int rank,p;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&p);
  if(argc!=2)MPI_Abort(MPI_COMM_WORLD,3);
  std::ifstream input(argv[1]);int declared;input>>declared;if(declared!=p)MPI_Abort(MPI_COMM_WORLD,4);
  std::vector<int>bytes(p);for(int& n:bytes)input>>n;
  std::vector<char>buffer(*std::max_element(bytes.begin(),bytes.end()),1),field(128*128*128*8);std::vector<double>receives(24*p);
  MPI_Barrier(MPI_COMM_WORLD);double begin=MPI_Wtime();
  for(int variable=0;variable<24;++variable){
    if(rank==0){for(int peer=1;peer<p;++peer){double start=MPI_Wtime();MPI_Recv(buffer.data(),bytes[peer],MPI_BYTE,peer,0,MPI_COMM_WORLD,MPI_STATUS_IGNORE);receives[variable*p+peer]=MPI_Wtime()-start;
        std::memcpy(field.data()+((peer*4096)%(field.size()-buffer.size())),buffer.data(),bytes[peer]);}}
    else MPI_Send(buffer.data(),bytes[rank],MPI_BYTE,0,0,MPI_COMM_WORLD);
  }
  double elapsed=MPI_Wtime()-begin;std::vector<double>all(p);MPI_Gather(&elapsed,1,MPI_DOUBLE,all.data(),1,MPI_DOUBLE,0,MPI_COMM_WORLD);
  if(rank==0){std::printf("{\"processes\":%d,\"variables\":24,\"root_elapsed_s\":%.17g,\"messages\":[",p,elapsed);bool first=true;
    for(int variable=0;variable<24;++variable)for(int peer=1;peer<p;++peer){std::printf("%s{\"field\":%d,\"peer\":%d,\"bytes\":%d,\"service_s\":%.17g}",first?"":",",variable,peer,bytes[peer],receives[variable*p+peer]);first=false;}
    std::printf("],\"rank_elapsed_s\":[");for(int i=0;i<p;++i)std::printf("%s%.17g",i?",":"",all[i]);std::printf("]}\n");}
  MPI_Finalize();
}
