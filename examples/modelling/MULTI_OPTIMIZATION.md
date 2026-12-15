# 多节点建模加速记录

在modelling分支优化LULESH四节点216rank、AMSS四节点256rank的建模入口。保留原训练数据、后端源码、训练规模、全部事件、全部成本样本及三轮预测，没有修改应用、采样器或计算/通信模型，也没有用目标实测重新拟合。

本文记录首轮多节点加速。后续AMSS三轮MPI累计进一步降至78.8秒，并按用户要求测试单轮、双轮和离线图，详见 [AMSS_PREDICTION_MODES.md](AMSS_PREDICTION_MODES.md)。用户随后选择默认单轮MPI，实测累计32.3秒；原三轮及legacy路线保留。

## 当前实测

全部编译、训练准备、建模、MPI仿真与检查通过Slurm执行，计时作业独占节点。原版使用上一轮7957/7958，优化版为7971/7969。单位为秒。

| 配置 | 环节 | 优化前 | 优化后 |
| --- | --- | ---: | ---: |
| LULESH多节点 | 输入处理与校验 | 81.646 | 1.287 |
| LULESH多节点 | 构建及保存 | 243.280 | 12.838 |
| LULESH多节点 | 完整模型就绪（累计） | 324.926 | **14.125** |
| LULESH多节点 | 完整预测及保存 | 61.053 | **15.771** |
| LULESH多节点 | 第一阶段累计 | 385.980 | **29.896** |
| AMSS多节点 | 输入处理与校验 | 66.139 | 1.760 |
| AMSS多节点 | 构建及保存 | 52.546 | 29.209 |
| AMSS多节点 | 完整模型就绪（累计） | 118.684 | **30.970** |
| AMSS多节点 | 完整预测及保存 | 120.098 | **87.349** |
| AMSS多节点 | 第一阶段累计 | 238.783 | **118.318** |

两种多节点模型均达到模型就绪小于一分钟。LULESH连同完整三轮预测也小于一分钟；AMSS仍需三轮真实在线MPI仿真，第一阶段累计尚未达到一分钟。新实测是单次记录，不是长期延迟保证。

LULESH优化版在kp105构建/预测；AMSS在kp101–104构建并执行256rank仿真。计时测试前已有调度器构建缓存，冷缓存首次编译会在模型构建段计时；没有把冷、热缓存耗时混为同一项保证。

## 提前准备与现场范围

两份准备目录分别为`training-archives/lulesh-multi.prepared`和`training-archives/amss-multi.prepared`，原压缩归档保留。Slurm7964/7965的准备耗时101.243/82.047秒，单独列为演示前原始数据准备。

准备仅解包、校验和无损解码原始JSON，不计算模板中位数、单位成本、模型或预测。LULESH保留1296份rank原始记录及11,644,560个事件；AMSS保留1536份及4,765,056个事件。原JSON和解码副本全部列入逐文件校验清单。

现场每次重新校验全部输入，重新构建全部模板及成本样本，再保存模型、运行完整预测。模型`inputs/`链接到已校验的准备目录，证书覆盖全部文件。若从原压缩包起算端到端耗时，必须把上述准备成本计入，不能把它隐藏为14/31秒完成从压缩包到全部结果。

## 减少的重复工作

Slurm7966原版分项结果：LULESH训练223.307秒，其中JSON读取154.653秒、阶段拆分7.503秒、中位数计算7.080秒，gzip9模型保存10.645秒。读取3895次，其中同一rank完整JSON被重复读取以取host和cpu。AMSS原版7967训练49.309秒，其中读取24.070秒，保存6.461秒。

- 提前解码原始记录，现场使用完整校验后的类型化副本。
- LULESH各rank的六组训练记录独立处理，在8个进程中重新验证拓扑、计算模板中位数及全部成本样本，随后按原run/rank顺序组装模型。原统计运算和样本顺序保留，避免进程间传输整份原始事件。
- AMSS保留原训练函数，仅避免重复读取已解码记录，并使用相同字段的直接事件签名。
- 模型仍使用pickle-v4和gzip容器，压缩级别由9改为0，兼容原读取器，保留全部内容。
- LULESH三轮预测继续使用原随机种子、全部阶段与原聚合逻辑，数字调度采用C++实现原静态图求解，保留节点编号、消息匹配、接收端推进机会及同时刻事件顺序，禁用浮点融合和快速浮点运算。
- AMSS仍串行执行原三轮MPI仿真。只优化事件副本的构造方式：原循环仅修改标量并替换完成请求列表，浅复制产生相同MPI输入，不减少调用、计算等待或采样轮次。

## 一致性与第二阶段

Slurm7973对LULESH进行全量检查：拟合参数、全部模板、全部联合成本样本均精确一致；输入绝对路径作为来源信息单独处理，逐文件SHA仍一致；**完整三轮预测JSON精确一致**。指标仍为compute4.330604376147625秒、MPI1.7782608088551346秒、program6.113280009426305秒。

Slurm7972对AMSS检查：模型参数、全部模板和联合成本样本精确一致，三轮共**768份rank仿真输入文件逐字节一致**，预测指令工作量一致。新仿真返回的通信时间是新测量，不声称它必须与旧运行数值相等；原整体预测18.242220秒，新测量18.420334秒。本轮不评价或调优目标精度。

Slurm7970的5项调度器检查通过，涵盖随机DAG的全部节点时间、成本改变后的接收端机会、空等待、已结束集合通信不能推进未来数据、非法成本和依赖环。比较的是全部节点开始/结束时间，未用误差容差替代相等。

第二阶段使用新模型与已有7962/7961目标记录做兼容性检查，分别为7974/7975；完整证书校验及数字报告生成成功。这是历史诊断，明确`fresh_prospective_validation=false`、`passed=false`，没有重新运行目标应用，也未重复生成未改变的完整Timeline。此前四种配置的全新独立运行见 [FOUR_CASE_CHECK.md](FOUR_CASE_CHECK.md)。

证据位于：

```text
results/modelling/lulesh-multi/model-7971/
results/modelling/amss-multi/model-7969/
results/modelling/checks/multi-equivalence-7973.json
results/modelling/checks/multi-equivalence-7972.json
results/modelling/checks/multi-profile-7966/profile.json
results/modelling/checks/multi-profile-7967/profile.json
multi-schedule-7970.err
```

原源码保存在`backends/`，`--legacy-multi`运行优化前的读取、压缩和调度实现。原归档、旧模型、旧结果和源码快照均保留；本次未commit/push。

## 复现命令

当前集群已经准备好两份数据，日常命令不变：

```bash
cd /A/u/shuixr/PerFlow
python3 examples/modelling/01_model.py --case lulesh-multi
python3 examples/modelling/01_model.py --case amss-multi
```

新环境在演示前准备一次：

```bash
sbatch examples/modelling/prepare_multi_training.sbatch \
  --archive training-archives/lulesh-multi.tar.gz \
  --output training-archives/lulesh-multi.prepared
sbatch examples/modelling/prepare_multi_training.sbatch \
  --archive training-archives/amss-multi.tar.gz \
  --output training-archives/amss-multi.prepared
```

输出目录必须不存在，保留同目录的`.prepared.sha256`侧文件。需要原实现时加`--legacy-multi`，默认改读原压缩归档。调度器检查：`sbatch examples/modelling/test_multi_schedule.sbatch`。完整新旧模型检查在Slurm中运行`check_multi_equivalence.py --reference ... --candidate ... --output ...`，仅在新预测生成后读取旧预测，不把旧结果作为建模输入。
