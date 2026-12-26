# UVMScope CSV v2

0.2 的采集器使用 CSV v2，驱动队列 ABI 仍为 V2。首行末尾为十进制订阅掩码，位号取自对应的驱动事件 ID。未订阅的类别不在 counts 中，已订阅但未观察到的类别为 0。对象级计数稀疏，结合 integrity.subscriptions 判读。旧版来源的订阅范围未知。

```text
uvmscope,2,v2,driver,capacity,poll_us,event_mask
cpu_fault,cpu,address,access_type,pid,thread_id,pc
fatal_fault,cpu,address,processor,access_type,fault_type,reason
thrashing,cpu,address,size,processors
throttle_start,cpu,address,processor
throttle_end,cpu,address,processor
map_remote,cpu,address,size,src,dst,cause,gpu_time
```

- 新增事件 ID 依次为 1、6、10、11、12、13。旧事件 ID 为 migration 2、fault 3、replay 4、duplicate 7、invalidate 8。未变更的行沿用下节格式。掩码不包含未支持的事件。CPU PC 为 0x 地址。CPU 致命事件的 GPU fault_type 留空，致命故障可能使程序来不及写出记录。
- thrashing 的 processors 以 | 分隔，由驱动报告。限流按原始队列顺序与精确 (processor,address) 配对。重复开始、孤立结束、逆序和未关闭的记录均报告异常，不对这些记录计算时长。只有同时订阅两端才能配对。丢失或不完整的 v2 文件不提供时长。CPU 纳秒区间不能直接累加成应用停顿。
- map_remote 的 src 是建立映射的处理器，dst 是驻留方，方向与迁移矩阵分开。cause 1–5 分别为一致性、抖动、策略、内存不足、驱逐。GPU 时间戳 0 可能表示不可用。映射和抖动字节累计事件覆盖范围，含重复范围，不能视为实际远程流量。
- behavior_equivalence 固定标记 unverified。无追踪对照不记录页事件，不能用两个诊断样本确认无追踪下的权限变更顺序。Replay 可能被广播，counts.replay 包含原始记录，需检查 replay_only_keys。

## 兼容 CSV v1

UTF-8，每行一种记录。CPU 和 GPU 时间戳均保留原始整数，地址以 0x 开头，其余数值为十进制。历史记录没有的字段留空。示例见 [demo.csv](../examples/demo.csv)。

```text
uvmscope,1,v2,driver,capacity,poll_us
processor,index,uuid_hex
fault,cpu,address,gpu_time,batch,gpu,client_type,fault_type,access_type,gpc_or_channel,client_id
replay,cpu,gpu_time,batch,gpu,client_type
migration,cpu,address,size,src,dst,cause,gpu_time,gpu_end
duplicate,cpu,address,size,processor_ids_joined_by_pipe
invalidate,cpu,address,size,resident
checkpoint,label,cumulative_dropped
drop,event_type_id,cumulative_dropped_for_id
checkpoint,stop,cumulative_dropped
end,event_count,cumulative_dropped
```

首行为版本记录。processor 可省略。五种事件交错出现，end 只计这些事件。普通 checkpoint 可重复，窗口按其出现次序区分，标签不可含引号、逗号、换行或 NUL。正常 stop 先 flush、关闭订阅并消费余项，然后写非零 drop 行、最终 checkpoint 和 end。普通 checkpoint 发现丢失会抛异常并中止，此时可能只有累计丢失数。

- closed 表示计数吻合且未报告丢失。该检查不能发现任意内容损坏，不能证明驱动覆盖了所有硬件行为。
- loss 表示已知丢失。incomplete 表示缺结束行或旧日志尾部未检查。累计数不跨 checkpoint 求和。
- imported 取代 v2 表示旧数据转换，队列参数填 0 表示未知，不补 end。单卡小写 fault 的地址和八列 F 用裸十六进制，九列 F 用十进制。迁移与副本行沿用 0x。不能从没有 Fault 行的旧记录区分未订阅与零事件。

## 用什么做关联

- 批次键为 (gpu, batch, client_type)，缺失 client_type 单列。默认单次采集内编号不回绕。跨窗口键和缺失、多条 Replay 均单独计数。client_type 为 1 时 gpc_or_channel 是 GPC 编号，为 2 时对应 channel 字段。client_id 取决于架构。不能以此指认 SM。
- 重复页记录比例为 1 − 不同的 (批次键, 虚拟页) 数量 / Fault 条数。它统计同批次同页的额外记录，不表示请求冗余或可消除开销。页大小默认 4096 字节，仅用于分析分箱。
- 处理器 0 为 CPU，其余为 UVM 处理器索引。矩阵按迁移记录累计字节。地址范围为左闭右开。副本快照显示处理器集合，失效记录中的 resident 是保留有效拷贝的目标。两次快照间的权限变化和恢复原因未知。
- 时间线使用 CPU 时间戳相对全局最早事件的偏移，按已检查驱动的纳秒口径显示。Fault 表示 CPU 开始处理，Migration 和 Replay 使用入队时刻。GPU 侧分别为写入故障缓冲、复制起止和回放完成。不同 GPU 之间以及 CPU 与 GPU 之间均未校准。按 CPU 时间稳定排序不会补齐因果关系。
- checkpoint 只标注读取窗口，末尾未检查的事件位于尾部窗口。异步事件可能晚到。不能凭先后关系判定某条 Migration 属于哪个 Fault。
