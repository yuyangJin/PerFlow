#ifndef PERFLOW_SAMPLING_FRAME_CONTEXT_H_
#define PERFLOW_SAMPLING_FRAME_CONTEXT_H_
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace perflow { namespace sampling {

// Only an accelerator key. A full unwind supplies the actual context. Use
// only with application frame pointers and verify against full unwinds for
// the workload before enabling the cache without per-call verification.
inline bool frame_context_key(uintptr_t frame,uintptr_t low,uintptr_t high,
                              uintptr_t return_address,uint64_t seed,uint64_t& key) noexcept {
  const size_t record_size=2*sizeof(uintptr_t);
  if(high<low || high-low<record_size) return false;
  uint64_t hash=seed;size_t depth=0;
  while(depth<64) {
    if(frame<low || frame>high-record_size || frame%alignof(uintptr_t)) return false;
    uintptr_t record[2];std::memcpy(record,reinterpret_cast<const void*>(frame),record_size);
    if(!record[1] || (depth==0 && record[1]!=return_address)) return false;
    hash=(hash^record[1])*0x100000001b3ULL;++depth;
    if(record[0]==0) { if(depth<2) return false;key=hash^depth;return true; }
    if(record[0]<=frame) return false;
    frame=record[0];
  }
  return false;
}

}} // namespace perflow::sampling
#endif
