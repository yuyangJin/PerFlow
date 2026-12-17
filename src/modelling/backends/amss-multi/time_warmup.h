#pragma once
#include <mpi.h>
#include <vector>
#include <cstdlib>
inline void perflow_warmup_if_enabled(){
  const char* enabled=std::getenv("PERFLOW_MPI_ENDPOINT_WARMUP");if(!enabled||enabled[0]!='1')return;
  int p;PMPI_Comm_size(MPI_COMM_WORLD,&p);std::vector<unsigned char>send(p*8,1),recv(p*8);
  for(int i=0;i<3;++i){PMPI_Alltoall(send.data(),8,MPI_BYTE,recv.data(),8,MPI_BYTE,MPI_COMM_WORLD);PMPI_Barrier(MPI_COMM_WORLD);}
}
