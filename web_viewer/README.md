## PerFlow Call Tree Viewer

纯静态页面，用于可视化 `perflow_post_analysis --json` 等导出的数据：

- `calltree.json`：调用树（可逐层展开）与右侧节点详情
- `node_imbalance.json`（可选）：与 calltree 的 `node_id` 对应；用于详情栏「所有进程数据」柱状图，以及 calltree 工具栏中的**数据展示**切换（全局合并 / 单 rank 占比 / 全 rank 平均 / 自定义 rank 集合平均——后三种在同一棵合并树上按 per-rank 占比重算列表中的主指标）
- `scalability.json`（可选）：`perflow_post_analysis --scalability` 导出的多规模对比结果；用于页面底部的**可扩展性分析**面板（各规模每进程时间与并行效率、按损失排序的瓶颈调用路径）
- `model.json`（可选）：`perflow_post_analysis --model` 导出的性能模型；用于页面底部的**性能建模**面板（每个计算、通信组件的模型公式、拟合误差、外推可信度、各预测规模下的时间及区间；点击某一行查看该组件的实测点、模型曲线和预测区间）

### 使用方式

1) 生成 JSON：

```bash
mkdir -p path/to/json_output_directory
path/to/perflow_post_analysis --json path/to/json_output_directory
```

2) 用静态服务器打开（避免浏览器本地文件跨域限制）：

```bash
cd examples/web_viewer
python3 -m http.server 8000
```

如需可扩展性分析，对同一程序在不同进程数下各采样一次（每次一个输出目录），再执行：

```bash
path/to/perflow_post_analysis --scalability path/to/samples_P8 path/to/samples_P27 path/to/samples_P64 \
    --weak --json path/to/json_output_directory
```

`--weak` 表示每进程问题规模固定（默认），`--strong` 表示总问题规模固定；进程数由各目录中的 rank 文件数自动识别。

如需性能建模，同样对同一程序在不同进程数下各采样一次（至少 3 个规模，建议 5 个以上），再执行：

```bash
path/to/perflow_post_analysis --model path/to/samples_P8 path/to/samples_P27 path/to/samples_P64 \
    path/to/samples_P125 path/to/samples_P216 \
    --weak --predict 512,1000 --json path/to/json_output_directory
```

- 工具为调用树上每个计算组件（函数）和通信组件（某一调用上下文中的 MPI 调用）自动拟合每进程时间的模型
  `t(P) = c0 + c1 · P^i · log2(P)^j`，以及"先涨后趋于平台"的形式 `t(P) = c0 − c1 · P^i (i<0)`；指数由留一交叉验证选出，不需要人工指定。
- `--predict` 指定要外推的进程数（默认为最大实测规模的 2 倍和 4 倍）。每个预测都带一个区间，来自所有拟合得同样好的候选模型；
  区间很宽说明现有数据不足以确定增长规律，此时"可信度"为低。
- `--holdout N` 把最大的 N 个规模留出不参与拟合，用模型预测它们并与实测比较，用来检验模型在这个程序上是否可信。
- 同一命令也会导出 `scalability.json`。
- 各规模应在同一运行方式下采集（例如都跨节点、每节点负载分布一致）；如果某个规模跨越了运行方式的变化
  （单节点到多节点、内存带宽饱和等），单一公式无法描述，外推会失真。

- 同一命令还按进程间依赖把运行时间拆成"最慢进程的计算""等待较慢进程""不含等待的通信"三项分别建模
  （`model.json` 的 `dependency`），程序时间按"最慢进程的计算 + 不含等待的通信"预测。

通信量建模（可选，使用通信采样器 `libperflow_mpi_comm_sampler.so` 在三个以上进程规模下的输出）：

```bash
path/to/perflow_post_analysis --comm-model path/to/comm_P8 path/to/comm_P27 path/to/comm_P64 path/to/comm_P125 \
    --holdout 1 --predict 512,1000 --json path/to/json_output_directory
```

- 对每个通信调用上下文（通信函数 + 调用路径）、每个通信函数和全部通信，分别拟合**每进程调用次数**和**每进程字节数**随进程数的模型，
  输出报告和 `comm_model.json`（页面暂不显示该文件）。通信量由算法和区域划分决定，不受机器和其他进程影响，比时间规则得多。
- 报告同时给出实测的每进程时间和每次调用时间：如果时间涨得比通信量快，多出来的部分是等待或竞争，而不是通信量变大。
- `--call-sites` 把同一函数内的不同调用点分开建模；`--top N` 控制报告中列出的上下文个数。
- 调用次数是精确计数；字节数和时间在自适应采样下是估计值。
- 如果采集时记录了全部调用（`PERFLOW_COMM_ADAPTIVE=0 PERFLOW_COMM_INIT_PROB=1`，且没有丢弃记录），报告还会给出三部分，并写入 `comm_model.json` 的 `timing`：
  - 依赖：最慢进程的计算、等待较慢进程、不含等待的通信，以及最慢的是哪个进程；
  - 重叠：非阻塞请求未完成期间，进程有多少时间在计算、多少时间阻塞在 `MPI_Wait`/`MPI_Waitall`；
  - 通信量换算成时间：`不含等待的通信 = a · 调用次数 + b · 字节数`，用通信量模型外推。
  全量记录会拖慢大规模运行，这三部分的时间应当与时间中断采样的结果对照着看。

3) 浏览器打开 `http://<host>:8000/`，选择 `calltree.json` 与（可选）`node_imbalance.json`、`scalability.json`、`model.json` 后点击「渲染」，或使用「从 json_out 加载」（需将 JSON 放在 `json_out/` 下）。

### 说明

- 当前页面**不读取** `imbalance.json`。
- 均衡区为**两列**：左「单帧」、右「融合」。侧栏添加的图进左列；任意两个 subpanel 互相拖拽融合后，新图飞入**右列**，原有两块保留。
- 热点列表（hotspot）界面已暂时移除。
