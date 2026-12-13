// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

/// @file perflow_post_analysis.cpp
/// @brief Post-analysis of PerFlow sampling data: hotspot, imbalance, compute/comm
///
/// Usage:
///   perflow_post_analysis <data_directory> [--fast] [--json <output_dir>]
///   perflow_post_analysis --model <dir_P1> <dir_P2> <dir_P3> [...]
///                         [--weak|--strong] [--predict P1,P2,...]
///                         [--holdout N] [--json <output_dir>]
///   perflow_post_analysis --comm-model <dir_P1> <dir_P2> <dir_P3> [...]
///                         [--predict P1,P2,...] [--holdout N] [--call-sites]
///                         [--top N] [--json <output_dir>]
///     (directories with the output of libperflow_mpi_comm_sampler.so)
///   perflow_post_analysis --scalability <dir_P1> <dir_P2> [<dir_P3> ...]
///                         [--weak | --strong] [--freq <Hz>] [--fast]
///                         [--json <output_dir>]
///
/// The second form compares runs of the same program at different process
/// counts (one sample directory per run) and reports scalability bottlenecks.
///
/// Outputs:
///   1. Top 20 hottest function stacks (function, file:line, library, time%)
///   2. Inter-process imbalance analysis
///   3. Computation vs communication breakdown
///   4. JSON data for web visualization (with --json)
///   5. Scalability analysis across runs (with --scalability; scalability.json)

#include <iostream>
#include <iomanip>
#include <fstream>
#include <vector>
#include <map>
#include <set>
#include <unordered_map>
#include <algorithm>
#include <cmath>
#include <sstream>
#include <string>
#include <cstring>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <thread>
#include <future>
#include <mutex>
#include <atomic>
#include <chrono>

#include "sampling/call_stack.h"
#include "sampling/data_export.h"
#include "sampling/library_map.h"
#include "sampling/static_hash_map.h"
#include "analysis/offset_converter.h"
#include "analysis/comm_volume_model.h"
#include "analysis/symbol_resolver.h"
#include "analysis/performance_tree.h"
#include "analysis/tree_builder.h"
#include "analysis/scalability_analysis.h"
#include "analysis/performance_model.h"

using namespace perflow::sampling;
using namespace perflow::analysis;

constexpr size_t kMaxDepth = 128;
constexpr size_t kCapacity = 65536;
using CallStackType = CallStack<kMaxDepth>;
using HashMapType = StaticHashMap<CallStackType, uint64_t, kCapacity>;

// ============================================================================
// File utilities
// ============================================================================

static bool file_exists(const char* path) {
  FILE* fp = std::fopen(path, "rb");
  if (!fp) return false;
  std::fclose(fp);
  return true;
}

// ============================================================================
// Text importers (.txt / .libmap.txt)
// ============================================================================

static bool import_libmap_text(const char* libmap_txt, LibraryMap& out_map) {
  std::ifstream in(libmap_txt);
  if (!in.is_open()) return false;
  out_map.clear();

  std::string line;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    // Example:
    // [0x0000000000400000 - 0x000000000055c000] (0x15c000 bytes) [x] /path/to/bin
    auto lbr = line.find('[');
    auto dash = line.find(" - ");
    auto rbr = line.find(']');
    if (lbr == std::string::npos || dash == std::string::npos ||
        rbr == std::string::npos || dash < lbr || rbr < dash) {
      continue;
    }
    std::string base_s = line.substr(lbr + 1, dash - (lbr + 1));
    std::string end_s = line.substr(dash + 3, rbr - (dash + 3));

    uintptr_t base = 0, end = 0;
    try {
      base = static_cast<uintptr_t>(std::stoull(base_s, nullptr, 16));
      end = static_cast<uintptr_t>(std::stoull(end_s, nullptr, 16));
    } catch (...) {
      continue;
    }

    bool exec = (line.find("[x]") != std::string::npos);
    std::string name;
    auto x_pos = line.find("] ");
    if (x_pos != std::string::npos) {
      // try find last "] " which precedes path
      size_t last = line.rfind("] ");
      if (last != std::string::npos) name = line.substr(last + 2);
    }
    if (name.empty()) name = "[unknown]";

    out_map.add_library(LibraryMap::LibraryInfo(name, base, end, exec));
  }
  return !out_map.empty();
}

static bool import_samples_text(const char* sample_txt, HashMapType& out_data) {
  std::ifstream in(sample_txt);
  if (!in.is_open()) return false;

  // NOTE: StaticHashMap has fixed capacity. If the file contains more unique
  // stacks than kCapacity, insert() will fail.
  std::string line;
  std::vector<uintptr_t> frames;
  uint64_t current_count = 0;
  size_t current_depth = 0;
  bool in_entry = false;

  auto flush_entry = [&]() -> bool {
    if (!in_entry) return true;
    if (current_depth == 0 || frames.size() < current_depth) return true;
    CallStackType stack(frames.data(), current_depth);
    return out_data.insert(stack, current_count);
  };

  while (std::getline(in, line)) {
    if (line.empty()) {
      if (!flush_entry()) return false;
      in_entry = false;
      frames.clear();
      current_count = 0;
      current_depth = 0;
      continue;
    }
    if (line[0] == '#') continue;

    if (!line.empty() && line[0] == '[') {
      // New entry header: [count] Call Stack (depth: N)
      if (!flush_entry()) return false;
      in_entry = true;
      frames.clear();
      current_count = 0;
      current_depth = 0;

      auto rb = line.find(']');
      if (rb == std::string::npos) continue;
      std::string count_s = line.substr(1, rb - 1);
      try {
        current_count = static_cast<uint64_t>(std::stoull(count_s));
      } catch (...) {
        current_count = 0;
      }
      auto dp = line.find("depth:");
      if (dp != std::string::npos) {
        auto rp = line.find(')', dp);
        std::string depth_s;
        if (rp != std::string::npos) {
          depth_s = line.substr(dp + 6, rp - (dp + 6));
        } else {
          depth_s = line.substr(dp + 6);
        }
        // trim spaces
        while (!depth_s.empty() && (depth_s.front() == ' ' || depth_s.front() == '\t'))
          depth_s.erase(depth_s.begin());
        while (!depth_s.empty() && (depth_s.back() == ' ' || depth_s.back() == '\t'))
          depth_s.pop_back();
        try {
          current_depth = static_cast<size_t>(std::stoull(depth_s));
        } catch (...) {
          current_depth = 0;
        }
        if (current_depth > kMaxDepth) current_depth = kMaxDepth;
      }
      continue;
    }

    if (!in_entry) continue;
    // Address line: "  0x0000...."
    auto ox = line.find("0x");
    if (ox == std::string::npos) continue;
    std::string addr_s = line.substr(ox + 2);
    // stop at whitespace
    size_t sp = addr_s.find_first_of(" \t\r\n");
    if (sp != std::string::npos) addr_s = addr_s.substr(0, sp);
    uintptr_t addr = 0;
    try {
      addr = static_cast<uintptr_t>(std::stoull(addr_s, nullptr, 16));
    } catch (...) {
      continue;
    }
    frames.push_back(addr);
  }

  if (!flush_entry()) return false;
  return true;
}

// ============================================================================
// Helper: classify libraries
// ============================================================================

static bool is_communication_lib(const std::string& lib_name) {
  const char* patterns[] = {
    "libmpi", "libopen-rte", "libopen-pal", "libucx", "ucp_", "libpmix"
  };
  for (const char* p : patterns) {
    if (lib_name.find(p) != std::string::npos) return true;
  }
  return false;
}

static bool is_exclude_lib(const std::string& lib_name) {
  const char* patterns[] = {
    "libmpi", "libopen-rte", "libopen-pal", "libucx", "libpmix",
    "libc.so", "libstdc++", "libpthread", "libc++.so", "libc++abi",
    "ld-linux", "libgcc_s", "libunwind", "libperflow_mpi_sampler", "[vdso]"
  };
  for (const char* p : patterns) {
    if (lib_name.find(p) != std::string::npos) return true;
  }
  return false;
}

// ============================================================================
// Per-rank data container
// ============================================================================

struct RankData {
  int rank;
  HashMapType call_stacks;
  LibraryMap lib_map;
  bool valid = false;
  bool used_text_format = false;
};

// ============================================================================
// Parallel data loading
// ============================================================================

static std::vector<RankData> load_all_ranks_parallel(const char* data_dir,
                                                      int num_ranks,
                                                      int num_threads) {
  std::vector<RankData> all_data(num_ranks);
  std::atomic<int> loaded_count(0);

  auto load_range = [&](int start, int end) {
    for (int r = start; r < end; ++r) {
      all_data[r].rank = r;
      char data_file[512], libmap_file[512];

      // Prefer binary format (.pflw/.libmap); fallback to text (.txt/.libmap.txt)
      std::snprintf(data_file, sizeof(data_file),
                    "%s/perflow_mpi_rank_%d.pflw", data_dir, r);
      std::snprintf(libmap_file, sizeof(libmap_file),
                    "%s/perflow_mpi_rank_%d.libmap", data_dir, r);

      bool ok = false;
      if (file_exists(data_file) && file_exists(libmap_file)) {
        LibraryMapImporter map_imp(libmap_file);
        if (map_imp.importMap(all_data[r].lib_map, nullptr) == DataResult::kSuccess) {
          DataImporter importer(data_file);
          if (importer.importData(all_data[r].call_stacks) == DataResult::kSuccess) {
            ok = true;
            all_data[r].used_text_format = false;
          }
        }
      }

      if (!ok) {
        std::snprintf(data_file, sizeof(data_file),
                      "%s/perflow_mpi_rank_%d.txt", data_dir, r);
        std::snprintf(libmap_file, sizeof(libmap_file),
                      "%s/perflow_mpi_rank_%d.libmap.txt", data_dir, r);
        if (file_exists(data_file) && file_exists(libmap_file)) {
          if (import_libmap_text(libmap_file, all_data[r].lib_map) &&
              import_samples_text(data_file, all_data[r].call_stacks)) {
            ok = true;
            all_data[r].used_text_format = true;
          }
        }
      }

      if (!ok) continue;
      all_data[r].valid = true;
      loaded_count.fetch_add(1, std::memory_order_relaxed);
    }
  };

  int actual_threads = std::min(num_threads, num_ranks);
  int ranks_per_thread = (num_ranks + actual_threads - 1) / actual_threads;
  std::vector<std::future<void>> futures;

  for (int t = 0; t < actual_threads; ++t) {
    int start = t * ranks_per_thread;
    int end = std::min(start + ranks_per_thread, num_ranks);
    if (start >= num_ranks) break;
    futures.push_back(std::async(std::launch::async, load_range, start, end));
  }
  for (auto& f : futures) f.wait();

  std::cout << "  Loaded " << loaded_count.load() << " / " << num_ranks
            << " ranks using " << actual_threads << " threads\n";
  return all_data;
}

// ============================================================================
// Context-aware stack key: (library, offset) per frame for cross-process match
// ============================================================================

static std::string build_stack_key(const std::vector<ResolvedFrame>& frames) {
  std::ostringstream oss;
  for (size_t i = 0; i < frames.size(); ++i) {
    if (i > 0) oss << "||";
    oss << frames[i].library_name << "|" << std::hex << frames[i].offset << std::dec;
  }
  return oss.str();
}

// Build a node identity key using call depth + (library, offset).
// Using ResolvedFrame::offset makes it stable across processes with different
// base address.
static std::string build_node_key(int depth, const ResolvedFrame& f) {
  std::ostringstream oss;
  oss << depth << "|"
      << f.library_name << "|"
      << std::hex << f.offset << std::dec;
  return oss.str();
}

// ============================================================================
// Analysis 1: Inter-process imbalance (overall + context-aware)
// ============================================================================

static void analysis_imbalance(const std::vector<RankData>& all_data,
                                int num_ranks) {
  std::cout << "\n=== 进程间不均衡性分析 (Inter-Process Imbalance) ===\n\n";
  std::vector<uint64_t> samples_per_rank(num_ranks, 0);
  for (const auto& rd : all_data) {
    if (!rd.valid || rd.rank >= num_ranks) continue;
    uint64_t total = 0;
    rd.call_stacks.for_each([&total](const CallStackType&, const uint64_t& c) {
      total += c;
    });
    samples_per_rank[rd.rank] = total;
  }

  uint64_t sum = 0, min_s = std::numeric_limits<uint64_t>::max(), max_s = 0;
  int active_ranks = 0;
  for (uint64_t s : samples_per_rank) {
    sum += s;
    if (s > 0) {
      active_ranks++;
      if (s < min_s) min_s = s;
    }
    if (s > max_s) max_s = s;
  }
  double mean = (active_ranks > 0) ? static_cast<double>(sum) / active_ranks : 0;
  double variance = 0;
  for (uint64_t s : samples_per_rank) {
    if (s > 0) {
      double d = static_cast<double>(s) - mean;
      variance += d * d;
    }
  }
  variance = (active_ranks > 1) ? variance / (active_ranks - 1) : 0;
  double stddev = std::sqrt(variance);
  double cv = (mean > 0) ? 100.0 * stddev / mean : 0;

  std::cout << "  总采样数: " << sum << ", 有效进程数: " << active_ranks << "\n";
  std::cout << "  平均每进程: " << std::fixed << std::setprecision(1) << mean << "\n";
  std::cout << "  标准差: " << stddev << ", 变异系数(CV): " << cv << "%\n";
  std::cout << "  最小: " << (min_s == std::numeric_limits<uint64_t>::max() ? 0ULL : min_s)
            << ", 最大: " << max_s << "\n";
  if (mean > 0 && max_s > 0) {
    double imbalance = 100.0 * (max_s - min_s) / mean;
    std::cout << "  不均衡度(相对平均): " << imbalance << "%\n";
  }

  std::cout << "\n  采样数最多的 5 个 rank:\n";
  std::vector<std::pair<int, uint64_t>> ranked;
  for (int r = 0; r < num_ranks; ++r)
    ranked.emplace_back(r, samples_per_rank[r]);
  std::sort(ranked.begin(), ranked.end(),
            [](const auto& a, const auto& b) { return a.second > b.second; });
  for (size_t i = 0; i < std::min(size_t(5), ranked.size()); ++i) {
    double pct = (sum > 0) ? 100.0 * ranked[i].second / sum : 0;
    std::cout << "    Rank " << ranked[i].first << ": " << ranked[i].second
              << " (" << std::setprecision(1) << pct << "%)\n";
  }
  std::cout << "\n  采样数最少的 5 个 rank:\n";
  size_t start = (ranked.size() >= 5) ? ranked.size() - 5 : 0;
  for (size_t i = start; i < ranked.size(); ++i) {
    double pct = (sum > 0) ? 100.0 * ranked[i].second / sum : 0;
    std::cout << "    Rank " << ranked[i].first << ": " << ranked[i].second
              << " (" << std::setprecision(1) << pct << "%)\n";
  }
}

// ============================================================================
// Analysis 1b: Context-aware imbalance (parallel, Top 20 most unbalanced stacks)
// ============================================================================

struct ImbalanceEntry {
  std::string stack_key;
  std::vector<ResolvedFrame> frames;  // representative frames (from rank 0)
  uint64_t total_samples = 0;
  std::vector<double> pct_per_rank;   // pct of rank's total
  double cv_pct = 0;                  // coefficient of variation
};

static std::vector<ImbalanceEntry> analysis_imbalance_context_parallel(
    const std::vector<RankData>& all_data,
    OffsetConverter& converter,
    int num_ranks,
    int num_threads,
    bool use_symbols,
    size_t top_n = 20) {
  std::cout << "\n=== 上下文相关进程间均衡性分析 (Top " << top_n << ") ===\n\n";

  // Per-rank total samples
  std::vector<uint64_t> total_per_rank(num_ranks, 0);
  for (const auto& rd : all_data) {
    if (!rd.valid || rd.rank >= num_ranks) continue;
    rd.call_stacks.for_each([&](const CallStackType&, const uint64_t& c) {
      total_per_rank[rd.rank] += c;
    });
  }

  // Thread-local: map stack_key -> (samples_per_rank, representative_frames)
  using LocalMap = std::unordered_map<std::string,
      std::pair<std::vector<uint64_t>, std::vector<ResolvedFrame>>>;
  std::vector<LocalMap> thread_maps(num_threads);

  auto process_rank_range = [&](int start_rank, int end_rank, int tid) {
    LocalMap& local = thread_maps[tid];
    for (int r = start_rank; r < end_rank; ++r) {
      if (r >= static_cast<int>(all_data.size()) || !all_data[r].valid) continue;
      const auto& rd = all_data[r];
      rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
        auto resolved = converter.convert(stack, rd.rank, use_symbols);
        if (resolved.empty()) return;
        // Exclude MPI/system libs for application-focused analysis
        const auto& leaf = resolved[0];
        if (is_exclude_lib(leaf.library_name)) return;

        std::string key = build_stack_key(resolved);
        auto it = local.find(key);
        if (it == local.end()) {
          std::vector<uint64_t> samples(num_ranks, 0);
          samples[r] = count;
          local[key] = std::make_pair(std::move(samples), resolved);
        } else {
          it->second.first[r] += count;
        }
      });
    }
  };

  int ranks_per_thread = (num_ranks + num_threads - 1) / num_threads;
  std::vector<std::future<void>> futures;
  for (int t = 0; t < num_threads; ++t) {
    int start = t * ranks_per_thread;
    int end = std::min(start + ranks_per_thread, num_ranks);
    if (start >= num_ranks) break;
    futures.push_back(std::async(std::launch::async, process_rank_range, start, end, t));
  }
  for (auto& f : futures) f.wait();

  // Merge thread-local maps
  std::unordered_map<std::string,
      std::pair<std::vector<uint64_t>, std::vector<ResolvedFrame>>> merged;
  for (auto& local : thread_maps) {
    for (auto& [key, val] : local) {
      auto& [samples, frames] = val;
      auto it = merged.find(key);
      if (it == merged.end()) {
        merged[key] = std::move(val);
      } else {
        for (int r = 0; r < num_ranks; ++r)
          it->second.first[r] += samples[r];
      }
    }
  }

  // Build ImbalanceEntry for each stack, compute cv
  std::vector<ImbalanceEntry> entries;
  for (auto& [key, val] : merged) {
    auto& [samples_per_rank, frames] = val;
    ImbalanceEntry e;
    e.stack_key = key;
    e.frames = std::move(frames);
    e.total_samples = 0;
    for (uint64_t s : samples_per_rank) e.total_samples += s;
    if (e.total_samples == 0) continue;

    e.pct_per_rank.resize(num_ranks);
    double sum_pct = 0;
    int active = 0;
    for (int r = 0; r < num_ranks; ++r) {
      double pct = (total_per_rank[r] > 0)
          ? 100.0 * samples_per_rank[r] / total_per_rank[r] : 0;
      e.pct_per_rank[r] = pct;
      if (total_per_rank[r] > 0) {
        sum_pct += pct;
        active++;
      }
    }
    double mean_pct = (active > 0) ? sum_pct / active : 0;
    double variance = 0;
    for (int r = 0; r < num_ranks; ++r) {
      if (total_per_rank[r] > 0) {
        double d = e.pct_per_rank[r] - mean_pct;
        variance += d * d;
      }
    }
    variance = (active > 1) ? variance / (active - 1) : 0;
    double stddev = std::sqrt(variance);
    e.cv_pct = (mean_pct > 0) ? 100.0 * stddev / mean_pct : (stddev > 0 ? 999.0 : 0);
    entries.push_back(std::move(e));
  }

  // Sort by cv_pct desc, then by total_samples desc
  std::sort(entries.begin(), entries.end(),
      [](const ImbalanceEntry& a, const ImbalanceEntry& b) {
        if (std::abs(a.cv_pct - b.cv_pct) > 0.01) return a.cv_pct > b.cv_pct;
        return a.total_samples > b.total_samples;
      });

  // Print Top N
  size_t n = std::min(top_n, entries.size());
  std::cout << "  Top " << n << " 最不均衡的函数栈 (按变异系数 CV 降序):\n\n";
  uint64_t global_total = 0;
  for (uint64_t s : total_per_rank) global_total += s;
  if (global_total == 0) global_total = 1;

  for (size_t i = 0; i < n; ++i) {
    const auto& e = entries[i];
    double total_pct = 100.0 * e.total_samples / global_total;
    std::cout << "  #" << (i + 1) << " CV=" << std::fixed << std::setprecision(1)
              << e.cv_pct << "%  总占比=" << std::setprecision(2) << total_pct
              << "%  samples=" << e.total_samples << "\n";
    for (size_t j = 0; j < e.frames.size(); ++j) {
      const auto& f = e.frames[j];
      std::cout << "    [" << j << "] ";
      if (!f.function_name.empty())
        std::cout << f.function_name;
      else
        std::cout << "0x" << std::hex << f.offset << std::dec;
      if (!f.filename.empty()) {
        std::cout << "\n         " << f.filename;
        if (f.line_number > 0) std::cout << ":" << f.line_number;
      }
      std::cout << "\n         " << f.library_name << "\n";
    }
    std::cout << "    各进程占比: ";
    for (int r = 0; r < num_ranks && r < 16; ++r)  // show first 16
      std::cout << "R" << r << "=" << std::setprecision(1) << e.pct_per_rank[r] << "% ";
    if (num_ranks > 16) std::cout << "...";
    std::cout << "\n\n";
  }
  return entries;
}

// ============================================================================
// Analysis 2: Computation vs Communication
// ============================================================================

static void analysis_compute_comm(const std::vector<RankData>& all_data,
                                   OffsetConverter& converter,
                                   bool use_symbols) {
  std::cout << "\n=== 计算与通信分析 (Computation vs Communication) ===\n\n";
  uint64_t total_comm = 0, total_comp = 0;
  for (const auto& rd : all_data) {
    if (!rd.valid) continue;
    rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
      auto resolved = converter.convert(stack, rd.rank, use_symbols);
      bool in_comm = false;
      for (const auto& f : resolved) {
        if (is_communication_lib(f.library_name)) { in_comm = true; break; }
      }
      if (in_comm) total_comm += count;
      else total_comp += count;
    });
  }
  uint64_t total = total_comm + total_comp;
  if (total == 0) total = 1;
  std::cout << "  通信(MPI/UCX等): " << total_comm << " ("
            << std::fixed << std::setprecision(1)
            << 100.0 * total_comm / total << "%)\n";
  std::cout << "  计算(应用/库):   " << total_comp << " ("
            << 100.0 * total_comp / total << "%)\n";
}

// ============================================================================
// Analysis 3: Hotspot — top 20 function stacks with full symbol info
// ============================================================================

namespace {
struct CSHash {
  size_t operator()(const CallStackType& s) const noexcept { return s.hash(); }
};
struct CSEqual {
  bool operator()(const CallStackType& a, const CallStackType& b) const noexcept {
    if (a.depth() != b.depth()) return false;
    for (size_t i = 0; i < a.depth(); ++i)
      if (a.frame(i) != b.frame(i)) return false;
    return true;
  }
};
}

static void analysis_hotspot(const std::vector<RankData>& all_data,
                              OffsetConverter& converter,
                              bool use_symbols,
                              size_t top_n = 20) {
  std::cout << "\n=== 热点分析 (Hotspot Analysis, Top " << top_n << ") ===\n\n";
  std::cout << "  排除: MPI/系统/运行时库, 仅统计应用代码\n\n";

  std::map<std::string, uint64_t> lib_hotness, func_hotness;
  std::unordered_map<CallStackType, uint64_t, CSHash, CSEqual> stack_counts;
  uint64_t total_included = 0, total_excluded = 0;

  for (const auto& rd : all_data) {
    if (!rd.valid) continue;
    rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
      auto resolved = converter.convert(stack, rd.rank, use_symbols);
      if (resolved.empty()) { total_excluded += count; return; }
      const auto& leaf = resolved[0];
      if (is_exclude_lib(leaf.library_name)) {
        total_excluded += count;
        return;
      }
      total_included += count;
      for (const auto& f : resolved) {
        lib_hotness[f.library_name] += count;
        if (!f.function_name.empty()) {
          std::string key = f.function_name;
          if (!f.filename.empty()) key += " @ " + f.filename;
          if (f.line_number > 0) key += ":" + std::to_string(f.line_number);
          func_hotness[key] += count;
        }
      }
      stack_counts[stack] += count;
    });
  }

  uint64_t total = total_included + total_excluded;
  std::cout << "  总采样: " << total
            << ", 纳入统计(应用): " << total_included
            << ", 排除(MPI/系统): " << total_excluded << "\n\n";

  // Top 15 hottest libraries
  std::cout << "  Top 15 热点库:\n";
  std::vector<std::pair<std::string, uint64_t>> sorted_lib(lib_hotness.begin(),
                                                            lib_hotness.end());
  std::sort(sorted_lib.begin(), sorted_lib.end(),
            [](const auto& a, const auto& b) { return a.second > b.second; });
  for (size_t i = 0; i < std::min(size_t(15), sorted_lib.size()); ++i) {
    double pct = (total_included > 0)
                     ? 100.0 * sorted_lib[i].second / total_included
                     : 0;
    std::string short_name = sorted_lib[i].first;
    size_t slash = short_name.rfind('/');
    if (slash != std::string::npos) short_name = short_name.substr(slash + 1);
    std::cout << "    " << (i + 1) << ". " << short_name << ": "
              << sorted_lib[i].second << " (" << std::fixed
              << std::setprecision(1) << pct << "%)\n";
  }

  // Top 20 hottest functions
  std::cout << "\n  Top " << std::min(top_n, func_hotness.size()) << " 热点函数:\n";
  std::vector<std::pair<std::string, uint64_t>> sorted_func(func_hotness.begin(),
                                                              func_hotness.end());
  std::sort(sorted_func.begin(), sorted_func.end(),
            [](const auto& a, const auto& b) { return a.second > b.second; });
  for (size_t i = 0; i < std::min(top_n, sorted_func.size()); ++i) {
    double pct = (total_included > 0)
                     ? 100.0 * sorted_func[i].second / total_included
                     : 0;
    std::cout << "    " << (i + 1) << ". " << sorted_func[i].first << ": "
              << sorted_func[i].second << " (" << std::fixed
              << std::setprecision(2) << pct << "%)\n";
  }

  // Top 20 hottest call stacks with full frame info
  std::vector<std::pair<CallStackType, uint64_t>> sorted_stacks(
      stack_counts.begin(), stack_counts.end());
  std::sort(sorted_stacks.begin(), sorted_stacks.end(),
            [](const auto& a, const auto& b) { return a.second > b.second; });

  std::cout << "\n  Top " << std::min(top_n, sorted_stacks.size())
            << " 最热点函数栈 (含函数、代码位置、时间占比):\n";
  int repr_rank = -1;
  for (const auto& rd : all_data) {
    if (rd.valid) { repr_rank = rd.rank; break; }
  }
  if (repr_rank < 0) repr_rank = 0;

  for (size_t i = 0; i < std::min(top_n, sorted_stacks.size()); ++i) {
    const auto& [stack, count] = sorted_stacks[i];
    double pct = (total_included > 0) ? 100.0 * count / total_included : 0;
    std::cout << "\n  #" << (i + 1) << " 采样数=" << count << " 占比="
              << std::fixed << std::setprecision(2) << pct << "%\n";
    auto resolved = converter.convert(stack, repr_rank, use_symbols);
    for (size_t j = 0; j < resolved.size(); ++j) {
      const auto& f = resolved[j];
      std::cout << "    [" << j << "] ";
      if (!f.function_name.empty())
        std::cout << f.function_name;
      else
        std::cout << "0x" << std::hex << f.offset << std::dec;
      if (!f.filename.empty()) {
        std::cout << "\n         " << f.filename;
        if (f.line_number > 0) std::cout << ":" << f.line_number;
      }
      std::cout << "\n         " << f.library_name << "\n";
    }
  }
}

// ============================================================================
// JSON export: performance tree for web visualization
// ============================================================================

static void write_json_string(std::ofstream& out, const std::string& s) {
  out << '"';
  for (char c : s) {
    switch (c) {
      case '"': out << "\\\""; break;
      case '\\': out << "\\\\"; break;
      case '\n': out << "\\n"; break;
      case '\t': out << "\\t"; break;
      default: out << c;
    }
  }
  out << '"';
}

static void write_tree_node_json(std::ofstream& out,
                                  const std::shared_ptr<TreeNode>& node,
                                  uint64_t tree_total,
                                  int depth,
                                  int max_depth) {
  if (!node || depth > max_depth) return;

  std::string indent(depth * 2, ' ');
  out << indent << "{\n";
  out << indent << "  \"name\": ";
  write_json_string(out, node->frame().function_name);
  out << ",\n";
  out << indent << "  \"library\": ";
  write_json_string(out, node->frame().library_name);
  out << ",\n";
  out << indent << "  \"file\": ";
  write_json_string(out, node->frame().filename);
  out << ",\n";
  out << indent << "  \"line\": " << node->frame().line_number << ",\n";
  out << indent << "  \"total_samples\": " << node->total_samples() << ",\n";
  out << indent << "  \"self_samples\": " << node->self_samples() << ",\n";
  double pct = (tree_total > 0) ? 100.0 * node->total_samples() / tree_total : 0;
  double self_pct = (tree_total > 0) ? 100.0 * node->self_samples() / tree_total : 0;
  out << indent << "  \"total_pct\": " << std::fixed << std::setprecision(2) << pct << ",\n";
  out << indent << "  \"self_pct\": " << std::fixed << std::setprecision(2) << self_pct << ",\n";

  const auto& children = node->children();
  out << indent << "  \"children\": [";
  if (!children.empty() && depth < max_depth) {
    out << "\n";
    // Sort children by total_samples desc for better visualization
    std::vector<std::shared_ptr<TreeNode>> sorted_children(children.begin(),
                                                            children.end());
    std::sort(sorted_children.begin(), sorted_children.end(),
              [](const auto& a, const auto& b) {
                return a->total_samples() > b->total_samples();
              });
    for (size_t i = 0; i < sorted_children.size(); ++i) {
      write_tree_node_json(out, sorted_children[i], tree_total, depth + 1,
                           max_depth);
      if (i + 1 < sorted_children.size()) out << ",";
      out << "\n";
    }
    out << indent << "  ";
  }
  out << "]\n";
  out << indent << "}";
}

static bool export_tree_json(const PerformanceTree& tree,
                              const char* output_path,
                              int max_depth = 50) {
  std::ofstream out(output_path);
  if (!out.is_open()) {
    std::cerr << "  Failed to open " << output_path << " for writing\n";
    return false;
  }
  uint64_t total = tree.total_samples();
  write_tree_node_json(out, tree.root(), total, 0, max_depth);
  out << "\n";
  out.close();
  return true;
}

// ============================================================================
// JSON export: calltree + per-node per-rank imbalance (for web viewer)
// ============================================================================

using NodeRankSamplesSparse =
    std::unordered_map<std::string, std::unordered_map<int, uint64_t>>;

struct NodeImbalanceItem {
  uint64_t node_id = 0;
  std::vector<std::pair<int, double>> pct_nonzero;  // (rank, pct)
};

// Forward declaration: defined later in this file.
static void normalize_frames_topdown(std::vector<ResolvedFrame>& frames);

static void compute_node_rank_samples_sparse_parallel(
    const std::vector<RankData>& all_data, OffsetConverter& converter,
    int num_ranks, size_t num_threads, bool use_symbols, int max_depth,
    NodeRankSamplesSparse& out_node_rank_samples,
    std::vector<uint64_t>& out_total_samples_per_rank) {
  out_node_rank_samples.clear();
  out_total_samples_per_rank.assign(num_ranks, 0);

  const size_t actual_threads = std::max<size_t>(1, std::min(num_threads, all_data.size()));
  std::vector<NodeRankSamplesSparse> thread_local_maps(actual_threads);

  int ranks_per_thread = static_cast<int>(
      (num_ranks + static_cast<int>(actual_threads) - 1) / static_cast<int>(actual_threads));

  std::vector<std::future<void>> futures;
  futures.reserve(actual_threads);
  for (size_t tid = 0; tid < actual_threads; ++tid) {
    int start = static_cast<int>(tid) * ranks_per_thread;
    int end = std::min(start + ranks_per_thread, num_ranks);
    if (start >= end) continue;

    futures.push_back(std::async(std::launch::async, [&, tid, start, end]() {
      auto& local = thread_local_maps[tid];
      for (int r = start; r < end; ++r) {
        if (r >= static_cast<int>(all_data.size()) || !all_data[r].valid) continue;
        const auto& rd = all_data[r];

        rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
          out_total_samples_per_rank[r] += count;

          auto frames = converter.convert(stack, rd.rank, use_symbols);
          if (frames.empty()) return;
          normalize_frames_topdown(frames);
          for (int depth = 1; depth <= max_depth && depth <= static_cast<int>(frames.size());
               ++depth) {
            const auto& f = frames[depth - 1];
            std::string key = build_node_key(depth, f);
            local[key][rd.rank] += count;
          }
        });
      }
    }));
  }
  for (auto& f : futures) f.wait();

  // Merge thread-local maps
  for (auto& local : thread_local_maps) {
    for (auto& [key, rank_map] : local) {
      auto& dst_rank_map = out_node_rank_samples[key];
      for (auto& [rank, samples] : rank_map) {
        dst_rank_map[rank] += samples;
      }
    }
  }
}

static void write_node_imbalance_json(
    const std::vector<NodeImbalanceItem>& items, int num_ranks,
    const char* output_path) {
  std::ofstream out(output_path);
  if (!out.is_open()) return;

  out << "{\n";
  out << "  \"num_ranks\": " << num_ranks << ",\n";
  out << "  \"items\": [\n";
  for (size_t i = 0; i < items.size(); ++i) {
    const auto& it = items[i];
    out << "    {\"node_id\": " << it.node_id << ", \"pct_nonzero\": [";
    for (size_t j = 0; j < it.pct_nonzero.size(); ++j) {
      const auto& [rank, pct] = it.pct_nonzero[j];
      if (j > 0) out << ", ";
      out << "[" << rank << ", " << std::fixed << std::setprecision(4) << pct << "]";
    }
    out << "]}";
    if (i + 1 < items.size()) out << ",";
    out << "\n";
  }
  out << "  ]\n";
  out << "}\n";
  out.close();
}

static void write_calltree_and_collect_node_imbalance(
    std::ofstream& out, const std::shared_ptr<TreeNode>& node, uint64_t& node_id_counter,
    uint64_t tree_total, int depth, int max_depth, int num_ranks,
    const NodeRankSamplesSparse& node_rank_samples,
    const std::vector<uint64_t>& total_samples_per_rank,
    std::vector<NodeImbalanceItem>& out_items) {
  if (!node || depth > max_depth) return;

  uint64_t node_id = node_id_counter++;

  std::string indent(depth * 2, ' ');
  out << indent << "{\n";
  out << indent << "  \"node_id\": " << node_id << ",\n";
  out << indent << "  \"name\": ";
  write_json_string(out, node->frame().function_name);
  out << ",\n";
  out << indent << "  \"library\": ";
  write_json_string(out, node->frame().library_name);
  out << ",\n";
  out << indent << "  \"file\": ";
  write_json_string(out, node->frame().filename);
  out << ",\n";
  out << indent << "  \"line\": " << node->frame().line_number << ",\n";
  out << indent << "  \"offset\": " << node->frame().offset << ",\n";
  out << indent << "  \"total_samples\": " << node->total_samples() << ",\n";
  out << indent << "  \"self_samples\": " << node->self_samples() << ",\n";
  double pct = (tree_total > 0) ? 100.0 * node->total_samples() / tree_total : 0;
  double self_pct = (tree_total > 0) ? 100.0 * node->self_samples() / tree_total : 0;
  out << indent << "  \"total_pct\": " << std::fixed << std::setprecision(2) << pct << ",\n";
  out << indent << "  \"self_pct\": " << std::fixed << std::setprecision(2) << self_pct << ",\n";

  // Collect per-node per-rank pct (sparse) for node_imbalance.json
  NodeImbalanceItem item;
  item.node_id = node_id;
  if (depth == 0) {
    // Root node corresponds to "everything": per-rank share is 100%.
    for (int r = 0; r < num_ranks; ++r) {
      if (total_samples_per_rank[r] == 0) continue;
      item.pct_nonzero.emplace_back(r, 100.0);
    }
  } else {
    std::string key = build_node_key(depth, node->frame());
    auto it = node_rank_samples.find(key);
    if (it != node_rank_samples.end()) {
      const auto& rank_map = it->second;
      for (const auto& [rank, samples] : rank_map) {
        if (samples == 0) continue;
        uint64_t denom = (rank >= 0 && rank < static_cast<int>(total_samples_per_rank.size()))
                            ? total_samples_per_rank[rank]
                            : 0;
        if (denom == 0) continue;
        // Per-rank percent: samples(node, rank) / total_samples(rank) * 100
        double r_pct = 100.0 * static_cast<double>(samples) /
                        static_cast<double>(denom);
        item.pct_nonzero.emplace_back(rank, r_pct);
      }
    }
  }
  out_items.push_back(std::move(item));

  const auto& children = node->children();
  out << indent << "  \"children\": [";
  if (!children.empty() && depth < max_depth) {
    out << "\n";
    // Sort children by total_samples desc for better visualization
    std::vector<std::shared_ptr<TreeNode>> sorted_children(children.begin(),
                                                            children.end());
    std::sort(sorted_children.begin(), sorted_children.end(),
              [](const auto& a, const auto& b) {
                return a->total_samples() > b->total_samples();
              });
    for (size_t i = 0; i < sorted_children.size(); ++i) {
      write_calltree_and_collect_node_imbalance(
          out, sorted_children[i], node_id_counter, tree_total, depth + 1, max_depth,
          num_ranks, node_rank_samples, total_samples_per_rank, out_items);
      if (i + 1 < sorted_children.size()) out << ",";
      out << "\n";
    }
    out << indent << "  ";
  }
  out << "]\n";
  out << indent << "}";
}

static bool export_calltree_and_node_imbalance_json(
    const PerformanceTree& tree, const char* calltree_output_path,
    const char* node_imbalance_output_path,
    const NodeRankSamplesSparse& node_rank_samples,
    const std::vector<uint64_t>& total_samples_per_rank, int num_ranks,
    int max_depth = 50) {
  std::ofstream out(calltree_output_path);
  if (!out.is_open()) {
    std::cerr << "  Failed to open " << calltree_output_path
              << " for writing\n";
    return false;
  }

  uint64_t tree_total = tree.total_samples();
  uint64_t node_id_counter = 0;
  std::vector<NodeImbalanceItem> items;
  items.reserve(1024);

  write_calltree_and_collect_node_imbalance(out, tree.root(), node_id_counter, tree_total, 0,
                                             max_depth, num_ranks, node_rank_samples,
                                             total_samples_per_rank, items);
  out << "\n";
  out.close();

  write_node_imbalance_json(items, num_ranks, node_imbalance_output_path);
  return true;
}

// ============================================================================
// JSON export: flat hotspot list for web visualization
// ============================================================================

static bool export_hotspot_json(const std::vector<RankData>& all_data,
                                 OffsetConverter& converter,
                                 const char* output_path) {
  std::map<std::string, uint64_t> func_hotness;
  uint64_t total_samples = 0;

  for (const auto& rd : all_data) {
    if (!rd.valid) continue;
    rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
      total_samples += count;
      auto resolved = converter.convert(stack, rd.rank, true);
      for (const auto& f : resolved) {
        if (!f.function_name.empty() && !is_exclude_lib(f.library_name)) {
          std::string key = f.function_name + "|" + f.library_name + "|" +
                            f.filename + "|" + std::to_string(f.line_number);
          func_hotness[key] += count;
        }
      }
    });
  }

  std::vector<std::pair<std::string, uint64_t>> sorted(func_hotness.begin(),
                                                        func_hotness.end());
  std::sort(sorted.begin(), sorted.end(),
            [](const auto& a, const auto& b) { return a.second > b.second; });

  std::ofstream out(output_path);
  if (!out.is_open()) return false;
  out << "[\n";
  size_t limit = std::min(size_t(200), sorted.size());
  for (size_t i = 0; i < limit; ++i) {
    // Parse key: func|lib|file|line
    const std::string& key = sorted[i].first;
    size_t p1 = key.find('|');
    size_t p2 = key.find('|', p1 + 1);
    size_t p3 = key.find('|', p2 + 1);
    std::string func = key.substr(0, p1);
    std::string lib = key.substr(p1 + 1, p2 - p1 - 1);
    std::string file = key.substr(p2 + 1, p3 - p2 - 1);
    std::string line = key.substr(p3 + 1);
    double pct = (total_samples > 0)
                     ? 100.0 * sorted[i].second / total_samples
                     : 0;

    out << "  {\"function\": ";
    write_json_string(out, func);
    out << ", \"library\": ";
    write_json_string(out, lib);
    out << ", \"file\": ";
    write_json_string(out, file);
    out << ", \"line\": " << line;
    out << ", \"samples\": " << sorted[i].second;
    out << ", \"pct\": " << std::fixed << std::setprecision(2) << pct;
    out << "}";
    if (i + 1 < limit) out << ",";
    out << "\n";
  }
  out << "]\n";
  out.close();
  return true;
}

// ============================================================================
// JSON export: imbalance (Top 20) for web visualization
// ============================================================================

static bool export_imbalance_json(const std::vector<ImbalanceEntry>& entries,
                                  size_t limit,
                                  const char* output_path) {
  std::ofstream out(output_path);
  if (!out.is_open()) return false;
  out << "[\n";
  size_t n = std::min(limit, entries.size());
  for (size_t i = 0; i < n; ++i) {
    const auto& e = entries[i];
    out << "  {\"index\": " << (i + 1);
    out << ", \"cv_pct\": " << std::fixed << std::setprecision(2) << e.cv_pct;
    out << ", \"total_samples\": " << e.total_samples;
    out << ", \"frames\": [";
    for (size_t j = 0; j < e.frames.size(); ++j) {
      const auto& f = e.frames[j];
      if (j > 0) out << ", ";
      std::string func_display;
      if (f.function_name.empty()) {
        std::ostringstream oss;
        oss << "0x" << std::hex << f.offset << std::dec;
        func_display = oss.str();
      } else {
        func_display = f.function_name;
      }
      out << "{\"function\": ";
      write_json_string(out, func_display);
      out << ", \"library\": "; write_json_string(out, f.library_name);
      out << ", \"file\": "; write_json_string(out, f.filename);
      out << ", \"line\": " << f.line_number;
      out << ", \"offset\": " << f.offset << "}";
    }
    out << "], \"per_rank_pct\": [";
    for (size_t r = 0; r < e.pct_per_rank.size(); ++r) {
      if (r > 0) out << ", ";
      out << std::fixed << std::setprecision(2) << e.pct_per_rank[r];
    }
    out << "]}";
    if (i + 1 < n) out << ",";
    out << "\n";
  }
  out << "]\n";
  out.close();
  return true;
}

// ============================================================================
// Detect number of ranks from data directory
// ============================================================================

static int detect_num_ranks(const char* data_dir, int max_ranks = 1024) {
  int num_ranks = 0;
  for (int i = 0; i < max_ranks; ++i) {
    char path[512];
    std::snprintf(path, sizeof(path), "%s/perflow_mpi_rank_%d.pflw", data_dir, i);
    if (file_exists(path)) { num_ranks = i + 1; continue; }
    std::snprintf(path, sizeof(path), "%s/perflow_mpi_rank_%d.txt", data_dir, i);
    if (file_exists(path)) { num_ranks = i + 1; continue; }
    break;
  }
  return num_ranks;
}

// ============================================================================
// Normalize call stack order for PerformanceTree insertion (top-down)
// ============================================================================

static void normalize_frames_topdown(std::vector<perflow::sampling::ResolvedFrame>& frames) {
  if (frames.empty()) return;

  // OffsetConverter::convert() is typically leaf -> root in this example program,
  // while PerformanceTree expects bottom(main/_start) -> top(leaf).
  std::reverse(frames.begin(), frames.end());

  // Prefer starting from "_start" if present (trim any prefix before it).
  auto start_it = std::find_if(frames.begin(), frames.end(),
                               [](const perflow::sampling::ResolvedFrame& f) {
                                 return f.function_name == "_start";
                               });
  if (start_it != frames.end()) {
    frames.erase(frames.begin(), start_it);
  }

  // Ensure every frame has a stable name for JSON export & merging.
  for (auto& f : frames) {
    if (!f.function_name.empty()) continue;
    std::ostringstream oss;
    oss << "0x" << std::hex << f.offset << std::dec;
    f.function_name = oss.str();
  }
}

// ============================================================================
// Build performance tree from loaded RankData (parallel)
// ============================================================================

static std::unique_ptr<PerformanceTree> build_tree_from_rankdata_parallel(
    const std::vector<RankData>& all_data,
    OffsetConverter& converter,
    size_t num_threads,
    double time_per_sample_us = 1000.0) {
  // Thread-local merge gives stable results with no contention during build.
  auto tree = std::make_unique<PerformanceTree>(
      TreeBuildMode::kContextFree, SampleCountMode::kBoth,
      ConcurrencyModel::kThreadLocalMerge);
  tree->set_process_count(all_data.size());

  // Prepare work list of valid ranks
  std::vector<int> ranks;
  ranks.reserve(all_data.size());
  for (const auto& rd : all_data) {
    if (rd.valid) ranks.push_back(rd.rank);
  }
  if (ranks.empty()) return tree;

  size_t actual_threads = std::min(num_threads, ranks.size());
  if (actual_threads == 0) actual_threads = 1;
  size_t ranks_per_thread = (ranks.size() + actual_threads - 1) / actual_threads;

  std::vector<std::unique_ptr<PerformanceTree>> locals;
  locals.reserve(actual_threads);
  for (size_t t = 0; t < actual_threads; ++t) {
    locals.push_back(tree->create_thread_local_tree());
  }

  std::vector<std::future<void>> futures;
  for (size_t t = 0; t < actual_threads; ++t) {
    size_t start = t * ranks_per_thread;
    size_t end = std::min(start + ranks_per_thread, ranks.size());
    if (start >= ranks.size()) break;

    futures.push_back(std::async(std::launch::async, [&, t, start, end]() {
      PerformanceTree& local = *locals[t];
      for (size_t idx = start; idx < end; ++idx) {
        int r = ranks[idx];
        const auto& rd = all_data[r];
        rd.call_stacks.for_each([&](const CallStackType& stack, const uint64_t& count) {
          bool resolve_symbols = converter.has_symbol_resolver();
          auto frames = converter.convert(stack, r, resolve_symbols);
          normalize_frames_topdown(frames);
          double total_time = static_cast<double>(count) * time_per_sample_us;
          local.insert_call_stack(frames, r, count, total_time);
        });
      }
    }));
  }
  for (auto& f : futures) f.wait();

  for (auto& lt : locals) tree->merge_thread_local_tree(*lt);
  return tree;
}

// ============================================================================
// Scalability analysis across runs at different process counts
// ============================================================================

static void write_json_number(std::ofstream& out, double v, int precision = 6) {
  if (std::isfinite(v)) {
    out << std::fixed << std::setprecision(precision) << v;
  } else {
    out << "null";
  }
}

template <typename T>
static void write_json_array(std::ofstream& out, const std::vector<T>& values) {
  out << "[";
  for (size_t i = 0; i < values.size(); ++i) {
    if (i > 0) out << ", ";
    out << values[i];
  }
  out << "]";
}

static void write_scalability_node_json(std::ofstream& out,
                                        const ScalabilityNode& node,
                                        const ScalabilityResult& result,
                                        int depth) {
  std::string indent(static_cast<size_t>(depth) * 2 + 2, ' ');
  out << indent << "{\"name\": ";
  write_json_string(out, node.name);
  out << ", \"library\": ";
  write_json_string(out, node.library);
  out << ", \"category\": \"" << (node.is_comm ? "communication" : "computation")
      << "\"";
  out << ", \"self_samples\": ";
  write_json_array(out, node.self_samples);
  out << ", \"total_samples\": ";
  write_json_array(out, node.total_samples);
  out << ", \"self_loss_s\": ";
  write_json_number(out, node.self_loss_s);
  out << ", \"total_loss_s\": ";
  write_json_number(out, node.total_loss_s);
  out << ", \"loss_pct\": ";
  write_json_number(out, node.loss_pct, 4);
  out << ", \"alpha\": ";
  write_json_number(out, node.alpha, 4);
  out << ", \"bottleneck\": " << (node.is_bottleneck ? "true" : "false");
  out << ", \"children\": [";
  if (!node.children.empty()) {
    // Largest subtree at the largest scale first
    std::vector<const ScalabilityNode*> sorted;
    for (const auto& c : node.children) sorted.push_back(c.get());
    std::sort(sorted.begin(), sorted.end(),
              [](const ScalabilityNode* a, const ScalabilityNode* b) {
                return a->total_samples.back() > b->total_samples.back();
              });
    out << "\n";
    for (size_t i = 0; i < sorted.size(); ++i) {
      write_scalability_node_json(out, *sorted[i], result, depth + 1);
      if (i + 1 < sorted.size()) out << ",";
      out << "\n";
    }
    out << indent;
  }
  out << "]}";
}

static bool export_scalability_json(const ScalabilityResult& result,
                                    const std::vector<std::string>& data_dirs,
                                    size_t max_ranked, const char* output_path) {
  std::ofstream out(output_path);
  if (!out.is_open()) {
    std::cerr << "  Failed to open " << output_path << " for writing\n";
    return false;
  }
  const bool weak = result.mode == ScalingMode::kWeak;

  out << "{\n";
  out << "  \"mode\": \"" << (weak ? "weak" : "strong") << "\",\n";
  out << "  \"sampling_freq_hz\": ";
  write_json_number(out, result.sampling_freq_hz, 2);
  out << ",\n  \"ideal_alpha\": ";
  write_json_number(out, result.ideal_alpha, 1);
  out << ",\n  \"scales\": [\n";
  for (size_t i = 0; i < result.scales.size(); ++i) {
    const ScalePoint& sp = result.scales[i];
    out << "    {\"procs\": " << sp.num_procs;
    out << ", \"data_dir\": ";
    write_json_string(out, i < data_dirs.size() ? data_dirs[i] : std::string());
    out << ", \"total_samples\": " << sp.total_samples;
    out << ", \"time_source\": \"" << (sp.time_measured ? "wall" : "samples")
        << "\"";
    out << ", \"seconds_per_sample\": ";
    write_json_number(out, sp.seconds_per_sample, 9);
    out << ", \"core_time_s\": ";
    write_json_number(out, sp.core_time_s);
    out << ", \"time_per_proc_s\": ";
    write_json_number(out, sp.time_per_proc_s);
    out << ", \"efficiency\": ";
    write_json_number(out, sp.efficiency);
    out << ", \"speedup\": ";
    write_json_number(out, sp.speedup);
    out << ", \"comm_pct\": ";
    write_json_number(out, 100.0 * sp.comm_fraction, 4);
    out << "}" << (i + 1 < result.scales.size() ? "," : "") << "\n";
  }
  out << "  ],\n";

  out << "  \"summary\": {";
  out << "\"base_procs\": " << result.scales.front().num_procs;
  out << ", \"max_procs\": " << result.scales.back().num_procs;
  out << ", \"efficiency\": ";
  write_json_number(out, result.scales.back().efficiency);
  out << ", \"total_loss_s\": ";
  write_json_number(out, result.total_loss_s);
  out << ", \"loss_pct\": ";
  write_json_number(out, result.loss_pct, 4);
  out << ", \"comm_loss_s\": ";
  write_json_number(out, result.comm_loss_s);
  out << ", \"comp_loss_s\": ";
  write_json_number(out, result.comp_loss_s);
  out << ", \"num_bottlenecks\": " << result.bottlenecks.size();
  out << "},\n";

  out << "  \"bottlenecks\": [\n";
  const size_t count = std::min(max_ranked, result.ranked.size());
  for (size_t i = 0; i < count; ++i) {
    const ScalabilityNode& node = *result.ranked[i];
    out << "    {\"rank\": " << (i + 1) << ", \"name\": ";
    write_json_string(out, node.name);
    out << ", \"library\": ";
    write_json_string(out, node.library);
    out << ", \"category\": \""
        << (node.is_comm ? "communication" : "computation") << "\"";
    out << ", \"significant\": " << (node.is_bottleneck ? "true" : "false");
    out << ", \"path\": [";
    auto path = node.path();
    for (size_t j = 0; j < path.size(); ++j) {
      if (j > 0) out << ", ";
      write_json_string(out, path[j]->name);
    }
    out << "], \"self_samples\": ";
    write_json_array(out, node.self_samples);
    out << ", \"time_per_proc_s\": [";
    for (size_t j = 0; j < result.scales.size(); ++j) {
      if (j > 0) out << ", ";
      write_json_number(out, static_cast<double>(node.self_samples[j]) *
                                 result.scales[j].seconds_per_sample /
                                 static_cast<double>(result.scales[j].num_procs));
    }
    out << "], \"loss_s\": ";
    write_json_number(out, node.self_loss_s);
    out << ", \"loss_pct\": ";
    write_json_number(out, node.loss_pct, 4);
    out << ", \"loss_share\": ";
    write_json_number(out, node.loss_share, 4);
    out << ", \"z_score\": ";
    write_json_number(out, node.z_score, 2);
    out << ", \"alpha\": ";
    write_json_number(out, node.alpha, 4);
    out << "}" << (i + 1 < count ? "," : "") << "\n";
  }
  out << "  ],\n";

  out << "  \"tree\":\n";
  write_scalability_node_json(out, *result.root, result, 0);
  out << "\n}\n";
  return true;
}

static void print_scalability_report(const ScalabilityResult& result,
                                     size_t top_n) {
  const bool weak = result.mode == ScalingMode::kWeak;
  std::cout << "\n=== 可扩展性分析 (Scalability, "
            << (weak ? "弱扩展 weak" : "强扩展 strong") << " scaling) ===\n\n";

  bool all_measured = true;
  for (const ScalePoint& sp : result.scales) all_measured &= sp.time_measured;
  std::cout << "  时间来源: "
            << (all_measured ? "实测墙钟时间 (按采样数分摊)"
                             : "采样数 / 采样频率 (缺少 .meta 文件)")
            << "\n\n";
  std::cout << "  进程数   每进程时间(s)   总核时(s)   并行效率   通信占比\n";
  for (const ScalePoint& sp : result.scales) {
    std::cout << "  " << std::setw(6) << sp.num_procs << "   " << std::fixed
              << std::setprecision(3) << std::setw(13) << sp.time_per_proc_s
              << "   " << std::setw(9) << sp.core_time_s << "   "
              << std::setprecision(1) << std::setw(7) << 100.0 * sp.efficiency
              << "%   " << std::setw(7) << 100.0 * sp.comm_fraction << "%\n";
  }

  const ScalePoint& base = result.scales.front();
  const ScalePoint& large = result.scales.back();
  std::cout << "\n  " << base.num_procs << " -> " << large.num_procs
            << " 进程: 损失 " << std::setprecision(3) << result.total_loss_s
            << " 核秒 (占 " << large.num_procs << " 进程运行时间的 "
            << std::setprecision(1) << result.loss_pct << "%)\n";
  if (result.total_loss_s > 0) {
    std::cout << "    其中通信: " << std::setprecision(3) << result.comm_loss_s
              << " 核秒 (" << std::setprecision(1)
              << 100.0 * result.comm_loss_s / result.total_loss_s
              << "%), 计算: " << std::setprecision(3) << result.comp_loss_s
              << " 核秒 (" << std::setprecision(1)
              << 100.0 * result.comp_loss_s / result.total_loss_s << "%)\n";
  }

  if (result.bottlenecks.empty()) {
    std::cout << "\n  未发现显著的可扩展性瓶颈。\n";
    return;
  }

  std::cout << "\n  可扩展性瓶颈 (按损失降序, 共 " << result.bottlenecks.size()
            << " 个, 显示前 " << std::min(top_n, result.bottlenecks.size())
            << " 个):\n";
  for (size_t i = 0; i < result.bottlenecks.size() && i < top_n; ++i) {
    const ScalabilityNode& node = *result.bottlenecks[i];
    std::cout << "\n  #" << (i + 1) << " " << node.name << "  ["
              << (node.is_comm ? "通信" : "计算") << "]\n";
    std::cout << "     损失 " << std::setprecision(3) << node.self_loss_s
              << " 核秒, 占总损失 " << std::setprecision(1) << node.loss_share
              << "%, 占运行时间 " << std::setprecision(2) << node.loss_pct << "%";
    if (std::isfinite(node.alpha)) {
      std::cout << ", 增长指数 alpha=" << std::setprecision(2) << node.alpha
                << " (理想 " << std::setprecision(0) << result.ideal_alpha << ")";
    }
    std::cout << "\n     每进程时间(s):";
    for (size_t s = 0; s < result.scales.size(); ++s) {
      std::cout << "  P=" << result.scales[s].num_procs << ": "
                << std::setprecision(3)
                << static_cast<double>(node.self_samples[s]) *
                       result.scales[s].seconds_per_sample /
                       static_cast<double>(result.scales[s].num_procs);
    }
    std::cout << "\n     调用路径: ";
    auto path = node.path();
    for (size_t j = 0; j < path.size(); ++j) {
      if (j > 0) std::cout << " -> ";
      std::cout << path[j]->name;
    }
    std::cout << "\n";
  }
}

/// Sum of the measured wall time of the sampled region over all ranks of a
/// run (from perflow_mpi_rank_N.meta); 0 if any rank has no metadata.
static double read_measured_core_time(const std::string& dir, int num_ranks) {
  double total = 0.0;
  for (int r = 0; r < num_ranks; ++r) {
    char path[512];
    std::snprintf(path, sizeof(path), "%s/perflow_mpi_rank_%d.meta", dir.c_str(), r);
    std::ifstream in(path);
    if (!in.is_open()) return 0.0;
    std::string line;
    double elapsed = 0.0;
    while (std::getline(in, line)) {
      if (line.rfind("sampled_region_s=", 0) == 0) {
        elapsed = std::atof(line.c_str() + std::strlen("sampled_region_s="));
      }
    }
    if (!(elapsed > 0.0)) return 0.0;
    total += elapsed;
  }
  return total;
}

// ============================================================================
// Performance models of computation and communication components
// ============================================================================

static void write_prediction_json(std::ofstream& out, const ModelPrediction& pr) {
  out << "{\"procs\": ";
  write_json_number(out, pr.procs, 0);
  out << ", \"value\": ";
  write_json_number(out, pr.value);
  out << ", \"low\": ";
  write_json_number(out, pr.low);
  out << ", \"high\": ";
  write_json_number(out, pr.high);
  if (pr.measured) {
    out << ", \"actual\": ";
    write_json_number(out, pr.actual);
    out << ", \"error_pct\": ";
    write_json_number(out, pr.error_pct, 3);
  }
  out << "}";
}

static const char* model_confidence_name(ModelConfidence c) {
  switch (c) {
    case ModelConfidence::kHigh: return "high";
    case ModelConfidence::kMedium: return "medium";
    default: return "low";
  }
}

static void write_component_model_json(std::ofstream& out,
                                       const ComponentModel& cm,
                                       const ModellingResult& /*result*/,
                                       const char* indent) {
  const PerformanceModel& m = cm.fit.best;
  out << indent << "{\"name\": ";
  write_json_string(out, cm.name);
  out << ", \"category\": \""
      << (cm.node == nullptr && cm.name.rfind("[program", 0) == 0
              ? "program"
              : (cm.is_comm ? "communication" : "computation"))
      << "\"";
  if (cm.node != nullptr) {
    out << ", \"library\": ";
    write_json_string(out, cm.node->library);
    out << ", \"path\": [";
    auto path = cm.node->path();
    for (size_t j = 0; j < path.size(); ++j) {
      if (j > 0) out << ", ";
      write_json_string(out, path[j]->name);
    }
    out << "]";
  }
  out << ",\n" << indent << " \"measured\": [";
  for (size_t i = 0; i < cm.measured.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, cm.measured[i]);
  }
  out << "], \"sigma\": [";
  for (size_t i = 0; i < cm.sigma.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, cm.sigma[i]);
  }
  out << "], \"fitted\": [";
  for (size_t i = 0; i < cm.fitted.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, cm.fitted[i]);
  }
  out << "],\n" << indent << " \"composite\": " << (cm.composite ? "true" : "false");
  out << ", \"model\": {\"formula\": ";
  write_json_string(out, cm.formula);
  out << ", \"growth\": ";
  write_json_string(out, cm.composite ? std::string("sum") : m.growth());
  out << ", \"c0\": ";
  write_json_number(out, m.c0, 9);
  out << ", \"c1\": ";
  write_json_number(out, m.c1, 9);
  out << ", \"exponent\": ";
  write_json_number(out, m.exponent, 4);
  out << ", \"log_exponent\": " << m.log_exponent;
  out << ", \"r2\": ";
  write_json_number(out, m.r2, 4);
  out << ", \"smape_pct\": ";
  write_json_number(out, m.smape, 3);
  out << ", \"cv_error\": ";
  write_json_number(out, m.cv_error, 3);
  out << ", \"cv_rel_error_pct\": ";
  write_json_number(out, 100.0 * m.cv_rel_error, 3);
  out << ", \"alternatives\": " << cm.fit.alternatives.size() << "},\n";
  out << indent << " \"confidence\": \"" << model_confidence_name(cm.confidence)
      << "\",\n";
  out << indent << " \"holdout\": [";
  for (size_t i = 0; i < cm.holdout.size(); ++i) {
    if (i > 0) out << ", ";
    write_prediction_json(out, cm.holdout[i]);
  }
  out << "], \"predictions\": [";
  for (size_t i = 0; i < cm.predictions.size(); ++i) {
    if (i > 0) out << ", ";
    write_prediction_json(out, cm.predictions[i]);
  }
  out << "]}";
}

static bool export_model_json(const ModellingResult& result,
                              const ModellingOptions& options, size_t max_components,
                              const char* output_path) {
  std::ofstream out(output_path);
  if (!out.is_open()) {
    std::cerr << "  Failed to open " << output_path << " for writing\n";
    return false;
  }
  out << "{\n  \"mode\": \""
      << (result.mode == ScalingMode::kWeak ? "weak" : "strong") << "\",\n";
  out << "  \"metric\": \"time_per_process_s\",\n";
  out << "  \"procs\": [";
  for (size_t i = 0; i < result.procs.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, result.procs[i], 0);
  }
  out << "],\n  \"fit_points\": " << result.fit_points;
  out << ",\n  \"predict_procs\": [";
  for (size_t i = 0; i < result.predict_procs.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, result.predict_procs[i], 0);
  }
  out << "],\n  \"relative_noise\": ";
  write_json_number(out, options.fit.relative_noise, 4);
  out << ",\n  \"min_share_pct\": ";
  write_json_number(out, options.min_share_pct, 4);
  out << ",\n  \"unmodelled_components\": " << result.unmodelled;
  out << ",\n  \"aggregates\": [\n";
  write_component_model_json(out, result.total, result, "    ");
  out << ",\n";
  write_component_model_json(out, result.computation, result, "    ");
  out << ",\n";
  write_component_model_json(out, result.communication, result, "    ");
  out << "\n  ],\n  \"dependency\": [";
  if (result.dependency.available) {
    const DependencyModel& dep = result.dependency;
    const ComponentModel* parts[] = {&dep.program, &dep.critical_computation,
                                     &dep.mean_computation, &dep.waiting,
                                     &dep.communication};
    out << "\n";
    for (size_t i = 0; i < 5; ++i) {
      write_component_model_json(out, *parts[i], result, "    ");
      out << (i + 1 < 5 ? "," : "") << "\n";
    }
    out << "  ";
  }
  out << "],\n  \"components\": [\n";
  const size_t count = std::min(max_components, result.components.size());
  for (size_t i = 0; i < count; ++i) {
    write_component_model_json(out, result.components[i], result, "    ");
    out << (i + 1 < count ? "," : "") << "\n";
  }
  out << "  ]\n}\n";
  return true;
}

static void print_model_line(const ComponentModel& cm, const ModellingResult& result,
                             const char* label) {
  const PerformanceModel& m = cm.fit.best;
  std::cout << "  " << label << cm.name << "\n";
  const char* confidence = cm.confidence == ModelConfidence::kHigh
                               ? "高"
                               : cm.confidence == ModelConfidence::kMedium ? "中" : "低";
  std::cout << "     模型: t(P) = " << cm.formula << "   [拟合误差 "
            << std::fixed << std::setprecision(1) << m.smape << "%, 交叉验证误差 "
            << 100.0 * m.cv_rel_error << "%, 同样好的候选 "
            << cm.fit.alternatives.size() << " 个, 外推可信度 " << confidence
            << "]\n";
  std::cout << "     实测(s):";
  for (size_t s = 0; s < cm.measured.size(); ++s) {
    std::cout << "  P=" << static_cast<long long>(result.procs[s]) << ": "
              << std::setprecision(3) << cm.measured[s];
    if (s >= result.fit_points) std::cout << "*";
  }
  std::cout << "\n";
  for (const ModelPrediction& pr : cm.holdout) {
    std::cout << "     留出验证 P=" << static_cast<long long>(pr.procs)
              << ": 预测 " << std::setprecision(3) << pr.value << " ["
              << pr.low << ", " << pr.high << "], 实测 " << pr.actual
              << ", 误差 " << std::showpos << std::setprecision(1)
              << pr.error_pct << std::noshowpos << "%\n";
  }
  std::cout << "     预测(s):";
  for (const ModelPrediction& pr : cm.predictions) {
    std::cout << "  P=" << static_cast<long long>(pr.procs) << ": "
              << std::setprecision(3) << pr.value << " [" << pr.low << ", "
              << pr.high << "]";
  }
  std::cout << "\n";
}

static void print_model_report(const ModellingResult& result, size_t top_n) {
  std::cout << "\n=== 性能建模 (Performance models, 每进程时间 t(P), "
            << (result.mode == ScalingMode::kWeak ? "弱扩展" : "强扩展")
            << ") ===\n\n";
  std::cout << "  用于拟合的规模: ";
  for (size_t s = 0; s < result.fit_points; ++s) {
    std::cout << (s ? ", " : "") << static_cast<long long>(result.procs[s]);
  }
  if (result.fit_points < result.procs.size()) {
    std::cout << "   留出验证 (*): ";
    for (size_t s = result.fit_points; s < result.procs.size(); ++s) {
      std::cout << (s > result.fit_points ? ", " : "")
                << static_cast<long long>(result.procs[s]);
    }
  }
  std::cout << "\n";
  if (result.fit_points < 5) {
    std::cout << "  注意: 只有 " << result.fit_points
              << " 个拟合点, 增长规律难以区分, 请以预测区间为准 (建议至少 5 个).\n";
  }
  std::cout << "\n";
  print_model_line(result.total, result, "");
  print_model_line(result.computation, result, "");
  print_model_line(result.communication, result, "");

  if (result.dependency.available) {
    const DependencyModel& dep = result.dependency;
    std::cout << "\n  按进程间依赖分解 (程序时间 = 最慢进程的计算 + 不含等待的通信;\n"
              << "  等待 = 最慢进程的计算 - 平均计算):\n\n";
    print_model_line(dep.program, result, "");
    print_model_line(dep.critical_computation, result, "");
    print_model_line(dep.mean_computation, result, "");
    print_model_line(dep.waiting, result, "");
    print_model_line(dep.communication, result, "");
  } else {
    std::cout << "\n  (缺少按进程的样本计数, 未做依赖分解)\n";
  }

  std::cout << "\n  组件模型 (按最大预测规模下的时间降序, 共 "
            << result.components.size() << " 个, 显示前 "
            << std::min(top_n, result.components.size()) << " 个):\n\n";
  for (size_t i = 0; i < result.components.size() && i < top_n; ++i) {
    const ComponentModel& cm = result.components[i];
    std::string label = "#" + std::to_string(i + 1) + " [" +
                        (cm.is_comm ? "通信" : "计算") + "] ";
    print_model_line(cm, result, label.c_str());
    if (cm.node != nullptr) {
      std::cout << "     调用路径: ";
      auto path = cm.node->path();
      for (size_t j = 0; j < path.size(); ++j) {
        if (j > 0) std::cout << " -> ";
        std::cout << path[j]->name;
      }
      std::cout << "\n";
    }
  }
}

static int run_scalability_analysis(const std::vector<std::string>& data_dirs,
                                    ScalingMode mode, double sampling_freq_hz,
                                    bool fast_mode, const char* json_dir,
                                    int num_threads,
                                    const ModellingOptions* model_options = nullptr) {
  struct Run {
    std::string dir;
    int num_ranks = 0;
    double core_time_s = 0.0;
    std::unique_ptr<PerformanceTree> tree;
  };
  std::vector<Run> runs;

  auto resolver = std::make_shared<SymbolResolver>(
      SymbolResolver::Strategy::kAutoFallback, true);

  std::cout << "--- Loading runs ---\n";
  for (const std::string& dir : data_dirs) {
    Run run;
    run.dir = dir;
    run.num_ranks = detect_num_ranks(dir.c_str());
    if (run.num_ranks == 0) {
      std::cerr << "Error: no perflow_mpi_rank_*.pflw files found in " << dir
                << "\n";
      return 1;
    }
    // The raw samples of a run are only needed until its tree is built
    std::vector<RankData> all_data =
        load_all_ranks_parallel(dir.c_str(), run.num_ranks, num_threads);
    OffsetConverter converter(fast_mode ? nullptr : resolver);
    for (const auto& rd : all_data) {
      if (rd.valid) converter.add_map_snapshot(rd.rank, rd.lib_map);
    }
    run.tree = build_tree_from_rankdata_parallel(
        all_data, converter, static_cast<size_t>(num_threads),
        1e6 / sampling_freq_hz);
    run.core_time_s = read_measured_core_time(dir, run.num_ranks);
    std::cout << "  " << dir << ": " << run.num_ranks << " rank(s), "
              << run.tree->total_samples() << " samples";
    if (run.core_time_s > 0) {
      std::cout << ", measured " << std::fixed << std::setprecision(3)
                << run.core_time_s / run.num_ranks << " s per rank";
    }
    std::cout << "\n";
    runs.push_back(std::move(run));
  }

  std::sort(runs.begin(), runs.end(),
            [](const Run& a, const Run& b) { return a.num_ranks < b.num_ranks; });

  std::vector<ScaleInput> inputs;
  std::vector<std::string> sorted_dirs;
  for (const Run& run : runs) {
    inputs.push_back({run.tree.get(), static_cast<size_t>(run.num_ranks),
                      run.core_time_s});
    sorted_dirs.push_back(run.dir);
  }

  ScalabilityOptions options;
  options.mode = mode;
  options.sampling_freq_hz = sampling_freq_hz;
  ScalabilityResult result = ScalabilityAnalyzer::analyze(inputs, options);
  if (result.scales.empty()) {
    std::cerr << "Error: scalability analysis needs at least two runs with "
                 "different process counts\n";
    return 1;
  }

  print_scalability_report(result, model_options ? 3 : 10);

  if (json_dir) {
    char path[512];
    std::snprintf(path, sizeof(path), "%s/scalability.json", json_dir);
    if (export_scalability_json(result, sorted_dirs, 50, path)) {
      std::cout << "\n  Scalability: " << path << "\n";
    }
  }

  if (model_options) {
    ModellingResult models = PerformanceModeller::build(result, *model_options);
    if (!models.valid()) {
      std::cerr << "Error: modelling failed\n";
      return 1;
    }
    print_model_report(models, 12);
    if (json_dir) {
      char path[512];
      std::snprintf(path, sizeof(path), "%s/model.json", json_dir);
      if (export_model_json(models, *model_options, 100, path)) {
        std::cout << "\n  Models: " << path << "\n";
      }
    }
  }
  return 0;
}

// ============================================================================
// Communication volume modelling (data of the communication sampler)
// ============================================================================

static int detect_num_comm_ranks(const char* data_dir, int max_ranks = 4096) {
  int num_ranks = 0;
  for (int i = 0; i < max_ranks; ++i) {
    char path[512];
    std::snprintf(path, sizeof(path), "%s/perflow_comm_rank_%d.ctx.txt", data_dir, i);
    if (!file_exists(path)) break;
    num_ranks = i + 1;
  }
  return num_ranks;
}

/// Read the context summaries of one run and merge them over the ranks.
/// Contexts are identified by the communication function and the names of
/// its callers; with `call_sites` the calling instruction is kept as well, so
/// that several calls inside one function stay apart.
/// Read the per-call records of one process. Returns false unless every call
/// of the process is in the file (sampling off, nothing dropped).
static bool load_comm_timeline(const std::string& base, CommRankTiming& timing) {
  // "# contexts: N  calls: C  sampled: S  dropped_records: D" in the summary
  unsigned long long calls = 0, sampled = 0, dropped = 1;
  {
    std::ifstream in(base + ".ctx.txt");
    std::string line;
    while (std::getline(in, line) && !line.empty() && line[0] == '#') {
      unsigned long long contexts = 0;
      if (std::sscanf(line.c_str(),
                      "# contexts: %llu calls: %llu sampled: %llu dropped_records: %llu",
                      &contexts, &calls, &sampled, &dropped) == 4) {
        break;
      }
    }
  }
  if (calls == 0 || sampled != calls || dropped != 0) return false;
  FILE* f = std::fopen((base + ".samples.csv").c_str(), "r");
  if (f == nullptr) return false;
  std::vector<CommEvent> events;
  events.reserve(static_cast<size_t>(calls));
  char line[512];
  while (std::fgets(line, sizeof(line), f) != nullptr) {
    // ctx,func,peer,tag,bytes,start_s,duration_s,prob
    char func[64];
    unsigned ctx = 0;
    int peer = 0, tag = 0;
    unsigned long long bytes = 0;
    double start = 0, duration = 0, prob = 0;
    if (std::sscanf(line, "%u,%63[^,],%d,%d,%llu,%lf,%lf,%lf", &ctx, func, &peer, &tag,
                    &bytes, &start, &duration, &prob) != 8) {
      continue;  // header
    }
    CommEvent e;
    e.kind = CommEvent::classify(func);
    e.start_s = start;
    e.duration_s = duration;
    // Completion calls record the number of requests in the size column
    e.requests = e.kind == CommEvent::kComplete ? static_cast<double>(bytes) : 0.0;
    events.push_back(e);
  }
  std::fclose(f);
  if (events.size() != calls) return false;
  timing = CommRankTiming::summarize(events);
  return true;
}

static bool load_comm_run(const std::string& dir, int num_ranks,
                          SymbolResolver* resolver, bool call_sites,
                          CommVolumeInput& input) {
  input.num_procs = static_cast<size_t>(num_ranks);
  std::map<std::pair<std::string, std::vector<std::string>>, CommContextRecord> merged;
  for (int r = 0; r < num_ranks; ++r) {
    const std::string base = dir + "/perflow_comm_rank_" + std::to_string(r);
    LibraryMap lib_map;
    {
      LibraryMapImporter importer((base + ".libmap").c_str());
      if (importer.importMap(lib_map, nullptr) != DataResult::kSuccess) {
        std::cerr << "Warning: cannot read " << base << ".libmap; callers of "
                  << "rank " << r << " stay unresolved\n";
      }
    }
    std::ifstream in(base + ".ctx.txt");
    if (!in) {
      std::cerr << "Error: cannot read " << base << ".ctx.txt\n";
      return false;
    }
    // Contexts of this rank that fall together after naming
    std::set<std::pair<std::string, std::vector<std::string>>> seen;
    std::string line;
    while (std::getline(in, line)) {
      if (line.empty() || line[0] == '#') continue;
      std::istringstream fields(line);
      // id func calls sampled est_calls final_prob halvings resets
      // sampled_time_s est_time_s min_time_s max_time_s est_bytes depth frames...
      std::string id, func, skip;
      double calls = 0, est_time = 0, est_bytes = 0;
      size_t depth = 0;
      fields >> id >> func >> calls >> skip >> skip >> skip >> skip >> skip >>
          skip >> est_time >> skip >> skip >> est_bytes >> depth;
      if (!fields || func.empty()) continue;
      std::vector<std::string> path;  // innermost caller first while reading
      for (size_t i = 0; i < depth; ++i) {
        std::string hex;
        if (!(fields >> hex)) break;
        const uintptr_t addr = static_cast<uintptr_t>(std::strtoull(hex.c_str(), nullptr, 16));
        std::string name;
        auto where = lib_map.resolve(addr);
        if (where.has_value()) {
          if (resolver != nullptr) {
            name = resolver->resolve(where->first, where->second).function_name;
          }
          if (name.empty() || (call_sites && i == 0)) {
            char offset[32];
            std::snprintf(offset, sizeof(offset), "+0x%lx",
                          static_cast<unsigned long>(where->second));
            if (name.empty()) {
              const size_t slash = where->first.find_last_of('/');
              name = slash == std::string::npos ? where->first
                                                : where->first.substr(slash + 1);
            }
            name += offset;
          }
        } else {
          name = "[unresolved]";
        }
        path.push_back(name);
      }
      std::reverse(path.begin(), path.end());
      // Drop the start-up frames above main
      for (size_t i = 0; i < path.size(); ++i) {
        if (path[i] == "main" || path[i].rfind("main+0x", 0) == 0) {
          path.erase(path.begin(), path.begin() + static_cast<long>(i));
          break;
        }
      }
      auto key = std::make_pair(func, path);
      CommContextRecord& rec = merged[key];
      rec.function = func;
      rec.path = path;
      rec.calls += calls;
      // Wait and test calls report the number of requests in this column
      if (func.rfind("MPI_Wait", 0) != 0 && func.rfind("MPI_Test", 0) != 0) {
        rec.bytes += est_bytes;
      }
      rec.time_s += est_time;
      if (seen.insert(key).second) rec.procs += 1;
    }
  }
  for (auto& kv : merged) input.records.push_back(std::move(kv.second));
  return true;
}

static std::string format_volume(double v) {
  char buf[48];
  const double a = std::fabs(v);
  if (a >= 1e9) std::snprintf(buf, sizeof(buf), "%.3fG", v / 1e9);
  else if (a >= 1e6) std::snprintf(buf, sizeof(buf), "%.3fM", v / 1e6);
  else if (a >= 1e4) std::snprintf(buf, sizeof(buf), "%.2fk", v / 1e3);
  else if (a >= 100 || v == std::floor(v)) std::snprintf(buf, sizeof(buf), "%.0f", v);
  else std::snprintf(buf, sizeof(buf), "%.2f", v);
  return buf;
}

static void print_volume_line(const ComponentModel& cm, const ModellingResult& frame,
                              const char* quantity) {
  const PerformanceModel& m = cm.fit.best;
  std::cout << "     " << quantity << "(P) = " << cm.formula << "   [拟合误差 "
            << std::fixed << std::setprecision(1) << m.smape << "%, 交叉验证误差 "
            << 100.0 * m.cv_rel_error << "%]\n          实测:";
  for (size_t s = 0; s < cm.measured.size(); ++s) {
    std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": "
              << format_volume(cm.measured[s]);
    if (s >= frame.fit_points) std::cout << "*";
  }
  std::cout << "\n";
  for (const ModelPrediction& pr : cm.holdout) {
    std::cout << "          留出验证 P=" << static_cast<long long>(pr.procs)
              << ": 预测 " << format_volume(pr.value) << " ["
              << format_volume(pr.low) << ", " << format_volume(pr.high)
              << "], 实测 " << format_volume(pr.actual) << ", 误差 "
              << std::showpos << std::setprecision(1) << pr.error_pct
              << std::noshowpos << "%\n";
  }
  std::cout << "          预测:";
  for (const ModelPrediction& pr : cm.predictions) {
    std::cout << "  P=" << static_cast<long long>(pr.procs) << ": "
              << format_volume(pr.value) << " [" << format_volume(pr.low) << ", "
              << format_volume(pr.high) << "]";
  }
  std::cout << "\n";
}

static void print_volume_entry(const CommVolumeEntry& e, const ModellingResult& frame) {
  std::cout << "  " << (e.function.empty() ? "[全部通信]" : e.function);
  if (!e.path.empty()) {
    std::cout << "  <- ";
    for (size_t i = 0; i < e.path.size(); ++i) {
      std::cout << (i ? " > " : "") << e.path[i];
    }
  }
  std::cout << "\n";
  print_volume_line(e.calls, frame, "每进程调用次数 calls");
  if (e.has_bytes) print_volume_line(e.bytes, frame, "每进程字节数 bytes");
  std::cout << "          实测每进程时间(s):";
  for (size_t s = 0; s < e.time_s.size(); ++s) {
    std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": "
              << std::fixed << std::setprecision(3) << e.time_s[s];
  }
  std::cout << "\n          每次调用时间(us):";
  for (size_t s = 0; s < e.time_s.size(); ++s) {
    const double calls = e.calls.measured[s];
    std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": "
              << std::setprecision(1) << (calls > 0 ? 1e6 * e.time_s[s] / calls : 0.0);
  }
  std::cout << "\n";
  bool partial = false;
  for (double share : e.proc_share) partial = partial || (share > 0 && share < 0.999);
  if (partial) {
    std::cout << "          出现该上下文的进程比例:";
    for (size_t s = 0; s < e.proc_share.size(); ++s) {
      std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": "
                << std::setprecision(2) << e.proc_share[s];
    }
    std::cout << "\n";
  }
}

static void write_volume_entry_json(std::ofstream& out, const CommVolumeEntry& e,
                                    const ModellingResult& frame, const char* indent) {
  out << indent << "{\"function\": ";
  write_json_string(out, e.function);
  out << ", \"path\": [";
  for (size_t i = 0; i < e.path.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_string(out, e.path[i]);
  }
  out << "], \"has_bytes\": " << (e.has_bytes ? "true" : "false") << ", \"time_s\": [";
  for (size_t i = 0; i < e.time_s.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, e.time_s[i]);
  }
  out << "], \"proc_share\": [";
  for (size_t i = 0; i < e.proc_share.size(); ++i) {
    if (i > 0) out << ", ";
    write_json_number(out, e.proc_share[i], 4);
  }
  const std::string inner = std::string(indent) + "  ";
  out << "],\n" << indent << " \"calls\":\n";
  write_component_model_json(out, e.calls, frame, inner.c_str());
  out << ",\n" << indent << " \"bytes\":\n";
  write_component_model_json(out, e.bytes, frame, inner.c_str());
  out << "}";
}

static bool export_comm_model_json(const CommVolumeResult& result,
                                   const CommTimingResult& timing,
                                   const std::string& filepath) {
  std::ofstream out(filepath);
  if (!out) return false;
  const ModellingResult& frame = result.frame;
  out << "{\n  \"quantity\": \"calls and bytes per process\",\n  \"procs\": [";
  for (size_t i = 0; i < frame.procs.size(); ++i) {
    out << (i ? ", " : "") << static_cast<long long>(frame.procs[i]);
  }
  out << "],\n  \"fit_points\": " << frame.fit_points << ",\n  \"predict_procs\": [";
  for (size_t i = 0; i < frame.predict_procs.size(); ++i) {
    out << (i ? ", " : "") << static_cast<long long>(frame.predict_procs[i]);
  }
  out << "],\n  \"total\":\n";
  write_volume_entry_json(out, result.total, frame, "    ");
  out << ",\n  \"functions\": [\n";
  for (size_t i = 0; i < result.functions.size(); ++i) {
    write_volume_entry_json(out, result.functions[i], frame, "    ");
    out << (i + 1 < result.functions.size() ? ",\n" : "\n");
  }
  out << "  ],\n  \"contexts\": [\n";
  for (size_t i = 0; i < result.contexts.size(); ++i) {
    write_volume_entry_json(out, result.contexts[i], frame, "    ");
    out << (i + 1 < result.contexts.size() ? ",\n" : "\n");
  }
  out << "  ],\n  \"timing\": {\"available\": " << (timing.available ? "true" : "false");
  if (timing.available) {
    out << ", \"seconds_per_call\": " << std::scientific << std::setprecision(6)
        << timing.seconds_per_call << ", \"seconds_per_byte\": "
        << timing.seconds_per_byte << std::fixed << ",\n    \"critical_rank\": [";
    for (size_t i = 0; i < timing.critical_rank.size(); ++i) {
      out << (i ? ", " : "") << timing.critical_rank[i];
    }
    out << "], \"waiting_max\": [";
    for (size_t i = 0; i < timing.waiting_max.size(); ++i) {
      if (i > 0) out << ", ";
      write_json_number(out, timing.waiting_max[i]);
    }
    out << "], \"overlap_share\": [";
    for (size_t i = 0; i < timing.overlap_share.size(); ++i) {
      if (i > 0) out << ", ";
      write_json_number(out, timing.overlap_share[i], 4);
    }
    out << "],\n";
    const std::pair<const char*, const ComponentModel*> series[] = {
        {"program", &timing.program},
        {"program_from_volume", &timing.program_from_volume},
        {"critical_computation", &timing.critical_computation},
        {"mean_computation", &timing.mean_computation},
        {"waiting", &timing.waiting},
        {"communication", &timing.communication},
        {"communication_from_volume", &timing.communication_from_volume},
        {"window", &timing.window},
        {"overlapped", &timing.overlapped},
        {"blocked", &timing.blocked}};
    const size_t count = sizeof(series) / sizeof(series[0]);
    for (size_t i = 0; i < count; ++i) {
      out << "    \"" << series[i].first << "\":\n";
      write_component_model_json(out, *series[i].second, result.frame, "      ");
      out << (i + 1 < count ? ",\n" : "\n");
    }
    out << "  ";
  }
  out << "}\n}\n";
  return static_cast<bool>(out);
}

static int run_comm_volume_modelling(const std::vector<std::string>& data_dirs,
                                     bool fast_mode, bool call_sites,
                                     const char* json_dir,
                                     const ModellingOptions& model_options,
                                     size_t top_contexts) {
  SymbolResolver resolver(SymbolResolver::Strategy::kAutoFallback, true);
  std::vector<CommVolumeInput> inputs;
  std::vector<CommTimingInput> timings;
  bool timelines_complete = true;
  std::cout << "--- Loading communication records ---\n";
  for (const std::string& dir : data_dirs) {
    const int num_ranks = detect_num_comm_ranks(dir.c_str());
    if (num_ranks == 0) {
      std::cerr << "Error: no perflow_comm_rank_*.ctx.txt files found in " << dir
                << " (data of libperflow_mpi_comm_sampler.so is needed)\n";
      return 1;
    }
    CommVolumeInput input;
    if (!load_comm_run(dir, num_ranks, fast_mode ? nullptr : &resolver, call_sites,
                       input)) {
      return 1;
    }
    CommTimingInput timing;
    timing.num_procs = static_cast<size_t>(num_ranks);
    timing.ranks.resize(timing.num_procs);
    bool complete = timelines_complete;
    for (int r = 0; r < num_ranks && complete; ++r) {
      complete = load_comm_timeline(dir + "/perflow_comm_rank_" + std::to_string(r),
                                    timing.ranks[static_cast<size_t>(r)]);
    }
    timelines_complete = timelines_complete && complete;
    std::cout << "  " << dir << ": " << num_ranks << " processes, "
              << input.records.size() << " contexts"
              << (complete ? ", complete time lines" : "") << "\n";
    inputs.push_back(std::move(input));
    timings.push_back(std::move(timing));
  }

  CommVolumeOptions options;
  options.modelling = model_options;
  const CommVolumeResult result = CommVolumeModeller::build(std::move(inputs), options);
  if (!result.valid()) {
    std::cerr << "Error: communication volume modelling needs runs at different "
                 "process counts\n";
    return 1;
  }
  const ModellingResult& frame = result.frame;
  CommTimingResult timing;
  if (timelines_complete) {
    timing = CommVolumeModeller::build_timing(std::move(timings), result, options);
  }

  std::cout << "\n=== 通信量建模 (Communication volume models, 每进程调用次数与字节数) ===\n\n";
  std::cout << "  用于拟合的规模: ";
  for (size_t s = 0; s < frame.fit_points; ++s) {
    std::cout << (s ? ", " : "") << static_cast<long long>(frame.procs[s]);
  }
  if (frame.fit_points < frame.procs.size()) {
    std::cout << "   留出验证 (*): ";
    for (size_t s = frame.fit_points; s < frame.procs.size(); ++s) {
      std::cout << (s > frame.fit_points ? ", " : "")
                << static_cast<long long>(frame.procs[s]);
    }
  }
  std::cout << "\n  调用上下文 " << result.contexts.size() << " 个, 通信函数 "
            << result.functions.size() << " 个\n\n";

  print_volume_entry(result.total, frame);
  std::cout << "\n  按通信函数:\n\n";
  for (const CommVolumeEntry& e : result.functions) print_volume_entry(e, frame);
  std::cout << "\n  按调用上下文 (前 " << std::min(top_contexts, result.contexts.size())
            << " 个, 按字节数、调用次数排序):\n\n";
  for (size_t i = 0; i < result.contexts.size() && i < top_contexts; ++i) {
    print_volume_entry(result.contexts[i], frame);
  }

  if (frame.fit_points < frame.procs.size()) {
    // Errors at the largest held-out scale over all contexts
    std::vector<double> call_err, byte_err;
    for (const CommVolumeEntry& e : result.contexts) {
      if (!e.calls.holdout.empty() && e.calls.holdout.back().actual > 0) {
        call_err.push_back(std::fabs(e.calls.holdout.back().error_pct));
      }
      if (e.has_bytes && !e.bytes.holdout.empty() && e.bytes.holdout.back().actual > 0) {
        byte_err.push_back(std::fabs(e.bytes.holdout.back().error_pct));
      }
    }
    auto summary = [](std::vector<double>& v, const char* what) {
      if (v.empty()) return;
      std::sort(v.begin(), v.end());
      std::cout << "    " << what << ": " << v.size() << " 个上下文, 中位误差 "
                << std::fixed << std::setprecision(2) << v[v.size() / 2]
                << "%, 最大 " << v.back() << "%\n";
    };
    std::cout << "\n  留出验证汇总 (P=" << static_cast<long long>(frame.procs.back())
              << ", 各调用上下文的 |误差|):\n";
    summary(call_err, "调用次数");
    summary(byte_err, "字节数");
  }

  if (timing.available) {
    auto values = [&](const char* label, const std::vector<double>& v, int precision,
                      double scale) {
      std::cout << "     " << label;
      for (size_t s = 0; s < v.size(); ++s) {
        std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": "
                  << std::fixed << std::setprecision(precision) << scale * v[s];
      }
      std::cout << "\n";
    };
    std::cout << "\n=== 依赖 (每进程秒数; 程序时间 = 最慢进程的计算 + 不含等待的通信,"
                 " 等待 = 最慢进程的计算 - 平均计算) ===\n\n";
    print_model_line(timing.program, frame, "");
    print_model_line(timing.critical_computation, frame, "");
    print_model_line(timing.mean_computation, frame, "");
    print_model_line(timing.waiting, frame, "");
    print_model_line(timing.communication, frame, "");
    std::cout << "  最慢的进程:";
    for (size_t s = 0; s < timing.critical_rank.size(); ++s) {
      std::cout << "  P=" << static_cast<long long>(frame.procs[s]) << ": rank "
                << timing.critical_rank[s];
    }
    std::cout << "\n";
    values("等待最久的进程等了(s):", timing.waiting_max, 3, 1.0);

    std::cout << "\n=== 重叠 (非阻塞请求未完成期间, 每进程秒数) ===\n\n";
    print_model_line(timing.window, frame, "");
    print_model_line(timing.overlapped, frame, "");
    print_model_line(timing.blocked, frame, "");
    values("窗口内用于计算的比例(%):", timing.overlap_share, 1, 100.0);

    std::cout << "\n=== 通信量换算成时间 (不含等待的通信 = a * 调用次数 + b * 字节数) ===\n\n";
    std::cout << "     a = " << std::scientific << std::setprecision(3)
              << timing.seconds_per_call << " s/次,  b = " << timing.seconds_per_byte
              << " s/字节" << std::fixed << "\n";
    print_model_line(timing.communication_from_volume, frame, "");
    print_model_line(timing.program_from_volume, frame, "");
  } else {
    std::cout << "\n  (时间线不完整: 依赖、重叠和通信量换算时间需要全量记录,"
                 " 采集时设 PERFLOW_COMM_ADAPTIVE=0 PERFLOW_COMM_INIT_PROB=1)\n";
  }

  if (json_dir != nullptr) {
    const std::string path = std::string(json_dir) + "/comm_model.json";
    if (export_comm_model_json(result, timing, path)) {
      std::cout << "\n  JSON: " << path << "\n";
    } else {
      std::cerr << "Error: cannot write " << path << "\n";
      return 1;
    }
  }
  return 0;
}


// ============================================================================
// Main
// ============================================================================

int main(int argc, char* argv[]) {
  auto t_start = std::chrono::steady_clock::now();
  std::cout << "PerFlow Post-Analysis\n";
  std::cout << "=====================\n\n";

  const char* data_dir = "/tmp";
  bool fast_mode = false;
  const char* json_dir = nullptr;

  std::vector<std::string> scalability_dirs;
  bool scalability_mode = false;
  ScalingMode scaling_mode = ScalingMode::kWeak;
  double sampling_freq_hz = 1000.0;
  bool model_mode = false;
  ModellingOptions model_options;
  bool comm_model_mode = false;
  bool comm_call_sites = false;
  size_t comm_top = 20;

  for (int i = 1; i < argc; ++i) {
    if (std::strcmp(argv[i], "--fast") == 0) {
      fast_mode = true;
    } else if (std::strcmp(argv[i], "--json") == 0 && i + 1 < argc) {
      json_dir = argv[++i];
    } else if (std::strcmp(argv[i], "--scalability") == 0) {
      scalability_mode = true;
    } else if (std::strcmp(argv[i], "--model") == 0) {
      scalability_mode = true;
      model_mode = true;
    } else if (std::strcmp(argv[i], "--comm-model") == 0) {
      scalability_mode = true;  // data directories follow, one per process count
      comm_model_mode = true;
    } else if (std::strcmp(argv[i], "--call-sites") == 0) {
      comm_call_sites = true;
    } else if (std::strcmp(argv[i], "--top") == 0 && i + 1 < argc) {
      comm_top = static_cast<size_t>(std::max(0, std::atoi(argv[++i])));
    } else if (std::strcmp(argv[i], "--predict") == 0 && i + 1 < argc) {
      std::stringstream list(argv[++i]);
      std::string item;
      while (std::getline(list, item, ',')) {
        const double procs = std::atof(item.c_str());
        if (procs >= 1.0) model_options.predict_procs.push_back(procs);
      }
    } else if (std::strcmp(argv[i], "--holdout") == 0 && i + 1 < argc) {
      model_options.holdout = static_cast<size_t>(std::max(0, std::atoi(argv[++i])));
    } else if (std::strcmp(argv[i], "--weak") == 0) {
      scaling_mode = ScalingMode::kWeak;
    } else if (std::strcmp(argv[i], "--strong") == 0) {
      scaling_mode = ScalingMode::kStrong;
    } else if (std::strcmp(argv[i], "--freq") == 0 && i + 1 < argc) {
      sampling_freq_hz = std::atof(argv[++i]);
      if (!(sampling_freq_hz > 0)) sampling_freq_hz = 1000.0;
    } else if (argv[i][0] != '-') {
      if (scalability_mode) {
        scalability_dirs.emplace_back(argv[i]);
      } else {
        data_dir = argv[i];
      }
    }
  }

  int hw_threads = static_cast<int>(std::thread::hardware_concurrency());
  if (hw_threads <= 0) hw_threads = 4;
  int num_threads = std::min(hw_threads, 16);

  if (comm_model_mode) {
    if (scalability_dirs.size() < 3 + model_options.holdout) {
      std::cerr << "Error: --comm-model needs at least three data directories "
                   "(one per process count) besides the held-out ones\n";
      return 1;
    }
    std::cout << "Mode: communication volume modelling, " << scalability_dirs.size()
              << " runs\n\n";
    return run_comm_volume_modelling(scalability_dirs, fast_mode, comm_call_sites,
                                     json_dir, model_options, comm_top);
  }

  if (scalability_mode) {
    if (scalability_dirs.size() < 2) {
      std::cerr << "Error: --scalability needs at least two data directories "
                   "(one per process count)\n";
      return 1;
    }
    if (model_mode && scalability_dirs.size() < 3 + model_options.holdout) {
      std::cerr << "Error: --model needs at least three data directories "
                   "(one per process count) besides the held-out ones\n";
      return 1;
    }
    std::cout << "Mode: " << (model_mode ? "performance modelling" : "scalability")
              << " ("
              << (scaling_mode == ScalingMode::kWeak ? "weak" : "strong")
              << " scaling), " << scalability_dirs.size() << " runs, "
              << sampling_freq_hz << " Hz\n";
    if (json_dir) std::cout << "JSON output: " << json_dir << "\n";
    std::cout << "Threads: " << num_threads << "\n\n";
    return run_scalability_analysis(scalability_dirs, scaling_mode,
                                    sampling_freq_hz, fast_mode, json_dir,
                                    num_threads,
                                    model_mode ? &model_options : nullptr);
  }

  std::cout << "Data directory: " << data_dir << "\n";
  if (fast_mode) std::cout << "Mode: fast (skip symbol resolution)\n";
  if (json_dir) std::cout << "JSON output: " << json_dir << "\n";
  std::cout << "Threads: " << num_threads << "\n\n";

  // 1. Detect ranks
  int num_ranks = detect_num_ranks(data_dir);
  if (num_ranks == 0) {
    std::cerr << "Error: no perflow_mpi_rank_*.pflw files found in "
              << data_dir << "\n";
    return 1;
  }
  std::cout << "Detected " << num_ranks << " rank(s)\n";

  // 2. Parallel load all rank data
  std::cout << "\n--- Loading data (parallel) ---\n";
  auto t_load_start = std::chrono::steady_clock::now();
  std::vector<RankData> all_data =
      load_all_ranks_parallel(data_dir, num_ranks, num_threads);
  auto t_load_end = std::chrono::steady_clock::now();
  double load_sec = std::chrono::duration<double>(t_load_end - t_load_start).count();
  std::cout << "  Load time: " << std::fixed << std::setprecision(2)
            << load_sec << "s\n";

  // 3. Create OffsetConverter with SymbolResolver
  bool use_symbols = !fast_mode;
  auto resolver = std::make_shared<SymbolResolver>(
      SymbolResolver::Strategy::kAutoFallback, true);
  OffsetConverter converter(resolver);
  for (const auto& rd : all_data) {
    if (rd.valid) converter.add_map_snapshot(rd.rank, rd.lib_map);
  }

  // 4. Run analyses
  std::cout << "\n--- Running analyses ---\n";
  auto t_analysis_start = std::chrono::steady_clock::now();

  analysis_imbalance(all_data, num_ranks);
  auto imbalance_entries = analysis_imbalance_context_parallel(
      all_data, converter, num_ranks, num_threads, use_symbols, 20);
  analysis_compute_comm(all_data, converter, use_symbols);
  analysis_hotspot(all_data, converter, use_symbols, 20);

  auto t_analysis_end = std::chrono::steady_clock::now();
  double analysis_sec =
      std::chrono::duration<double>(t_analysis_end - t_analysis_start).count();
  std::cout << "\n  Analysis time: " << std::fixed << std::setprecision(2)
            << analysis_sec << "s\n";

  // 5. Build performance tree (parallel) + export JSON
  if (json_dir) {
    std::cout << "\n--- Building performance tree (parallel) ---\n";
    auto t_tree_start = std::chrono::steady_clock::now();

    // Build from already-loaded data (works for both binary + text inputs)
    auto tree = build_tree_from_rankdata_parallel(
        all_data, converter, static_cast<size_t>(num_threads), 1000.0);

    auto t_tree_end = std::chrono::steady_clock::now();
    double tree_sec =
        std::chrono::duration<double>(t_tree_end - t_tree_start).count();
    std::cout << "  Built tree from " << num_ranks << " rank(s), "
              << (tree ? tree->total_samples() : 0) << " total samples\n";
    std::cout << "  Tree build time: " << std::fixed << std::setprecision(2)
              << tree_sec << "s\n";

    // Export JSON
    char tree_json[512], hotspot_json[512];
    std::snprintf(tree_json, sizeof(tree_json), "%s/calltree.json", json_dir);
    std::snprintf(hotspot_json, sizeof(hotspot_json), "%s/hotspot.json",
                  json_dir);

    std::cout << "\n--- Exporting JSON ---\n";
    char node_imbalance_json[512];
    std::snprintf(node_imbalance_json, sizeof(node_imbalance_json),
                  "%s/node_imbalance.json", json_dir);

    if (tree) {
      std::cout << "\n--- Building node imbalance map ---\n";
      NodeRankSamplesSparse node_rank_samples;
      std::vector<uint64_t> total_samples_per_rank;
      // Note: max_depth must match export_calltree_and_node_imbalance_json()
      compute_node_rank_samples_sparse_parallel(
          all_data, converter, num_ranks, static_cast<size_t>(num_threads),
          use_symbols, /*max_depth*/ 50, node_rank_samples,
          total_samples_per_rank);

      if (export_calltree_and_node_imbalance_json(
              *tree, tree_json, node_imbalance_json, node_rank_samples,
              total_samples_per_rank, num_ranks, /*max_depth*/ 50)) {
        std::cout << "  Call tree:   " << tree_json << "\n";
        std::cout << "  Node imbalance: " << node_imbalance_json << "\n";
      }
    }
    if (export_hotspot_json(all_data, converter, hotspot_json)) {
      std::cout << "  Hotspot:    " << hotspot_json << "\n";
    }
    char imbalance_json[512];
    std::snprintf(imbalance_json, sizeof(imbalance_json), "%s/imbalance.json",
                  json_dir);
    if (export_imbalance_json(imbalance_entries, 20, imbalance_json)) {
      std::cout << "  Imbalance:  " << imbalance_json << "\n";
    }
  }

  auto t_end = std::chrono::steady_clock::now();
  double total_sec = std::chrono::duration<double>(t_end - t_start).count();
  std::cout << "\nTotal time: " << std::fixed << std::setprecision(2)
            << total_sec << "s\n";

  std::cout << "\nUsage: " << (argc > 0 ? argv[0] : "perflow_post_analysis")
            << " <data_dir> [--fast] [--json <output_dir>]\n"
            << "       " << (argc > 0 ? argv[0] : "perflow_post_analysis")
            << " --model <dir_P1> <dir_P2> <dir_P3> [...] [--weak|--strong]"
               " [--predict P1,P2] [--holdout N] [--json <out>]\n"
            << "       " << argv[0]
            << " --comm-model <dir_P1> <dir_P2> <dir_P3> [...] [--predict P1,P2]"
               " [--holdout N] [--call-sites] [--top N] [--json <out>]\n"
            << "       " << argv[0]
            << " --scalability <dir_P1> <dir_P2> [...] [--weak|--strong]"
               " [--freq <Hz>] [--json <output_dir>]\n";
  return 0;
}
