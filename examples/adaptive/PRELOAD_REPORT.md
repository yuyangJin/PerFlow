# adaptive 分支在线预加载采集库验证

已将独立 POSIX 时间中断采样器接入 `adaptive` 的 CMake 构建和 Runtime 安装。
应用启动时通过 `LD_PRELOAD` 加载库，MPI_Init/MPI_Init_thread 成功后开始采样，MPI_Finalize 前停止定时器并导出。
不需要修改应用源码或重新链接应用；这是启动时预加载，不是对已经运行的进程执行 attach 或动态二进制改写。

## 使用与默认值

- 构建目标：`perflow_mpi_adaptive_sampler`。
- 采集库：`build/lib/libperflow_mpi_adaptive_sampler.so`。
- 通用入口：`build/bin/perflow-record --output 新目录 -- 程序 参数...`，应由 MPI 启动器在每个 rank 内执行。
- `cmake --install build --prefix 安装目录 --component Runtime` 安装库和启动器；已验证 lib64 布局下可定位库。
- 默认自适应开启、1000 Hz 基础频率、0.1 抖动、64 样本窗口、2% 估计开销预算、控制日志开启；环境变量可覆盖。
- 计时预算是控制器目标，不是实测总开销保证；详细构建、直接 preload 与启动器命令见 [README.md](README.md)。

## 本次实测

Slurm 作业 7603/7604，在 kp101 独占节点运行；LULESH 使用原有二进制、8 rank、`-s 30 -i 300`。
`--map-by core --bind-to core`，OMP/BLAS线程数1，先无采集基线，再默认配置采集，只做一次配对，未扩规模。

| 计时范围 | 基线 | 带采集 | 配对开销 |
|---|---:|---:|---:|
| 应用演化区间，高精度原生 overall | 16.519294 s | 16.863408 s | **+2.083104%** |
| 启动至退出墙钟，包含采集导出 | 16.91 s | 17.28 s | **+2.188054%** |

墙钟来自 `/usr/bin/time`，只有百分之一秒精度；不是对每个 MPI 组件扰动的精度证明。
这次两个口径均低于5%，但一次配对不能提供跨输入、跨规模或统计上界保证。

8 个 rank 各有 `.pflw`、`.libmap`、`.sampling.txt`，均非空；二进制权重总和与日志逐 rank 一致。
原始样本数为每 rank 1113–1115，控制等级从 0 到 4，表明实际定时器发生降频。
等级4对应控制频率62.5 Hz，预算可将频率压到稳定性控制下限以下；不将该频率称为严格送达率。
本轮未重新运行标记 A/B/A 阶段负载，未新增阶段变化响应延迟的实测结论。

## 在线加载和退出证据

- 同一个 C++ MPI 探针在无 preload 时查不到采集库符号，预加载后通过 `dlsym/dladdr` 查到新库的实际路径。
- `readelf` 检查探针的 DT_NEEDED 没有 PerFlow，证明不是通过应用链接获得采集功能。
- C MPI_Init 和 MPI_Init_thread 两条路径均在2个rank上通过；启用 `LD_BIND_NOW=1` 验证即时符号解析。
- Fortran 传统 mpif.h 初始化/退出在2个rank上通过，使用 Runtime 安装后的启动器与 lib64 库。
- 探针在 MPI_Finalize 返回后仍短暂存活并检查导出文件，退出流程正常。
- libunwind/共享库映射完整性、默认自适应设置和各 rank 动态频率由 `check_preload.py` 实际核验。
- 203 项 CTest 在7603全部通过；修复平台 Fortran 链接后，7604重新构建库并完成集成检查，没有重复运行已通过的同一套C++单元测试。

7603 的补充 Fortran 无采样基线曾失败：

```text
error while loading shared libraries: libgfortran.so.4:
cannot open shared object file: No such file or directory
```

原因是平台默认 mpifort 链接参数带入不需要的 mpi_f08 运行库。
探针只使用 mpif.h，因此改为先通过 mpifort 编译，再仅链接 `mpi_mpifh`、MPI 和当前 gfortran 运行库；7604通过。
没有安装替代运行库或更改原应用。mpi_f08 绑定本轮未验证。

7604 库 SHA256：`fb207b3429be335c2cd819ab0ee8590165f6d2835c50f75bce00382d7e6b80b8`。
远程目录：`/A/u/shuixr/perflow-platform-20261213/adaptive-preload-results/7603` 和 `7604`。
本地机器结果：[preload-result.json](preload-result.json)。

本轮未重复 AMSS、多节点或包装式自适应性能试验，未提交或推送 Git。
