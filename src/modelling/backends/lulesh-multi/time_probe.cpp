// Reuse the audited AMSS PMPI boundaries; extend request coverage for LULESH.
// LULESH's two native MPI_Wtime calls delimit its evolution region.
#define MPI_Finalize perflow_probe_finalize_base
#include "partition_probe.cpp"
#undef MPI_Finalize
namespace { int marks=0; bool exported=false; }
extern "C" {
int MPI_Finalize(){
#ifdef LULESH_SCOPE
  if(!exported){valid=false;output();}
  return PMPI_Finalize();
#else
  return perflow_probe_finalize_base();
#endif
}
#ifdef LULESH_SCOPE
double MPI_Wtime(){
  if(++marks==1){events.clear();totals.clear();pending.clear();active_request_ids.clear();next_id=0;valid=true;compute=observer=0;
    last_count=count();origin=last=now();active=true;return origin;}
  if(marks==2){double value=now();output();exported=true;return value;}
  return now();
}
#endif
int MPI_Wait(MPI_Request* request,MPI_Status* status){S("Wait");
#ifndef AMSS_REFERENCE
  if(*request!=MPI_REQUEST_NULL)s.e.done.push_back(identity(*request));
#endif
  s.begin();int rc=PMPI_Wait(request,status);s.end();
#ifndef AMSS_REFERENCE
  for(auto id:events.back().done)completed(id);
#endif
  double leave=now();observer+=leave-last;last_count=count();last=leave;return rc;
}
int MPI_Reduce(const void* a,void* b,int n,MPI_Datatype t,MPI_Op op,int root,MPI_Comm c){
  D("Reduce",n,t);comm(c);s.e.root=root;s.begin();return PMPI_Reduce(a,b,n,t,op,root,c);
}
}
