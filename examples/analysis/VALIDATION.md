# 当前平台实测验收记录

## 封存归档与按case现场重分析

归档8182完成。`analysis_demo.py --case lulesh|amss|hpcg|lammps|sweep3d` 已分别在
8184/8185/8186/8187/8189从归档原始证据实际重跑，执行12/18/18/18/24次C++后处理，
全部通过原始证据审计、输入前后SHA复核和新报告浏览器检查，未复用旧分析结果。
8190的47项边界/回归通过。输入归档为物理副本，保留旧报告作参考，压缩包与manifest SHA均已留存。
现场命令、输出、计时与移植限制见 [一键验收](ACCEPTANCE.md)。

## 五应用强、弱扩展均已覆盖

补测8174～8178完成，汇总及原始证据审计8180通过，覆盖10组强/弱实验、80个规模组合、
320组基线/采集配对、5984份PMU rank记录与33424份证据SHA256。
输入、合并、判据及trace入口的36项回归8181通过。
最终离线HTML的十组切换、函数趋势、最大规模rank表、手动导入与移动视口经Chrome检查通过。
本地 `trace-viewer/strong-weak-scaling/report.html`；配置、效率与复现详见
[五应用强、弱扩展记录](STRONG_WEAK_SCALING.md)。以下保留原单模式和早期验收记录。

## 单节点扩大系列

已完成五应用 40 个应用/规模组合：LULESH 到 125，AMSS/HPCG/LAMMPS 到 128，
Sweep3D 到 121。原始证据独立审计作业 8172 通过，涵盖 160 组基线/采集配对、
2,992 份 PMU rank 记录和 16,552 份原始文件 SHA256。
五份本地报告及汇总页的全部规模、函数趋势、硬件 rank 表与应用切换经真实 Chrome 检查通过。
完整输入、作业号、基线结果、计时范围与复现路径见 [单节点扩大系列记录](SINGLE_NODE_SCALABILITY.md)。
以下早期两规模结果作为历史记录保留。

## 原 web_viewer 页面增加硬件分析

按用户要求，正式报告恢复使用原 `web_viewer/index.html`：保留原调用树、节点详情、
rank/平均占比、均衡图拖拽融合、可扩展性调用树和函数趋势，只增加硬件面板和完整报告导入。
新增 hardware-analysis.js/css，支持 IPC/MPKI/指令数/周期/单位成本等指标、逐 rank 表格、
PMU 覆盖率、校准与诊断证据、CSV 导出，以及 rank 与原调用树联动。
进程硬件计数不解释成所选函数的计数；无 PMU 输入时不构造指标。

8151 完成 7 项 trace 输入与原页面单文件导出测试。
8152 使用已有 LULESH8 trace 和原 PMU/MPI 计数重新分析导出，应用/采集器运行次数均为 0。
输出在 `results/analysis/lulesh-original-hardware-viewer/`，本地为
`trace-viewer/single-trace-lulesh8-hardware/report.html`。

真实 Chrome 验证：自动加载、完整报告手动导入、8 行 PMU 数据、指标切换、rank3 与调用树联动、
原节点详情、两张单帧均衡图拖拽生成融合图、8 行 CSV、五应用/规模切换、无 PMU 的原页面、
430px 适配均通过，无 JavaScript 异常。原三 JSON 导入及可扩展性函数趋势的完整浏览器回归也通过。
本轮没有重新采集数据，没有提交或推送 analysis。

## 已有 trace 为起点的分析入口

`analyze_trace.py --trace ... --output ...` 已在 Slurm 8149 完成三种输入检查：
原始 PFLW/libmap、调用栈伴随 PMU/MPI 计数、完整多规模采集归档。
本轮应用运行和采集次数均为 0；分析前后原始输入文件集合及 SHA256 保持一致。
7 项输入边界单测、原有 8 项判据单测以及符号缓存并发回归通过。
Chrome 检查两份新报告：裸 trace 不显示虚构的 PMU 图/扩展效率，伴随 PMU 正确显示 8 rank，
两者函数树选择正常；原五应用页面交互检查仍通过。

8148 首次检查在第二次并发后处理时触发原始错误 `double free or corruption (fasttop)`。
定位到共享符号缓存缺少同步，现已为查询、写入、统计与清空加锁；原始失败日志保留在
`results/analysis/logs/trace-entry-check-8148.err` 和该作业 `raw-pmu/post.log`。
8149 使用修复后的实际后处理器完成全部路径，不以隐藏错误或省略符号解析绕过。

本地可打开 `trace-viewer/bottlenecks/trace-reports/lulesh-raw-only/viewer/bottlenecks.html`
与 `lulesh-raw-pmu/viewer/bottlenecks.html`。源码、页面和复现说明均保留在 analysis 分支工作区，未提交。

## 五应用原始实测记录

平台：Kunpeng-920 / aarch64，Slurm 独占节点，MPI 每 rank 绑定一个物理核，单线程。
所有下列编译、运行、分析和自动审计均在 Slurm 计算节点完成。

| 应用 | 采集作业 | 进程规模 | 重复 | 扩展模式 | 无采样基线（小 / 大规模，秒） | 大规模效率 |
|---|---:|---|---:|---|---|---:|
| LULESH | 8130 | 8 / 27 | 2 | 弱 | 15.000 / 20.000 | 75.00% |
| AMSS-NCKU | 8131 | 8 / 16 | 2 | 强 | 4.81175 / 4.80334 | 50.09% |
| HPCG | 8132 | 8 / 16 | 2 | 弱 | 4.65819 / 5.47135 | 85.14% |
| LAMMPS | 8133 | 8 / 16 | 2 | 强 | 5.76881 / 2.82442 | 102.12% |
| Sweep3D | 8137 | 8 / 16 | 2 | 强 | 1.21208 / 0.67448 | 89.85% |

基线为每个规模全部无采样运行的均值。LULESH 使用应用原生日志的有限精度输出；
HPCG quick path 无独立应用区间标记，使用完整 mpirun 启动至退出墙钟。
LAMMPS 的 102.12% 是这两组小算例的实测效率，不截断为 100%，不外推为一般超线性结论。
HPCG 为功能集成而非正式排名运行。

## 证据与检查

- 平台核对 8128；构建 8129；Sweep3D 修复重链接 8135。
- 同平台硬件/均衡性对照 8136：访存正例、计算负例、不均衡正例、均衡负例，四项通过。
- 软件/硬件判据 8139：8 项独立单元测试通过。
- 五应用汇总后处理 8138，完整包位于集群
  `/A/u/shuixr/PerFlow/results/analysis/five-app-report-v1/`。
- 独立原始证据审计 8140：五个独立应用、10 个应用/规模组合、40 组基线/采集配对，
  262 份硬件 rank 记录有效；报告所列 1,352 份原始证据的 SHA256 全部一致。
  审计重新从原始无采样基线计算扩展效率，核验先基线后采集的文件时间顺序，
  检查所有计数有效性、绑核和时间分区守恒。
- 本地 Chrome 实际离线页面检查：五应用切换、两规模全部 rank、4 张图表、
  函数树展开/折叠、函数选择、口径切换、返回全程序、430px 适配均通过；无 JavaScript 异常。
- 8144 补充核验五应用都解析到实际计算内核，而非只有 MPI/启动栈；原始证据再次校验通过。
- 8141/8142 核验单应用重新导出、源码语法和嵌入数据一致性，避免仓库示例覆盖本次报告；
  Chrome 也验证单应用报告和文件选择导入五应用 JSON。
- 8143 归档关键原始采集数据、输入、硬件校准、报告和工具源码，
  `five-app-evidence.tar.gz` 为 6,146,106 字节。本地副本在
  `.cluster-check/five-app-delivery/`，原始失败日志与作业日志另行保留。

硬件压力判据在 HPCG 上给出缓存/访存候选；其他应用未触发该组合判据。
未触发不表示没有硬件瓶颈。PMU 指标和原始证据仍完整展示，不为凑案例预设诊断结果。

## 保留的失败与边界

Sweep3D 首次作业 8134 的原始错误保留在
`results/analysis/sweep3d/8134/P8/warmup/run.log`：

```
error while loading shared libraries: libgfortran.so.4: cannot open shared object file: No such file or directory
```

HPC-X 的未使用 mpi_f08 库引入旧 Fortran 运行库依赖。原始 Sweep3D 使用 `mpif.h`；
采用 `-Wl,--as-needed` 保留实际依赖后，8137 的两个规模和全部采集完成。
未用不兼容运行库的软链接绕过 ABI，不修改 Sweep3D 计算内核。

8131/8132/8133 的采集完成后，首次后处理因部署时 `report.py` 尚未到位而报
`ModuleNotFoundError: No module named 'report'`。原始错误保留；部署完整后用 8138
对既有原始采集完成后处理，未重跑应用替换数据。8130/8137 自带后处理直接完成。

本指标不设采样开销 5% 的额外通过线。开销逐次列在页面，不隐藏高开销配对。
CPU 周期调用栈采样开销与低开销 PMU/MPI 计数开销不同，不将它们混称为自适应采样结果。
CPU/缓存访存分析已验证；GPU、文件系统、内存控制器带宽饱和或跨节点链路归因未验证。

## 复核命令

构建与采集命令见 README。对既有包的独立审计可重新通过 Slurm 提交：

```bash
sbatch --job-name=analysis-audit --cpus-per-task=1 \
  --output=results/analysis/audit-%j.out --error=results/analysis/audit-%j.err \
  examples/analysis/job.sbatch examples/analysis/verify.py \
  --bundle results/analysis/five-app-report-v1/viewer/bottlenecks.json \
  --output results/analysis/five-app-report-v1/recheck.json
```

保留本地 `trace-viewer/bottlenecks/index.html` 历史示例；新的五应用入口为
`trace-viewer/bottlenecks/bottlenecks.html`，仓库入口为 `web_viewer/bottlenecks.html`。
生成的示例数据文件保留 8138 的测量快照；重跑导出会生成新的独立结果目录。
