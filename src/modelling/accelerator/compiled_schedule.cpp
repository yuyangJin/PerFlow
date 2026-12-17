// Exact numeric counterpart of compiled_schedule.py; no fast floating point.
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <queue>
#include <set>
#include <utility>
#include <vector>
struct Schedule {
    int size,ranks;bool gated;
    std::vector<std::vector<int>> deps,successors;
    std::vector<int> degrees,entry,exit,work,gate;
    Schedule(int n,const int* offsets,const int* flat,const int* enter,const int* leave,const int* previous,const int* gates,int r):
        size(n),ranks(r),gated(false),deps(n),successors(n),degrees(n),entry(enter,enter+n),exit(leave,leave+n),work(previous,previous+n),gate(gates,gates+n) {
        for(int i=0;i<n;++i){deps[i].assign(flat+offsets[i],flat+offsets[i+1]);degrees[i]=deps[i].size();for(int before:deps[i])successors[before].push_back(i);if(gate[i]>=0)gated=true;}
    }
    int solve(const double* cost,double* start,double* finish)const {
        for(int i=0;i<size;++i){if(!std::isfinite(cost[i])||cost[i]<0)return 1;start[i]=finish[i]=0;}
        auto degree=degrees;int visited=0;
        if(!gated) {
            std::queue<int> ready;for(int i=0;i<size;++i)if(!degree[i])ready.push(i);
            while(!ready.empty()) {
                int i=ready.front();ready.pop();++visited;double at=0;
                for(int before:deps[i])at=std::max(at,finish[before]);
                start[i]=at;finish[i]=at+cost[i];
                for(int after:successors[i])if(--degree[after]==0)ready.push(after);
            }
        } else {
            std::vector<int> active(ranks,-1);std::vector<std::set<int>> pending(ranks);
            std::priority_queue<std::pair<double,int>,std::vector<std::pair<double,int>>,std::greater<std::pair<double,int>>> ready;
            auto enqueue=[&](int i) {
                int opportunity=-1;
                if(gate[i]>=0){opportunity=active[gate[i]];if(opportunity<0){pending[gate[i]].insert(i);return;}}
                double at=0;for(int before:deps[i])at=std::max(at,finish[before]);
                if(opportunity>=0)at=std::max(at,finish[opportunity]);
                start[i]=at;finish[i]=at+cost[i];ready.emplace(finish[i],i);
            };
            for(int i=0;i<size;++i)if(!degree[i])enqueue(i);
            while(!ready.empty()) {
                int i=ready.top().second;ready.pop();++visited;
                if(exit[i]>=0&&active[exit[i]]==work[i])active[exit[i]]=-1;
                if(entry[i]>=0){if(active[entry[i]]>=0)return 3;active[entry[i]]=i;for(int transfer:pending[entry[i]])enqueue(transfer);pending[entry[i]].clear();}
                for(int after:successors[i])if(--degree[after]==0)enqueue(after);
            }
        }
        return visited==size?0:2;
    }
};
extern "C" {
void* pf_schedule_create(int n,const int* offsets,const int* flat,const int* entry,const int* exit,const int* work,const int* gates,int ranks) {
    try{return new Schedule(n,offsets,flat,entry,exit,work,gates,ranks);}catch(...){return nullptr;}
}
int pf_schedule_solve(void* handle,const double* cost,double* start,double* finish) {
    try{return static_cast<Schedule*>(handle)->solve(cost,start,finish);}catch(...){return 4;}
}
void pf_schedule_destroy(void* handle){delete static_cast<Schedule*>(handle);}
}
