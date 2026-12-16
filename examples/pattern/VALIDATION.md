# pattern分支验证记录

## 新增运行、采集与生成代码调用链

下表为本轮新增验证；后文7411等记录作为历史证据保留。

| 检查 | 作业 / 结果 |
|---|---|
| 从仓库构建固定采样器、独立自适应运行时、完整后处理器和 PMU 伴随工具 | 8252，通过；未构建或修改应用 |
| Python 回归 | 8276，77项通过：原33项、共享后端10项、代码生成15项、高层接口19项 |
| 固定频率现场完整链路 | 8265，LULESH8、局部30³、300步；warmup→baseline→fixed1000Hz→counter；8 rank完整，11分析节点完成 |
| 自适应现场完整链路 | 8266，同一配置，基础1000Hz、最低名义125Hz、成本预算0；8 rank完整，11分析节点完成 |
| 当前 Pass 后端重新读取两组现场 trace | 8274，两组生成代码均实际执行；与现场运行后结果逐字段相同，没有新应用运行 |
| 冻结模型、预测、独立验证与等待依赖接口 | 8263，6节点完成；7344模型重新预测与保留的P125冻结参考逐字段相同，无重新拟合 |
| LULESH 全规模强弱扩展高层分析 | 8254，11节点完成 |
| HPCG 全规模强弱扩展高层分析 | 8256，11节点完成 |
| LAMMPS 全规模强弱扩展高层分析 | 8257，11节点完成 |
| Sweep3D 全规模强弱扩展高层分析 | 8262，11节点完成，完整原始证据审计通过 |
| 上述四应用原始证据和跨运行比较 | 8272，通过；LULESH1/8/27进程强、弱比较均与原始无采样基线一致，没有扩规模运行应用 |
| AMSS 全规模强弱扩展高层分析 | 8268，强弱各8个规模、11节点全部完成；完整原始证据审计通过，未以历史汇总结果替代 |
| AMSS 独立原始证据复核 | 8277，通过；与8272合计10系列、80规模点、320组基线/采集配对、5984份硬件rank文件、33424项SHA256核对 |

接口支持 `run/read/read_archive → filter → hotspot_detection → imbalance_analysis → breakdown_analysis`，
以及硬件、强弱扩展、依赖、建模/冻结模型/预测/独立验证等原有后端。
`run()` 实际执行应用；Pass 返回带类型的延迟引用，`report()` 生成具体节点和连线的 Python 源码并启动新进程执行。
原有 WorkflowBuilder 和底层节点接口保留。
`.V` 为调用树节点引用，不声明重建旧版静态/动态混合 PAG 的全部依赖。

现场两次运行均独占kp101、物理核绑定；原应用二进制和可定位应用源码的哈希保持不变。
固定1000Hz的一次配对：应用区间+21.1700%，启动至退出+21.2835%；
自适应一次配对：应用区间+2.0718%，启动至退出+10.6740%。
PMU 伴随运行单独计时，不叠加成同一次采样的逐函数计数；采样器策略未修改。
这些数据不构成启动至退出稳定小于5%的结论，不改变原模型精度结论。

实际产物位于集群 `results/pattern/` 的 `live-v3`、`live-replay-v7`、`model-api-v2`、
`highlevel-v1`、`highlevel-v2`、`highlevel-v4` 和 `workflow-audit-fixed`。
同名 `.out/.err` 原始日志保留在 `results/pattern/logs`。
本地离线入口是工作区 `trace-viewer/pattern/index.html`；源码生成、实际执行DAG、源码下载、
原调用树/硬件/扩展报告和430px手机显示均检查，无JavaScript异常。

### 本轮失败记录

- 8258：Sweep3D落到系统库不同的节点，原始错误：
  `Frozen symbol dependency missing/changed: /usr/lib64/libgcc_s-12.so.1`。
  8262在匹配的kp101通过；案例目录的归档默认节点已设为kp101，可显式覆盖。
- 8260/8261：启动应用前，独占资源检查只识别旧版 `Shared=0`，
  而本平台返回 `OverSubscribe=NO NumCPUs=128`。检查已兼容两种格式，且检查全节点CPU占用；
  后续8265/8266通过。失败两次均未执行应用。
- 8255：AMSS完整符号解析触及30分钟作业时限，原始日志为：
  `JOB 8255 ON kp102 CANCELLED ... DUE TO TIME LIMIT`。
  保留失败目录，后续归档任务并行处理强弱系列，资源时限90分钟，未跳过符号解析。
  8268完整通过。AMSS的128进程单点后处理实测298.35秒，接近原300秒子进程时限；
  后处理单点时限已放宽至900秒，跨规模后处理1800秒，避免正常解析因轻微波动被中断。
- 8270：跨运行比较未创建后处理器要求的 `scaling/` 子目录，
  原始错误为 `FileNotFoundError: ... compare-strong/scaling/scalability.json`。
  修复后8272使用真实既有1/8/27进程数据验证两种比较通过；四应用原始审计也全部通过。

## 历史验证（7411）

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
