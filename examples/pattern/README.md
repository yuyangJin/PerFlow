# 指标四：高层性能分析编程模型

`pattern` 以远端 `main` 的 `8df7978` 为起点，承接独立Python分析脚本、数据流图和执行器。
从 `modelling` 的 `912f79f` 迁入可复用高层节点、执行校验和实际案例所需的共享Python分析后端。
没有迁入采样器、硬件计数器或其他分支的C++建模实现。沿用main测试副本的增量rank保留修复与在线分析兼容修复。
实验性native成本校准不作为本分支高层API或中期验收案例。

本轮指标是“完成面向高精度性能分析的高层编程模型设计”。用户以高层声明构建独立于应用源码的分析图，
执行器自动连接和运行分析步骤；这里不声称输出独立Python/C++源码文件。
设计及节点类型见 [接口说明](../../docs/api-reference/pattern-workflows.md)。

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
