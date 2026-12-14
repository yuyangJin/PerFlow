# 本轮目标逐项证据审计

审计范围遵守用户最新指示：四项中期功能；指标二明确接受5.336451%并停止继续调优。
正文任务书结题数字不自动扩成本轮工作。所有证据路径以下均相对于集群ROOT下 `goal-results/`，
同名本地归档可按 [复现指南](REPRODUCE_ACCEPTED_CASES.md) 查找。
本审计保留不达原严格5%的事实，不把门禁文件存在本身作为正确性证明。

| 目标要求 | 已检查的直接证据 | 审计结论 |
|---|---|---|
| 一1：稳定降频、变化后升频/复位 | 7319各rank控制与阶段日志；7331 actual-rate-checks/equivalence，记录实际timer档位，而非仅环境配置 | 24阶段/rank与48实际升频检查通过 |
| 一2：每个case开销≤5% | 7319三重复phases/lulesh配对baseline/adaptive日志、7351 sampling.repetitions | 两类各三对全部≤5%，最高1.922226% |
| 一3：完整性、热点、阶段覆盖 | 7331及7348 phase_response，逐rank采样、独立函数/阶段边界、固定参考、样本数/加权守恒 | 48逐rank热点覆盖检查通过；不是几乎停采样 |
| 一4：独立阶段负载与真实应用分开 | 7319 protocol.json的phases/lulesh各独立三组，原二进制与日志保留 | 分开报告 |
| 一5：预定重复、不挑选、波动 | 7319/7321协议与原中断日志、全部六对采样结果；固定参考高开销保留 | 全部重复披露；负值不作采样加速 |
| 二1：组件、上下文、参数、预测 | 7342 full-context验证、7344 model/templates/prediction/training-equivalence，源码work_templates/work_model | 高层及直接训练参数/模板一致；明确LULESH适配器 |
| 二2：各重复C/MPI/end独立5% | 7347 holdout-checks：三组全过；7352 minimal-reference-checks：rep2MPI −5.336451102776141%，passed=false | **原严格要求未全过；用户明确接受此项**，原检查不改写 |
| 二3：主要组件、所有rank、均值/最大/关键rank | 7347 validation-report.parts.components、7351 component_summary及prediction，报告列举主要段和大误差 | 明细覆盖全部rank；没有宣称逐组件/逐rank均≤5% |
| 二4：先量后时间 | 7344 quantity_features/单位成本/发送calls+bytes、7347工作量对照、源适配器说明 | 指令代理、缓存事件与几何工作量明确；不是FLOPs |
| 二5：数据就绪/接收发布/传输→请求→Wait、集体推进、重叠、关键路径 | dependency_model.build_mpi_graph、evaluate_mpi_progress；tests/test_dependency_model.py与test_mpi_progress.py；7344预测图/7350溯源 | 依赖计算而非等待曲线；观测计算诊断明确为非预测 |
| 二6：统一区域、组件与聚合、observer独立 | 7340 PMPI边界延迟注入回归；7342/7345 protocol/metadata均pmpi_call_only；load_run/train/validate混口径拒绝测试 | 同一MPI_Wtime区域；PMPI实际调用与计数/登记开销隔离 |
| 二7：先冻结后留出、hash/seed、不回填 | 7344 freeze-record/training-inputs/template证书；7345 prediction-verified-before-collection；7352 protocol；7363重新核对全部训练/平台输入SHA | 原始预测不变、训练限8/27/64；同125配置多轮研究的泛化限制已披露 |
| 二8：适配器范围公开 | 7344 model.quantity_features/limitations；work_templates.py；最终报告 | 固定LULESH设置；没有声称任意应用自动源码建模 |
| 三1：有无问题及依据 | 7348 balanced_control/skew_balance/good_scaling/bad_scaling与直接后端逐值对照 | 阴性和阳性均正确，不凭生成报告判定 |
| 三2：rank/函数/路径/源码/阶段/退化区间 | 7347 diagnosis.component_balance/weak_scalability，7350 wait-report，7286控制真值 | 源位置、最慢rank、三个弱扩展区间均有明确输出 |
| 三3：严重程度与组件贡献 | 7351指令/时间/单位成本CV，baseline效率/损失、工作调整组件增量 | 区分rank均值贡献与端到端关键路径增量 |
| 三4：工作量、单位成本、通信服务与等待原因 | 7351 balance/weak_scalability；7350冻结服务依赖诊断；7286两rank真值 | 沿Wait追上游；未知硬件物理原因未伪造；强扩展/多节点未验 |
| 四：加载/提取、建模/预测/验证、均衡、扩展、采样与统一报告 | 7344五节点、7347验证及11节点诊断、7350四节点、7348三十节点37边全部COMPLETED | 全部具名任务有实际执行证据 |
| 四：可复用节点、端口、依赖、执行语义 | analysis_nodes.py、builder.py、graph.py、executor.py；HIGH_LEVEL_DESIGN | 每个节点调用基本分析函数，非单个外部脚本黑盒 |
| 四：正确后端一致、守恒、错误传播、可追溯 | 7344 training-equivalence、7346 prediction-equivalence、7348独立直接函数对照；test_dataflow_analysis.py；输入/模板/二进制证书 | mock测试与真实数据验证区分；main旧错误数值不作参考 |
| main设计基础检查 | main/origin-main同8df7978；源码快照；7376运行原始33项单元测试 | 有高层隔离、运行时构图和自动执行；未发现独立源码生成器；中期设计无需额外增加该条件 |
| 执行范围与约束 | 所有sbatch及baseline/profile/bindings日志，模型placement；原LULESH git状态 | 单节点物理核，125跨插槽而非跨节点；不commit/push、不修改LULESH |
| 交付脚本/实现说明/证据/机器结果/报告 | examples/indicators现有实际执行入口；FINAL_GOAL_REPORT、HIGH_LEVEL_DESIGN、REPRODUCE_ACCEPTED_CASES、accepted_case_manifest、acceptance-decision；主包/补充包已SHA校验 | 交付齐全；精简包未含全部大CSV，完整原路径与hash保留 |

最终只读审计7363验证冻结模型无后续native成本修正，保留7352原false，并另记用户接受。
7359及其后续未完成候选不纳入验收。没有通过重新定义数值、删失败、重新挑重复或继续调参来完成本轮。

最终交付复核7391：采样库/分析工具/测试目标构建成功；248项CTest全部通过；
用交付代码只读执行30节点统一工作流和4节点等待诊断，与冻结结果及直接后端一致。
最终接受决定与7363逐字段相同；没有新采集、训练或调参。
