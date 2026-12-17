"""Build a separate observer copy; do not modify the accepted AMSS observer.

Open MPI may return the same completed-request handle for several eager
sends. The logical request identities must remain distinct until waited.
"""
import pathlib,sys
path=pathlib.Path(sys.argv[1]);source=path.read_text()
replacements={
 '#include <mpi.h>':'#include <mpi.h>\n#include "time_warmup.h"',
 'last_count=count();origin=last=now();active=true;':'perflow_warmup_if_enabled();last_count=count();origin=last=now();active=true;',
 '#include <cstring>':'#include <cstring>\n#include <deque>\n#include <set>',
 'std::map<MPI_Fint,uint64_t> pending;':'std::map<MPI_Fint,std::deque<uint64_t>> pending;std::set<uint64_t> active_request_ids;',
 'return it->second;}':'auto id=it->second.front();it->second.pop_front();if(it->second.empty())pending.erase(it);return id;}',
 'void completed(uint64_t id){if(!id)return;for(auto i=pending.begin();i!=pending.end();++i)if(i->second==id){pending.erase(i);return;}valid=false;}':
 'void completed(uint64_t id){if(id&&!active_request_ids.erase(id))valid=false;}',
 'pending[PMPI_Request_c2f(*r)]=id;':'pending[PMPI_Request_c2f(*r)].push_back(id);active_request_ids.insert(id);',
 'if(!pending.empty())valid=false;':'if(!pending.empty()||!active_request_ids.empty())valid=false;'
}
for old,new in replacements.items():
    expected=2 if old=='pending[PMPI_Request_c2f(*r)]=id;' else 1
    if source.count(old)!=expected:raise ValueError('Unexpected observer source: '+old)
    source=source.replace(old,new)
path.write_text(source)
