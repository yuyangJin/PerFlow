# 从仓库运行四组采集

最新四配置耗时占比对照见 [TIME_SHARE_REPORT.md](TIME_SHARE_REPORT.md)。
复用既有采集目录：`sbatch examples/adaptive/four_time_shares.sbatch /path/to/inputs.json`。

最新用户已将质量对照收窄为单个LULESH时间点比较，入口为
`sbatch examples/adaptive/run_timeline.sbatch`，指标定义、结果和限制见
[TIMELINE_REPORT.md](TIMELINE_REPORT.md)。四个正常采集入口继续保持各自独立。

脚本位于 `examples/adaptive/`，在 PerFlow 仓库根目录提交。集群当前仓库为
`/A/u/shuixr/PerFlow`，分支 `adaptive`。不需要部署 `adaptive-scripts/` 副本。
当前工作区修改尚未提交或推送，普通远端分支 checkout 暂不包含这些新脚本。

## 配置和构建

复制 `examples/adaptive/sampling.env.example` 为仓库根目录 `sampling.env`，
填入现有 LULESH、AMSS 可执行文件的绝对路径；非系统依赖可设置 `PERFLOW_DEPS_DIR`。
这些脚本不修改、也不重新编译应用。AMSS 使用仓库内 `examples/amss/prepare_case.py` 生成输入。

```bash
cd /A/u/shuixr/PerFlow
# 首次使用时编辑 sampling.env；当前集群已配置。
sbatch examples/adaptive/build_runtime.sbatch
```

等构建成功后再提交负载。构建输出为 `build/adaptive/bin/perflow-record`、
`build/adaptive/lib/libperflow_mpi_adaptive_sampler.so` 和通信包装采集库。
可用 `PERFLOW_RUNTIME_DIR` 指定另一构建/安装目录；也支持独立的
`PERFLOW_RECORD`、`PERFLOW_ADAPTIVE_LIBRARY` 和 `PERFLOW_COMM_LIBRARY`。
配置文件通过 `PERFLOW_SAMPLING_CONFIG` 指定，默认读取仓库根目录 `sampling.env`。

## 四个入口

```bash
cd /A/u/shuixr/PerFlow
sbatch examples/adaptive/run_lulesh_single.sbatch
sbatch examples/adaptive/run_lulesh_multi.sbatch
sbatch examples/adaptive/run_amss_single.sbatch
sbatch examples/adaptive/run_amss_multi.sbatch
```

| 入口 | 实际负载 | 节点 / MPI 进程 |
|---|---|---|
| `run_lulesh_single.sbatch` | `-s 30 -i 300` | 1 / 8 |
| `run_lulesh_multi.sbatch` | `-s 20 -i 300` | 4 / 216，54/节点 |
| `run_amss_single.sbatch` | 全局 32³，36 步 | 1 / 8 |
| `run_amss_multi.sbatch` | 全局 128³，12 步 | 4 / 256，64/节点 |

每个入口独占节点、绑定物理核，先运行无采集基线，再通过每 rank 的
`perflow-record` 在线预加载中断自适应采集库。基础频率 1000 Hz、
自适应开启、0.1 抖动、64 样本窗口、125 Hz 稳定降频下限、2% 控制器成本预算。
预算可能进一步降频；预算不是应用额外开销的保证。
四个命令可以单独选用，通常依次提交以避免竞争同一组节点。
若从其他目录提交，先 `export PERFLOW_REPO_ROOT=/absolute/path/to/PerFlow`。

## 结果位置

默认 `results/adaptive/<case>/<JOB_ID>/`，`<case>` 分别是
`lulesh-single`、`lulesh-multi`、`amss-single`、`amss-multi`。
可设置 `PERFLOW_RESULTS_DIR` 改变 `results/adaptive` 这个根目录。

```text
<case>/<JOB_ID>/
  protocol.json                 # 配置、实际程序/库/脚本路径和 SHA256
  submitted.sbatch              # Slurm 保存的实际入口
  slurm-job.txt / hostfile       # 分配及节点证据；绑核输出在 run.log
  baseline/run.log, run.json     # 无采集运行输出、命令和计时
  sampled/run.log, run.json      # 自适应采集运行输出、命令和计时
  samples/perflow_mpi_rank_N.pflw
  samples/perflow_mpi_rank_N.libmap
  samples/perflow_mpi_rank_N.sampling.txt
  rank-archives/<hostname>.tar.gz
  summary.json
```

采集先写各计算节点 `/tmp/perflow-case-JOB_ID/<case>/sampled/samples`，
MPI 退出后归档并合并至共享 `samples/`，检查所有 rank 和真实节点分布。
AMSS 数值场输出保留在节点本地短路径（见 `case.json`），不随性能数据归档。
Slurm 总日志位于提交目录的 `sampling-JOB_ID.out/.err`。

`summary.json` 分别给出应用原生区间、启动至退出（含本地采集导出）的耗时和开销；
`sampled_pipeline_wall_s` 还包括归档、拷贝和校验。正常退出表示采集功能与完整性通过，
开销是否小于 5% 要看实际字段。负开销是运行变化，一次配对不构成统计保证。

当前仓库入口实际运行记录见 [REPOSITORY_RUN_REPORT.md](REPOSITORY_RUN_REPORT.md)。

## 固定 / 自适应采集对照

该对照是单独的实验，不由上述四个入口自动执行。
每一类采集均依次运行无采集预热、无采集基线、固定采集、自适应采集。
中断参考为严格周期 1000 Hz，关闭自适应、抖动和成本预算；
MPI 包装参考为概率 1 的全量记录，双方统一使用 `context=full`。

```bash
sbatch --nodelist=kp101 examples/adaptive/compare_sampling.sbatch lulesh-single
sbatch --nodelist=kp101 examples/adaptive/compare_sampling.sbatch amss-single

# 多节点显式使用 RC 传输配置，所有模式继承同一配置。
export UCX_TLS=rc,sm,self
sbatch --nodelist='kp[101-104]' --nodes=4 --ntasks=216 --ntasks-per-node=54 \
  examples/adaptive/compare_sampling.sbatch lulesh-multi
sbatch --nodelist='kp[101-104]' --nodes=4 --ntasks=256 --ntasks-per-node=64 \
  examples/adaptive/compare_sampling.sbatch amss-multi

# 等采集成功，再分析对应目录；也可用 --dependency=afterok:<采集作业号>。
sbatch examples/adaptive/analyze_comparison.sbatch \
  /A/u/shuixr/PerFlow/results/adaptive/comparison/CASE/JOB_ID
```

对照目录保存各模式的 `run.log/run.json/samples/rank-archives`，以及
`runs.json`、`protocol.json`、分析生成的 `comparison.json`。
分析比较样本减少比例、加权热点分布、函数上下文覆盖、均衡性敏感度、
计算/MPI 栈占比、通信字节数与调用次数，以及事件序列完整性。
不重新拟合或更改已接受的预测模型，不把这两种不同规模/输入冒充强/弱扩展曲线。
