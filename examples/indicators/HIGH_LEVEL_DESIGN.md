# 高层编程模型：main基础与本轮case

本轮要求是中期“完成面向高精度性能分析的高层编程模型设计”，并结合实际case执行验证。
结题的独立分析源码自动生成不作为本轮新增条件。

## main已有能力

本地 `main` 与 `origin/main` 均为 `8df7978a93893adea9c103fcd3145261d193ed39`。
通过 `git show main:...` 检查，未切换或修改工作分支。
对应原始文件快照保存在工作区 `.cluster-check/main-review/`。

| 能力 | 实现依据 | 结论 |
|---|---|---|
| 应用代码与分析代码隔离 | `examples/dataflow_analysis_example.py:67`，独立Python脚本加载采样/映射文件，不修改被分析应用 | 已具备设计与实现 |
| 用高层声明组织基本分析 | `python/perflow/dataflow/builder.py:58/102/133`，load_data/find_hotspots/analyze_balance构造节点并连接数据源 | 已具备 |
| 自动安排执行 | `builder.py:361`→`graph.py:581`→`executor.py:59`，校验图、拓扑排序、收集上游输出、调用node.execute | 已具备 |
| 重用基础分析实现 | `nodes.py:82/174/232`，分别调用TreeBuilder、HotspotAnalyzer、BalanceAnalyzer | 已具备，旧后端数值问题另计 |
| 扩展分析步骤 | Filter、TreeTraversal、Transform、Merge、Aggregate、CustomNode及显式connect | 已具备 |
| 顺序/并行/缓存执行 | GraphExecutor、ParallelExecutor、CachingExecutor | 有实现；本轮验收主要用顺序执行 |
| 生成独立Python/C++分析源码 | 检查builder、graph、executor、nodes和调用示例，没有发现源码导出或编译生成路径 | 未发现此能力，不与运行时构图混称 |

真实调用路径是“高层声明→运行时分析图→自动调度已有分析实现”。
可以表述为自动组织和执行分析流程；若“生成代码”专指生成独立源码文件，则不能声称main已经实现。
中期设计依据不依赖这种额外的源码生成解释。
Slurm7376运行main原始 `tests/test_dataflow.py`：33项通过。
这些测试使用mock；真实绑定历史案例另见 [REPORT.md](REPORT.md)，其旧热点/均衡数值不作为本轮正确性参考。

## 本轮对四项case的统一抽象

模型由三层组成：数据对象、可复用基本分析节点、声明式工作流与执行器。
每个节点声明输入/输出端口类型，边传递中间数据，不是以一个外部命令节点封装整套分析。

| 输入类型 | 节点/高层调用 | 输出类型 |
|---|---|---|
| 采集目录及预声明协议 | load_sampling_results | SamplingCollection |
| SamplingCollection | verify_sampling、verify_phase_response | SamplingReport |
| 运行目录 | load_work_runs | WorkRunSet |
| WorkRunSet、可选MPIProgressPolicy | model_components | WorkModelBundle |
| WorkModelBundle | predict_components | PredictionReport |
| Frozen prediction文件 | load_frozen_prediction | PredictionReport |
| PredictionReport与留出目录 | validate_predictions | ValidationReport |
| WorkRunSet与符号二进制 | extract_work_components | ComponentRunSet |
| ComponentRunSet | analyze_component_balance、analyze_component_scalability | BalanceReport、ScalabilityReport |
| ComponentRunSet、PredictionReport | validate_component_details | ComponentValidationReport |
| 采样目录与符号二进制 | load_sample_profile→find_profile_hotspots / analyze_profile_balance | HotspotReport、BalanceReport |
| 受控case目录 | load_control_runs→analyze_control_balance / analyze_control_scalability | 对照分析报告 |
| 事件目录 | load_dependency_trace | MPITrace |
| MPITrace、可选冻结WorkModelBundle | diagnose_waits | DependencyReport |
| 上游具名报告 | report_analysis | AnalysisReport |

```mermaid
flowchart LR
  Training[训练运行] --> Model[工作量与单位成本建模]
  Progress[MPI推进校准] --> Model
  Model --> Predict[冻结模型与预测]
  Predict --> Validate[留出验证]
  Target[新留出运行] --> Validate
  Target --> Components[组件提取]
  Components --> Balance[均衡性定位]
  Components --> Scaling[弱扩展诊断]
  Trace[通信事件] --> Wait[依赖等待溯源]
  Sampling[配对采样与阶段日志] --> Check[自适应核验]
  Validate --> Report[统一报告]
  Balance --> Report
  Scaling --> Report
  Wait --> Report
  Check --> Report
```

实际源码在 `python/perflow/dataflow/analysis_nodes.py`，分析函数位于 `python/perflow/analysis/`。
高层脚本仅连接基本步骤，直接后端使用相同公开分析函数并独立调用，以验证编排结果一致。

## 实际case与执行语义

- `native_model_workflow.py`：7344实际5节点，训练加载、MPI推进校准、组件建模/冻结、125预测、报告。参数与模板另经独立直接训练对照。
- `validate_native_holdout.py`：7347读冻结预测后才加载新留出，核对逐重复精度与逐rank组件守恒。
- `native_bottleneck_workflow.py`：7347/diagnosis实际11节点，组合组件、采样热点、均衡、弱扩展、请求依赖分析。
- `calibrated_wait_workflow.py`：7350实际4节点，冻结模型→通信事件→等待原因→报告；使用观测计算的诊断标记为非预测。
- `acceptance_workflow.py`：7348实际30节点37边，所有节点COMPLETED，13项门禁通过；分别对照独立后端和先前独立验证结果。

默认GraphExecutor执行前重置节点状态、校验图并拓扑排序；按依赖收集输入，成功后保存输出并标记COMPLETED，
异常标记FAILED并向调用方抛出，后继不会继续运行。报告采用有类型的多输入端口收集各部分结果。
文件分析节点 `cacheable=False`，避免缓存掩盖输入文件变化。

本轮新增连接检查拒绝类型不匹配、必需输入未连接、多个边写同一输入，以及图中存在环等错误。
`tests/test_dataflow_analysis.py` 还验证失败传播、文件源更新、加权样本守恒、截断输入拒绝、阳性/阴性区分及诊断口径匹配。
逐rank组件时间求和与总体C/MPI一致；工作量、调用数、字节数与输入数据对应。
冻结文件、模板、采集二进制、训练/平台输入路径与SHA，以及工作流节点状态用于结果追溯。

## 范围

高层设计可表达当前四项任务，本轮正确性证据来自修正后端与真实数据。
没有用main旧数值证明分析正确，也没有把mock接口测试当作性能预测验证。
后续未验收的native成本校准节点是可选实验；冻结模型7344没有启用它们，本轮不继续调优。
