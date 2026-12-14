#include <gtest/gtest.h>
#include "sampling/frame_context.h"
using perflow::sampling::frame_context_key;

TEST(FrameContextKey, CallerReturnAddressesDistinguishReusedStackSlots) {
  alignas(16) uintptr_t frames[6]={0,100,0,200,0,300};
  frames[0]=reinterpret_cast<uintptr_t>(&frames[2]);frames[2]=reinterpret_cast<uintptr_t>(&frames[4]);
  uintptr_t low=reinterpret_cast<uintptr_t>(frames),high=low+sizeof(frames);uint64_t first=0,second=0;
  ASSERT_TRUE(frame_context_key(low,low,high,100,1,first));
  frames[3]=201;
  ASSERT_TRUE(frame_context_key(low,low,high,100,1,second));
  EXPECT_NE(first,second);
}
TEST(FrameContextKey, InvalidChainsAreRejectedBeforeDereference) {
  alignas(16) uintptr_t frames[4]={0,100,0,200};
  uintptr_t low=reinterpret_cast<uintptr_t>(frames),high=low+sizeof(frames);uint64_t key=0;
  EXPECT_FALSE(frame_context_key(low-16,low,high,100,1,key));
  frames[0]=low;
  EXPECT_FALSE(frame_context_key(low,low,high,100,1,key));
  frames[0]=low+sizeof(frames)-sizeof(uintptr_t);
  EXPECT_FALSE(frame_context_key(low,low,high,100,1,key));
  frames[0]=reinterpret_cast<uintptr_t>(&frames[2]);
  EXPECT_FALSE(frame_context_key(low,low,high,101,1,key));
}
