# NPB-MPI 单节点采样

采用 LLNL/NPB 的 NPB 3.4 MPI 版本，源码提交为 `35cd0e4a895da7dea0316fac34b4da9ab5d7cba5`。从本地 Git 副本生成源码包，再传到集群的 `PerFlow/results/adaptive/npb/npb-mpi-source.tgz`：

```bash
git -C NPB archive --format=tar.gz -o ../npb-mpi-source.tgz 35cd0e4a895da7dea0316fac34b4da9ab5d7cba5 NPB3.4/NPB3.4-MPI LICENSE.md
```

在集群仓库根目录运行以下命令。需要已构建的 `build/adaptive-demo` 采样器和仓库根目录的 `sampling.env`。

```bash
cd /A/u/shuixr/PerFlow
build_job=$(sbatch --parsable -o results/adaptive/npb/build-%j.log examples/adaptive/build_npb.sbatch results/adaptive/npb/npb-mpi-source.tgz)
for app in cg bt ft mg lu; do
  sbatch --dependency="afterok:$build_job" --kill-on-invalid-dep=yes --nodelist=kp101 \
    -o "results/adaptive/npb/$app-%j.log" examples/adaptive/npb_trace.sbatch "$app" \
    "results/adaptive/npb/build-$build_job/NPB3.4/NPB3.4-MPI/bin"
done
```

每个作业独占一个节点，16 个 MPI rank 绑定 16 个物理核。CG 使用 B 类，BT 和 LU 使用 A 类，FT 和 MG 使用 C 类。四次运行依次为预热、无采样、固定 10000 Hz、自适应 10000 Hz 起步。应用时间取 NPB 输出的 `Time in seconds`，分辨率为 0.01 秒。各次均核对基准的数值验证与活动进程数。采样时段还可能包含 NPB 内部计时之外的初始化；报告沿用现有圆饼图按应用耗时校正的样本减少率。

NPB 默认策略为 `--policy fast2`。连续 2 个同阶段样本可降一级，观测到新阶段或熟悉阶段切换时使用 3 个样本的确认门槛。窗口仍为 16 个样本；稳定窗口数为 1，稳定和变化距离阈值为 0.55、0.75。允许的名义频率为 10000、5000、2500、1250、625 Hz。固定参考关闭调频和抖动，自适应保留原来的 ±10% 抖动。加 `--policy original` 可运行历史策略；`--policy fast` 可复现首轮 3 样本降频、62.5 Hz 下限的候选。完整运行后以同次基线和固定参考分别检验应用开销与全函数 TV。

结果保存在 `results/adaptive/npb/<程序>/<采集作业号>/`。下载 `sampling-pies.html` 可离线查看双饼、函数占比差异、应用开销和采样减少率。两个模式各自保存 16 份 PFLW、地址映射、统计日志和逐 rank 校验结果。样本捕获失败、丢弃或权重不一致会中止报告；已捕获但仅能恢复部分帧的样本保留在分母内，截断和展开报错数量随报告记录。
