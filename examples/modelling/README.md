# 建模工具：两个独立演示脚本

本入口属于 **modelling 分支**，与 adaptive 采样演示分开。本地 `repo/PerFlow` 和集群 `/A/u/shuixr/PerFlow` 已切换到 modelling，日常验收直接使用该目录。adaptive 已以 `99e37c1` 提交并推送；本次建模改动仍待验收，未提交。

用户日常只运行两个脚本：

1. `01_model.py`：读取已归档的原始训练数据，校验、构建模型、预测目标配置，保存模型、完整预测、计时和校验清单。
2. `02_validate.py`：验证第一步的模型/预测及训练输入，随后运行新的目标程序，生成独立验证报告和可视化。

两者登录侧只提交/跟随 Slurm，所有数据解包、训练、预测、数值应用、导出及检查在计算节点执行。计时和目标验证均独占节点；MPI 绑物理核，每 rank 单核，不超额运行。

四种配置已全部完成新的建模、三组新目标验证及报告/浏览器检查，记录见 [FOUR_CASE_CHECK.md](FOUR_CASE_CHECK.md)。后续加速后，四种模型的最新就绪记录均小于一分钟；LULESH多节点约14秒，AMSS多节点约7秒，优化记录见 [MULTI_OPTIMIZATION.md](MULTI_OPTIMIZATION.md)及下方模式对比。精度和参考质量单独记录，不能把脚本跑通当成指标全部通过。

四种标准入口当前均默认一轮完整预测，之前的加速优化继续启用；真实运行及轮数核对见 [SINGLE_ROUND_DEFAULTS.md](SINGLE_ROUND_DEFAULTS.md)。AMSS多节点用在线MPI，其余三种保持离线依赖图；统一参数为`--draws`，旧`--amss-draws`别名保留。通信精度仍单独验收，不能因更快宣称精度通过。

## 已提前准备的训练归档

`training-archives/` 位于仓库目录内，用于存放大数据文件；校验清单 `training_manifest.json` 随演示源代码保存。每份 `.tar.gz` 有对应 `.sha256` 和内部逐文件 manifest，包含训练原始记录、平台校准、同版本应用/观察器的运行资产。它们不包含目标实测或预训练模型/预测结果。后端源代码在 `backends/`，版本出处与逐文件 SHA256 在其 `PROVENANCE.json` 中。

| case | 训练输入 | 默认目标 | 预测范围 |
| --- | --- | --- | --- |
| `amss-single` | 8 rank / 全局32³，12与24步 | 8 rank / 48步 | 固定布局，步数外推 |
| `lulesh-single` | 单节点8／27／64 rank，各三组，局部30³、300步 | 单节点125 rank / 300步 | 进程数外推，固定局部问题规模 |
| `lulesh-multi` | 四节点216 rank，60与120步，各三组，局部20³ | 四节点216 rank / 300步 | 已知布局，步数外推 |
| `amss-multi` | 四节点256 rank，10与15步，各三组，全局128³ | 四节点256 rank / 20步 | 短程工作量＋在线MPI仿真 |

AMSS多节点第一步需要目标布局的四节点资源，执行合成MPI调用，不运行目标数值演化。该路线不是纯离线预测；全部仿真耗时计入第一步。未自动将多节点模型解释为未见进程数外推。

训练数据准备工具为 `prepare_training.py/.sbatch`，仅在演示前使用，不是第三个现场步骤。当前四份归档已生成。重新准备时使用一个新目录，不能覆盖原归档：

```bash
cd /A/u/shuixr/PerFlow
sbatch examples/modelling/prepare_training.sbatch \
  --platform /A/u/shuixr/perflow-platform-20261213 --output /new/training-archives
```

归档资产针对当前ARM64/Open MPI平台；新平台需要安装依赖、重新构建应用/观察器及重新校准，不能直接复用这里的性能结论。

LULESH单节点还支持提前无损解码原始事件，避免每次现场演示重新解包并解析CSV。当前集群已经准备好，第一步会自动使用：

```bash
# 仅在演示前准备一次；只解码原始数据，不拟合模型，不运行应用。
sbatch examples/modelling/prepare_native_training.sbatch \
  --archive training-archives/lulesh-single.tar.gz \
  --output training-archives/lulesh-single.prepared
```

准备目录保留原始CSV、计数、上下文及运行资产，额外保存所有事件的已解码副本；两份数据都有逐文件校验。现场重新校验全部文件并构建模型，不读取已拟合模型或既有预测。这次准备耗时约69秒，属于提前训练数据准备，未计入现场建模；如果要计算从压缩包开始的总时间，应把该成本一并列出。

两个多节点case同样支持提前无损解码原始JSON，当前集群已准备好`CASE.prepared`，第一步自动使用。准备命令和101/82秒的一次性准备成本见 [MULTI_OPTIMIZATION.md](MULTI_OPTIMIZATION.md)。`--legacy-multi`保留优化前读取、压缩和三轮调度路线，并默认使用原压缩归档；原有训练数据和全部事件保留。

## 第一步：重新建模与预测

当前集群已配置 `modelling.env` 的依赖路径。新检出可参考 `modelling.env.example`。

```bash
cd /A/u/shuixr/PerFlow

# 任选一种，默认从仓库的 training-archives/ 读取。
python3 examples/modelling/01_model.py --case amss-single --nodelist kp101
python3 examples/modelling/01_model.py --case lulesh-single --nodelist kp105
python3 examples/modelling/01_model.py --case lulesh-multi --nodelist kp106
python3 examples/modelling/01_model.py --case amss-multi --nodelist 'kp[101-104]'
```

`--training /path/to/CASE.tar.gz` 可指定另一份同case归档，必须保留同目录的 `CASE.sha256`；已准备的原始数据目录也可作为输入。`--workers 8` 控制训练处理或独立推演轮次的并行度。标准入口均默认`--draws 1`，显式多轮时按原随机种子顺序选择样本，全部训练数据和每轮事件保留。`--target-steps` 可改变固定布局模型的预测步数；只有 `lulesh-single` 支持 `--target-processes`，且必须为立方数、不是训练规模，并有归档中的CPU/NUMA布局校准；该模型的步数仍固定300。`--detach` 只提交，默认跟随日志。

LULESH单节点默认启用精确加速：各训练运行独立处理后按原顺序汇总，拟合的算术及候选顺序不变；依赖图采用C++紧凑实现，保留消息匹配、MPI推进和同一时刻事件的处理顺序。事件模板改存二进制，保留全部字段。第一次需要计算节点上的`g++`；编译缓存位于`build/modelling-native/`，冷编译成本会计入构建时间。

`--legacy-native` 可运行保留的原LULESH单节点实现，并默认读取原压缩归档；原后端源码未修改。优化对比、完整一致性检查和实际耗时见 [OPTIMIZATION.md](OPTIMIZATION.md)。

输出位于 `results/modelling/CASE/model-JOB_ID/`，终端会直接打印 `MODEL_DIRECTORY=...` 和第二步命令。目录包含：

```text
inputs/                 # 已校验的训练、校准与运行资产；提前准备模式下链接到准备目录
model.json 或 model.pkl.gz
model.json.templates.*  # LULESH单节点的完整事件模板（优化版为pickle-v4）
prediction.json         # 全部既定轮次的预测
prediction-summary.json # 计算/MPI/整体和逐rank预测
timing.json
source-snapshot/        # 本次建模/预测的源码快照
freeze.json             # 结果、训练和算法的校验记录
```

计时明确列出归档校验/解包、原始文件检查、模型构建及写出、完整预测及写出。`model_ready_s` 从第一步worker入口计到完整模型保存，包含归档处理；`first_prediction_ready_s` 还包括全部预测轮次。不会仅展示模型拟合内部耗时来声称整体一分钟达标。大型归档处理可能明显超过一分钟，应按实际记录验收。

## 第二步：独立验证、报告和可视化

把第一步打印的模型目录传给第二步：

```bash
python3 examples/modelling/02_validate.py \
  --model /A/u/shuixr/PerFlow/results/modelling/amss-single/model-JOB_ID \
  --nodelist kp101
```

资源由冻结配置自动决定：单节点模型请求其目标进程数，多节点请求四节点216/256进程。验证节点、rank布局、MPI配置应与训练/校准一致。默认三次新目标运行，每次先无采集基线再独立轻量参考；第一组再记录完整事件诊断，供Timeline使用。原应用不修改，不用功能一的自适应trace估计精度。

计算/MPI误差采用独立参考的rank均值，整体误差采用无采集程序自身区间；参考扰动另判定，阈值为绝对5%。单节点精度阈值5%，多节点10%；每次结果全部保留。程序执行成功与精度通过分别显示，数值失败不会被隐藏或自动反复调参。

输出 `results/modelling/CASE/validate-JOB_ID/`：

- `report.html`：离线交互报告，包含各次精度/参考扰动、计时及所有rank误差，可切换重复、指标和单位。
- `report.json`：完整结构化结果。
- `prospective.json`：目标开始于本次预测冻结之后的记录。
- `repN/{baseline,reference,trace}/`：真实命令、计时、原始日志及rank数据，trace仅第一组。
- `viewer/model-timeline.html`：AMSS单节点、LULESH多节点可导出实测/预测Timeline，显示rank0–7。其他两种后端目前输出全部rank的数字可视化报告，未生成逐事件Timeline；不会伪造不存在的传输区间。

Timeline中的实测仍是剔除观察器后的累计分段重建；跨主机起点各自归零。预测侧显示一个固定种子的完整轨迹，正式预测指标仍是原完整集合，不能把均值拼成执行轨迹。导出单独计时，未并入第一步模型构建。

`--no-timeline` 可跳过额外轨迹导出，仍生成数字可视化报告。`--repetitions` 改变验证重复数，默认3；改变后报告会记录实际次数。`--existing-target /path/to/target` 仅用于开发/历史重算，会明确标记非新事前验收，`passed` 不会置true。

## 查看结果

将验证目录下载到本地后，双击 `report.html`；有 `viewer/` 时，可打开其中 `model-timeline.html`，保留整个目录。无需联网或安装前端依赖。集群日志在 `results/modelling/logs/`。

现有各case的精度结论、成功/失败和本轮检查范围见 `VALIDATION.md`。原已接受模型和旧实验数据不覆盖；训练归档大文件和生成结果不自动提交Git。集群主目录的 `training-archives/` 和 `results/modelling/` 链接到原建模工作目录的数据，保留历史绝对路径及正在执行的作业；原工作目录仅保留作备份，不再占用 modelling 分支。
