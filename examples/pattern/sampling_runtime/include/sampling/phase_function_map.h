// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0
#ifndef PERFLOW_PHASE_FUNCTION_MAP_H_
#define PERFLOW_PHASE_FUNCTION_MAP_H_

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <elf.h>
#include <fcntl.h>
#include <link.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
#include <vector>

namespace perflow { namespace sampling {

/// Resolve function ranges before arming the timer. The interrupt only searches
/// an immutable array; exported stacks retain the original instruction PCs.
class PhaseFunctionMap {
 public:
  struct Range { uintptr_t begin, end; };
  void initialize() {
    ranges_.clear();
    dl_iterate_phdr(collect_module, this);
    normalize();
  }
  explicit PhaseFunctionMap(std::vector<Range> ranges = {}) : ranges_(std::move(ranges)) {
    normalize();
  }
  uintptr_t function(uintptr_t pc) const noexcept {
    size_t lo = 0, hi = ranges_.size();
    while (lo < hi) {
      const size_t mid = lo + (hi - lo) / 2;
      if (ranges_[mid].begin <= pc) lo = mid + 1;
      else hi = mid;
    }
    return lo && pc < ranges_[lo - 1].end ? ranges_[lo - 1].begin : 0;
  }
  uint64_t key(uintptr_t pc) const noexcept {
    const uintptr_t start = function(pc);
    // Low bit separates function identities from unresolved 4 KiB regions.
    return start ? (static_cast<uint64_t>(start) << 1) | 1ULL
                 : static_cast<uint64_t>(pc >> 12) << 1;
  }
  size_t size() const { return ranges_.size(); }
 private:
  static bool within(size_t offset, size_t length, size_t size) {
    return offset <= size && length <= size - offset;
  }
  static int collect_module(dl_phdr_info* module, size_t, void* data) {
    auto& self = *static_cast<PhaseFunctionMap*>(data);
    const bool executable = !module->dlpi_name || !*module->dlpi_name;
    const char* path = executable ? "/proc/self/exe" : module->dlpi_name;
    const int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    struct stat info{};
    if (fstat(fd, &info) || info.st_size < static_cast<off_t>(sizeof(Elf64_Ehdr))) {
      close(fd); return 0;
    }
    const size_t bytes = static_cast<size_t>(info.st_size);
    void* mapped = mmap(nullptr, bytes, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (mapped == MAP_FAILED) return 0;
    const auto* base = static_cast<const unsigned char*>(mapped);
    const auto* elf = reinterpret_cast<const Elf64_Ehdr*>(base);
    if (std::memcmp(elf->e_ident, ELFMAG, SELFMAG) == 0 &&
        elf->e_ident[EI_CLASS] == ELFCLASS64 && elf->e_ident[EI_DATA] == ELFDATA2LSB &&
        elf->e_shentsize == sizeof(Elf64_Shdr) &&
        within(elf->e_shoff, size_t(elf->e_shnum) * sizeof(Elf64_Shdr), bytes)) {
      const auto* sections = reinterpret_cast<const Elf64_Shdr*>(base + elf->e_shoff);
      for (size_t i = 0; i < elf->e_shnum; ++i) {
        const auto& section = sections[i];
        // Main executable: local/Fortran functions too; shared objects: dynamic
        // symbols only, to limit initialization work.
        if (section.sh_type != SHT_DYNSYM && !(executable && section.sh_type == SHT_SYMTAB)) continue;
        if (section.sh_entsize != sizeof(Elf64_Sym) ||
            !within(section.sh_offset, section.sh_size, bytes)) continue;
        const auto* symbols = reinterpret_cast<const Elf64_Sym*>(base + section.sh_offset);
        for (size_t j = 0; j < section.sh_size / sizeof(Elf64_Sym); ++j) {
          const auto& symbol = symbols[j];
          if (ELF64_ST_TYPE(symbol.st_info) != STT_FUNC || symbol.st_shndx == SHN_UNDEF ||
              !symbol.st_size || symbol.st_shndx >= elf->e_shnum ||
              !(sections[symbol.st_shndx].sh_flags & SHF_EXECINSTR)) continue;
          const uintptr_t start = module->dlpi_addr + symbol.st_value;
          if (symbol.st_size <= UINTPTR_MAX - start)
            self.ranges_.push_back({start, start + symbol.st_size});
        }
      }
    }
    munmap(mapped, bytes);
    return 0;
  }
  void normalize() {
    std::sort(ranges_.begin(), ranges_.end(), [](const Range& a, const Range& b) {
      return a.begin < b.begin || (a.begin == b.begin && a.end < b.end);
    });
    size_t count = 0;
    for (const auto& range : ranges_) {
      if (range.end <= range.begin) continue;
      if (count && range.begin < ranges_[count - 1].end)
        ranges_[count - 1].end = std::max(ranges_[count - 1].end, range.end);
      else ranges_[count++] = range;
    }
    ranges_.resize(count);
  }
  std::vector<Range> ranges_;
};
}}
#endif
