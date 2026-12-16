# 按应用一键验收

正式入口为 `analysis_demo.py --case <应用>`。现场读取事先封存的原始采集归档，
重新执行软件/硬件、均衡性及强/弱扩展分析，审计后导出可离线打开的报告。
旧分析结果也归档保留，位于 `reference/`；现场不据其生成新指标，不复用旧调用树或扩展性结果。
应用、采集器和硬件校准属于提前准备，现场不重复执行。

## 现场命令

```bash
cd /A/u/shuixr/PerFlow

python3 examples/analysis/analysis_demo.py --case lulesh
python3 examples/analysis/analysis_demo.py --case amss
python3 examples/analysis/analysis_demo.py --case hpcg
python3 examples/analysis/analysis_demo.py --case lammps
python3 examples/analysis/analysis_demo.py --case sweep3d
```

选择相应应用执行。每条命令自动提交一个 Slurm 作业，默认跟随日志直到完成；
默认输出是独立新目录，重复运行不覆盖以前结果。每个 case 都处理该应用的强、弱扩展全系列。
无需再手工运行 `03_scaling_report.py`。需要先提交后稍后查看时，加 `--detach`。

```bash
# 可选：明确输出位置，目录必须不存在
python3 examples/analysis/analysis_demo.py --case lulesh \
  --output results/analysis/acceptance/my-lulesh-test
```

默认归档由仓库 `cases.json` 定位并固定 manifest SHA256。
可通过 `--archive /path/to/prepared-case` 指定另一份已封存的同应用归档；内部逐文件校验仍执行。
`--workers` 默认16，两个模式在该Slurm分配的CPU集合内并行，子进程分别绑定不重叠的CPU子集。
Ctrl+C只停止前台跟随日志，已提交的Slurm作业继续运行；取消作业需显式使用Slurm命令。

## 现场实际流程

1. 校验归档case、固定manifest SHA、完整文件集合及每个文件的大小/SHA。
2. 核对原始libmap所需ELF文件及其SHA，防止更换二进制后解析出错误符号。
3. 从 `collections/strong` 和 `collections/weak` 重读原始trace、PMU记录、原始输入和无采样基线。
4. 每个进程规模重新执行C++后处理器，再分别执行完整强、弱扩展分析。
5. 从原始证据审计rank集合、计数有效性、绑定、基线配对、实际工作量约束及扩展效率。
6. 再次核对封存归档，确认分析没有改动输入，导出双模式HTML与运行证据。

入口不传入逐规模缓存，且检查 `reused_point_analysis` 为空、实际C++调用数为
`强扩展点数 + 弱扩展点数 + 2`。调用命令全部保存在新结果中。
失败会保留原始stderr、各规模post.log及失败标记，不打印验收完成标记。

正常结束打印：

```text
ANALYSIS_ACCEPTANCE_READY=/A/u/shuixr/PerFlow/results/analysis/acceptance/<case>/analysis-<time>-<id>/report.html
```

取回这个单文件HTML到本地双击即可，数据、脚本和样式已内嵌。
选择强/弱扩展即可同步查看原调用树、均衡图、函数趋势、基线曲线及硬件分析。

输出还包含：

| 文件 | 用途 |
|---|---|
| `bottlenecks.json` | 本次重新计算的强/弱扩展完整结果 |
| `audit.json` | 对原始采集证据的独立审计 |
| `analysis-run.json` | 输入manifest SHA、实际C++调用数、未运行应用/采集器、未复用旧结果、输入未改变等证据 |
| `timing.json` | 校验、重分析、审计、复核、导出及总耗时；不含Slurm排队 |
| `strong/`、`weak/` | 两组逐规模分析、中间JSON和原始后处理日志 |
| `source-snapshot/` | 本次源码快照及其SHA清单 |
| `acceptance-complete.json` | 成功标记，包含本次Slurm job ID与报告路径 |

程序扩展效率仍只使用归档中的无采样基线；分析耗时与采集开销分别报告。
HPCG仍为含MPI启动/退出成本的quick-path功能测试，不是正式排名运行。

## 提前归档与备份

当前平台默认归档在 `results/analysis/acceptance-inputs/v1/<case>/`。
每个case包含完整的两组物理数据副本，**不依赖原始采集目录的符号链接**：

- `collections/{strong,weak}/`：trace、PMU、基线、输入、日志、校准、协议与采集源码。
- `reference/{strong,weak}.json`：旧分析结果，只作留档参考。
- `assets/`：冻结的后处理器、原始ELF符号依赖备份。
- `manifest.json`：文件集、SHA、case及来源信息。

文件和目录封存为只读；旁边有五个 `<case>.tar.gz` 及 `prepared-index.json`，记录包大小与SHA。
归档在仓库结果目录内，较大数据不进入Git；`cases.json`和全部准备/运行脚本进入版本管理。
当前集群已准备好，验收不需要再执行下方归档命令。

```bash
python3 examples/analysis/prepare_acceptance.py \
  --bundle results/analysis/strong-weak/full-report/bottlenecks.json \
  --output results/analysis/acceptance-inputs/new-version
```

该命令也提交Slurm，先重新核对来源证据，再复制、校验和封存，不运行应用或采集器。
使用新版本时应同步更新 `cases.json` 中的路径和manifest SHA，保留旧版本。
原始libmap中的ELF绝对路径必须可访问且SHA一致；当前集群已具备这些依赖。
迁移平台需恢复对应路径（归档包含备份），本入口不静默改写原始libmap或忽略符号依赖变更。
后处理器为当前平台ARM64构建；HTML可直接在Windows查看，数值分析继续在集群Slurm执行。

## 当前平台验证记录

归档作业8182完成，五份默认归档的manifest SHA已固定在 `cases.json`，压缩包也备份到本地仓库
`results/analysis/acceptance-inputs/v1/`。边界/回归作业8190的47项测试通过，包含旧结果不被解析、
拒绝缓存复用、校验失败、输出不得落入输入目录，以及完成标记早于日志刷盘时仍打印最终报告路径。

五个默认case都已实际从归档重分析，以下为当次16分析CPU的观测，不含排队时间：

| case | Slurm作业 | 实际C++后处理调用 | 总耗时 / s |
|---|---:|---:|---:|
| lulesh | 8184 | 12 | 150.266 |
| amss | 8185 | 18 | 1440.022 |
| hpcg | 8186 | 18 | 139.008 |
| lammps | 8187 | 18 | 870.245 |
| sweep3d | 8189 | 24 | 148.119 |

每个case的 `analysis-run.json` 均确认旧结果复用为false、应用/采集器执行为false、归档未改变为true，
并通过独立原始证据审计。完整规模的AMSS/LAMMPS后处理较慢，本入口不承诺一分钟完成。
五份新HTML已取回本地 `trace-viewer/analysis-acceptance/<case>/report.html`，Chrome检查两种模式切换、
各规模趋势、最大规模硬件rank表、对照按钮与430px视口均通过，无JavaScript异常。

集群本轮验收输出在 `results/analysis/acceptance-check/v1/<case>/`。
前台默认跟随日志路径由LULESH8184实际跑通；另外四个case用 `--detach` 提交后完整运行到完成。
