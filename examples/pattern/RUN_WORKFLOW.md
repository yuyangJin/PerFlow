# 高层调用链与复现

## 写法与执行时机

高层脚本属于分析代码，不需要插入被测应用。`run()` 在独占 Slurm 分配内实际运行程序；
各 Pass 返回延迟执行的分析引用，`report()` 验证端口、生成独立 Python 源码并启动新 Python 进程执行。
`read()` 和 `read_archive()` 允许复用已有输入。`nprocs` 始终表示应用 MPI rank 数，与分析执行器的并发度分开。

```python
from perflow import PerFlow

pflow = PerFlow('LULESH analysis')
data = pflow.run(
    binary='/path/to/lulesh2.0',
    cmd='mpirun -np 8 /path/to/lulesh2.0 -s 30 -i 300',
    nprocs=8, nodes=1,
    sampling='fixed', frequency=1000,
    application='lulesh', output='/new/output/collection',
    post='/path/to/PerFlow/build/pattern-tools/post/bin/perflow_post_analysis',
)
comm = pflow.filter(data.V, name='MPI_*')
hot = pflow.hotspot_detection(comm, top_n=20, inclusive=True)
imb = pflow.imbalance_analysis(hot)
breakdown = pflow.breakdown_analysis(imb)
hardware = pflow.hardware_analysis(data)
pflow.report(imbalance=imb, breakdown=breakdown, hardware=hardware,
             output='/new/output/analysis')
```

`cmd` 接受 `mpirun/mpiexec -np/-n N BINARY ARGS`，也可用 `arguments=[...]` 替代 `cmd`。
PerFlow 按 Slurm 节点构建 hostfile，统一使用物理核绑定与禁止超额运行；其他 launcher 选项会明确报错。
对自备命令和配置，应用可用 `application='amss'/'hpcg'/'lammps'/'sweep3d'` 标识；
输入文件通过 `input_files={'case.input':'/path/to/original.input'}` 复制到各次独立运行目录，原件保持不变。
内置 CLI 的其他应用现场运行需指定 `--binary`，按需提供 `--app-args` 和可重复的 `--input-file NAME=PATH`。
这轮新增现场运行验证仅使用 LULESH 8 进程；其他应用通过已有真实归档重新分析验证。

## 采样与硬件伴随运行

`sampling='fixed'` 是默认值。`sampling='adaptive', frequency=1000, minimum_frequency=125`
使用原已验证的自适应运行时，按最低频率限幅，成本预算为0；本轮不修改采样策略、不调优精度或开销。
固定采样器与后处理器、自适应扩展和 PMU 工具均可通过 `build_tools.sbatch` 从仓库构建。
独立源码快照分别保留其来源清单，避免替换 pattern 原有 C++ 分析后端。

`counter_library='/path/to/PerFlow/build/pattern-tools/probe.so'` 可额外进行 PMU 伴随运行，
报告计算区域的 cycles、instructions、cache-misses、IPC/MPKI 和 MPI 函数聚合计时。
配合已通过控制的同平台 `calibration='/path/to/hardware-calibration.json'` 才进行相应阈值诊断。
CLI 默认启用伴随运行并在已有校准可用时导入。伴随运行与 trace 是独立测量，不生成虚假的逐调用路径 PMU 归因。
缺少 PMU、依赖 trace 或可比规模时，相应结论明确为证据不足。

每次 `run()` 保存 warmup、无采样基线、采样运行，以及可选伴随计数运行的日志与命令。
分别计算 `(采样应用耗时/基线应用耗时-1)×100%` 和启动至退出开销。
归档与分析时间不计入采样运行计时；单次配对的负变化不称为加速。

## 不同规模比较

```python
# a、b 是同一个 pflow 会话中不同 nprocs 的 run() 返回值
comparison = pflow.compare([a, b], mode='weak', post='/path/to/perflow_post_analysis')
scaling = pflow.scalability_analysis(comparison, mode='weak', function='MPI_*')
pflow.report(scaling=scaling, output='/new/scaling-output')
```

`compare()` 要求不同进程数、同一二进制、相同采样模式/基础频率，且有无采样器基线。
同一个 Python 会话可在独占分配中依次调用不同 `nprocs` 的 `run()`；
Slurm `--ntasks` 预留本次会话的最大进程数，各次运行可使用更少 rank，仍逐次进行物理核绑定和完整性检查。
强扩展保持全局工作量和迭代数不变，弱扩展保持每进程工作量和迭代数不变。
LULESH 的工作量从 `-s/-i` 和进程数核对；其他应用通过 `problem={'global_work':...,'per_process_work':...,'iterations':...}`
提供与实际输入对应的工作量描述。它是调用方提供的元数据，不替代应用输入真实性验证。
全程序效率只使用无采样基线，逐函数趋势保留样本占比的统计语义。
归档模式使用已验证的五应用输入规则重新检查所有强弱扩展规模与原始证据。
强、弱两个系列并行重新分析，保留完整符号解析；归档任务的 Slurm 上限为90分钟，
这只是资源时限，不是性能承诺。大型 AMSS 的完整源代码符号解析明显慢于只做单规模热点分析。
当前归档目录固定了符号依赖版本，案例目录默认选择已验证兼容的 `kp101`；
只有在符号依赖同样可用时才用 `--nodelist` 改到其他节点。

## 建模、依赖与既有节点

```python
model = pflow.load_model('/path/to/frozen/model.json')
prediction = pflow.predict(model, processes=125)
validation = pflow.validate(prediction, '/path/to/independent/holdout')
waits = pflow.dependency_analysis('/path/to/mpi-work-trace', '/path/to/application', model=model)
pflow.report(prediction=prediction, validation=validation, waits=waits, output='/new/model-report')
```

`pflow.model(training_directories)`、`components()`、`component_balance()`、`component_scalability()`
接入原有训练、逐组件分析；`sampling_analysis()` 复用已有采样验收结果的核验与阶段响应分析。
`operation(name, parameters, inputs, port)` 暴露代码生成白名单中的全部节点，包括 MPI 推进校准和控制案例节点。
生成层复用原算法及其精度限制，不代表重新达到模型预测误差指标；示例 `model_analysis_workflow.py`
只重新预测、验证和诊断已接受的7344模型，不重新拟合。

## 输出与界限

```text
output/
  collection/{protocol.json,summary.json,warmup/,baseline/,fixed或adaptive/,counter/}
  analysis/
    generated/{generated_analysis.py,workflow.json,bindings.json,plan.json,manifest.json}
    execution/{results.json,execution.json,report.html,evidence-1/}
  complete.json
```

主 HTML 展示实际执行 DAG、逐节点状态和耗时、筛选后结果以及生成的代码；
`evidence-1/report.html` 保留原 web_viewer 的可展开调用树、均衡、硬件与扩展趋势界面。
归档模式的详细报告同时包含强、弱两种系列。所有输出必须使用新目录，不覆盖原始输入或旧报告。
生成源码、工作流、绑定、计划及 Python 后端源码均记录 SHA256，执行前后核对后端源码。
输出及源码可迁移；重新执行需同版本 PerFlow 仓库、设置 `PYTHONPATH=仓库/python`，
并提供绑定中原始数据、符号文件与工具。直接打开 HTML 不需要安装 Python 或原始应用。

`.V`/`.vs` 是当前调用树节点的分析引用，不是旧版本 igraph PAG 对象。
它保留调用路径、样本指标、各 rank 分布；通信聚合和完整请求依赖来自各自额外证据。
不能仅从堆栈采样恢复旧版静态/动态混合 PAG 的全部控制流、数据流和通信依赖。
函数样本占比、估计时间、PMU 区域计时与完整应用墙钟分别呈现。
