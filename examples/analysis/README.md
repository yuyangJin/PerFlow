# 五应用软硬件性能瓶颈分析

工作分支为 `analysis`。所有构建、应用运行、PMU 校准和后处理均由 Slurm 提交；
采集作业独占节点，使用物理核，MPI 显式 `--bind-to core`，固定单线程。
无采样器基线先于每一次带采集器运行。代码、输入生成器、源码锁、报告及网页均在本仓库。

每个应用的强/弱扩展输入、补测命令和双模式报告入口见
[五应用强、弱扩展实验](STRONG_WEAK_SCALING.md)。`--scaling both` 提交两种模式，
`--scaling complement` 只补旧数据缺少的模式；`--full` 覆盖完整单节点进程范围。

## 第三方现场入口：按应用重新分析归档

```bash
cd /A/u/shuixr/PerFlow
python3 examples/analysis/analysis_demo.py --case lulesh
python3 examples/analysis/analysis_demo.py --case amss
python3 examples/analysis/analysis_demo.py --case hpcg
python3 examples/analysis/analysis_demo.py --case lammps
python3 examples/analysis/analysis_demo.py --case sweep3d
```

每个case自动从封存的强/弱扩展原始数据重算分析、审计并导出完整HTML，默认跟随Slurm日志。
旧分析结果保留作参考；逐规模调用树和完整扩展分析均重新执行，不运行应用或采集器。
输出目录自动生成，结束打印 `ANALYSIS_ACCEPTANCE_READY`；取回单文件报告即可离线查看。
归档、校验、计时与输出说明见 [一键验收](ACCEPTANCE.md)。

## 自选 trace 目录入口

本功能现场验收的起点是已有 trace 目录，流程为：
读取 trace → 校验完整性 → 执行瓶颈分析 → 导出报告和可视化。
下方应用构建、运行、采集及硬件校准属于提前准备，不要求现场重新执行。

```bash
cd /A/u/shuixr/PerFlow
python3 examples/analysis/analyze_trace.py \
  --trace /path/to/trace-directory \
  --output /path/to/new-analysis-output
```

命令自动提交 Slurm，只分析已有记录，不启动应用、采样器或硬件校准。
输入目录只读；输出必须位于输入目录之外，并且不能覆盖已有目录。
完成后打印 `TRACE_ANALYSIS_READY`，打开输出的 `report.html` 即可离线查看。
这是内嵌本次 JSON、脚本与样式的单文件报告，无需手动导入或依赖旁边的 JS 文件；
报告使用原 `web_viewer/index.html` 页面：调用树、节点详情、rank 占比、均衡图与拖拽融合、
可扩展性调用树和函数趋势均保留，并在同一页新增硬件分析面板。
目录版入口为 `viewer/index.html`；数据为 `bottlenecks.json`，可直接导入原页面。
硬件部分支持指标切换、rank 选择与调用树联动、诊断证据和 CSV 导出。
只有调用栈数据时，原有调用树与均衡图正常展示，硬件面板说明缺少 PMU，不填造指标。
脚本不按五种应用名称分支计算，五应用要求由五份真实 trace 证明适用性。

支持两种输入：

1. 原始调用栈 trace 目录：包含连续的 `perflow_mpi_rank_0.pflw`、
   `perflow_mpi_rank_0.libmap` 等文件，每个 rank 各一对；`.meta` 可选。
   可分析热点、调用树和各 rank 的函数采样占比分布。
2. 完整采集归档：包含 `protocol.json`、`collection-complete.json`、
   `build-manifest.json` 和多个 `P*/rep*/` 目录。直接读取里面的 trace、
   PMU 记录和无采样基线，分析均衡性、软硬件瓶颈及可扩展性。

裸 trace 中没有的指标不会自动补采或虚构。硬件分析需要已有的 PMU/MPI 计数目录，
可扩展性需要同一应用的可比多规模记录及明确的强/弱扩展配置。
函数采样占比不当作实测函数耗时；没有基线时不计算采样开销。

对裸 trace，显式补充已经归档的硬件数据与同平台校准：

```bash
python3 examples/analysis/analyze_trace.py \
  --trace /path/to/timer/samples \
  --counter-trace /path/to/counter/samples \
  --calibration /path/to/hardware-calibration.json \
  --app lulesh \
  --output /path/to/new-analysis-output
```

`--app` 仅为裸 trace 的展示名称，不执行应用，也不据名称预设诊断结论。
计数目录须与调用栈 trace 对应同一应用/配置；它可来自独立的计数运行，
不会据此回填逐函数硬件计数。没有校准文件时仍展示 IPC/MPKI，硬件归因标记证据不足。
完整归档的可选校准默认只读取归档内的 `hardware-calibration.json`；
不会隐式加载本机后来更新的校准。也可以通过 `--calibration` 显式指定已归档文件。

默认后处理器为仓库已构建的 `build/analysis-demo/perflow/bin/perflow_post_analysis`；
可用 `--post /path/to/perflow_post_analysis` 指定现有工具，不需要构建或启动被测应用。
源级符号解析需要采集时对应的应用/共享库可访问，缺失符号保留未知结果。

当前平台可直接试：

```bash
# 只有调用栈：不要求 PMU、校准或无采样器基线
python3 examples/analysis/analyze_trace.py \
  --trace results/analysis/lulesh/8130/P8/rep1/timer/samples \
  --output results/analysis/lulesh-trace-report

# 已归档多规模输入：应用、规模和扩展口径从目录元数据读取
python3 examples/analysis/analyze_trace.py \
  --trace results/analysis/sweep3d/8137 \
  --calibration build/analysis-demo/hardware-calibration.json \
  --output results/analysis/sweep3d-trace-report
```

## 应用和固定输入

| 应用 | 默认进程数 | 输入 | 扩展口径 |
|---|---|---|---|
| LULESH | 1、8、27 | 局部网格 30³，300 步 | 弱扩展 |
| AMSS-NCKU | 1、2、4、8 | 全局网格 32³，36 步，CPU BSSN 小算例 | 强扩展 |
| HPCG | 1、2、4、8 | 每 rank 32³，`--rt=0` 官方 quick path | 弱扩展 |
| LAMMPS | 1、2、4、8 | LJ FCC，24³ 晶胞，55,296 原子，800 步 | 强扩展 |
| Sweep3D | 1、4、9 | 原始 ASCI Fortran 内核，96³，6 个角度，8 次迭代 | 强扩展 |

### 单节点小规模与扩大系列

当前默认小规模改为：LULESH `1/8/27`，AMSS/HPCG/LAMMPS `1/2/4/8`，
Sweep3D `1/4/9`。LULESH 在 1～9 内只有两个立方数，因此第三点取 27。
早期 8/16 等验收配置的历史输入和结果保留。

128 物理核单节点的扩大点可单独提交，不重复上面的点：

```bash
python3 examples/analysis/01_collect.py --app all --large
```

扩大点：LULESH `64/125`，AMSS/HPCG/LAMMPS `16/32/64/128`，
Sweep3D `16/25/36/49/64/81/100/121`。
所有点保持各自原始问题规模/步数，先无采样基线再计数/采样，独占节点、物理核绑定。
Sweep3D 上游支持网格余数分配；96³ 在 11×11 上的局部网格宽度为 8/9，
这种天然工作量差异不能单独作为硬件瓶颈结论。程序不做 oversubscribe。

小/大批次完成后，可把同一应用的 trace 组合为一个只读多规模目录：

```bash
python3 examples/analysis/merge_collections.py \
  --inputs results/analysis/lulesh/8154 results/analysis/lulesh/8160 \
  --output results/analysis/single-node/lulesh
```

此命令只提交 Slurm 后处理，不运行应用。它核对二进制、实际输入、强/弱口径、
重复次数、采样频率及硬件校准一致性，拒绝重复规模或混用不同问题。
已完成的单规模调用树按原始输入 SHA 验证后复用，明确记录来源；多规模分析重新读取全部 trace。
完整报告显示无采样器基线的程序扩展效率，原调用路径分析仍保留，并标为采集运行的归一化结果。

HPCG 用于分析工具的功能测试，不是 1800 秒正式排名运行，不发布正式 HPCG 分数。
AMSS 是小规模集成算例，不作生产物理解的准确性声明。
源码版本与下载 SHA256 见 `sources.lock.json`。Sweep3D 使用锁定镜像内的原始
`sweep3d.tar`，不用镜像后来修改的 driver，也不用 MPI 通信回放替代应用。
LULESH 源码只读，在独立 build 目录构建。

## 1. 提前准备

在本地下载锁定的三个应用源码归档，然后通过本地上传至集群，集群不依赖 GitHub：

```powershell
python repo/PerFlow/examples/analysis/00_prepare.py --download-only --source-cache .cluster-check/analysis-sources
scp -i C:/Users/shuixirui/.ssh/id_rsa .cluster-check/analysis-sources/hpcg.tar.gz .cluster-check/analysis-sources/lammps.tar.gz .cluster-check/analysis-sources/sweep3d.tar.gz shuixr@kp.th-hpca.com:/A/u/shuixr/
```

集群仓库配置 `analysis.env`（不要提交机器配置）：

```bash
export PERFLOW_DEPS_DIR=/A/u/shuixr/perflow-platform-20261213/deps-install
```

从仓库提交离线构建。当前平台复用已验证的 AMSS CPU 二进制，保存并校验其 SHA256。

```bash
cd /A/u/shuixr/PerFlow
python3 examples/analysis/00_prepare.py \
  --source-cache /A/u/shuixr \
  --deps /A/u/shuixr/perflow-platform-20261213/deps-install \
  --lulesh-source /A/u/shuixr/perflow-platform-20261213/LULESH \
  --amss-binary /A/u/shuixr/perflow-platform-20261213/amss-results/7480/bin/ABE
```

构建完成会打印 `BUILD_READY`，清单为 `build/analysis-demo/build-manifest.json`。
更换 AMSS 二进制或输入后需要重新准备和采集，不能沿用原结果。
AMSS 的 CPU 配置和输入生成器是 `prepare_amss.py`；它接受 `--source`
配置隔离的 AMSS 源码副本，使用上游宏生成器，并记录已知未初始化输出时钟的修复。
新平台需提供适配本平台 MPI/Fortran 的 AMSS 构建，不能复制 ARM 二进制到不同架构运行。

## 2. 校准和采集

先运行同平台正负对照校准：

```bash
python3 examples/analysis/00_calibrate.py
```

`HARDWARE_CONTROLS_PASS` 表示：访存对照触发候选、计算对照不误报访存压力、
人为不均衡可检出、均衡对照不误报。所有原始 rank 计数与日志保留。

五个应用分别提交，各自独占一个节点；默认每规模两轮：

```bash
python3 examples/analysis/01_collect.py --app lulesh
python3 examples/analysis/01_collect.py --app amss
python3 examples/analysis/01_collect.py --app hpcg
python3 examples/analysis/01_collect.py --app lammps
python3 examples/analysis/01_collect.py --app sweep3d
# 或一次提交上面五项：
python3 examples/analysis/01_collect.py --app all
```

每个规模依次执行：预热 → 基线 → PMU/MPI 计数 → 基线 → CPU 周期调用栈采集。
之后自动后处理。输出为 `results/analysis/<app>/<JOB_ID>/`，不会覆盖历史结果。
不传 `--scales` 即使用上面的默认小规模配置；`--large` 使用扩大点。
LULESH 进程数必须为立方数；Sweep3D 扩大系列使用平方布局。
`--hz` 为现有 CPU 周期采样器的名义频率，不是保证的墙钟采样率。

## 3. 汇总与网页

已采好的数据可以反复后处理，无须重跑应用。将五个真实采集目录传入：

```bash
python3 examples/analysis/02_report.py --inputs \
  results/analysis/lulesh/8130 \
  results/analysis/amss/8131 \
  results/analysis/hpcg/8132 \
  results/analysis/lammps/8133 \
  results/analysis/sweep3d/8137 \
  --output results/analysis/five-app-report
```

命令自动提交 Slurm。完成打印 `FIVE_APP_REPORT`。下载整个 `viewer/` 后，
双击输出的 `report.html` 即可离线查看，不需要 Web 服务：

- 硬件面板切换应用/进程规模，查看逐 rank 硬件计数与时间。
- 原调用树、节点详情、单 rank/平均占比，以及均衡图拖拽融合。
- 原可扩展性调用树和函数趋势保留，读取同次后处理的 `scalability.json`；
  完整报告的无采样器基线扩展指标仍保存在 JSON 中，采样归一化结果在原页面按原口径注明。
- 实测 IPC、通用 cache-misses MPKI、有效 PMU 覆盖率和同平台对照。
- 均衡性、通信时间、缓存访存压力候选、扩展性判据及建议。
- 两种耗时口径的采集开销、运行作业号、二进制和原始文件 SHA256。

原 `web_viewer/index.html` 的调用树、rank 占比、均衡图和图形融合交互保留；
此前独立交付的可扩展性展开树和函数趋势已移回仓库。

## 判据与边界

计算均衡性使用实测计算区间耗时 CV，同时列出指令工作量 CV 与单位指令成本 CV。
MPI 占比大于 20% 标记通信/同步时间问题，不直接归咎网络。扩展效率低于 90%
标记扩展性问题。阈值是本示例公开的诊断设置，不是用户需求中的额外合格线。

硬件压力使用有效覆盖率至少 99% 的同组 instructions/cycles/cache-misses。
相对同平台计算对照，MPKI 大于 `max(5,4×参考MPKI)` 且 IPC 小于 `0.75×参考IPC`
时，标记缓存/访存压力候选，并保留阈值和参考值。通用 cache-misses 不自动代表某个
缓存层级，不据此宣称 DRAM 带宽饱和。MPI 时间包含等待，不等于纯传输服务时间。
当前工具支持 CPU/MPI 应用；未验证 GPU、文件系统或内存控制器带宽瓶颈。

函数调用树来自独立 CPU 周期采样；周期样本占比和实测墙钟分别展示。
旧视图中按墙钟归一化的函数秒数为估计量，不能当作逐函数直接计时。
当前新视图的函数趋势直接展示周期样本占比，不进行该换算。

`coverage.json` 检查五个独立应用、完整 rank、计数有效性、绑核、先基线后采集、
多规模、重复运行和硬件校准。通过表示本功能验收案例覆盖，不表示应用不存在瓶颈、
所有硬件类别均已覆盖，或采样开销小于 5%。

## 原始数据归档

对既有五应用包归档关键原始采集输入、校准与工具源码，同样通过 Slurm 执行：

```bash
sbatch --job-name=analysis-archive --cpus-per-task=1 \
  --output=results/analysis/archive-%j.out --error=results/analysis/archive-%j.err \
  examples/analysis/job.sbatch examples/analysis/archive.py \
  --bundle results/analysis/five-app-report-v1/viewer/bottlenecks.json \
  --output results/analysis/five-app-report-v1/new-evidence.tar.gz
```

原始二进制与共享库的定位依赖构建清单和采集时的 libmap。
在其他机器复现实验，应从锁定源码重新构建、校准并采集，不能把旧 PMU 数据当作新平台测量。
