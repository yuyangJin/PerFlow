# 采集入口与已有耗时核对

后续已补齐独立中断自适应库的 CMake 目标、Runtime 安装与通用 `perflow-record` 在线预加载入口，
并在当前分支完成新验证，见 [PRELOAD_REPORT.md](PRELOAD_REPORT.md)。
四个独立入口现已补齐，运行与结果目录见 [RUN_CASES.md](RUN_CASES.md)；下文保留历史总入口与已有耗时记录。
四入口后续已在仓库实际运行，新的配对数据见 [REPOSITORY_RUN_REPORT.md](REPOSITORY_RUN_REPORT.md)，不以本页历史数据代替。

本次只检查入口和已有原始记录，没有重新编译或提交性能试验。
主工作区 `repo/PerFlow` 已切换到 `adaptive`，HEAD 为 `6b43653`。
原 adaptive 独立工作区保留为同提交的 detached 备份，其未提交采集迁移内容已复制到主工作区；没有 commit 或 push。

这里的“两种配置”指此前的单节点小配置与四节点大配置。
以下历史开销对应**独立 POSIX 时间中断自适应采样库** `libperflow_mpi_adaptive_sampler.so`，
不是固定 1000 Hz，也不是 PMPI 包装式自适应采样。
基础频率 1000 Hz、抖动 0.1、窗口 64、稳定后降频、预算 2%；预算值不等于实测总开销。

## 四组主要配置

开销定义：`100 × (带采集的应用耗时 / 无采集的应用耗时 − 1)`。
耗时均为应用自身计时标记，不包含 MPI 启动、采样导出及后处理。
LULESH 使用 Grind-time 行的高精度 overall 数字；AMSS 使用 `This run used`。

| 应用/配置 | 输入 | 基线秒 | 自适应采集秒 | 配对开销 | 证据 |
|---|---|---:|---:|---:|---|
| LULESH 单节点，第1组 | 8 rank，`-s 30 -i 300` | 16.45614711 | 16.69490676 | +1.450884% | 7319/lulesh/rep1 |
| LULESH 四节点 | 216 rank，54/节点，`-s 20 -i 300` | 6.1469906 | 6.4005547 | +4.125012% | 7500/lulesh/P216 |
| AMSS 单节点 | 8 rank，全局 32³，36 步 | 4.778680 | 5.000180 | +4.635171% | 7484 |
| AMSS 四节点 | 256 rank，64/节点，全局 128³，12 步 | 16.969000 | 16.281100 | −4.053863% | 7500/amss/P256 |

AMSS 四节点的负值只能解释为配对运行的观测变化，不能解释为采集加速。
四节点和 AMSS 单节点 36 步配置均只有一次配对，不能据此保证任意运行都低于 5%。
最近 10/15→20 步建模试验使用的是计算量观察器和独立 PMPI 参考，**没有运行时间中断自适应采样器**，
所以不能把那批 20 步耗时当成此表的更新结果。

LULESH 单节点完整三组为：

| 重复 | 基线秒 | 自适应采集秒 | 开销 |
|---|---:|---:|---:|
| 1 | 16.45614711 | 16.69490676 | +1.450884% |
| 2 | 16.43311962 | 16.64173755 | +1.269497% |
| 3 | 16.32813228 | 16.64199594 | +1.922226% |

AMSS 较早的单节点 12 步试跑为 **1.707010→1.814860 s，+6.318065%**，超过 5%，同样保留。

四节点完整规模记录为：

| 应用 | rank | 输入 | 基线秒 | 自适应采集秒 | 开销 |
|---|---:|---|---:|---:|---:|
| LULESH | 27 | `-s 40 -i 300` | 35.513147 | 36.089209 | +1.622109% |
| LULESH | 64 | `-s 30 -i 300` | 17.942874 | 18.359853 | +2.323925% |
| LULESH | 125 | `-s 24 -i 300` | 11.412480 | 11.611436 | +1.743320% |
| LULESH | 216 | `-s 20 -i 300` | 6.1469906 | 6.4005547 | +4.125012% |
| AMSS | 32 | 全局128³、12步 | 37.876700 | 38.360600 | +1.277566% |
| AMSS | 64 | 同上 | 27.114300 | 26.537000 | −2.129135% |
| AMSS | 128 | 同上 | 22.805000 | 23.830100 | +4.495067% |
| AMSS | 256 | 同上 | 16.969000 | 16.281100 | −4.053863% |

所以此前四节点 AMSS 的“最大开销 4.495%”来自 128 rank，不能写成 256 rank 的开销。

## 实际入口及运行方式

平台根目录：`/A/u/shuixr/perflow-platform-20261213`。
所有编译、应用运行和核验通过 Slurm；计时独占节点，显式传递 preload 和采集环境。

| 配置 | 历史采集入口 | 实际调用 | 现状 |
|---|---|---|---|
| LULESH 单节点 | 平台根目录 `goal-phase-response.sbatch` | 8 rank LULESH 基线/自适应/固定频率，三组；还运行 A/B/A 阶段负载 | 不是仅 LULESH 的独立入口；还包含构建、测试、核验 |
| AMSS 单节点36步 | `amss-scripts/holdout.sbatch` → `holdout.py` | 基线/独立参考/计数探针/自适应采集 | 依赖已冻结模型；还跑1/2/4进程强扩展，不是纯采集脚本 |
| LULESH 四节点 | `multinode-scripts/collect.sbatch` → `collect.py` | 各规模 baseline→adaptive→reference→comm | 与 AMSS 共用入口，运行全部规模与模式 |
| AMSS 四节点 | 同上 | 同上 | 没有独立的 AMSS-only 大配置采集入口 |

本地历史 LULESH 提交脚本为 `.cluster-check/goal-phase-response.sbatch`；
实际7319采集使用并由7321续完的脚本快照位于
`.cluster-check/goal-role-phase-evidence/goal-results/7319/submitted-7321.sbatch`。
AMSS 入口仍保存在 `examples/amss/`，四节点入口在 `examples/multinode/`；这两目录当前均未提交。

以下是现有历史总入口的命令，**本次没有执行**。它们会触发上述额外负载，尚不是四个整理好的单配置一键入口：

```bash
cd /A/u/shuixr/perflow-platform-20261213

# LULESH单节点+标记阶段负载；脚本会解包历史源码到PerFlow并构建，
# 后续整理入口时应改成独立构建目录，避免影响当前分支工作副本。
sbatch goal-phase-response.sbatch

# AMSS单节点36步；7483模型的target_steps=36，已有依赖如下。
AMSS_BUILD_JOB=7480 AMSS_TRAIN_JOB=7482 AMSS_MODEL_JOB=7483 \
  sbatch amss-scripts/holdout.sbatch

# 两应用四节点、全部8个规模点；不是单独216或256rank一组。
sbatch multinode-scripts/collect.sbatch
```

`examples/amss/01_sampling.py` 与 `examples/multinode/01_sampling.py` 是**已有数据核验入口**，
只读文件、检查动态频率/权重/覆盖并输出 JSON，不启动 MPI 应用：

```bash
# 下列Python命令须放在Slurm作业内；使用当前平台已部署Python后端。
export PYTHONPATH=/A/u/shuixr/perflow-platform-20261213/candidates/final-delivery-v1/PerFlow/python
python3 amss-scripts/01_sampling.py \
  --target amss-results/7484 --pilot amss-results/7481 --output amss-sampling-check.json
python3 multinode-scripts/01_sampling.py \
  --collection multinode-results/7500 --output sampling-checks
```

`examples/adaptive/verify_sampling.py` 则核验标记阶段负载/LULESH三重复的数据，
需要 collection 下有 `protocol.json`、应用二进制、日志及每 rank 输出；它也不是负载采集入口。

## 包装式采样与当前分支缺口

PMPI 包装式库 `libperflow_mpi_comm_sampler.so` 支持自适应概率，
但上述四节点通信记录使用 `PERFLOW_COMM_ADAPTIVE=0 PERFLOW_COMM_INIT_PROB=1 PERFLOW_COMM_CONTEXT=full`。
这属于全量包装采集，已有大配置结果为：

| 应用/四节点大配置 | 基线秒 | 全量通信采集秒 | 开销 |
|---|---:|---:|---:|
| LULESH 216 rank | 6.1469906 | 6.7927279 | +10.504934% |
| AMSS 256 rank | 16.969000 | 17.817600 | +5.000884% |

不能把这两项称为“包装式自适应开销”。当前没有这四组应用配置的包装式自适应完整对照表。

入口核对时 adaptive 尚未登记历史独立库所用的 `perflow_mpi_adaptive_sampler` 目标，
现已补齐并完成 Slurm 新验证；迁入源码和新改动仍未提交。
本表历史低开销数据来自平台候选构建，应与7604的新单节点LULESH配对分开。
此后已新增四个独立入口，并完成参数与语法预检；尚未重跑四组性能负载。

此外，历史 `collect.sbatch`/`holdout.sbatch` 使用通配 `cp` 复制脚本；
如果源目录出现 `__pycache__` 子目录，会报 `cp: -r not specified; omitting directory ...`。
整理独立入口时应只复制普通文件。这是静态核对发现的问题，本次没有运行旧总脚本。

## 原始证据索引

- LULESH单节点：`.cluster-check/goal-role-phase-evidence/goal-results/7319/lulesh/rep1..3/*-overhead.json` 与原始日志。
- AMSS单节点：`.cluster-check/amss-evidence/amss-results/7484/{baseline,adaptive}/run.json`、`measurement-overhead.json`。
- AMSS12步失败：同一证据目录下 `7481/pilot-checks.json`。
- 四节点高精度时间与开销：`.cluster-check/multinode-evidence/multi-summary-final.json`；集群 `multinode-results/7500` 原始日志。
- 四节点全量包装采集：`.cluster-check/sampling-audit/*-full-comm.json`，LULESH高精度值另核对原始Grind-time行。

以上是已有结果的核对，不是一次新的测试或性能保证。
