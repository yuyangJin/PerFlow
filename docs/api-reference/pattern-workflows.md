# pattern高层分析接口

分析脚本独立于应用源码。WorkflowBuilder声明节点及其输入输出，GraphExecutor校验依赖图、拓扑排序、
传递中间对象并执行节点。节点调用可复用Python分析函数，不把完整分析包装为单个外部命令。

| 高层调用 | 输入 | 输出 |
|---|---|---|
| load_sampling_results → verify_sampling / verify_phase_response | 采集目录、协议、符号二进制 | SamplingReport |
| load_work_runs → extract_work_components | WorkRunSet | ComponentRunSet |
| model_components | WorkRunSet及可选MPIProgressPolicy | WorkModelBundle |
| load_frozen_model → predict_components | WorkModelBundle、目标进程数 | PredictionReport |
| load_frozen_prediction → validate_predictions | PredictionReport、独立留出目录 | ValidationReport |
| analyze_component_balance / analyze_component_scalability | ComponentRunSet | BalanceReport / ScalabilityReport |
| load_sample_profile → find_profile_hotspots / analyze_profile_balance | SampleProfile | HotspotReport / BalanceReport |
| load_dependency_trace → diagnose_waits | MPITrace及可选冻结模型 | DependencyReport |
| report_analysis | 具名的上游报告 | AnalysisReport |

```python
from perflow.dataflow import WorkflowBuilder

results = (WorkflowBuilder('ModelAndValidation')
    .load_frozen_model('/data/model.json')
    .predict_components(125)
    .validate_predictions('/data/heldout/P125/rep1')
    .report_analysis({'validation': ('validation', 'summary')}, '/output/report.json')
    .execute())
```

普通分析使用顺序执行器。执行前拒绝类型不匹配、必需输入未连接、重复输入边或环；
异常节点标记FAILED并向调用者抛错，后继不继续运行。
文件分析节点不可缓存，避免返回过期外部数据。原有并行与缓存执行器保留，原接口单元测试一并运行。

实际case见 [examples/pattern](../../examples/pattern/README.md)。
模型及模板的SHA、输入路径和来源、节点状态、逐rank组件守恒、独立直接后端对照用于复核。
加载目标运行的数据源可显式依赖冻结预测，使执行顺序可检查。
输入口径混用、截断数据和缺失的原生扩展会明确报错，不能以零值代替失败。

main原始 `load_data/find_hotspots/analyze_balance` 仍可调用原生扩展；
本轮真实数据case使用迁入的修正后端，避免继承main旧数值问题。
当前工作量适配器限固定LULESH配置、单节点弱扩展；本分支不声称任意应用自动建模或跨节点验证。
# Python Pass 写法与代码生成

`from perflow import PerFlow` 提供运行、数据读取和 Pass 链式编程入口。
`run()` 实际执行 warmup、无采样基线、默认固定频率采样和可选 PMU 伴随采集；
`sampling='adaptive'` 切换到独立的自适应扩展接口。`read()`/`read_archive()` 只声明已有数据源。
应用执行通过 Slurm 独占节点完成，应用进程数与分析任务并发度分别配置。

`filter()`、`hotspot_detection()`、`imbalance_analysis()` 返回带类型的节点集合引用，
下一个 Pass 消费前一个实际筛选出的结果。`breakdown_analysis()` 补充已选函数的 MPI 聚合证据；
`hardware_analysis()`、`scalability_analysis()`、`dependency_analysis()` 分别消费相应证据。
`compare()` 接入同一应用不同运行进程数的测量，核对基线和强弱扩展工作量约束。
`model()`、`load_model()`、`predict()`、`validate()` 复用原有建模后端；
`operation()` 可显式组合注册的所有分析节点。

`report()` 将声明转换为带类型端口的 DAG，生成独立 `generated_analysis.py`，
在新 Python 进程中执行该文件，并保存 JSON、HTML、节点状态和耗时。
生成层输出的是具体节点构造和连线代码，不仅是保存一个结果 JSON。
生成前检查未知操作、错误参数、端口类型、环、缺少输入、重复连接和输出位置；
运行时核对生成代码、计划、绑定和后端 Python 源码的 SHA256，失败保留原始错误并阻止下游成功报告。

完整代码及复现命令见 [高层调用链](../../examples/pattern/RUN_WORKFLOW.md)。
下文 `WorkflowBuilder` 及底层节点 API 继续可用，生成的代码也使用相同执行器和后端。
