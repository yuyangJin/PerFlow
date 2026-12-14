# 四项指标的实测示例

本轮按中期四项功能交付，最终结果见 [FINAL_GOAL_REPORT.md](FINAL_GOAL_REPORT.md)，
复现命令见 [REPRODUCE_ACCEPTED_CASES.md](REPRODUCE_ACCEPTED_CASES.md)，
main已有设计及本轮高层节点见 [HIGH_LEVEL_DESIGN.md](HIGH_LEVEL_DESIGN.md)。
指标二固定采用7344；独立轻量参考的通信最大绝对误差5.336451%经用户明确接受，原严格5%失败保留，不再调优。
任务书结题新增要求不纳入本轮，详见 [TASKBOOK_REVIEW.md](TASKBOOK_REVIEW.md)。
机器决定见 [acceptance-decision.json](acceptance-decision.json)，不等同于正式第三方结题报告。
历史过程及原始失败保留在 [GOAL_PROGRESS.md](GOAL_PROGRESS.md)、[CURRENT_ACCEPTANCE.md](CURRENT_ACCEPTANCE.md)、
[MPI_PROGRESS_AND_BOUNDARIES.md](MPI_PROGRESS_AND_BOUNDARIES.md)、[ROLE_AND_PHASE_REPORT.md](ROLE_AND_PHASE_REPORT.md)。
下方 `01`–`04` 为历史分支迁移示例；其中“流程通过”不表示满足当前5%精度或开销要求，
旧main绑定的数值不作为当前正确性参考。

当前案例入口：

| 脚本 | 实际任务 |
|---|---|
| `goal_workflow.py` / `acceptance_protocol.json` | A/B/A与LULESH各三组配对的自适应控制、开销、完整性、热点覆盖验收 |
| `native_model_workflow.py` / `work_model_protocol.json` | 从训练数据估算指令/通信量、校准组件成本、构造依赖图；冻结模型/模板/输入hash和125进程预测，再独立直接训练对照 |
| `validate_native_holdout.py` | 读冻结预测后再加载三组新留出，逐组检查计算/MPI/端到端5%，披露各组件及各rank明细 |
| `control_workflow.py` | 均衡/失衡、正常/退化弱扩展、接收等待→发送进程计算的已知真值对照 |
| `native_bottleneck_workflow.py` | 真实LULESH的源码热点、工作量/成本均衡、组件弱扩展、请求等待溯源 |
| `acceptance_workflow.py` | 用可复用高层节点执行上述已采集case，统一结果、与独立后端报告对照并输出全部门禁 |

所有入口都须在Slurm作业中运行。工作区 `.cluster-check/goal-*.sbatch` 提供当前平台的提交脚本；
性能采集独占节点、先基线再采集，模型训练/预测完成之后才能创建新的留出运行。
单独重复已完成的分析不需要重跑负载。调度依赖只保证先后关系，数值是否达标以JSON门禁为准。

```bash
# 以下命令放在sbatch脚本内；ROOT为平台根目录，JOBID取实际完成的作业。
python3 PerFlow/examples/indicators/native_model_workflow.py \
  --collection "$ROOT/goal-results/TRAINING_JOB" --placements "$ROOT/goal-results/7291" \
  --links "$ROOT/goal-results/7293" --output "$ROOT/goal-results/MODEL_JOB"
# 然后通过独立Slurm作业采集全新留出并做直接CLI预测对照，最后再验证：
python3 PerFlow/examples/indicators/validate_native_holdout.py \
  --model "$ROOT/goal-results/MODEL_JOB" --collection "$ROOT/goal-results/HOLDOUT_JOB" \
  --output "$ROOT/goal-results/VALIDATION_JOB"
```

计算量是指令数代理；工作量适配器只适用于固定LULESH `-s 30 -i 300`、默认材料设置。
新版区分普通工作与材料重复工作，仅在训练rank留出验证改善时采用不同单位指令成本。
所有等待时间由消息、请求和集体通信依赖产生，不单独拟合等待曲线。
目前仅验证单节点弱扩展；跨插槽不等于跨节点，跨节点网络和强扩展没有验收证据。

这组脚本在鲲鹏 Slurm 平台演示四项功能，每个指标都有明确的机器检查。脚本不会 commit 或 push，不会修改 LULESH。

| 入口 | 对应分支 | 通过条件 |
|---|---|---|
| `01_adaptive.sh` | adaptive | 真实 MPI 三阶段负载；8 个 rank 的采样控制日志均有降频、阶段变化复位、多档频率及非空加权样本；报告无采样基线与采样时间差 |
| `02_modelling.sh` | modelling | 真实弱扩展采样自动产生计算、通信组件时间模型和通信调用次数/字节模型；前三规模拟合，64 进程留出，公式、预测和实测值均可读取 |
| `03_bottlenecks.sh` | analysis | 真实 LULESH 均衡性报告与四规模可扩展性报告；另用可控 rank-0 计算偏斜负载验证检测到 `phase_a` 的高变异调用上下文 |
| `04_dataflow.sh` | main | 实际编译的 Python 原生绑定；WorkflowBuilder 编排 LoadData → Hotspot/Balance → 自定义 Report，4 节点、4 边均成功执行，8 个 rank，总样本数与独立二进制计数一致 |

这里的建模通过表示功能及留出验证链路完成，不表示预测误差达到某个精度门槛。结果文件保留误差和可信度，不能只展示拟合误差。`--predict 125` 仅作公式预测，不运行 125 进程负载。

第四项的数据流由高层接口声明依赖，再交给 executor 调度原生分析节点。Report 是示例定义的自定义节点，展示接口的可扩展性：

```mermaid
flowchart LR
    L[LoadData: 八个 rank] --> H[HotspotAnalysis]
    L --> B[BalanceAnalysis]
    H --> R[自定义 Report]
    B --> R
```

## 平台准备

先使用已验证的平台源码及补丁，构建以下目录。工作目录可通过环境变量覆盖：

```bash
export PERFLOW_PLATFORM_ROOT=/A/u/shuixr/perflow-platform-20261213
```

- `$PERFLOW_PLATFORM_ROOT/build/lulesh/lulesh2.0`：MPI ON、OpenMP OFF，带 `-g`。
- `build/adaptive/lib/libperflow_mpi_sampler_timer.so`：已应用 MPI_Init 后启动计时采样的兼容补丁。
- `build/perflow/{lib,bin}`：modelling 的时间/通信采样库和后处理工具。
- `build/analysis/bin/perflow_post_analysis`：analysis 的分析工具。
- `branches/main/python/perflow/_perflow*.so`：main 的真实 Python 绑定；需要 pybind11、与计算节点 Python 匹配的开发头文件和库。依赖在本地准备后传到服务器，不在服务器访问 GitHub。

平台兼容补丁、libunwind 构建步骤及已知限制参见工作区 `.cluster-check/RESULTS.md`。`build_python.sbatch` 使用共享开发文件构建 Python 原生模块，解决计算节点缺少开发头文件的问题：

```bash
# 本平台登录节点仅进行文件复制，不在登录节点编译或执行测试。
cd "$PERFLOW_PLATFORM_ROOT"
mkdir -p deps/python-include
tar -cf python-headers.tar -C /usr/include python3.11
tar -xf python-headers.tar -C deps/python-include
cp -L /usr/lib64/libpython3.11.so.1.0 deps/libpython3.11.so.1.0
# pybind11 v2.13.6 在本地获取、打包后上传并解压到 branches/main/third_party/pybind11。
cd path/to/indicators
sbatch build_python.sbatch
```

头文件和库必须与计算节点 `/usr/bin/python3` ABI 匹配。本轮均为 3.11.6；此路径是当前平台配置，不是通用 Python 安装方案。

## 一次执行完整示例

把本目录传到服务器后，在该目录提交：

```bash
sbatch run_all.sbatch
```

### 125 进程扩规模示例

在一台 128 物理核节点上执行下一个立方规模，并复用已完成的小规模数据：

```bash
export PERFLOW_PREVIOUS_RESULTS="$PERFLOW_PLATFORM_ROOT/indicator-results/7258"
sbatch run_125.sbatch
```

`run_125.sbatch` 申请 125 task、192 GB、独占单节点。它运行 125 进程自适应三阶段测试，以及 LULESH 125 进程基线/时间采样/全量通信采样，然后执行建模、均衡性/可扩展性和 Python 数据流。LULESH 仍为 `-s 30 -i 300`。

模型有两组独立对照：先前 `--predict 125` 的预测保持不变，对照这次实测；更新模型则用 1/8/27/64 拟合、125 留出。新数据不参与拟合。`check_125.py` 验证两个对照的实测点、125 个 rank 的数据完整性与高层接口样本守恒。更大规模不重复 8 进程的偏斜阳性对照，直接检查 125 进程 LULESH 均衡性报告。

`PERFLOW_PREVIOUS_RESULTS` 必须指向包含完整 `scales/` 和 `02_modelling/` 的前次结果。该脚本不会自动重跑这些较小规模。

主作业独占一台 128 物理核节点，申请 64 个 MPI task、128 GB 内存、LONG 分区 45 分钟。它顺序执行：

1. 8 进程三阶段固定计算量负载的基线和动态计时采样。
2. `collect_scales.sh`：LULESH 1/8/27/64 进程，固定 `-s 30 -i 300`。每个规模先基线，再时间采样和全量通信采样。两种采样开销各自写 JSON，不混淆时间采样与全量通信记录的运行时间。
3. 自动建模、均衡性/可扩展性分析、带偏斜的阳性对照，以及 Python 数据流示例。计算和通信建模共用第二步数据，不重复跑负载。

输出：`$PERFLOW_PLATFORM_ROOT/indicator-results/JOBID/`。也可显式设置 `PERFLOW_INDICATOR_RESULTS` 为新目录。不要复用旧输出目录来混合不同配置的数据。

入口脚本只能在 Slurm allocation 中执行。分项运行可在申请同等资源的 `sbatch` 作业内调用相应脚本；建模、分析和数据流脚本要求已有 `scales/` 数据，偏斜测试会在必要时编译自己的 `phase_workload`。一律在计算节点运行，不能在登录节点直接执行。

## 设计与限制

工作量驱动预测及 MPI 依赖图的实验入口见 [WORK_MODEL.md](WORK_MODEL.md)。它独立于上述旧时间拟合，
精度必须用冻结预测和留出规模核验；诊断回放不算预测。

- 所有 MPI 进程按物理核绑定，并显式传播 LD_PRELOAD。沿用验证过的 `UCX_MEM_EVENTS=n UCX_MEM_MMAP_HOOK_MODE=none --mca memory '^patcher'`；只验证本轮单节点 CPU 配置。
- `phase_workload.cpp` 是独立测试程序，使用固定循环次数的 A/B/A 三阶段；采样中断会延长运行时间，基线比值因此反映实际计算负载扰动。它不改 LULESH。
- `check.py` 验证真实二进制采样文件边界、每 rank 非空记录；全量通信数据检查 calls=sampled、prob=1 和 dropped_records=0。
- LULESH 原始 Elapsed time 仅两位有效数字；开销同时按源代码公式用 Grind time 恢复精确时间。不重复运行估计方差，因此开销不是稳定性结论。
- analysis/modelling 名为 timer 的 Linux 采样库实际默认使用 CPU-cycle overflow；配置 1000 不保证严格 1000 Hz。模型使用 `.meta` 的实测区域时间。adaptive 是 POSIX 定时器。
- Python 示例验证高层接口的编排、真实绑定及样本守恒，不据此宣称 main 的旧符号解析、热点和均衡性数值准确性均已修复。
- 分阶段自适应、偏斜阳性对照、LULESH 弱扩展是不同实验，不混合建模。
