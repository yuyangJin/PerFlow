# 单节点扩大系列实测记录

平台为 Kunpeng-920，单节点 128 个物理核。全部应用运行、分析、测试和原始证据审计
由 Slurm 执行；采集作业独占节点、单线程、MPI `--bind-to core`，没有超额运行。
这是当前平台的单节点验证，未据此外推多节点效果。

## 输入与覆盖

| 应用 | 完整进程规模 | 输入与扩展模式 | 小 / 大批次作业 | 合并分析作业 |
|---|---|---|---|---|
| LULESH | 1、8、27、64、125 | 每 rank 30³，300 步，弱扩展 | 8154 / 8160 | 8166 |
| AMSS | 1、2、4、8、16、32、64、128 | 全局 32³，36 步，强扩展 | 8155 / 8161 | 8167 |
| HPCG | 1、2、4、8、16、32、64、128 | 每 rank 32³，rt=0 quick path，弱扩展 | 8156 / 8162 | 8169 |
| LAMMPS | 1、2、4、8、16、32、64、128 | 55,296 个 LJ 原子，800 步，强扩展 | 8157 / 8163 | 8170 |
| Sweep3D | 1、4、9、16、25、36、49、64、81、100、121 | 全局 96³，6 个角度，8 次迭代，强扩展 | 8158 / 8164 | 8171 |

每个规模预热后执行两轮：无采样基线 → PMU/MPI 计数 → 无采样基线 → 调用栈采集。
共 40 个应用/规模组合、160 组基线与采集器配对。
应用、输入、频率、校准、二进制及原始证据校验信息保留在各批次目录。
LULESH 通过 `Grind_us * local_edge³ * iterations / 1e6` 读取原生高精度计算区间，
避免原 `Elapsed` 日志有限有效位数造成误差；未修改 LULESH 源码。

HPCG 是功能集成测试，使用完整 MPI 启动至退出墙钟，包含启动成本，不是正式 HPCG 评分。
Sweep3D 使用上游余数分配，11×11 布局局部网格宽度为 8/9；这种工作量差异不能直接归因为硬件。
小/大批次在不同作业中运行，页面展示重复区间，不把一次差异当作平台通用结论。

## 无采样基线结果

下表直接摘录审计作业 8172 的 `summary.json`。每点基线为该规模无采样运行的均值。
强扩展效率为 `T1 / (P * TP)`；弱扩展效率为 `T1 / TP`。

| 应用 | P1 基线 / s | 最大规模基线 / s | 最大规模效率 |
|---|---:|---:|---:|
| LULESH | 12.85755 | 22.05269（P125） | 58.30% |
| AMSS | 19.55050 | 5.29748（P128） | 2.88% |
| HPCG | 2.70592 | 15.65046（P128） | 17.29% |
| LAMMPS | 40.03440 | 0.40738（P128） | 76.77% |
| Sweep3D | 10.32833 | 0.08930（P121） | 95.59% |

AMSS 此小输入在 P8 后基本不再加速；HPCG quick path 的启动和短运行成本限制了该口径的扩展性。
高进程数、短应用区间下采集开销可明显增大，原始计数/调用栈配对开销均保留在报告与审计中。
这不是自适应采样低于 5% 的验证。程序扩展效率仅用无采样基线；逐函数趋势是采集运行的
归一化估计，单独标注，不能作为无采样实测逐函数时间。

## 审计与页面验证

独立审计作业 **8172** 通过：五个真实应用、40 个规模组合、160 组配对、2,992 份有效 PMU rank
记录、16,552 份原始证据 SHA256。检查覆盖 rank 完整性、物理核绑定、先基线后采集、
相同应用/配置配对、从原始基线重算效率、调用树和均衡数据、同平台硬件正负对照。
扩大输入测试作业 8159 的 8 项测试、合并输入作业 8165 的 5 项测试通过。

本地 Chrome 直接打开离线 HTML，五份独立报告和汇总报告均通过检查：全部规模可见、
基线表行数正确、可扩展性调用树展开、点击函数切换全部规模趋势、最大规模硬件表 rank 完整、
汇总页五应用切换，无 JavaScript 异常。

## 位置与复现

集群原始批次：`results/analysis/<app>/<JOB_ID>/`。
合并输入：`results/analysis/single-node/<app>/`，使用指向完整原始批次的只读输入链接。
各应用页面：`results/analysis/single-node/<app>/report/report.html`。
汇总与独立审计：`results/analysis/single-node/full-report/{report.html,audit.json,summary.json}`。

本地离线汇总：`trace-viewer/single-node-scaling/overview/report.html`。
五份独立页面：`trace-viewer/single-node-scaling/<app>/report.html`。
页面仍使用原 web_viewer，保留调用树、均衡图与融合、可扩展性函数趋势，增加硬件证据与无采样基线表。
硬件数据对应进程主线程 MPI 外区间，不能解释成选中函数的 PMU 计数。

在新输出目录复现时，先用 `01_collect.py --app all` 及 `--app all --large` 提交各自批次。
批次完成后，对每个应用提交 `merge_collections.py --inputs <small> <large> --output <new-merged>`。
合并检查相同二进制、实际问题输入、重复次数、频率、校准与强/弱模式；拒绝重复规模和不同问题混用。
部分已完成逐规模调用树经原始 trace SHA 验证后复用，记录在 `reused_point_analysis`；
完整多规模分析重新读取全部 trace，不重跑应用。

```bash
python3 examples/analysis/bundle_reports.py \
  --inputs <merged-lulesh> <merged-amss> <merged-hpcg> <merged-lammps> <merged-sweep3d> \
  --output <new-summary-directory>
```

该打包脚本是 Slurm worker，需通过 `sbatch examples/analysis/trace_analysis.sbatch`
传入脚本和参数执行。已有数据也可直接用 `analyze_trace.py --trace <merged-directory> --output <new-output>`
提交完整重新分析，无需重复采集。详情参见 README。
