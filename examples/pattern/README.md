# 指标四：高层性能分析编程模型

`pattern` 以远端 `main` 的 `8df7978` 为起点，承接独立Python分析脚本、数据流图和执行器。
从 `modelling` 的 `912f79f` 迁入可复用高层节点、执行校验和实际案例所需的共享Python分析后端。
原基础提交未迁入采样器、硬件计数器或其他分支的C++建模实现；
本轮在 `examples/pattern` 追加独立采样/后处理源码快照和PMU伴随工具，不替换原主C++建模后端。
沿用main测试副本的增量rank保留修复与在线分析兼容修复。
实验性native成本校准不作为本分支高层API或中期验收案例。

本轮指标是“完成面向高精度性能分析的高层编程模型设计”。用户以独立 Python 分析脚本声明工作流，
PerFlow 自动生成可检查、可单独执行的 Python 分析代码，再由带类型的数据流执行器运行。
`PerFlow.run()` 实际执行应用并采集；默认固定频率，也支持 `sampling='adaptive'`。
基础应用源码、运行数据、高层分析脚本和生成代码分别保存，不需要修改应用源码。
设计及节点类型见 [接口说明](../../docs/api-reference/pattern-workflows.md)。

## 完整调用链

```text
run(binary, cmd, nprocs, sampling='fixed')
  → Slurm 独占资源内：warmup → 无采样基线 → 固定/自适应采样 → 可选 PMU 伴随运行
  → 各 rank 数据完整性检查、应用与启动至退出两种开销
  → filter → hotspot_detection → imbalance_analysis → breakdown_analysis
  → hardware_analysis / scalability_analysis / dependency_analysis / model / predict / validate
  → report：生成独立 Python 源码 → 实际执行 → JSON、HTML、各节点耗时与来源记录
```

一个 trace 不足以验证可扩展性：`compare()` 用不同运行进程数的结果和无采样基线比较，
检查强/弱扩展问题规模约束。已有五应用归档可直接走 `read_archive()`，重新运行后处理器和完整原始证据审计。
新版 `.V` 是调用树节点的分析引用；不宣称恢复旧版静态/动态混合 PAG 的全部依赖边。

```bash
cd /A/u/shuixr/PerFlow
# 已有 sampling.env 可继续使用；新环境先设置依赖和应用路径
source examples/pattern/environment.example.sh
# 首次构建固定采样器、自适应扩展、后处理器和 PMU 伴随工具；不构建或修改应用
sbatch examples/pattern/build_tools.sbatch

# 默认：LULESH，单节点 8 进程，局部网格30³，300步，固定1000Hz
python3 examples/pattern/workflow_demo.py --case lulesh

# 同一配置，改用自适应，最低名义频率125Hz
python3 examples/pattern/workflow_demo.py --case lulesh --sampling adaptive --minimum-frequency 125

# 只重新分析五应用已有强弱扩展数据；--case 还支持 amss/hpcg/lammps/sweep3d
python3 examples/pattern/workflow_demo.py --case lulesh --source archive
```

脚本自动申请独占 Slurm 节点、跟随日志并打印 `WORKFLOW_REPORT`。
完整 API、输入文件传递、冻结模型复用和输出结构见 [运行说明](RUN_WORKFLOW.md)。
采样器不会仅因成功导出 trace 就被判定开销小于5%；两种计时口径均如实保存。
归档模式需要指标三已准备的 `results/analysis/acceptance-inputs/v1/<case>/` 原始输入，
源码仓库不包含这些大型数据文件。案例 SHA256 固定在 `profile-cases.json`；
缺少输入或符号依赖时会报错，不回退读取历史汇总报告。

## 当前案例入口

| 脚本 | 高层任务 |
|---|---|
| `native_model_workflow.py` | 加载训练数据、工作量/单位成本建模、MPI推进校准、冻结和预测；仅在明确需要训练时运行 |
| `frozen_prediction_workflow.py` | 从已有模型重新推导预测，与冻结结果及直接后端一致性对照，不重新拟合 |
| `validate_native_holdout.py` | 留出验证、逐组件及所有rank明细 |
| `native_bottleneck_workflow.py` | 组件提取、均衡、弱扩展、源码位置、等待依赖 |
| `calibrated_wait_workflow.py` | 加载冻结服务策略、读取实际事件、沿依赖定位等待上游；明确属于诊断而非独立预测 |
| `control_workflow.py` | 阳性/阴性均衡、正常/退化扩展和已知等待真值的对照 |
| `acceptance_workflow.py` | 统一采样核验、建模验证、控制case、真实应用诊断和报告，含30节点37条边 |

## 复用已采集数据

所有编译、测试与分析均通过Slurm。`replay.sbatch` 不启动负载，不重新训练模型：

```bash
export PERFLOW_CASE_ROOT=/A/u/shuixr/perflow-platform-20261213
export PERFLOW_PATTERN_SOURCE=/path/to/pattern-checkout
sbatch examples/pattern/replay.sbatch
```

默认使用冻结模型7344、训练采集7342、新留出7345、验证7347和采样7319；
也需要保留控制数据7284/7286、模板、源码符号二进制及manifest引用文件。
输出写入独立的 `replays/JOB`，不覆盖原始证据。
冻结模型、预测、随机种子及数据保持不变。

高层API正确性以节点实际执行、正确后端对照、数据守恒、错误传播和来源记录为依据。
不能用main旧热点/均衡数值或仅有报告文件代替验证。
7352独立轻量参考的通信最大误差5.336451%已由用户接受；原严格5%失败保留，
本分支只迁移高层模型，不通过调参改变该结论。

## 测试

启用 `PERFLOW_BUILD_TESTS=ON` 后，CTest包含main原生测试、原33项Python接口测试及共享后端/新节点测试。
文件源默认不使用缓存；端口类型、未连接输入、重复输入、环与异常传播均有检查。
平台上的实际运行记录见 `VALIDATION.md`。
新增运行/采集和代码生成验证摘要见 [workflow-validation.json](workflow-validation.json)。
