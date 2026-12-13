// Copyright 2024 PerFlow Authors
// Licensed under the Apache License, Version 2.0

#ifndef PERFLOW_ANALYSIS_SYMBOL_RESOLVER_H_
#define PERFLOW_ANALYSIS_SYMBOL_RESOLVER_H_

#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <dlfcn.h>
#if defined(__linux__)
#include <cxxabi.h>
#include <elf.h>
#endif
#if defined(__linux__)
#include <link.h>
#elif defined(__APPLE__)
#include <mach-o/dyld.h>
#endif
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <string>
#include <unordered_map>
#include <sstream>
#include <iomanip>
#include <iostream>
#include <array>
#include <algorithm>
#include <fstream>
#include <mutex>
#include <vector>

namespace perflow {
namespace analysis {

/// Symbol information resolved from an address
struct SymbolInfo {
  std::string function_name;  // Function name (empty if not resolved)
  std::string filename;       // Source file path (empty if not available)
  uint32_t line_number;       // Line number (0 if not available)
  
  SymbolInfo() noexcept : function_name(), filename(), line_number(0) {}
  
  SymbolInfo(const std::string& func, const std::string& file, uint32_t line) noexcept
      : function_name(func), filename(file), line_number(line) {}
  
  /// Check if symbol was resolved successfully
  bool is_resolved() const noexcept {
    return !function_name.empty();
  }
};

/// SymbolResolver resolves memory addresses to function names and source locations
/// using multiple resolution strategies with graceful fallback:
/// 1. dladdr() - Fast, uses export/dynamic symbols
/// 2. addr2line - Slower, uses DWARF debug information
/// 3. Fallback - Returns hex offset if symbols unavailable
class SymbolResolver {
 public:
  /// Resolution strategy
  enum class Strategy {
    kDlAddrOnly,     // Only use dladdr (fast, export symbols only)
    kAddr2LineOnly,  // Only use addr2line (slower, needs debug symbols)
    kAutoFallback    // Try dladdr first, fallback to addr2line
  };
  
  /// Constructor
  /// @param strategy Resolution strategy to use
  /// @param enable_cache Whether to cache resolved symbols
  /// @param debug_mode Whether to print debug information
  explicit SymbolResolver(Strategy strategy = Strategy::kAutoFallback,
                          bool enable_cache = true,
                          bool debug_mode = false) noexcept;
  
  /// Destructor
  ~SymbolResolver() noexcept;
  
  // Disable copy (resources might be heavy)
  SymbolResolver(const SymbolResolver&) = delete;
  SymbolResolver& operator=(const SymbolResolver&) = delete;
  
  // Enable move
  SymbolResolver(SymbolResolver&&) noexcept;
  SymbolResolver& operator=(SymbolResolver&&) noexcept;
  
  /// Resolve an address to symbol information
  /// @param library_path Path to the library/executable
  /// @param offset Offset within the library
  /// @return SymbolInfo with function name and location (may be empty if not resolved)
  SymbolInfo resolve(const std::string& library_path, uintptr_t offset) const;
  
  /// Clear the symbol cache
  void clear_cache() noexcept;
  
  /// Get cache statistics
  struct CacheStats {
    size_t hits;
    size_t misses;
    size_t size;
  };
  
  CacheStats get_cache_stats() const noexcept;
  
  /// Enable or disable debug mode
  void set_debug_mode(bool enabled) noexcept;
  
 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

// ============================================================================
// Implementation
// ============================================================================

// Cache key: library path + offset
using CacheKey = std::pair<std::string, uintptr_t>;

struct CacheKeyHash {
  size_t operator()(const CacheKey& key) const noexcept {
    // Simple hash combining
    size_t h1 = std::hash<std::string>{}(key.first);
    size_t h2 = std::hash<uintptr_t>{}(key.second);
    return h1 ^ (h2 << 1);
  }
};

#if defined(__linux__)
/// Function symbols of one ELF object, read straight from the file.
///
/// The object is never loaded into the analysis process: loading would run
/// its constructors (MPI/UCX plugins and PerFlow's own sampler libraries do
/// real work there), which is unsafe and has crashed the analysis tools.
class ElfSymbolTable {
 public:
  /// Read .symtab and .dynsym of a 64-bit ELF file. An unreadable or
  /// non-ELF file yields an empty table.
  explicit ElfSymbolTable(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) return;

    Elf64_Ehdr eh;
    if (!in.read(reinterpret_cast<char*>(&eh), sizeof(eh))) return;
    if (std::memcmp(eh.e_ident, ELFMAG, SELFMAG) != 0 ||
        eh.e_ident[EI_CLASS] != ELFCLASS64 ||
        eh.e_shentsize != sizeof(Elf64_Shdr) || eh.e_shnum == 0) {
      return;
    }

    std::vector<Elf64_Shdr> sections(eh.e_shnum);
    in.seekg(static_cast<std::streamoff>(eh.e_shoff));
    if (!in.read(reinterpret_cast<char*>(sections.data()),
                 static_cast<std::streamsize>(sections.size() * sizeof(Elf64_Shdr)))) {
      return;
    }

    // Section names tell whether the file carries line number information
    if (eh.e_shstrndx < sections.size()) {
      const Elf64_Shdr& names_sh = sections[eh.e_shstrndx];
      std::vector<char> names(names_sh.sh_size);
      in.seekg(static_cast<std::streamoff>(names_sh.sh_offset));
      if (in.read(names.data(), static_cast<std::streamsize>(names.size()))) {
        static const char kDebugLine[] = ".debug_line";
        for (const Elf64_Shdr& sh : sections) {
          if (sh.sh_name + sizeof(kDebugLine) <= names.size() &&
              std::memcmp(names.data() + sh.sh_name, kDebugLine,
                          sizeof(kDebugLine)) == 0) {
            has_line_info_ = true;
            break;
          }
        }
      }
      in.clear();
    }

    for (const Elf64_Shdr& sh : sections) {
      if (sh.sh_type != SHT_SYMTAB && sh.sh_type != SHT_DYNSYM) continue;
      if (sh.sh_entsize != sizeof(Elf64_Sym) || sh.sh_link >= sections.size()) continue;
      const Elf64_Shdr& str_sh = sections[sh.sh_link];

      std::vector<Elf64_Sym> syms(sh.sh_size / sizeof(Elf64_Sym));
      std::vector<char> strtab(str_sh.sh_size);
      in.clear();
      in.seekg(static_cast<std::streamoff>(sh.sh_offset));
      if (!in.read(reinterpret_cast<char*>(syms.data()),
                   static_cast<std::streamsize>(syms.size() * sizeof(Elf64_Sym)))) {
        continue;
      }
      in.seekg(static_cast<std::streamoff>(str_sh.sh_offset));
      if (!in.read(strtab.data(), static_cast<std::streamsize>(strtab.size()))) {
        continue;
      }

      for (const Elf64_Sym& sym : syms) {
        const unsigned type = ELF64_ST_TYPE(sym.st_info);
        if (type != STT_FUNC && type != STT_GNU_IFUNC) continue;
        if (sym.st_shndx == SHN_UNDEF || sym.st_value == 0) continue;
        if (sym.st_name >= strtab.size()) continue;
        const char* name = strtab.data() + sym.st_name;
        const size_t max_len = strtab.size() - sym.st_name;
        const size_t len = strnlen(name, max_len);
        if (len == 0 || len == max_len) continue;
        symbols_.push_back(Symbol{sym.st_value, sym.st_size, std::string(name, len)});
      }
    }

    std::sort(symbols_.begin(), symbols_.end(),
              [](const Symbol& a, const Symbol& b) {
                if (a.addr != b.addr) return a.addr < b.addr;
                return a.size > b.size;
              });
  }

  /// Name of the function that contains the given address (an address
  /// relative to the object's load base), demangled; empty if none does.
  std::string lookup(uintptr_t offset) const {
    auto it = std::upper_bound(symbols_.begin(), symbols_.end(), offset,
                               [](uintptr_t value, const Symbol& sym) {
                                 return value < sym.addr;
                               });
    if (it == symbols_.begin()) return std::string();
    --it;
    // Symbols with the same start address are sorted largest first: move to
    // the first (largest) one of the group.
    while (it != symbols_.begin() && (it - 1)->addr == it->addr) --it;
    if (offset < it->addr + it->size || (it->size == 0 && offset == it->addr)) {
      return demangle(it->name);
    }
    return std::string();
  }

  bool empty() const noexcept { return symbols_.empty(); }

  /// True if the file has DWARF line tables (source file and line can be
  /// looked up with addr2line).
  bool has_line_info() const noexcept { return has_line_info_; }

 private:
  struct Symbol {
    uint64_t addr;
    uint64_t size;
    std::string name;
  };

  static std::string demangle(const std::string& name) {
    if (name.size() < 2 || name[0] != '_' || name[1] != 'Z') return name;
    int status = 0;
    char* out = abi::__cxa_demangle(name.c_str(), nullptr, nullptr, &status);
    if (status != 0 || out == nullptr) {
      std::free(out);
      return name;
    }
    std::string result(out);
    std::free(out);
    return result;
  }

  std::vector<Symbol> symbols_;
  bool has_line_info_ = false;
};
#endif  // __linux__

// Implementation details
struct SymbolResolver::Impl {
  Strategy strategy;
  bool enable_cache;
  bool debug_mode;
  
  // Symbol cache. resolve() is called from several threads when trees are
  // built in parallel, so every access goes through cache_mutex.
  mutable std::mutex cache_mutex;
  mutable std::unordered_map<CacheKey, SymbolInfo, CacheKeyHash> cache;
  mutable size_t cache_hits;
  mutable size_t cache_misses;

#if defined(__linux__)
  // Symbol tables read from ELF files, one per library
  mutable std::mutex elf_mutex;
  mutable std::unordered_map<std::string, std::shared_ptr<ElfSymbolTable>> elf_tables;
#endif
  
  Impl(Strategy strat, bool cache_enabled, bool debug) noexcept
      : strategy(strat), enable_cache(cache_enabled), debug_mode(debug),
        cache_hits(0), cache_misses(0) {
    if (debug_mode) {
      std::cerr << "[SymbolResolver] Initialized with strategy=";
      switch (strategy) {
        case Strategy::kDlAddrOnly: std::cerr << "kDlAddrOnly"; break;
        case Strategy::kAddr2LineOnly: std::cerr << "kAddr2LineOnly"; break;
        case Strategy::kAutoFallback: std::cerr << "kAutoFallback"; break;
      }
      std::cerr << ", cache=" << (enable_cache ? "enabled" : "disabled") << "\n";
    }
  }
  
  /// Try to resolve using dladdr (fast, export symbols)
  SymbolInfo resolve_with_dladdr(const std::string& library_path, 
                                  uintptr_t offset) const {
#if defined(__linux__)
    // Read the symbol table from the file instead of loading the library.
    std::shared_ptr<ElfSymbolTable> table;
    {
      std::lock_guard<std::mutex> lock(elf_mutex);
      auto it = elf_tables.find(library_path);
      if (it == elf_tables.end()) {
        it = elf_tables.emplace(library_path,
                                std::make_shared<ElfSymbolTable>(library_path)).first;
      }
      table = it->second;
    }
    std::string name = table->lookup(offset);
    if (name.empty()) {
      return SymbolInfo();
    }
    SymbolInfo info(name, "", 0);
    // The symbol table has no source location; ask addr2line for it when the
    // file has line tables (and only then, as it costs a process per address).
    if (strategy == Strategy::kAutoFallback && table->has_line_info()) {
      SymbolInfo located = try_addr2line(library_path, offset);
      info.filename = located.filename;
      info.line_number = located.line_number;
    }
    return info;
#else
    // For dladdr, we need an actual runtime address, not just an offset.
    // We open/ensure the image is loaded, then compute base + offset.

    void* handle = dlopen(library_path.c_str(), RTLD_LAZY | RTLD_NOLOAD);
    bool should_close = false;
    
    if (!handle) {
      // Loading a library runs its constructors inside the analysis process.
      // PerFlow's own sampler libraries install a sampler in theirs (and tear
      // it down at exit), so they must never be loaded here; addr2line can
      // still resolve their frames.
      if (library_path.find("libperflow_") != std::string::npos) {
        return SymbolInfo();
      }
      // Library not loaded yet, try to load it
      handle = dlopen(library_path.c_str(), RTLD_LAZY);
      if (!handle) {
        return SymbolInfo();
      }
      should_close = true;
    }
    
    uintptr_t base_addr = 0;

#if defined(__linux__)
    // On Linux, use link_map via dlinfo to find the base load address.
    struct link_map* map = nullptr;
    if (dlinfo(handle, RTLD_DI_LINKMAP, &map) == 0 && map != nullptr) {
      base_addr = static_cast<uintptr_t>(map->l_addr);
    }
#elif defined(__APPLE__)
    // On macOS, walk dyld-loaded images to find the requested image base.
    // Match by full path when possible, otherwise by filename suffix.
    const uint32_t n = _dyld_image_count();
    for (uint32_t i = 0; i < n; ++i) {
      const char* name = _dyld_get_image_name(i);
      if (!name) continue;
      const std::string img(name);
      const bool match_full = (img == library_path);
      const bool match_suffix =
          (!match_full && img.size() >= library_path.size() &&
           img.compare(img.size() - library_path.size(), library_path.size(), library_path) == 0);
      if (!match_full && !match_suffix) continue;

      const struct mach_header* hdr = _dyld_get_image_header(i);
      const intptr_t slide = _dyld_get_image_vmaddr_slide(i);
      if (hdr) {
        base_addr = reinterpret_cast<uintptr_t>(hdr) + static_cast<uintptr_t>(slide);
        break;
      }
    }
#else
    (void)offset;
#endif

    if (base_addr != 0) {
      void* addr = reinterpret_cast<void*>(base_addr + offset);
      Dl_info info;
      if (dladdr(addr, &info) != 0 && info.dli_sname != nullptr) {
        std::string func_name = info.dli_sname;
        if (should_close) {
          dlclose(handle);
        }
        return SymbolInfo(func_name, "", 0);
      }
    }
    
    if (should_close) {
      dlclose(handle);
    }
    return SymbolInfo();
#endif  // __linux__
  }
  
  /// Try to resolve using addr2line (slower, needs debug symbols)
  SymbolInfo resolve_with_addr2line(const std::string& library_path,
                                     uintptr_t offset) const {
    if (debug_mode) {
      std::cerr << "[SymbolResolver] resolve_with_addr2line(" << library_path 
                << ", 0x" << std::hex << offset << std::dec << ")\n";
    }
    
    // The offset is relative to the object's load base (see LibraryMap), which
    // is exactly what addr2line expects.
    SymbolInfo result = try_addr2line(library_path, offset);
    if (result.is_resolved()) {
      return result;
    }

    if (debug_mode) {
      std::cerr << "[SymbolResolver]   FAILED to resolve\n";
    }
    return SymbolInfo();
  }
  
  /// Helper to try addr2line with a specific offset
  SymbolInfo try_addr2line(const std::string& library_path,
                           uintptr_t offset) const {
    // Build addr2line command
    std::ostringstream cmd;
    cmd << "addr2line -e " << library_path 
        << " -f -C 0x" << std::hex << offset 
        << " 2>/dev/null";
    
    if (debug_mode) {
      std::cerr << "[SymbolResolver]     Executing: " << cmd.str() << "\n";
    }
    
    FILE* pipe = popen(cmd.str().c_str(), "r");
    if (!pipe) {
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     ERROR: popen failed\n";
      }
      return SymbolInfo();
    }
    
    // Read function name (first line)
    std::array<char, 512> func_buffer{};
    if (!fgets(func_buffer.data(), func_buffer.size(), pipe)) {
      pclose(pipe);
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     ERROR: Failed to read function name line\n";
      }
      return SymbolInfo();
    }
    
    std::string func_name(func_buffer.data());
    // Remove trailing newline and whitespace
    while (!func_name.empty() && (func_name.back() == '\n' || func_name.back() == '\r' || func_name.back() == ' ')) {
      func_name.pop_back();
    }
    
    if (debug_mode) {
      std::cerr << "[SymbolResolver]     Function name: '" << func_name << "'\n";
    }
    
    // Read source location (second line)
    std::array<char, 512> loc_buffer{};
    if (!fgets(loc_buffer.data(), loc_buffer.size(), pipe)) {
      pclose(pipe);
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     No location line, checking if function is valid\n";
      }
      // We have function name but no location
      // Accept function name if it looks valid (not ?? or empty)
      if (!func_name.empty() && func_name != "??" && func_name != "??:0" && func_name != "??:?") {
        if (debug_mode) {
          std::cerr << "[SymbolResolver]     Returning function only: " << func_name << "\n";
        }
        return SymbolInfo(func_name, "", 0);
      }
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     Function name not valid, returning unresolved\n";
      }
      return SymbolInfo();
    }
    
    std::string location(loc_buffer.data());
    // Remove trailing newline and whitespace
    while (!location.empty() && (location.back() == '\n' || location.back() == '\r' || location.back() == ' ')) {
      location.pop_back();
    }
    
    if (debug_mode) {
      std::cerr << "[SymbolResolver]     Location: '" << location << "'\n";
    }
    
    pclose(pipe);
    
    // Check if resolution failed - addr2line returns "??" for unresolved
    // Be more lenient - only reject if both function and location are clearly unresolved
    if (func_name == "??" && (location == "??:0" || location == "??:?" || location == "??")) {
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     Both function and location unresolved (" "?" "?" ")\n";
      }
      return SymbolInfo();  // Not resolved
    }
    
    // If function name is valid but location is ??, still return the function
    if (func_name == "??") {
      // Only function is unresolved, check if we have location
      if (location != "??:0" && location != "??:?" && location != "??") {
        func_name = "";  // Clear unresolved function but keep location
        if (debug_mode) {
          std::cerr << "[SymbolResolver]     Function unresolved but have location\n";
        }
      } else {
        if (debug_mode) {
          std::cerr << "[SymbolResolver]     Both unresolved\n";
        }
        return SymbolInfo();  // Both unresolved
      }
    }
    
    std::string filename;
    uint32_t line_number = 0;
    
    // Parse location if it doesn't look like an unresolved marker
    if (!location.empty() && location != "??:0" && location != "??:?" && location != "??") {
      size_t colon_pos = location.rfind(':');
      if (colon_pos != std::string::npos) {
        filename = location.substr(0, colon_pos);
        std::string line_str = location.substr(colon_pos + 1);
        
        // Try to parse line number
        try {
          if (line_str != "?" && !line_str.empty()) {
            line_number = static_cast<uint32_t>(std::stoul(line_str));
          }
        } catch (...) {
          // Failed to parse line number, keep it as 0
          if (debug_mode) {
            std::cerr << "[SymbolResolver]     Failed to parse line number: " << line_str << "\n";
          }
        }
      }
    }
    
    // Return if we have at least function name or filename
    if (!func_name.empty() || !filename.empty()) {
      if (debug_mode) {
        std::cerr << "[SymbolResolver]     Resolved: func='" << func_name 
                  << "', file='" << filename << "', line=" << line_number << "\n";
      }
      return SymbolInfo(func_name, filename, line_number);
    }
    
    if (debug_mode) {
      std::cerr << "[SymbolResolver]     No valid info, returning unresolved\n";
    }
    return SymbolInfo();
  }
};

inline SymbolResolver::SymbolResolver(Strategy strategy, bool enable_cache, bool debug_mode) noexcept
    : impl_(std::make_unique<Impl>(strategy, enable_cache, debug_mode)) {
}

inline SymbolResolver::~SymbolResolver() noexcept = default;

inline SymbolResolver::SymbolResolver(SymbolResolver&&) noexcept = default;

inline SymbolResolver& SymbolResolver::operator=(SymbolResolver&&) noexcept = default;

inline void SymbolResolver::set_debug_mode(bool enabled) noexcept {
  impl_->debug_mode = enabled;
}

inline SymbolInfo SymbolResolver::resolve(const std::string& library_path, 
                                    uintptr_t offset) const {
  if (impl_->debug_mode) {
    std::cerr << "\n[SymbolResolver] resolve(\"" << library_path 
              << "\", 0x" << std::hex << offset << std::dec << ")\n";
  }
  
  // Check cache first
  if (impl_->enable_cache) {
    CacheKey key(library_path, offset);
    std::lock_guard<std::mutex> lock(impl_->cache_mutex);
    auto it = impl_->cache.find(key);
    if (it != impl_->cache.end()) {
      impl_->cache_hits++;
      if (impl_->debug_mode) {
        std::cerr << "[SymbolResolver] Cache HIT -> " << it->second.function_name << "\n";
      }
      return it->second;
    }
    impl_->cache_misses++;
    if (impl_->debug_mode) {
      std::cerr << "[SymbolResolver] Cache MISS\n";
    }
  }
  
  SymbolInfo result;
  
  // Try resolution based on strategy
  switch (impl_->strategy) {
    case Strategy::kDlAddrOnly:
      if (impl_->debug_mode) {
        std::cerr << "[SymbolResolver] Using kDlAddrOnly strategy\n";
      }
      result = impl_->resolve_with_dladdr(library_path, offset);
      break;
      
    case Strategy::kAddr2LineOnly:
      if (impl_->debug_mode) {
        std::cerr << "[SymbolResolver] Using kAddr2LineOnly strategy\n";
      }
      result = impl_->resolve_with_addr2line(library_path, offset);
      break;
      
    case Strategy::kAutoFallback:
      if (impl_->debug_mode) {
        std::cerr << "[SymbolResolver] Using kAutoFallback strategy\n";
        std::cerr << "[SymbolResolver] Trying dladdr first...\n";
      }
      // Try dladdr first (faster)
      result = impl_->resolve_with_dladdr(library_path, offset);
      
      // If dladdr didn't find the symbol, try addr2line
      if (!result.is_resolved()) {
        if (impl_->debug_mode) {
          std::cerr << "[SymbolResolver] dladdr failed, trying addr2line...\n";
        }
        result = impl_->resolve_with_addr2line(library_path, offset);
      } else if (impl_->debug_mode) {
        std::cerr << "[SymbolResolver] dladdr succeeded: " << result.function_name << "\n";
      }
      break;
  }
  
  // Cache the result
  if (impl_->enable_cache) {
    CacheKey key(library_path, offset);
    std::lock_guard<std::mutex> lock(impl_->cache_mutex);
    impl_->cache[key] = result;
  }
  
  return result;
}

inline void SymbolResolver::clear_cache() noexcept {
  std::lock_guard<std::mutex> lock(impl_->cache_mutex);
  impl_->cache.clear();
  impl_->cache_hits = 0;
  impl_->cache_misses = 0;
}

inline SymbolResolver::CacheStats SymbolResolver::get_cache_stats() const noexcept {
  std::lock_guard<std::mutex> lock(impl_->cache_mutex);
  return CacheStats{
    impl_->cache_hits,
    impl_->cache_misses,
    impl_->cache.size()
  };
}

}  // namespace analysis
}  // namespace perflow

#endif  // PERFLOW_ANALYSIS_SYMBOL_RESOLVER_H_
