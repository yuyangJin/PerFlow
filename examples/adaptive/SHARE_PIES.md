# 固定与自适应采样的函数占比饼图

本地交付入口：工作区 `trace-viewer/sampling-share/index.html`。
默认展示函数阶段125Hz策略的LULESH，可切换AMSS及六种已测策略。
左右分别固定1000Hz和自适应，函数颜色在两侧及不同策略间保持一致。
主要8个/12个函数在两侧共同选取，其余以同一灰色“其他”组显示；也可展开全部函数。
点击切片、图例或函数行联动高亮；表格列出占比、变化百分点、对TV的贡献。
页面支持导入完整统计JSON，以及导出JSON、SVG和下载PNG。

TV为全函数加权占比分布的 `0.5 × Σ |自适应占比 - 固定占比|`。
每个加权样本归属栈上最内层可解析应用函数，所有rank合并后归一化；父子函数不会重复计数。
例如60%/40%变为55%/45%，TV=5%；除以二避免把同一份额的一增一减算两遍。
TV反映整体分布差异，时间顺序与周期结构需结合Timeline判断。
“其他”内的相反变化可能抵消，完整TV始终在合并之前计算。

## 重新统计已有数据

在adaptive仓库根目录执行，统计通过Slurm，不启动应用或采样器：

```bash
sbatch --nodelist=kp101 examples/adaptive/share_comparison.sbatch \
  /path/to/new-share-output
```

`build_share_comparison.py`内列出六种策略的12组真实单节点8rank数据。
默认复用当前集群的 `results/adaptive/comparison` 和 `/A/u/shuixr/sampler-revision`；
其他部署可直接在Slurm内传 `--repository`、`--revision-root`。
脚本读取全部PFLW、libmap及采样权重，通过批量符号解析生成全函数占比，
核验应用二进制哈希、输入运行前后哈希、各侧占比总和100%，并与已有分析TV逐项核对。
产物包含 `shares.json`、`shares-data.js`、HTML/CSS/JS和 `verification.json`。
后五版的分布来自诊断trace；开销单独引用普通production采集，两者不是同一次测量。

本轮统计作业8296通过，12组TV均与原记录一致，所有输入未改变。
8295首次因旧runs.json多一层runs封装而停止；原始错误 `KeyError: 'timer-adaptive'` 和失败目录保留，
补充格式兼容后通过，没有新增应用运行。

## 独立图片

在有Matplotlib的可视化机器上，使用已经统计好的JSON渲染PNG和SVG：

```bash
python3 examples/adaptive/render_share_figures.py \
  --data /path/to/share-output/shares.json \
  --output /path/to/share-output/figures
```

此步骤仅渲染既有统计数据，不读取trace、不运行性能分析或应用。
默认每个案例生成主要8个函数＋其他的双饼图，共12份PNG和12份SVG。
`--top 12`增加显示函数，`--replace`允许替换先前生成的图片。
Matplotlib无需成为离线网页的运行依赖。

本轮本地浏览器检查覆盖12个案例的100%饼图总和、两侧同色、选择联动、全部函数表、
JSON导入、SVG导出、PNG链接和430px手机布局，无JavaScript异常。
默认125Hz版完整TV：LULESH2.0273%，AMSS1.2095%；原始数据、模型与采样策略未修改。
