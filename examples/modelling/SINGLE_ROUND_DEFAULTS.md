# 四种配置统一单轮预测

按用户要求，标准入口四种case均默认`--draws 1`，此前全部加速优化继续默认启用，已同步到集群modelling分支。单轮指完成一次整个目标配置的预测，不减少目标步数、训练数据或每轮事件。

| 配置 | 预测方法 | 原入口轮数 | 当前默认 |
| --- | --- | ---: | ---: |
| LULESH单节点 | 离线指令工作量与MPI依赖图 | 固定1 | 1 |
| LULESH多节点 | 离线依赖图与成本样本 | 3 | 1 |
| AMSS单节点 | 离线联合成本样本与MPI依赖图 | 32 | 1 |
| AMSS多节点 | 在线合成计算及真实MPI通信 | 1 | 1 |

四种统一的是预测轮数，保持原来的预测方法。第二个脚本的独立验证仍默认三组基线/参考，与预测轮数分别记录。

## 仍启用的加速

- LULESH单节点：原始数据提前无损解码、并行处理训练运行、跳过无用循环扫描、二进制完整模板、相同算术的成本计算与C++依赖图求解。
- LULESH多节点：原始JSON提前无损解码、按rank并行训练、gzip0模型保存、拓扑复用和C++数字调度。
- AMSS单节点：暂停事件处理的循环扫描、复用事件存储、保留原后端的样本选择与聚合；一轮使用一个worker，避免启动无用进程。模型的ensemble及运行配置都记录实际一轮。
- AMSS多节点：按rank并行训练、二进制原始输入、gzip0、并行生成每rank仿真输入，保留一套256rank独立MPI进程和完整执行序列。

## 实际检查

四种都使用未显式传轮数的普通命令，从原始训练数据重新构建并完成预测。以下是Slurm独占节点单次记录，单位为秒，输入准备成本沿用前文单独记录的原始数据准备；不代表稳定耗时保证。

| 配置 | 作业 | 模型就绪 | 完整预测 | 累计 |
| --- | ---: | ---: | ---: | ---: |
| LULESH单节点 | 8105 | 31.489 | 54.900 | 86.389 |
| LULESH多节点 | 8106 | 14.796 | 11.913 | 26.710 |
| AMSS单节点 | 8104 | 3.503 | 2.253 | 5.756 |
| AMSS多节点 | 8107 | 8.123 | 25.526 | 33.649 |

四种建模仍均小于一分钟；LULESH单节点的完整模型加预测累计仍超过一分钟，它原先就是单轮，统一轮数不会再使该部分降为原来的三分之一。

Slurm8112通过`check_single_round.py`完成冻结证书及实际轮数检查：AMSS单节点模型/预测ensemble均1，且完整预测与未修改后端直接计算的一轮精确一致；LULESH单节点一条固定轨迹和C++求解记录存在；LULESH多节点预测列表只有1轮、3个编译阶段、并行训练/gzip0启用；AMSS多节点只有1轮结果和1次MPI启动。不是仅修改界面标签。

轮数减少后，单轮预测不等同于之前32轮/3轮均值，不能把旧多轮精度结论直接用于新单轮。当前四种检查没有重新运行目标数值程序，不是四组新的独立精度验收；原有精度超差记录保留。

## 命令

```bash
cd /A/u/shuixr/PerFlow
python3 examples/modelling/01_model.py --case lulesh-single
python3 examples/modelling/01_model.py --case lulesh-multi
python3 examples/modelling/01_model.py --case amss-single
python3 examples/modelling/01_model.py --case amss-multi
```

标准入口均等效于加`--draws 1`。需要时，AMSS单/多节点及LULESH多节点可显式`--draws 2/3`；AMSS单节点可`--draws 32`复现原轮数。原`--amss-draws`作为`--draws`别名继续支持。LULESH单节点维持其固定单轨迹，拒绝虚构多轮重复。

可选AMSS多节点离线入口也默认一轮；本轮没有额外计时离线单轮，之前离线三轮结果用`--amss-predictor offline --draws 3`复现。`--legacy-multi`显式选择原始三轮路线；`--legacy-native`保留LULESH原固定单轮实现。原后端源码、旧模型和结果未修改，未commit/push。

证据：`results/modelling/checks/four-single-defaults.json`、`four-single-8112.out`及上述四个`model-JOB_ID`目录。
