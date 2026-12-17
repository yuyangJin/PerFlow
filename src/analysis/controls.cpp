// Copyright 2026 PerFlow Authors. SPDX-License-Identifier: Apache-2.0
#include <mpi.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
volatile double sink;
__attribute__((noinline)) void compute_kernel(int rounds){
 double a=1.01,b=1.02,c=1.03,d=1.04;
 for(int i=0;i<rounds;++i){a=a*.9999991+.000001;b=b*.9999992+.000002;c=c*.9999993+.000003;d=d*.9999994+.000004;}
 sink=a+b+c+d;
}
__attribute__((noinline)) void memory_kernel(int rounds){
 // 64 MiB per rank, random-order dependent pointer chase, larger than local L3.
 const uint32_t n=1u<<24;std::vector<uint32_t> next(n);
 // An odd-stride permutation covers every element. Stride defeats prefetch.
 for(uint32_t i=0;i<n;++i)next[i]=(i+8191)&(n-1);
 uint32_t index=0;for(int j=0;j<rounds;++j)for(uint32_t i=0;i<n;++i)index=next[index];sink=index;
}
int main(int argc,char** argv){
 MPI_Init(&argc,&argv);int rank;MPI_Comm_rank(MPI_COMM_WORLD,&rank);
 const char* mode=argc>1?argv[1]:"compute";MPI_Barrier(MPI_COMM_WORLD);double start=MPI_Wtime();
 if(!std::strcmp(mode,"memory"))memory_kernel(2);
 else compute_kernel(!std::strcmp(mode,"imbalance")&&rank==0?160000000:40000000);
 MPI_Barrier(MPI_COMM_WORLD);double seconds=MPI_Wtime()-start;
 if(!rank)std::printf("CONTROL %s %.9f\n",mode,seconds);
 MPI_Finalize();
}
