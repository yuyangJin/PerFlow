# 在线预加载的中断自适应采样

功能一第三方测试的展示顺序、开销口径、通过条件和待补齐项见 [ACCEPTANCE_DEMO.md](ACCEPTANCE_DEMO.md)。

最新四配置固定/自适应的**耗时占比**比较见 [TIME_SHARE_REPORT.md](TIME_SHARE_REPORT.md)，
包括计算/MPI占比、主要函数变化和固定参考干扰的限制。仅复用数据分析，没有追加负载。
耗时接近的两对四节点自适应trace及重复占比分析见 [CLOSE_DURATION_REPORT.md](CLOSE_DURATION_REPORT.md)。

四种应用配置各自的 `sbatch` 命令和结果目录见 [RUN_CASES.md](RUN_CASES.md)。
入口已独立为 `run_lulesh_single.sbatch`、`run_lulesh_multi.sbatch`、`run_amss_single.sbatch`、`run_amss_multi.sbatch`。
已从实际仓库根目录完成四组运行，结果见 [REPOSITORY_RUN_REPORT.md](REPOSITORY_RUN_REPORT.md)。
固定/自适应汇总对照见 [SAMPLING_QUALITY_REPORT.md](SAMPLING_QUALITY_REPORT.md)。
最新单例逐时刻对照见 [TIMELINE_REPORT.md](TIMELINE_REPORT.md)：1ms函数状态差异66.06%，
明确为同轨迹离线重放，不能当作真实在线逐时刻精确误差率。

当前分支的新构建和实测结果见 [PRELOAD_REPORT.md](PRELOAD_REPORT.md)：203项CTest通过，
C/C++及传统Fortran入口通过；LULESH8单次应用区间/含导出墙钟开销为2.08%/2.19%。

`libperflow_mpi_adaptive_sampler.so` 在应用启动时通过 `LD_PRELOAD` 加载，
在 MPI 初始化成功后启动 POSIX 定时器，采集主 MPI 线程的调用栈；MPI_Finalize 前停止并导出。
不需要修改应用源码或把 PerFlow 链接进应用。它是启动时的动态库预加载方案，不是对运行中进程执行 attach 或二进制代码改写。

## 构建与安装

以下编译及运行命令在集群上都应放入 Slurm 作业，计时使用独占节点。
需要 C++17、MPI、libunwind、POSIX 定时器；无需 PAPI。

```bash
cmake -S /path/to/PerFlow -B build \
  -DPERFLOW_BUILD_TESTS=OFF -DPERFLOW_BUILD_EXAMPLES=OFF -DPERFLOW_BUILD_PYTHON=OFF
cmake --build build --target perflow_mpi_adaptive_sampler -j4
# 仅安装预加载库和启动器，不安装Python绑定或整个分析开发包。
cmake --install build --prefix /path/to/perflow-runtime --component Runtime
```

构建树提供 `build/lib/libperflow_mpi_adaptive_sampler.so` 和可执行的 `build/bin/perflow-record`。
安装目录提供 `bin/perflow-record` 和 `lib` 或 `lib64` 下的采集库。
自定义路径的 libunwind/MPI 依赖仍需通过环境模块或 `LD_LIBRARY_PATH` 提供。

## 运行方式

推荐让每个 MPI rank 分别执行启动器，避免将采集库加载进 `mpirun`：

```bash
mpirun -n 8 --bind-to core \
  /path/to/build/bin/perflow-record --output /path/to/new-run/samples -- \
  /path/to/lulesh2.0 -s 30 -i 300
```

也可直接显式传递 `LD_PRELOAD`：

```bash
mkdir -p /path/to/new-run/samples
mpirun -n 8 --bind-to core \
  -x LD_PRELOAD=/path/to/build/lib/libperflow_mpi_adaptive_sampler.so \
  -x PERFLOW_OUTPUT_DIR=/path/to/new-run/samples \
  /path/to/lulesh2.0 -s 30 -i 300
```

每次使用新的输出目录。多节点需所有节点能访问采集库、启动器和程序；输出可用共享目录或结束后归档的节点本地目录。
启动器通过 `exec` 将采集库加载到应用，保留已有其他预加载库；同次运行只选择一个 PerFlow 采样器。
`--library FILE` 或 `PERFLOW_ADAPTIVE_LIBRARY` 可以指定采集库；库路径不能含空白或冒号。
应用应为动态链接的 MPI 程序。采集范围是 MPI 初始化返回后至最终退出前，尚未验证 Fortran `mpi_f08` 绑定。

## 默认设置与输出

| 参数 | 默认值 |
|---|---:|
| `PERFLOW_SAMPLING_FREQ` | 1000 Hz |
| `PERFLOW_TIMER_ADAPTIVE` | 1 |
| `PERFLOW_TIMER_JITTER` | 0.1 |
| `PERFLOW_TIMER_WINDOW` / `PERFLOW_TIMER_STABLE_N` | 64 / 1 |
| `PERFLOW_TIMER_MIN_FREQ` | 基础频率 / 8 |
| `PERFLOW_TIMER_OVERHEAD_BUDGET` | 2% |
| `PERFLOW_TIMER_LOG` | 1 |

环境变量可以覆盖默认值。预算控制采集器估计的采样成本，**不是总开销低于 2% 或 5% 的保证**。
固定频率对照需同时设置 `PERFLOW_TIMER_ADAPTIVE=0 PERFLOW_TIMER_JITTER=0 PERFLOW_TIMER_OVERHEAD_BUDGET=0`。
Linux 上使用 `SIGRTMIN` 并定向到调用 MPI_Init 的线程；有冲突信号用途的应用需要另行适配。

每个 rank 导出：

- `perflow_mpi_rank_N.pflw`：加权调用栈样本。
- `perflow_mpi_rank_N.libmap`：运行时模块地址映射。
- `perflow_mpi_rank_N.sampling.txt`：默认启用的采样决策、频率等级、权重与成本日志。

基础频率 / `2^level` 是控制频率；样本权重为 `2^level`。预算可能将频率限制得比稳定性控制下限更低。
信号送达与采集存在开销，不能将标称 1000 Hz 当成严格实际采样率。

## 当前平台验证入口

`preload_check.sbatch` 在隔离目录构建当前分支，运行 CTest，安装 Runtime，
再检查 C/C++ MPI_Init、MPI_Init_thread、Fortran mpif.h 初始化/退出的在线预加载。
探针程序不链接 PerFlow，使用符号与导出文件核验实际加载；最后执行一次 LULESH 8 进程 `-s 30 -i 300` 基线/采集配对。
`check_preload.py` 校验各 rank 文件、样本权重、默认自适应配置和动态频率，分别报告应用区间与含导出的启动到退出墙钟时间。

平台复现需先把本分支源码打包为 `adaptive-preload-source.tar.gz` 放到平台根目录，再提交：

```bash
cd /A/u/shuixr/perflow-platform-20261213
sbatch preload_check.sbatch
```

提交脚本来自本目录；它不覆盖平台现有 PerFlow 源码或接受模型。
原四组应用的历史入口和耗时见 [APPLICATION_CASES.md](APPLICATION_CASES.md)，历史结果不代替当前分支的新实测。
`verify_sampling.py` 核验已有标记阶段负载数据，不负责启动应用。
# 参数化现场采集入口

预热 → 无采样正常运行 → 在线自适应采样，并直接打印两种计时口径及开销：
见 [TRACE_DEMO.md](TRACE_DEMO.md)。支持 LULESH/AMSS、节点数/进程数/规模/步数参数，
仓库内包含可重建的125Hz策略版本，不需要引用临时试验目录。

## 固定与自适应热点占比饼图

新增离线双饼图、共享函数颜色、逐函数占比差及TV解释，支持LULESH/AMSS六种已测策略。
已有trace统计通过Slurm，未追加应用运行；渲染图像使用已生成的JSON。
源码、复现步骤与验证记录见 [SHARE_PIES.md](SHARE_PIES.md)。

[七个应用的 fast2 采样对比报告](reports/fast2/index.html)按固定采样的前 10 个热点计算函数占比平均绝对误差（百分点），并给出应用区间采样开销与相对降幅。[逐应用核算数据](reports/fast2/hotspot-audit.jsonl)。
