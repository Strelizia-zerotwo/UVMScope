# UVMScope 0.3 · 权限交接研究中的低扰动采集

## 如何选

在无法容忍交接行为变化的主实验中不要启动 tracker。单独的诊断轮按需启用，优先用程序已有的边界，保留无追踪对照。现有 Tracer 保持兼容。新增两条路径都不会在执行区间内调用 CUDA 同步、回放、用户态后台消费或逐条文件写入，但开启驱动订阅仍会产生回调和锁开销。

参考 [Nsight Compute Profiling Guide](https://docs.nvidia.com/nsight-compute/ProfilingGuide/index.html) 的 Sets and Sections、Overhead 和 Replay。保留按需选指标、限定区间、单遍采集。避免为合并指标回放 kernel、恢复托管内存、清空缓存或序列化并发 kernel。NCU 的硬件计数器和这里的驱动软件计数器开销不同，本次没有运行 NCU。

### 复用失效队列

```cpp
#include <uvmscope/invalidations.hpp>

// CUDA 和 UVM VA space 建立后，在被测循环外构造一次
uvmscope::Invalidations inv(12);  // 4096 个槽位，可用 4095
inv.start();
// 原应用的一个完整阶段，包含其已有的多设备同步
unsigned n = inv.stop();
for (unsigned i = 0; i < n; ++i) {
    auto e = inv.at(i);
    // e.cpu_ns, e.address, e.bytes, e.retained_processor
}
// 可以在下一轮 start() 前用 inv.write(FILE*) 导出。
```

仅追踪 ReadDuplicateInvalidate。retained_processor 是保留有效拷贝的 UVM 处理器，未覆盖无副本写权限变更、一般迁移或完整服务时序。仅在已验证同步生成的 NVIDIA 550.54.14 路径中省去 FLUSH_EVENTS。参考 [uvm_tools.c](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/550.54.14/kernel-open/nvidia-uvm/uvm_tools.c#L1602)。不要把这项优化直接用于异步的迁移、Replay、远程映射。单线程控制，一个区间绑定当前进程同一 VA space；调用方确保已完成被测工作。下一次 start 会释放上一段的槽位，溢出直接报错并停止复用。导出使用现有 CSV v2，轻量导出不查询驱动版本，文件头为 unknown。没有有效同步点时不应为使用这个 API 强行插入额外同步。

### 只统计总量

```cpp
#include <uvmscope/counters.hpp>
uvmscope::Counters c; // 也可以仅选 uvmscope::counters::gpu
c.start();
// 在已有同步点结束
auto s = c.stop();
// s.gpu_fault_callbacks, s.cpu_faults, s.h2d_bytes, s.d2h_bytes
```

每次 start 清零，可选掩码为 counters::gpu、cpu、h2d、d2h 的按位组合。未订阅字段为 std::nullopt。使用 UVM_TOOLS_ENABLE_COUNTERS，按 VA space 汇总，不创建事件队列。GPU Fault 回调可以包含多条已合并实例，不与原始 Fault 行数等同。没有 GPU 间迁移字节或页面归属。不能由 0 H2D/D2H 推断无卡间迁移。

## 双 A100 实测

CUDA 12.4，驱动 550.54.14，物理卡 0 和 1。每个套件在同一进程内运行，先预热两轮，再按固定随机种子逐轮打乱模式，轮换首发设备，保留 off 和 repeat 两个无订阅对照。每轮每种模式均重新分配托管内存。独立运行之间不复用页面状态。serial 模拟原交替更新，实际没有观察到副本失效。race 将 256 个 4 KiB ReadMostly 页预取到两卡，用两张 GPU 的 system-scope CAS 争写每页首字，并用双方返回值及最终值验证。它测量第一次成功写入的 GPU，不能直接看到硬件写权限的完整交接。每轮 256 页均由同一张卡胜出，统计单位为轮。

主比较 focus96 共 96 个有效配对轮次。每轮以同轮 off 计算百分比开销，再取中位数。work 为原有发射和同步阶段，total 额外包含采集器建立、结束、销毁和文件导出，不含 CUDA 初始化、输入准备与事后校验。括号为相邻两轮组成一块、3000 次 bootstrap 的近似 95% 区间。没有独占保证。

| 争写模式 | work 中位耗时 μs | work 配对开销 % | total 配对开销 % | 首发卡先写成功 |
|---|---:|---:|---:|---:|
| off | 666.47 | 0 | 0 | 57/96 |
| repeat | 664.32 | 0.10 | 0.09 | 57/96 |
| basic 驱动计数器 | 733.91 | 9.31 | 22.10 | 57/96 |
| full 十一类 | 851.29 | 24.26 (21.01, 26.00) | 216.95 | 61/96 |
| replicas 复制与失效 | 691.04 | 2.35 | 145.90 | 58/96 |
| invalidate 原 Tracer 只订失效 | 693.29 | 2.53 (1.30, 3.49) | 142.11 | 54/96 |
| lean 专用失效队列 | 686.66 | 1.81 (0.98, 3.02) | 36.35 | 52/96 |

lean 和 invalidate 同样只订失效，分别用 1024 和 32768 个槽位。lean 省去了中途写文件和结束时的异步事件 flush，原 Tracer 也仅在结束时写事件。总开销差异包含队列大小、生命周期和导出实现。不能把 work 的差异单独归功于任何一项改动。full 和 lean 的信息覆盖不同。

lean 相对 off 的首发卡胜率差为 −5.21 个百分点，近似区间 [−11.46, +1.04]。现有样本尚不能排除有实际意义的行为变化。两个无订阅对照的首发卡胜率相同也不代表逐轮顺序相同。整个套件的 784 份事件日志含预热均通过完整性检查。serial 中 basic 的 work 开销为 0.72%，full 为 5.81%，不能外推到其他负载。

### 单独的队列复用验证

reuse96 与 repeat96 两组各 96 轮。每个进程都在循环外保持一个未订阅的已连接 tracker，只有 reuse 模式为其启用失效事件。reuse 的 total 覆盖启停与逐页读取校验，无文件输出，未包含一次性初始化。每轮检查 256 个页面的地址、大小和唯一性，交替检查 serial 区间为零，覆盖回绕。两次运行均通过。两次结束时观察到 GPU 额外显存占用，第一组末尾还有大幅耗时异常，以下仅作参考，不并入主比较。

| 数据 | 争写 work 开销 | 争写 total 开销 | 相对 off 的首发胜率差 |
|---|---:|---:|---:|
| reuse96 | 3.95% | 5.09% | +5.21 个百分点 |
| repeat96 | 3.68% | 4.82% | −4.17 个百分点 |

## 复现

每组用新的工作目录，选择两张支持 concurrent managed access 和系统级原子操作的空闲 GPU。工程路径中使用 CMake 的 UVMSCOPE_CUDA=ON，CUDA_ARCHITECTURES 配置为 80，Release 编译。运行中不需要加载 NCU。

```sh
cmake -S . -B build03 -DUVMSCOPE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=80 -DCMAKE_BUILD_TYPE=Release
cmake --build build03 -j2
mkdir trial
(cd trial && CUDA_VISIBLE_DEVICES=0,1 ../build03/disturbance 96 focus > runs.csv)
python3 -m uvmscope.disturbance trial trial.csv
```

将 focus 改成 reuse 可测复用版本，省略模式可复现首轮探索的订阅组合。分析器保留每轮的首发顺序，输出中 *_pct 是配对开销，*_lo 与 *_hi 是区间端点。真实数据和合成微基准只用于工具验证。
