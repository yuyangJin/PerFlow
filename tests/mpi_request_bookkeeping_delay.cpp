// Test interposer: deliberately slow only request-handle bookkeeping.
#include <mpi.h>
#include <dlfcn.h>
#include <unistd.h>
#include <cstdlib>
extern "C" MPI_Fint PMPI_Request_c2f(MPI_Request request){
  using Convert=MPI_Fint(*)(MPI_Request);
  static Convert real=reinterpret_cast<Convert>(dlsym(RTLD_NEXT,"PMPI_Request_c2f"));
  if(!real)std::_Exit(9);
  usleep(10000);
  return real(request);
}
