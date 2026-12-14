# 四项中期case的复现与取证

本轮结果与解释见 [FINAL_GOAL_REPORT.md](FINAL_GOAL_REPORT.md)，高层接口见 [HIGH_LEVEL_DESIGN.md](HIGH_LEVEL_DESIGN.md)。
以下是**已完成数据的分析复现**，不重新训练、修改模型或追加负载。
用户已要求停止指标二调优。历史训练/采集脚本用于溯源，不自动再次提交。
所有分析、测试及编译命令均放在Slurm作业内运行。

## 固定位置与版本

```bash
ROOT=/A/u/shuixr/perflow-platform-20261213
SRC="$ROOT/candidates/pmpi-model-v1/PerFlow"
DIAG="$ROOT/candidates/pmpi-diagnosis-v1/PerFlow"
MODEL="$ROOT/goal-results/7344"
TRAIN="$ROOT/goal-results/7342"
TARGET="$ROOT/goal-results/7345"
SAMPLES="$ROOT/goal-results/7319"
```

`SRC` 为 `goal-pmpi-model-source-v1.tar.gz` 的冻结快照，`DIAG` 为可选冻结服务等待诊断的扩展快照。
不得用后续7359实验模型替换7344。
主模型SHA：`d2e34cb5c598285d90c8e03c74633b860e061aaeb6b045f039e09b11647ff7f8`；
预测SHA：`37f4e0cde8a11a12002c99f7b497bc52a0227a2f5a135c31c0a67203f93e6d9b`。

## 四个可执行案例

以下shell内容放进一个 `.sbatch` 文件，每次为选定case使用独立输出目录；输出不得写回历史 `goal-results/JOB`。
提交方式为 `sbatch --chdir=/A/u/shuixr/perflow-platform-20261213 replay.sbatch`。

```bash
#!/bin/bash
#SBATCH --partition=LONG
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --time=00:20:00
#SBATCH --output=replay-%j.out
#SBATCH --error=replay-%j.err
set -euo pipefail
ROOT=/A/u/shuixr/perflow-platform-20261213
SRC="$ROOT/candidates/pmpi-model-v1/PerFlow"
DIAG="$ROOT/candidates/pmpi-diagnosis-v1/PerFlow"
OUT="$ROOT/replays/$SLURM_JOB_ID"
mkdir -p "$OUT"
export PYTHONPATH="$SRC/python"
export LD_LIBRARY_PATH="$ROOT/deps-install/lib:${LD_LIBRARY_PATH:-}"
# 在这里粘贴下方某一case的命令。
```

### Case 1：自适应响应、开销、逐rank覆盖

```bash
python3 "$SRC/examples/indicators/verify_phase_response.py" \
  --collection "$ROOT/goal-results/7319" --output "$OUT/phase-response.json"
```

入口实际在7331通过对应后端和高层节点对照。
输出包括三组配对开销、稳定降频、变化复位、每rank阶段与热点覆盖、实际定时器升频。
关键原始文件：7319的 `protocol.json`、每组baseline/adaptive/fixed日志、rank的PFLW/libmap及控制/阶段日志。

### Case 2：冻结预测的留出验证与组件明细

```bash
python3 "$SRC/examples/indicators/validate_native_holdout.py" \
  --model "$ROOT/goal-results/7344" --collection "$ROOT/goal-results/7345" \
  --output "$OUT/validation"
```

入口实际运行于7347。保存每组计算/MPI/端到端误差、各组件及所有rank明细。
7352独立轻量参考原始结果位于 `goal-results/7352/minimal-reference-checks.json`，其中 `passed=false` 是原结果；
不得改为true。最终用户接受决定另见 `acceptance-decision.json`，不能通过运行此全计数case掩盖7352失败。

原训练命令保存在 `goal-pmpi-model.sbatch`（7344）；它调用 `native_model_workflow.py`，
仅用7342 P8/27/64×3、7291布局、7293链路及7332推进校准，生成模型/模板/预测/冻结证书。
采集和模型流水线的实际顺序是7342→7344冻结→7345新留出→7346直接预测对照→7347验证，
另有7352独立参考。此处不再运行训练。

### Case 3：均衡、弱扩展、源码位置及等待原因

```bash
python3 "$SRC/examples/indicators/native_bottleneck_workflow.py" --root "$ROOT" \
  --model-job 7344 --training-job 7342 --target-job 7345 --sampling-job 7284 \
  --output "$OUT/diagnosis"
PYTHONPATH="$DIAG/python" python3 "$DIAG/examples/indicators/calibrated_wait_workflow.py" \
  --model "$ROOT/goal-results/7344/model.json" --directory "$ROOT/goal-results/7342/P8/rep1" \
  --executable "$ROOT/goal-results/7344/bin/lulesh2.0" --output "$OUT/wait-diagnosis"
```

两入口实际运行于7347/diagnosis、7350；后者使用观测计算，不是新的独立预测。
阴性/阳性受控case的原数据为7284、7286，正确判断和定位已在7348统一工作流重新对照；
不能仅凭真实应用“生成了报告”判断检测器正确。

### Case 4：统一高层数据流与正确后端对照

```bash
python3 "$SRC/examples/indicators/acceptance_workflow.py" --root "$ROOT" \
  --model-job 7344 --training-job 7342 --target-job 7345 --validation-job 7347 \
  --sampling-job 7319 --output "$OUT/integrated"
```

入口实际运行于7348，30节点37边全部执行，13项门禁通过。
其中预测门禁对应7345全计数参考，7352的独立参考例外另行披露。
这些脚本实际调用可复用节点与分析函数；高层节点没有通过外部命令包裹整套分析。

## 最终决定的只读审计

工作区 `.cluster-check/goal-final-acceptance-audit.sbatch` 对应已运行7363。
其核心命令如下；`audit_accepted_cases.py` 与manifest已经上传到平台ROOT：

```bash
python3 "$ROOT/audit_accepted_cases.py" --root "$ROOT" \
  --manifest "$ROOT/accepted_case_manifest.json" --output "$OUT/acceptance-decision.json"
```

它校验冻结model/prediction SHA、训练/平台输入hash、采样与受控对照、30节点状态、
直接后端一致性、7352唯一严格5%例外与用户接受记录。它不重新拟合，也不修改任何原检查值。

## 原始证据与构建

| 证据 | 集群ROOT下路径 |
|---|---|
| 自适应完整采集与协议 | `goal-results/7319`，7321恢复日志、`goal-results/7331` |
| 控制负载、依赖真值 | `goal-results/7284`、`goal-results/7286`、`goal-results/7287` |
| PMPI边界修复及247项CTest | `goal-results/7340/tests.log`、`boundary-regression.json`；`goal-pmpi-wall-fix.sbatch` |
| 主训练与基线开销 | `goal-results/7342/P{8,27,64}/rep{1,2,3}` |
| 冻结模型、模板、预测、直接训练对照 | `goal-results/7344` |
| 新125数据、基线、符号二进制 | `goal-results/7345` |
| 留出检查/所有组件rank明细/真实诊断 | `goal-results/7347` |
| 统一工作流 | `goal-results/7348` |
| 冻结服务等待溯源 | `goal-results/7350` |
| 汇总、组件均值/最大值/关键rank | `goal-results/7351/pmpi-acceptance-summary.json` |
| 独立轻量参考全部三组、原始失败 | `goal-results/7352` |
| 最终只读决定审计 | `goal-results/7363` |
| main接口复核33项测试 | `goal-results/7376/tests.log` |
| 最终交付构建、248项CTest与真实数据只读重算 | `goal-results/7391`；`goal-delivery-verification.sbatch` |

源码、构建命令、二进制hash与依赖路径保存在每次提交脚本/协议/manifest中。
例如7340通过CMake配置本地已上传的googletest，使用 `deps-install` 的libunwind，
编译 `perflow_mpi_comm_sampler` 与 `perflow_tests` 后运行CTest；没有依赖集群连接GitHub。
Python分析后端主要使用标准库及平台符号工具；main旧绑定若要重编需pybind11和匹配的Python开发文件，
旧失败与成功构建记录见历史 [REPORT.md](REPORT.md)。

本地主证据和补充包已SHA校验，详见最终报告；7352原始JSON、日志、probe源码和冻结二进制在补充包中。
最终交付构建与只读重算使用 `goal-final-delivery-source-v1.tar.gz`；其后v2只更新交付文档/元数据，
代码与该受测快照逐文件hash核对相同。交付元数据见 `delivery-verification.json`。
主包排除了大事件CSV、模板和部分二进制，完整文件留在原集群路径，模型的 `training_inputs`、`platform_inputs`、
模板及二进制证书记录hash。补充包的 `inventory.json` 记录包含/排除文件和大小。
因此精简证据包用于审查，不是完整可离线重算的数据集；重算必须保留或取回以上原始文件。

需要取回文件时，在本地使用 `scp -i C:/Users/shuixirui/.ssh/id_rsa` 从集群下载并核对证书。
不要在集群直接访问GitHub，不要覆盖冻结数据。本轮未commit或push。
