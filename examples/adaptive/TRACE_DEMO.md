# 预热、无采样基线、自适应采集演示

本入口属于 **adaptive 分支**。所有演示脚本、125Hz 策略源码及独立构建入口均在仓库内；无需从 `.cluster-check` 或旧试验目录取采样器。应用路径由仓库根目录 `sampling.env` 指定，构建与运行均通过 Slurm，现有 LULESH、AMSS 程序不修改。

## 首次准备

在 PerFlow 仓库根目录，根据 `sampling.env.example` 配置应用和 libunwind 路径；当前集群的配置示例为 `examples/adaptive/demo_cluster.env.example`。已有配置时保留它。随后构建一次：

```bash
cd /A/u/shuixr/PerFlow
sbatch examples/adaptive/build_demo_runtime.sbatch
```

等待构建日志出现 `DEMO_RUNTIME_READY`。本入口使用 `build/adaptive-demo/` 中的库；这份源码保留原样例的 125Hz 最低频率策略，不依赖另一个分支或后来暂停调优的策略。源码出处和校验值在 `demo_runtime/PROVENANCE.json`。

## 四种现有配置

**当前验收状态：** LULESH 单节点应用区间有一次低于5%的验证，但启动至退出未低于5%。用户随后运行的四节点216进程两次均明显超过5%，当前125Hz策略版本不能宣称四节点低开销达标。以下命令用于复现对应配置，不是四组已通过验收的声明。详情见 [验证与失败记录](TRACE_DEMO_REPORT.md)。

下列是四个独立命令，选择需要的配置执行。脚本自动请求独占节点，依次执行 **warmup → baseline → adaptive**，默认跟随打印作业日志，结束后直接显示耗时和开销。`--detach` 可改为只提交；`--nodelist 'kp[101-104]'` 可指定节点。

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

每个模式保存实际命令、退出码、应用区间和启动墙钟计时。默认结果路径为：

```text
results/adaptive/demo/logs/trace-JOB_ID.out / .err
results/adaptive/demo/APP-nN-pP/JOB_ID/
  protocol.json
  warmup/run.log, run.json
  baseline/run.log, run.json
  adaptive/run.log, run.json
  adaptive/samples/perflow_mpi_rank_N.{pflw,libmap,sampling.txt}
  adaptive/rank-checks.json
  summary.json
```

开销公式为 `(adaptive / baseline − 1) × 100%`，预热不参与计算。分别打印应用自身区间、启动至退出墙钟的正常/采样耗时和 `<5%` 判定。后者包含库初始化与退出本地导出；节点归档、共享存储复制和文件校验不计入这两项计时。应用成功结束不等于开销自动达标，单次配对也不构成统计保证，负值只说明本次运行波动。

采样基准1000Hz、最低名义125Hz、不使用成本预算限频。采样器由每个 rank 内的 `perflow-record` 明确设置 `LD_PRELOAD`，所有采样参数也显式传递到各 rank；warmup 和 baseline 清除采样器环境。输出完整后检查所有 rank、样本权重、重建错误和最低频率，失败保留原始日志，不自动重跑。

默认是普通 trace 采集。若要额外导出当前 Timeline 网页使用的 `.timeline.csv`，在任一命令后增加 `--timeline`；这是额外时间戳诊断，会增加开销。不会用关闭诊断时的时间冒充开启诊断的开销。函数名符号导出是单独的后处理，未并入本脚本。

Ctrl+C 仅停止终端日志跟随，已提交作业继续运行；可用 `scancel JOB_ID` 取消。各运行使用新作业目录，不覆盖旧数据。没有自动提交或推送 Git 的操作。
