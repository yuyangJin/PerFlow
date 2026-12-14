// Actual A/B/A boundaries are recorded after the timed region, not printed
// during computation. This fixture does not modify the application workload.
#include <mpi.h>
#include <sched.h>
#include <time.h>
#include <cstdio>
#include <cstdlib>
#include <vector>
static volatile double sink;
static double now() { timespec t{};clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec+t.tv_nsec*1e-9; }
__attribute__((noinline)) double phase_a(long n) {
  volatile double x=.1;for(long i=0;i<n;++i)x=x*.9999999+.0000003;return x;
}
__attribute__((noinline)) double phase_b(long n) {
  volatile double a=.3,b=.7;for(long i=0;i<n;++i){a=a*.9999997+b*.0000001;b=b*.9999999+.0000002;}return a+b;
}
int main(int argc,char**argv) {
  MPI_Init(&argc,&argv);int rank=0,size=0;MPI_Comm_rank(MPI_COMM_WORLD,&rank);MPI_Comm_size(MPI_COMM_WORLD,&size);
  const long n=argc>2?std::atol(argv[2]):180000000L;
  MPI_Barrier(MPI_COMM_WORLD);const double start=MPI_Wtime();double marks[6];
  marks[0]=now();sink=phase_a(n);marks[1]=now();
  marks[2]=now();sink=phase_b(n);marks[3]=now();
  marks[4]=now();sink=phase_a(n);marks[5]=now();
  MPI_Barrier(MPI_COMM_WORLD);const double elapsed=MPI_Wtime()-start;
  std::vector<double> gathered(size*6);std::vector<int> cpus(size);int cpu=sched_getcpu();
  MPI_Gather(marks,6,MPI_DOUBLE,gathered.data(),6,MPI_DOUBLE,0,MPI_COMM_WORLD);
  MPI_Gather(&cpu,1,MPI_INT,cpus.data(),1,MPI_INT,0,MPI_COMM_WORLD);
  if(rank==0) {
    std::printf("PHASE_ELAPSED=%.9f RANKS=%d WORK=%ld MODE=phases\n",elapsed,size,n);
    const char* names[]={"A1","B","A2"};
    for(int r=0;r<size;++r)for(int p=0;p<3;++p)std::printf("PHASE_MARK rank=%d cpu=%d phase=%s start=%.9f end=%.9f\n",
        r,cpus[r],names[p],gathered[r*6+p*2],gathered[r*6+p*2+1]);
  }
  MPI_Finalize();return 0;
}
