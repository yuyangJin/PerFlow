#include <gtest/gtest.h>
#include "sampling/work_counter.h"
using namespace perflow::sampling;

TEST(WorkCounterAccounting, PartitionPreservesWorkAndTime) {
  WorkSnapshot start{},before_mpi{},after_mpi{},finish{};
  before_mpi.instructions=1000; before_mpi.cycles=2000; before_mpi.cache_misses=5;
  before_mpi.wall_s=2; before_mpi.cpu_s=1.9;
  after_mpi.instructions=1100; after_mpi.cycles=2500; after_mpi.cache_misses=7;
  after_mpi.wall_s=3; after_mpi.cpu_s=2.4;
  finish.instructions=3100; finish.cycles=6500; finish.cache_misses=17;
  finish.wall_s=7; finish.cpu_s=6.4;
  WorkTotals compute,communication;
  compute.add(start,before_mpi); communication.add(before_mpi,after_mpi);
  compute.add(after_mpi,finish);
  EXPECT_EQ(compute.instructions,3000u);
  EXPECT_EQ(communication.instructions,100u);
  EXPECT_EQ(compute.cycles+communication.cycles,6500u);
  EXPECT_EQ(compute.cache_misses+communication.cache_misses,17u);
  EXPECT_DOUBLE_EQ(compute.wall_s+communication.wall_s,7.0);
  EXPECT_DOUBLE_EQ(compute.cpu_s+communication.cpu_s,6.4);
}
