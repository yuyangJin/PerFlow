# pattern分支验证记录

验证基线为远端main的 `8df7978a93893adea9c103fcd3145261d193ed39`。
高层节点和共享Python后端来自modelling的 `912f79f`，本次没有追加性能采集、重新训练或调整模型。
机器结果见 [validation.json](validation.json)。

## 已完成的验证

Slurm作业7411在独占计算节点完成编译、测试及现有数据分析复核。
受测源码包 `goal-pattern-source-v2.tar.gz` 的SHA256为：
`53220b09eef32573ca152d30b22f443c6ba2665b9e6fdf80753e962a0a4c7ba3`。

| 检查 | 结果 |
|---|---|
| C++测试目标及online_analysis_example编译 | 通过 |
| CTest | 190/190通过，8.44秒；含178项main原生测试及12套Python测试 |
| 原Python接口 | 原33项接口/执行器测试通过 |
| 冻结模型高层预测 | 3节点2条边完成；与冻结7344预测及独立直接后端逐字段相同 |
| 统一高层工作流 | 30节点37条边全部完成，13项检查全通过 |
| 冻结服务等待诊断 | 4节点完成，与直接后端一致；明确属于观测计算诊断 |
| 留出验证及组件明细 | 高层结果与直接后端一致，模型和原预测未改写 |
| 真实应用瓶颈分析 | 11节点完成，均衡、弱扩展、源码位置与等待溯源均与直接后端一致 |

冻结模型SHA256为 `d2e34cb5c598285d90c8e03c74633b860e061aaeb6b045f039e09b11647ff7f8`，
原预测SHA256为 `37f4e0cde8a11a12002c99f7b497bc52a0227a2f5a135c31c0a67203f93e6d9b`。
本轮从这些参数重新推导依赖图，未重新拟合成本或使用目标时间回填。

原始日志与报告保存在集群平台根目录的 `goal-results/7411/`，
本地副本位于工作区 `.cluster-check/pattern-verification/7411/`。
完整数据仍引用原采集目录，不能仅凭本仓库内的小型验证摘要离线重算。
复核命令见 [README.md](README.md) 和 [replay.sbatch](replay.sbatch)。

## 首轮失败及修正

作业7410中C++及原Python接口测试通过，但4套迁入测试仍导入旧的 `src/analysis` 兼容入口，报错为：

```text
ModuleNotFoundError: No module named 'dependency_model'
ModuleNotFoundError: No module named 'work_quantity_model'
ModuleNotFoundError: No module named 'work_templates'
ModuleNotFoundError: No module named 'work_model'
```

已改为直接导入本分支的 `perflow.analysis` 包；没有删除测试或改变断言。
7410原始日志和源码包继续保留。修正后7411重新完成全部测试及真实数据复核。

## 验证范围

本轮验证指标四的高层设计与当前案例执行，不等同于全部结题验收。
实际数值使用修正后的Python后端，不用main旧数值作为正确性依据。
本次没有重新验证其他应用、强扩展、跨节点通信或FLOPs模型，也未实现独立Python/C++源码生成器。
原7352独立轻量参考的5.336451%通信误差保留，沿用用户接受决定。
