# 用旧 A100 数据验证对象归属

这里重放已有记录，未运行新的 GPU 任务。以下命令从 UVMScope 目录执行，原始数据仅保留在本地父项目。独立源码包可直接运行合成示例。

## 大图 PPR

两次独立采集分别对应原配置和对 ppr_next、ppr_ranks 两个输出数组取消 ReadMostly。每次从同次运行的日志读取七个数组的基址和有效长度，保留 16 轮 pull 和 copy 的 32 个窗口。

```sh
python -m uvmscope objects ../hol/large/ppr.evt ../hol/large/ppr-trace.log --exclude '/(init|verify)$'
python -m uvmscope objects ../hol/large/opt-big.evt ../hol/large/opt-big.log --exclude '/(init|verify)$'
```

| 观测量 | 原配置 | 两数组取消 |
|---|---:|---:|
| 迁移字节，含未归属部分 | 816,320,512 | 816,320,512 |
| 全部 GPU fault 记录 | 1,642,791 | 904,461 |
| fault_type 3 记录 | 1,598,005 | 847,299 |
| ppr_next 的 type 3 | 571,016 | 0 |
| ppr_ranks 的 type 3 | 87,753 | 0 |
| 两个输出数组的迁移字节合计 | 0 | 0 |
| 未落入有效数组区间的迁移字节 | 4,196 | 4,196 |

550.54.14 中 type 3 是 UvmFaultTypeWrite。它和 access_type 为 Write 的请求含义不同。两数组共减少 658,769 条，其他数组的计数也有变化。即使迁移字节完全相同，仍值得对照具体数组的写保护行为。这重现了此前 HOL 实验的诊断。两份旧日志各有 34 个检查点，报告丢失数为 0，无独立结束标记。事件数不能换算成节省的时间。

另外逐行读取原始 F 的第 5 列和第 7 列，按目标数组区间计数，并直接累加 migration 的第 4 列。与对象分析器的两组 type 3 总数、目标数组计数和迁移字节一致。

## BFS

```sh
python -m uvmscope report ../hol/phase/bfs.evt --log ../hol/phase/bfs-trace.log -o bfs.html
python -m uvmscope objects ../hol/phase/bfs.evt ../hol/phase/bfs-trace.log
```

包含初始化及校验的 20 个窗口里共 27,920 条事件。20,589 条 Fault 中有 20,426 条落在 bfs_levels。按 4 KiB 统计为 272 个不同 Fault 页，175 个批次键均各有一条 Replay。批内重复页记录 17,334 条。无法由此确定单个 warp 被迫等待的时长。

## 已执行的验证

- 使用 Linux GCC 13.3、NVIDIA 550.54.14 官方头文件通过 CTest。合成队列从槽 6 跨到槽 2，覆盖五类事件，检查二次消费为空。Python 读取其输出为 closed。
- 7 项 Python 测试覆盖历史格式、地址进制、64 位时间戳、跨页查询、异常输入、丢失与截断、批次、对象边界和报告转义。
- single/v2/uvm.csv、rmstudy/probe.csv、hol/phase/bfs.evt 和 hol/phase/mis.evt 转换前后，除格式来源等元数据外，summary 全部一致。最初的仅迁移与副本格式使用合成样例测试。
- 在 Edge 无头浏览器检查 BFS 报告，验证热点页、批次和读取窗口切换。
