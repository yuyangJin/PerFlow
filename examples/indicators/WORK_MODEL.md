# 工作量与依赖关系建模（实验功能）

此功能在 `modelling` 分支，入口为 `src/analysis/work_model.py`，仅依赖 Python 标准库。
它与原来直接拟合组件时间的 `--model` 分开，旧命令的行为没有改变。

## 数据与时间定义

通信采样器设置 `PERFLOW_COMM_WORK=1 PERFLOW_COMM_WORK_TRACE=1`，在 MPI 边界精确读取
主线程 Linux perf 计数器：instructions、cycles、cache-misses。需要可用的硬件计数权限。
不依赖 PAPI，不通过溢出信号采样；覆盖率低于 99%、其他 MPI 线程、无效请求轨迹会拒绝输入。
计数范围为 MPI_Init 后到 MPI_Finalize 前；MPI 外为计算，MPI 内包括通信和依赖等待，
采集器自身时间另列为 observer。这里只把 instructions 作为计算量代理，尚未统计 FLOPs，
通用 cache-misses 也不能直接解释成 DRAM 字节。

使用全量上下文记录：

```sh
mpirun --map-by core --bind-to core -n 8 \
  -x LD_PRELOAD=/path/libperflow_mpi_comm_sampler.so \
  -x PERFLOW_OUTPUT_DIR=/path/results/samples \
  -x PERFLOW_COMM_WORK=1 -x PERFLOW_COMM_WORK_TRACE=1 \
  -x PERFLOW_COMM_ADAPTIVE=0 -x PERFLOW_COMM_INIT_PROB=1 -x PERFLOW_COMM_CONTEXT=full \
  /path/lulesh2.0 -s 30 -i 300
```

请按平台要求加 MPI/UCX 环境设置。在 Slurm 独占节点先运行未加载采集器的同配置基线，
检查采集开销、各 rank 的 `.work.json` 与 `.work.events.csv`，再分析。

Linux 分组计数读取格式见 [perf_event_open 原始文档](https://man7.org/linux/man-pages/man2/perf_event_open.2.html)。

## 预测过程

1. **估算工作量**：本适配器使用 LULESH 三维网格边界类别推导消息邻居，并重现材料分区算法
   的元素数和加权重复次数。用训练数据校准这些工作描述到 instructions/cache 事件的系数。
2. **换算执行成本**：按应用调用路径分组，校准非负的指令、缓存事件及共享域占用单位成本。
   传输成本使用就绪后延迟样本估计延迟与字节成本。
3. **推导依赖**：计算 → 本地 MPI 调用；发送数据就绪与接收发布 → 消息完成；消息完成 →
   对应 Wait；集体通信依赖各进程到达。等待没有独立拟合的持续时间，整体时间来自 DAG 最长路径。

程序保留计算和 MPI 内时间的原定义，不把 MPI 等待重新归为计算，也不把通信只改成纯传输时间。
非阻塞计算/通信重叠通过图依赖表达，不能简单累加所有传输延迟。

```sh
python3 src/analysis/work_model.py train RUN/P1 RUN/P8 RUN/P27 RUN/P64 --output model.json
sha256sum model.json > frozen.sha256
python3 src/analysis/work_model.py predict --model model.json --processes 125 --output prediction.json
python3 src/analysis/work_model.py validate RUN/P125 --model prediction.json --output validation.json
```

`predict` 不接受目标数据目录，不读取目标时间或轨迹。`model.json.templates.json` 是训练模板，
需要与模型一起保留。`validate` 只负责比较已冻结的预测与留出数据，不能用于回填模型参数。
单进程没有邻居 MPI 调用，后继 MPI 上下文会吸收不同计算阶段，所以 P1 仅作计数参考；
多进程分段工作量与单位成本实际用 P8/P27/P64 校准。集体通信服务成本取最后参与者到达之后
的延迟，不取整个调用时长的分位数；后者仍可能包含等待，会在图中重复计费。
组件时间以剔除 observer 的采集分段作参考，整体以未加采集器的基线作参考；组件仍可能受采集
扰动，整体低开销不等于每个组件都没有扰动。

`replay RUN --output replay.json` 使用**实测计算时间**诊断依赖图，结果明确标记为非预测，
不能作为留出精度证明。

## 适用范围

当前是明确的 **LULESH 应用适配器**，尚不是通用自动源码工作量提取。假设 `-s 30 -i 300`、
默认 11 区域/balance=1/cost=1，与目标程序相同的 libc 随机数实现、同一可执行文件、单节点、
连续物理核绑定和 32 核共享域。改变参数、程序、平台或多节点需要重新校准并验证。

依赖图目前支持 WORLD 中的 Isend/Irecv、Wait/Waitall/Waitany、Allreduce/Reduce/Barrier；
不支持任意 communicator、通配接收、阻塞点对点、Test/持久请求等通用轨迹。
非空 peer 的立即空请求也会拒绝，避免丢失其完成依赖。
Reduce 使用全部到达的近似门控，没有表达非根进程提前返回。传输没有网络竞争/进度引擎模型；
这些限制会影响精度，不能无条件承诺 5%。验证结果另见本轮报告。
