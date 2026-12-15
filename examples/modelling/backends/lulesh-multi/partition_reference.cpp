#define AMSS_REFERENCE
#include "partition_probe.cpp"
// Extend the scope observer for LULESH's additional MPI operations.
extern "C" {
int MPI_Wait(MPI_Request* r,MPI_Status* status){S("Wait");s.begin();return PMPI_Wait(r,status);}
int MPI_Reduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,int root,MPI_Comm c){D("Reduce",n,t);comm(c);s.e.root=root;s.begin();return PMPI_Reduce(a,b,n,t,op,root,c);}
}
