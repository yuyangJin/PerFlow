// Source-backed communication geometry only: no AMSS evolution, no MPI load.
// Link against the application's unchanged objects (excluding its main).
#include <mpi.h>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <vector>
#include <map>
#include "Parallel.h"
#include "parameters.h"
namespace parameters {
  std::map<std::string,int> int_par;
  std::map<std::string,double> dou_par;
  std::map<std::string,std::string> str_par;
}
int main(int argc,char** argv){
  MPI_Init(&argc,&argv);
  if(argc!=4){std::fprintf(stderr,"usage: geometry cells processes output.json\n");MPI_Abort(MPI_COMM_WORLD,2);}
  int cells=std::atoi(argv[1]),processes=std::atoi(argv[2]);int shape[3]={cells,cells,cells};double bounds[6]={-16,-16,-16,16,16,16};
  Patch* patch=new Patch(3,shape,bounds,0,false,0);MyList<Patch>* patches=new MyList<Patch>(patch);
  Parallel::distribute(patches,processes,0,0,false);
  std::vector<uint64_t> block_cells(processes);int blocks=0;
  for(auto b=patch->blb;b;b=b->next){auto p=b->data;block_cells[p->rank]+=uint64_t(p->shape[0])*p->shape[1]*p->shape[2];++blocks;if(b==patch->ble)break;}
  auto ghosts=Parallel::build_ghost_gsl(patch);
  std::vector<std::map<int,uint64_t>> halos(processes);
  for(int rank=0;rank<processes;++rank){
    auto owned=Parallel::build_owned_gsl0(patch,rank);MyList<Parallel::gridseg> *source=nullptr,*destination=nullptr;
    Parallel::build_gstl(owned,ghosts,&source,&destination);
    for(auto d=destination;d;d=d->next){auto g=d->data;int peer=g->Bg->rank;if(peer!=rank)halos[rank][peer]+=uint64_t(g->shape[0])*g->shape[1]*g->shape[2];}
    if(owned)owned->destroyList();if(source)source->destroyList();if(destination)destination->destroyList();
  }
  FILE* out=std::fopen(argv[3],"w");if(!out){std::perror("geometry output");MPI_Abort(MPI_COMM_WORLD,3);}
  int dims[3],minwidth[3]={2*Mymax(ghost_width,buffer_width),2*Mymax(ghost_width,buffer_width),2*Mymax(ghost_width,buffer_width)};
  int split=Mymax(minwidth[0]*minwidth[1]*minwidth[2],cells*cells*cells/processes);
  Parallel::partition3(dims,split,minwidth,processes,shape);
  std::fprintf(out,"{\"kind\":\"AMSS_original_geometry_planner\",\"cells\":%d,\"processes\":%d,\"blocks\":%d,\"ghost_width\":%d,\"grid\":[%d,%d,%d],\"ranks\":[",cells,processes,blocks,ghost_width,dims[0],dims[1],dims[2]);
  for(int rank=0;rank<processes;++rank){std::fprintf(out,"%s{\"rank\":%d,\"block_cells\":%llu,\"halo_messages\":[",rank?",":"",rank,(unsigned long long)block_cells[rank]);
    bool first=true;for(auto peer:halos[rank]){std::fprintf(out,"%s{\"peer\":%d,\"cells_per_variable\":%llu}",first?"":",",peer.first,(unsigned long long)peer.second);first=false;}std::fprintf(out,"]}");}
  std::fprintf(out,"]}\n");std::fclose(out);
  if(ghosts)ghosts->destroyList();Parallel::KillBlocks(patches);patches->destroyList();MPI_Finalize();
}
