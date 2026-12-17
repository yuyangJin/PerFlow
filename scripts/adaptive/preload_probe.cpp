// A normal MPI executable: it does not link to any PerFlow library.
#include <mpi.h>
#include <dlfcn.h>
#include <unistd.h>
#include <sys/stat.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>
int main(int argc,char**argv){
    bool threaded=argc>1&&std::strcmp(argv[1],"thread")==0;
    bool expected=argc>2&&std::strcmp(argv[2],"preload")==0;
    int provided=0;
    if(threaded)MPI_Init_thread(&argc,&argv,MPI_THREAD_FUNNELED,&provided);else MPI_Init(&argc,&argv);
    int rank;MPI_Comm_rank(MPI_COMM_WORLD,&rank);
    void* symbol=dlsym(RTLD_DEFAULT,"perflow_arm_timer");Dl_info info{};
    bool loaded=symbol&&dladdr(symbol,&info)&&info.dli_fname;
    int valid=loaded==expected;
    if(threaded&&provided<MPI_THREAD_FUNNELED)valid=0;
    double started=MPI_Wtime(),value=1;
    while(MPI_Wtime()-started<.6)for(int i=0;i<1000;++i)value=std::sin(value)+1.0;
    int all;MPI_Allreduce(&valid,&all,1,MPI_INT,MPI_MIN,MPI_COMM_WORLD);
    std::printf("PRELOAD_PROBE rank=%d mode=%s loaded=%d library=%s value=%.9g\n",rank,threaded?"thread":"init",loaded,loaded?info.dli_fname:"none",value);
    MPI_Finalize();
    // Returning from Finalize must leave no sampling signals active.
    usleep(100000);
    if(expected){char path[4096];const char* out=std::getenv("PERFLOW_OUTPUT_DIR");struct stat st{};
        std::snprintf(path,sizeof(path),"%s/perflow_mpi_rank_%d.pflw",out?out:".",rank);
        if(stat(path,&st)||st.st_size<=64)return 3;
    }
    return all?0:2;
}
