# 五应用强、弱扩展实验

当前平台已完成两种模式的完整单节点系列；本地可直接打开
`trace-viewer/strong-weak-scaling/report.html`。该目录也包含五份 `<app>/report.html`。
独立审计及浏览器检查通过，数据与作业记录见文末。

每个应用保留两组独立实验。强扩展固定总问题规模并增加进程数；弱扩展固定平均每进程
问题规模，使总问题规模随进程数同比增加。两组都固定步数和算法配置，报告分别计算效率，
不把两种实验的绝对耗时直接相除。

## 固定输入

| 应用 | 强扩展 | 弱扩展 | 迭代配置 |
|---|---|---|---|
| LULESH | 全局 60³ 单元，局部边长为 60 / 进程网格边长 | 每进程 30³ 单元 | 300 步 |
| AMSS | 全局 32³ 网格单元 | 全局各轴为 16 × 相应均衡进程网格轴长度，平均每进程 16³ 单元 | 36 步 |
| HPCG | 全局 128×64×64 矩阵行网格，显式指定进程网格 | 每进程 32³ 矩阵行 | 官方 rt=0 quick path |
| LAMMPS | 全局 55,296 个原子，FCC 24³ 晶胞 | 每进程 6,912 个原子，区域各轴为 12 × 对应进程网格轴长度 | LJ，密度 0.8442，800 步 |
| Sweep3D | 全局 96³ 网格 | 全局 32×Px、32×Py、96，二维进程网格，局部 32×32×96 | 6 个角度，8 次迭代 |

LULESH 为立方数进程，范围 1/8/27/64/125。AMSS/HPCG/LAMMPS 为
1/2/4/8/16/32/64/128。Sweep3D 为 1/4/9/16/25/36/49/64/81/100/121。
所有配置都限制在 128 物理核单节点内，不使用 oversubscribe。
HPCG 强扩展的每个局部轴均至少 16，避免上游自动增大过小输入、破坏固定全局问题。
LAMMPS 与 HPCG 显式指定近立方进程网格。AMSS 继续使用应用自身的划分器；表中工作量为
内域网格总数/进程数，实际工作量均衡性另用逐 rank 记录分析，不假定 PMU 指令数完全相同。

网格、原子或矩阵行数是输入工作量代理，不是精确 FLOP。实际计算还包括 halo、边界、
邻居表、求解器收敛等成本。固定步数也不代表不同网格在相同物理终止时间结束。
AMSS 是 CPU 集成算例；HPCG 包含启动成本且不是正式排名运行。
Sweep3D 强扩展在非整除的进程网格上使用上游余数分配，局部工作量可能存在自然差异。

## 采集入口

所有构建、测试、采集及后处理都通过 Slurm；计时采集独占节点，MPI 绑定物理核，单线程。
每规模先预热，两轮重复中分别执行无采样器基线 → PMU/MPI 计数 → 无采样器基线 → 调用栈采集。
`--scaling native`（默认）保留旧配置，已有报告和原始数据不覆盖。

```bash
cd /A/u/shuixr/PerFlow

# 已有五应用原模式数据时，只补缺少的一组；包含完整单节点规模
python3 examples/analysis/01_collect.py --app all --scaling complement --full

# 新平台从头采集十组实验；默认仅使用各应用的小规模点
python3 examples/analysis/01_collect.py --app all --scaling both

# 指定应用、模式及进程数
python3 examples/analysis/01_collect.py --app lulesh --scaling strong --scales 1 8 27
python3 examples/analysis/01_collect.py --app lammps --scaling weak --full
```

`both` 和 `complement` 是提交策略。每个真实采集作业只有一个明确的 strong/weak 模式，
保存 `problem.json`、完整命令、实际输入、运行日志及源码快照。
`scaling_cases.py` 生成并约束输入；采集、分析和独立审计从实际命令/输入文件重新读取工作量，
校验强扩展总量不变、弱扩展每进程平均量不变，并核对步数和基线/采集配对。
分析并不只相信文件夹名字或 problem.json 中的声明。

## 从已有 trace 出发

单个强或弱系列仍使用原入口，不重跑应用：

```bash
python3 examples/analysis/analyze_trace.py --trace <collection-directory> --output <new-report>
```

小/大批次可用 `merge_collections.py` 合并同一应用、同一扩展方式的可比 trace。
不同强弱模式不能合并成一个进程系列；它们并列保存在报告中。

下面的命令把旧五应用汇总和五个补测目录组成十组实验。参数也可全部传入单系列采集目录，
或含 applications 列表的已有 JSON。脚本检查每个应用恰好有 strong/weak 各一份，
随后提交 Slurm 原始证据审计与静态网页导出，不重复调用 C++ 后处理器或运行应用。

```bash
python3 examples/analysis/03_scaling_report.py \
  --inputs results/analysis/single-node/full-report/bottlenecks.json \
           results/analysis/lulesh/8174 results/analysis/amss/8175 \
           results/analysis/hpcg/8176 results/analysis/lammps/8177 \
           results/analysis/sweep3d/8178 \
  --output results/analysis/strong-weak/new-report
```

需要所有输入先完成，输出目录必须尚不存在。脚本不接受缺组、重复应用/模式组合或混用不同
实际工作量的系列；审计通过后才导出 HTML。网页仍为原 web_viewer，加入强/弱选择、
两组摘要、实际总量/每进程工作量、无采样基线与理想耗时曲线。切换模式同步更新调用树、
均衡图、可扩展性调用路径、逐函数趋势、PMU 和开销来源。

## 指标口径

每组以最小进程数 P0 和其无采样基线 T0 为参考：

- 强扩展理想时间：`T0 × P0/P`；效率：`T0 × P0 / (P × TP)`。
- 弱扩展理想时间：`T0`；效率：`T0 / TP`。

实测时间为重复无采样基线均值；竖线/表格范围为重复运行范围，不是置信区间。
采集开销按同配置相邻基线分别报告，不承诺低于 5%。逐函数趋势来自带采集器运行的
墙钟归一化估计，不是无采样直接函数计时。主线程 MPI 外 PMU 指标也不回填为逐函数计数。

## 当前平台实测验收

原有五个模式沿用 `single-node/full-report` 的不可变数据，不重新采集。
补测作业：LULESH 强扩展8174、AMSS 弱扩展8175、HPCG 强扩展8176、
LAMMPS 弱扩展8177、Sweep3D 弱扩展8178。全部采集与后处理完成。
8173 的6项新增输入测试、8179 的34项回归、加入显式强扩展批次合并边界后8181的36项回归通过。

汇总/独立审计作业 **8180** 通过：5个独立应用、10个应用/模式系列、80个应用/模式/进程组合，
320组基线/采集配对，5984份有效PMU rank记录，33424份原始证据SHA256。
审计从实际命令与输入文件核对总量/每进程量约束、步数、所有配对、绑定、有效计数和基线效率，
而非仅检查模式标签。原始记录与所有失败/历史实验均保留。

以下值摘自8180的 `summary.json`，均相对各自系列P1无采样基线，不能把不同基准问题的两列
效率解释成同一个问题的直接竞争结果。

| 应用 | 最大进程数 | 强扩展效率 | 弱扩展效率 |
|---|---:|---:|---:|
| LULESH | 125 | 78.01% | 58.30% |
| AMSS | 128 | 2.88% | 15.34% |
| HPCG | 128 | 10.82% | 17.29% |
| LAMMPS | 128 | 76.77% | 72.45% |
| Sweep3D | 121 | 95.59% | 40.44% |

这些是当前小算例与当前计时范围的结果，不是多节点或生产问题规模的通用结论。
HPCG 的完整启动/退出墙钟在高进程数短计算时占比可能很高；采集开销另列。

本地Chrome对最终离线汇总检查通过：十组模式的全部规模、两种方式的选择联动与对照按钮、
基线/理想曲线、总量/每进程量、逐函数趋势、最大规模硬件rank表、完整116MB JSON手动导入、
430px视口和原裸trace缺失数据处理均正常，无JavaScript异常。
复现入口及验收记录均保留在仓库内。

集群：`results/analysis/strong-weak/full-report/`。
本地：`trace-viewer/strong-weak-scaling/`，含报告、完整JSON、审计和摘要。
