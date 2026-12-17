// Endpoint preparation for every run, without sampling or app code changes.
#include "time_warmup.h"
extern "C" {
int MPI_Init(int*argc,char***argv){int rc=PMPI_Init(argc,argv);if(rc==MPI_SUCCESS)perflow_warmup_if_enabled();return rc;}
int MPI_Init_thread(int*argc,char***argv,int requested,int*provided){int rc=PMPI_Init_thread(argc,argv,requested,provided);if(rc==MPI_SUCCESS)perflow_warmup_if_enabled();return rc;}
}
