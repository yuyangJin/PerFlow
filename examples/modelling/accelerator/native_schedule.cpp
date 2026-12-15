// Compact implementation of the frozen Python MPI dependency scheduler.
// Node numbering, stream order, event ties and arithmetic are preserved.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <queue>
#include <set>
#include <stdexcept>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using namespace std;
template<class T> T read(istream& in) { T v; in.read(reinterpret_cast<char*>(&v), sizeof(v)); if(!in) throw runtime_error("Truncated schedule input"); return v; }
struct Node { double cost; vector<int> deps; int enter=-1,leave=-1,work=-1,gate=-1; };
struct Event { int rank,kind,peer,tag,phase,work,api,gate; uint64_t bytes,request; double service; vector<uint64_t> completed; };
struct Request { int node; bool completed=false; };
struct Stream { vector<int> outgoing,incoming; };
int main(int argc,char** argv) { try {
    if(argc!=3) throw runtime_error("Expected input and output paths");
    ifstream in(argv[1],ios::binary); char magic[8]; in.read(magic,8);
    if(string(magic,8)!="PFNS0001") throw runtime_error("Schedule version mismatch");
    auto ranks=read<uint32_t>(in),phases=read<uint32_t>(in);
    if(!ranks || !phases) throw runtime_error("Empty schedule");
    vector<Node> nodes; vector<Event> events;
    vector<tuple<int,int,int,int>> calls;
    vector<int> ends(ranks);
    vector<vector<int>> collective_groups;
    map<tuple<int,int,int>,size_t> stream_index;
    vector<Stream> streams;
    vector<unordered_map<uint64_t,Request>> requests(ranks);
    vector<double> compute(ranks,0),communication(ranks,0),blocked(ranks,0);
    vector<vector<double>> phase_compute(phases,vector<double>(ranks,0)),phase_mpi=phase_compute;
    auto node=[&](double cost,vector<int> deps=vector<int>{}) {
        if(!isfinite(cost)||cost<0) throw runtime_error("Invalid node cost");
        nodes.push_back(Node{cost,move(deps)}); return int(nodes.size()-1);
    };
    bool progress=read<uint32_t>(in)!=0;
    for(uint32_t rank=0;rank<ranks;++rank) {
        auto count=read<uint64_t>(in); int previous=-1,collective=0;
        if(!count) throw runtime_error("Empty rank trace");
        for(uint64_t i=0;i<count;++i) {
            Event e{}; e.rank=rank; e.kind=read<int32_t>(in);e.peer=read<int32_t>(in);e.tag=read<int32_t>(in);
            e.phase=read<int32_t>(in);e.gate=read<int32_t>(in);e.request=read<uint64_t>(in);e.bytes=read<uint64_t>(in);
            double cost=read<double>(in),api=read<double>(in);e.service=read<double>(in);
            auto completed=read<uint32_t>(in),event_id=read<uint32_t>(in);
            if(event_id!=i+1 || e.phase<0 || unsigned(e.phase)>=phases || e.kind<0 || e.kind>8) throw runtime_error("Invalid event");
            for(uint32_t c=0;c<completed;++c)e.completed.push_back(read<uint64_t>(in));
            e.work=node(cost,previous<0?vector<int>{}:vector<int>{previous});
            compute[rank]+=cost;phase_compute[e.phase][rank]+=cost;
            if(e.kind==0) { previous=e.work;e.api=-1;events.push_back(move(e));continue; }
            e.api=node(api,{e.work});calls.emplace_back(rank,e.work,e.api,e.phase);
            if(!(e.kind>=3&&e.kind<=5&&e.completed.empty())) {
                nodes[e.work].enter=rank;nodes[e.api].leave=rank;nodes[e.api].work=e.work;
            }
            if(e.kind==1 || e.kind==2) {
                if(e.peer>=0) {
                    if(unsigned(e.peer)>=ranks||!e.request)throw runtime_error("Invalid peer/request");
                    auto key=e.kind==1?make_tuple(int(rank),e.peer,e.tag):make_tuple(e.peer,int(rank),e.tag);
                    auto found=stream_index.find(key);
                    if(found==stream_index.end()) { stream_index[key]=streams.size();streams.emplace_back();found=stream_index.find(key); }
                    (e.kind==1?streams[found->second].outgoing:streams[found->second].incoming).push_back(events.size());
                    if(requests[rank].count(e.request))throw runtime_error("Duplicate request");
                    requests[rank][e.request]=Request{node(0)};
                }
            } else if(e.kind>=6) {
                if(collective_groups.size()<=size_t(collective))collective_groups.resize(collective+1);
                collective_groups[collective++].push_back(events.size());
            }
            previous=e.api;events.push_back(move(e));
        }
        ends[rank]=previous;
    }
    // Python iterates the send dictionary, whose order is first SEND occurrence;
    // a receive may have inserted a stream earlier in the input.
    vector<size_t> send_order;
    unordered_set<size_t> seen_streams;
    for(const auto& e:events)if(e.kind==1&&e.peer>=0) {
        auto index=stream_index.at(make_tuple(e.rank,e.peer,e.tag));
        if(seen_streams.insert(index).second)send_order.push_back(index);
    }
    uint64_t messages=0,gated=0;
    for(auto index:send_order) {
        const auto& stream=streams[index];
        if(stream.outgoing.size()!=stream.incoming.size())throw runtime_error("Unmatched message count");
        for(size_t i=0;i<stream.outgoing.size();++i) {
            const auto& s=events[stream.outgoing[i]];const auto& r=events[stream.incoming[i]];
            if(s.bytes!=r.bytes)throw runtime_error("Message size mismatch");
            int transfer=node(s.service,{s.api,r.api});
            if(s.gate&1){nodes[transfer].gate=r.rank;++gated;}
            nodes[requests[s.rank].at(s.request).node].deps.push_back((s.gate&2)?s.api:transfer);
            nodes[requests[r.rank].at(r.request).node].deps.push_back(transfer);
            ++messages;
        }
    }
    for(const auto& stream:streams)if(stream.outgoing.empty()!=stream.incoming.empty())throw runtime_error("Unmatched stream");
    for(const auto& e:events)if(e.kind>=3&&e.kind<=5)for(auto identity:e.completed) {
        auto found=requests[e.rank].find(identity);
        if(found==requests[e.rank].end()||found->second.completed)throw runtime_error("Unmatched/repeated completion");
        nodes[e.api].deps.push_back(found->second.node);found->second.completed=true;
    }
    for(const auto& rank:requests)for(const auto& item:rank)if(!item.second.completed)throw runtime_error("Outstanding request");
    for(const auto& group:collective_groups) {
        if(group.size()!=ranks)throw runtime_error("Collective count mismatch");
        const auto& first=events[group[0]];vector<int> deps;
        for(int index:group) { const auto& e=events[index];if(e.kind!=first.kind||e.bytes!=first.bytes)throw runtime_error("Collective mismatch");deps.push_back(e.work); }
        int transfer=node(first.service,move(deps));
        for(int index:group)nodes[events[index].api].deps.push_back(transfer);
    }
    vector<vector<int>> successors(nodes.size());vector<int> degrees(nodes.size());
    for(size_t i=0;i<nodes.size();++i) {
        auto& deps=nodes[i].deps;sort(deps.begin(),deps.end());deps.erase(unique(deps.begin(),deps.end()),deps.end());
        degrees[i]=deps.size();for(int before:deps)successors[before].push_back(i);
    }
    vector<double> starts(nodes.size(),0),finishes(nodes.size(),0);
    uint64_t visited=0;
    if(progress&&gated) {
        vector<int> active(ranks,-1);vector<set<int>> pending(ranks);
        priority_queue<pair<double,int>,vector<pair<double,int>>,greater<pair<double,int>>> ready;
        auto schedule=[&](int i) {
            const auto& n=nodes[i];int opportunity=-1;
            if(n.gate>=0){opportunity=active[n.gate];if(opportunity<0){pending[n.gate].insert(i);return;}}
            double start=0;for(int before:n.deps)start=max(start,finishes[before]);
            if(opportunity>=0)start=max(start,finishes[opportunity]);
            starts[i]=start;finishes[i]=start+n.cost;ready.emplace(finishes[i],i);
        };
        for(size_t i=0;i<nodes.size();++i)if(!degrees[i])schedule(i);
        while(!ready.empty()) {
            int i=ready.top().second;ready.pop();++visited;const auto& n=nodes[i];
            if(n.leave>=0&&active[n.leave]==n.work)active[n.leave]=-1;
            if(n.enter>=0) {
                if(active[n.enter]>=0)throw runtime_error("Overlapping MPI calls");
                active[n.enter]=i;for(int transfer:pending[n.enter])schedule(transfer);pending[n.enter].clear();
            }
            for(int after:successors[i])if(--degrees[after]==0)schedule(after);
        }
    } else {
        queue<int> ready;for(size_t i=0;i<nodes.size();++i)if(!degrees[i])ready.push(i);
        while(!ready.empty()) {
            int i=ready.front();ready.pop();++visited;double start=0;
            for(int before:nodes[i].deps)start=max(start,finishes[before]);
            starts[i]=start;finishes[i]=start+nodes[i].cost;
            for(int after:successors[i])if(--degrees[after]==0)ready.push(after);
        }
    }
    if(visited!=nodes.size())throw runtime_error("MPI progress deadlock or dependency cycle");
    for(const auto& call:calls) {
        auto [rank,work,api,phase]=call;
        double duration=finishes[api]-finishes[work],delay=starts[api]-finishes[work];
        communication[rank]+=duration;blocked[rank]+=delay;phase_mpi[phase][rank]+=duration;
    }
    ofstream out(argv[2]);out<<setprecision(17);
    auto array=[&](const vector<double>& values) { out<<'[';for(size_t i=0;i<values.size();++i){if(i)out<<',';out<<values[i];}out<<']'; };
    out<<"{\"nodes\":"<<nodes.size()<<",\"messages\":"<<messages<<",\"collectives\":"<<collective_groups.size();
    out<<",\"program_s\":"<<*max_element(finishes.begin(),finishes.end());
    out<<",\"compute_s\":";array(compute);out<<",\"communication_s\":";array(communication);
    out<<",\"dependency_blocked_s\":";array(blocked);out<<",\"rank_end_s\":";
    vector<double> rank_ends;for(int end:ends)rank_ends.push_back(finishes[end]);array(rank_ends);
    out<<",\"receiver_progress_gated_messages\":"<<gated<<",\"components\":[";
    for(uint32_t phase=0;phase<phases;++phase) {if(phase)out<<',';out<<"{\"compute_s\":";array(phase_compute[phase]);out<<",\"communication_s\":";array(phase_mpi[phase]);out<<'}';}
    out<<"]}";if(!out)throw runtime_error("Cannot save schedule output");
    return 0;
} catch(const exception& e){cerr<<e.what()<<'\n';return 1;} }
