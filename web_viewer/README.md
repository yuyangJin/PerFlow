## PerFlow Call Tree Viewer

入口保持为 [index.html](index.html)。在原调用树、节点详情、进程占比、均衡图拖拽融合、
可扩展性调用树和函数趋势基础上，新增「硬件性能分析」面板。
可按原方式加载调用树文件，也可单独导入脚本输出的 `bottlenecks.json`，一次载入该次分析。
脚本导出的 `report.html` 内嵌原页面、样式、脚本与本次数据，可直接离线打开。
构建、采集、校准及分析复现见 [examples/analysis/README.md](../examples/analysis/README.md)。

硬件面板支持应用/规模选择、IPC/MPKI/指令数/周期数/计算成本等指标切换、逐 rank 图表、
覆盖率、诊断判据和 CSV 导出。点击硬件柱或表格 rank，与上方调用树的单进程占比联动。
选择调用树节点时，硬件面板明确说明数据覆盖进程计算区间，不将进程指标当成逐函数计数。
缺少 PMU 记录的 trace 仍可完整使用原有功能，硬件面板只显示缺失说明。
单独加载调用树与硬件报告时会核对调用路径、节点和样本计数，避免串用不同 trace。

纯静态页面，用于可视化 `perflow_post_analysis --json` 等导出的数据：

- `calltree.json`：调用树（可逐层展开）与右侧节点详情
- `node_imbalance.json`（可选）：与 calltree 的 `node_id` 对应；用于详情栏「所有进程数据」柱状图，以及 calltree 工具栏中的**数据展示**切换（全局合并 / 单 rank 占比 / 全 rank 平均 / 自定义 rank 集合平均——后三种在同一棵合并树上按 per-rank 占比重算列表中的主指标）
- `scalability.json`（可选）：`perflow_post_analysis --scalability` 导出的多规模对比结果；用于页面底部的**可扩展性分析**面板（各规模每进程时间与并行效率、按损失排序的瓶颈调用路径）

### 使用方式

1) 生成 JSON：

```bash
mkdir -p path/to/json_output_directory
path/to/perflow_post_analysis --json path/to/json_output_directory
```

2) 用静态服务器打开（避免浏览器本地文件跨域限制）：

```bash
cd web_viewer
python3 -m http.server 8000
```

如需可扩展性分析，对同一程序在不同进程数下各采样一次（每次一个输出目录），再执行：

```bash
path/to/perflow_post_analysis --scalability path/to/samples_P8 path/to/samples_P27 path/to/samples_P64 \
    --weak --json path/to/json_output_directory
```

`--weak` 表示每进程问题规模固定（默认），`--strong` 表示总问题规模固定；进程数由各目录中的 rank 文件数自动识别。

3) 浏览器打开 `http://<host>:8000/`，选择 `calltree.json` 与（可选）`node_imbalance.json`、`scalability.json` 后点击「渲染」，或使用「从 json_out 加载」（需将 JSON 放在 `json_out/` 下）。

### 说明

- 当前页面**不读取** `imbalance.json`。
- 均衡区为**两列**：左「单帧」、右「融合」。侧栏添加的图进左列；任意两个 subpanel 互相拖拽融合后，新图飞入**右列**，原有两块保留。
- 热点列表（hotspot）界面已暂时移除。

## 强、弱扩展并列展示

完整报告允许同一个应用各有一份 strong 和 weak 系列。应用选择只列五个独立应用，
“扩展方式”分别选择两组数据；硬件面板与可扩展性面板的选择同步。
可扩展性对照表显示工作量约束与各自最大规模效率，基线表列出实际总工作量和每进程工作量，
曲线对比当前模式的无采样实测时间与理想时间。不同实验的基准输入可能不同，效率分别计算。
旧的单模式报告和裸 trace 仍能正常导入。复现入口见 `examples/analysis/03_scaling_report.py`。
