#include <mpi.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
static volatile double sink;
__attribute__((noinline)) double phase_a(long n) {
    volatile double x=0.1;
    for(long i=0;i<n;++i) x=x*0.9999999+0.0000003;
    return x;
}
__attribute__((noinline)) double phase_b(long n) {
    volatile double a=0.3,b=0.7;
    for(long i=0;i<n;++i) { a=a*0.9999997+b*0.0000001; b=b*0.9999999+0.0000002; }
    return a+b;
}
__attribute__((noinline)) double scaling_penalty(long n) {
    volatile double x=0.2;
    for(long i=0;i<n;++i) x=x*0.9999999+0.0000003;
    return x;
}
int main(int argc,char**argv) {
    MPI_Init(&argc,&argv);
    int rank,size; MPI_Comm_rank(MPI_COMM_WORLD,&rank); MPI_Comm_size(MPI_COMM_WORLD,&size);
    const long n=argc>2 ? std::atol(argv[2]) : 180000000L;
    MPI_Barrier(MPI_COMM_WORLD); double start=MPI_Wtime();
    if(argc>1 && !std::strcmp(argv[1],"skew")) sink=phase_a(rank==0 ? n : n/4);
    else if(argc>1 && !std::strcmp(argv[1],"dependency")) {
        int value=7; MPI_Request request=MPI_REQUEST_NULL;
        if(rank==1) MPI_Irecv(&value,1,MPI_INT,0,42,MPI_COMM_WORLD,&request);
        sink=phase_a(rank==0 ? n : n/4);
        if(rank==0) MPI_Isend(&value,1,MPI_INT,1,42,MPI_COMM_WORLD,&request);
        if(rank<2) MPI_Wait(&request,MPI_STATUS_IGNORE);
    }
    else if(argc>1 && !std::strcmp(argv[1],"scaling_good")) sink=phase_a(n);
    else if(argc>1 && !std::strcmp(argv[1],"scaling_bad")) {
        sink=phase_a(n); sink=scaling_penalty(n*(size-1)/4);
    }
    else { sink=phase_a(n); sink=phase_b(n); sink=phase_a(n); }
    MPI_Barrier(MPI_COMM_WORLD);
    double elapsed=MPI_Wtime()-start;
    if(rank==0) std::printf("PHASE_ELAPSED=%.9f RANKS=%d WORK=%ld MODE=%s\n",elapsed,size,n,argc>1?argv[1]:"phases");
    MPI_Finalize();
}
