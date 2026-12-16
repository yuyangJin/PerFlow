# 预热、无采样基线、自适应采集演示

本入口属于 **adaptive 分支**。所有演示脚本、调频策略源码及独立构建入口均在仓库内；无需从 `.cluster-check` 或旧试验目录取采样器。应用路径由仓库根目录 `sampling.env` 指定，构建与运行均通过 Slurm，现有 LULESH、AMSS 程序不修改。

## 首次准备

在 PerFlow 仓库根目录，根据 `sampling.env.example` 配置应用和 libunwind 路径；当前集群的配置示例为 `examples/adaptive/demo_cluster.env.example`。已有配置时保留它。随后构建一次：

```bash
cd /A/u/shuixr/PerFlow
sbatch examples/adaptive/build_demo_runtime.sbatch
```

等待构建日志出现 `DEMO_RUNTIME_READY`。本入口使用 `build/adaptive-demo/` 中的库；这份源码保留原样例的 125Hz 最低频率策略，不依赖另一个分支或后来暂停调优的策略。源码出处和校验值在 `demo_runtime/PROVENANCE.json`。

## 四种现有配置

LULESH、AMSS 和 NPB 默认使用 `fast2`。10000 Hz 起步时可降至 625 Hz，连续 2 个同阶段样本可降一级，变化确认门槛为 3 个样本。显式传入 `--policy original` 可复现原策略；固定参考和自适应共用同次无采样基线。采集后可用 `sbatch --wait examples/adaptive/trace_pies.sbatch <采集作业号>` 查看应用开销和函数占比 TV。

无参数执行 `python3 examples/adaptive/trace_demo.py` 默认使用 LULESH、单节点（8 进程、局部 30³、300 步），初始频率为 10000 Hz。用 `--app lulesh|amss` 选择应用，`--config single|multi` 选择该应用的单节点或四节点预设，`--initial-freq 5000` 等整数值指定起始 Hz。显式给出的 `--nodes`、`--processes`、`--size`、`--steps` 优先于预设值。复现以往的 1000 Hz 作业需加 `--initial-freq 1000 --policy original`。

**单节点验证。** 10000 Hz 起步的 fast2 在 LULESH 作业 8480 和 AMSS 作业 8481 的应用区间开销分别为 1.02% 和 2.94%，函数分布 TV 分别为 4.00% 和 2.86%。四节点 fast2 尚待验证。

下列是四个独立命令，选择需要的配置执行。脚本自动请求独占节点，依次执行 **warmup → baseline → fixed → adaptive**，默认跟随打印作业日志，结束后直接显示耗时和开销。`--detach` 可改为只提交；`--nodelist 'kp[101-104]'` 可指定节点。

```bash
cd /A/u/shuixr/PerFlow

# LULESH：单节点，8 rank，局部网格边长30，300步。
python3 examples/adaptive/trace_demo.py --app lulesh --nodes 1 --processes 8 --size 30 --steps 300

# LULESH：四节点，216 rank，每节点54 rank，局部网格边长20，300步。
python3 examples/adaptive/trace_demo.py --app lulesh --nodes 4 --processes 216 --size 20 --steps 300

# AMSS：单节点，8 rank，全局32³，36步。
python3 examples/adaptive/trace_demo.py --app amss --nodes 1 --processes 8 --size 32 --steps 36

# AMSS：四节点，256 rank，每节点64 rank，全局128³，12步。
python3 examples/adaptive/trace_demo.py --app amss --nodes 4 --processes 256 --size 128 --steps 12
```

`--size` 对 LULESH 表示每进程局部网格边长，对 AMSS 表示全局网格边长；不是四个配置共用的总问题规模。LULESH 进程数必须是立方数，进程数须能被节点数整除。每 rank 使用一个物理核，`--bind-to core` 绑定，不允许超额运行。MPI 调用在独占 Slurm 作业中执行，不在登录节点运行。

## 输出与开销

每个模式保存实际命令、退出码、应用自身报告的运行区间耗时。默认结果路径为：

```text
results/adaptive/demo/logs/trace-JOB_ID.out / .err
results/adaptive/demo/APP-nN-pP/JOB_ID/
  protocol.json
  warmup/run.log, run.json
  baseline/run.log, run.json
  fixed/run.log, run.json
  fixed/samples/perflow_mpi_rank_N.{pflw,libmap,sampling.txt}
  fixed/rank-checks.json
  adaptive/run.log, run.json
  adaptive/samples/perflow_mpi_rank_N.{pflw,libmap,sampling.txt}
  adaptive/rank-checks.json
  summary.json
```

两种采样共用本次 baseline，各自的开销为 `(采样耗时 / baseline 耗时 − 1) × 100%`。固定频率等于 `--initial-freq`，固定模式关闭调频和抖动。最终表格按应用自身运行区间列出三种耗时、两种开销和差值（固定减自适应，单位为百分点）。这些开销同时写入 summary.json 的 overhead_comparison。预热不计入比较。采样开销按应用区间计算。应用成功结束不等于开销自动达标，单次配对也不构成统计保证，负值只说明本次运行波动。

默认采样基准10000Hz、最低名义625Hz、不使用成本预算限频。采样器由每个 rank 内的 `perflow-record` 明确设置 `LD_PRELOAD`，所有采样参数也显式传递到各 rank；warmup 和 baseline 清除采样器环境。输出完整后检查所有 rank、样本权重、重建错误和最低频率，失败保留原始日志，不自动重跑。

默认是普通 trace 采集。若要额外导出当前 Timeline 网页使用的 `.timeline.csv`，在任一命令后增加 `--timeline`；这是额外时间戳诊断，会增加开销。不会用关闭诊断时的时间冒充开启诊断的开销。函数名符号导出是单独的后处理，未并入本脚本。

Ctrl+C 仅停止终端日志跟随，已提交作业继续运行；可用 `scancel JOB_ID` 取消。各运行使用新作业目录，不覆盖旧数据。没有自动提交或推送 Git 的操作。
