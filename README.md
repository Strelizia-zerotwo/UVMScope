# UVMScope · 0.4 研究原型

用 NVIDIA UVM Tools V2 采集本进程事件，用 Python 离线检查批次、迁移方向、地址范围和数组。当前最有用的问题是“哪些数组有大量写保护 fault，迁移量是否随之变化”。[案例和复核结果](docs/cases.md) 给出真实记录的分析方法。

## 命令行采集

Linux CUDA 单进程托管内存程序可直接运行。需要 CUDA Toolkit、CUPTI、对应驱动的头文件和 UVM Tools 设备访问权限。[限制与验证结果](docs/launcher.md)

```sh
cmake -S . -B build04 -DUVMSCOPE_LAUNCHER=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build04 -j2
./build04/uvmscope ./app
./build04/uvmscope --set full --queue-log2 19 -o run.trace ./app
./build04/uvmscope summary run.trace
./build04/uvmscope report run.trace -o run.html
```

默认只追踪 ReadMostly 副本失效。要分析 GPU 缺页及 Replay 请指定 --set fault。未验证原应用行为等价性。

## 低扰动采集

[使用示例、双 A100 测量和边界](docs/low-overhead.md)。优先用程序原本的同步点，不增加同步、回放或后台消费者。完全禁止改变程序时序的运行应关闭采集。现有 Tracer 的默认订阅保持不变。

- 想知道哪个处理器在 ReadMostly 副本失效后保留有效页，用 `uvmscope::Invalidations`。支持复用队列、内存读取和计算完成后可选的 CSV 导出。
- 需要整个进程的缺页回调数、CPU/GPU 间迁移字节总量，用 `uvmscope::Counters`。
- 需要详细批次、迁移原因或时序时再用 `uvmscope::Tracer`。这些模式的可观测内容不同。

## 六类新增事件与测量约束

**严格要求保持权限交接行为的运行请关闭追踪。** UVM Tools 订阅本身会改变驱动工作量，零丢失、正确的计算结果和相近的运行时间均不能证明权限交接顺序未变。报告中 `behavior_equivalence=unverified` 与 `status=closed` 独立。请勿把诊断采集的时序作为无追踪性能或自然交接顺序的证据。

新增 CPU Fault、Fatal Fault、Thrashing、Throttling Start/End、Map Remote。显式调用 Tracer.start() 时默认沿用原五类 core，不会自动扩大订阅。可按位组合 `uvmscope::events` 下的常量，仅开启必要事件。配置在驱动订阅前生效。

```cpp
uvmscope::Config cfg;
cfg.event_mask = uvmscope::events::extra; // 仅新增六类
// 单独检查限流时可改为 events::throttle_start | events::throttle_end
uvmscope::Tracer tracer("events.trace", cfg);
tracer.start();
// 在需要的所有设备上完成任务并同步
tracer.stop();
```

可在有两张空闲、支持并发托管访问的 GPU 上用 [policy_probe.cu](examples/policy_probe.cu) 验证。编译见下节的 CUDA 构建命令。默认无参数运行不创建采集器。示例在最终同步后统一读队列，不在交接过程中轮询或写文件。队列太小时仍会丢失。程序不主动触发致命故障。

```sh
./build/gpu/policy_probe
./build/gpu/policy_probe extra extra.trace > extra.log
python3 -m uvmscope summary extra.trace
python3 -m uvmscope report extra.trace --log extra.log -o extra.html
```

- policy 选择抖动、限流起止和远程映射四类。extra 再加 CPU 和致命缺页。full 合并 core 与 extra，共 11 类。core 保持原五类。
- 生成报告包含虚拟地址、CPU 指令地址、PID、线程号等敏感信息，应限制访问。日志格式和字段见 [format.md](docs/format.md)，服务器样例结果见 [双卡验证](docs/validation-02.md)。

## 先看一份合成记录

在本目录运行，分析端仅依赖 Python 3.10+ 标准库。无需 CUDA 或管理员权限。已有输出文件不会被覆盖。

```sh
python -m uvmscope summary examples/demo.csv
python -m uvmscope page examples/demo.csv 0x1000
python -m uvmscope batch examples/demo.csv 1 7
python -m uvmscope report examples/demo.csv -o demo.html
python -m unittest discover -s tests -v
```

浏览器直接打开 demo.html。示例包含 11 条合成事件，处理器 1 和 9 都用了批次号 7。选热点页后点批次，查看该窗口内同组 Fault 和 Replay。上面的计数、矩阵和时间线跟随窗口，下方查页只过滤表格。悬停时间线查看各行分箱计数。各行高度独立缩放。报告保留地址、文件名、对象名和窗口名，排除 UUID。请按敏感实验数据管理。

有需要可在虚拟环境中执行 `python -m pip install .`，然后直接使用 `uvmscope` 命令。Python 包只包含离线分析器和报告模板。

```python
import uvmscope as u
t = u.load("examples/demo.csv", page_size=4096)
print(t.summary()["faults"])
for e in t.page(0x1000):
    print(e.cpu, e.kind, e.processors, e.resident)
print(t.region(0x1800, 8192))
print(t.batch(1, 7, client_type=1))
```

## 使用历史日志

```sh
python -m uvmscope convert app.evt -o app.v1.csv
python -m uvmscope summary app.evt --page-size 4096
python -m uvmscope objects app.evt app-trace.log --exclude '/(init|verify)$'
python -m uvmscope report app.evt --log app-trace.log -o app.html
```

- 原 IPR、single、rmstudy、HOL 的 CSV 可直接读取。转换保留处理器 UUID。旧日志无结束校验，转换后保留此限制。
- 对象日志每行形如 `managed=values address=0x1000 bytes=8192`，只能使用同一进程、同一次运行、静态且互不重叠的地址范围。可跟随 reserved_bytes 等字段。objects 按有效区间交集拆分字节，未归属部分单列。Fault 按上报地址计数，页对齐和共享页面会限制归属精度。没有地址的 Replay 不计入数组。报告表格按事件起点标名。
- summary 单遍读取，内存随不同页面、批次和批内页面数增长。objects 按窗口汇总。load、page、batch 和 report 读入事件，report 默认上限 250000 条，可用 --limit 调整。大日志优先用 summary、objects 或遍历 `u.Reader(path).events()`。流式调用须迭代到末尾再检查完整性。
- 先查看 integrity。丢失、截断、格式错误均返回退出码 2，旧格式末尾有零丢失检查点时返回 0 并标记 legacy-unverified。未知事件类型、数组重叠或汇总不一致会报错。[格式与分析边界](docs/format.md)

## Linux 采集

依赖支持该接口的 Linux NVIDIA 驱动、与运行版本匹配的 [NVIDIA 头文件](https://github.com/NVIDIA/open-gpu-kernel-modules/tree/550.54.14/kernel-open)、C++17 和 pthread。编译时通过 UVM_ROOT 指向包含 nvidia-uvm 和 common/inc 的目录。默认从 /sys/module/nvidia/version 推测 /usr/src 路径。V2 协商通过仍需验证字段语义。

```sh
cmake -S . -B build/test -DUVM_ROOT=/usr/src/nvidia-550.54.14
cmake --build build/test
(cd build/test && ctest --output-on-failure)
```

接入自己的应用时包含 include 目录和上述两处驱动头文件路径，启用 -std=c++17 -pthread。也可链接 CMake 的 uvmscope 接口目标。在 CUDA 上下文和托管内存建立后采集，应用负责检查 CUDA 返回码并同步所有参与 GPU。完整单卡示例见 [probe.cu](examples/probe.cu)。

```cpp
#include <uvmscope/tracer.hpp>
// CUDA 初始化完成，已建立 UVM VA space
uvmscope::Config cfg;
cfg.queue_log2 = 19;
cfg.poll_us = 500;
uvmscope::Tracer trace("run.trace", cfg);
trace.start();
// 启动工作并同步相关设备
trace.checkpoint("step-0");
trace.stop();
```

单实例单次会话，由同一应用线程控制。只追踪当前进程找到的首个可用 CUDA UVM VA space。输出路径须不存在。异常中止不会补造结束行。默认容量 65536 项，实际可用容量少一项，poll_us 为 0 时只在 checkpoint 和 stop 消费。非零时单后台线程轮询并直接格式化写 CSV。写盘慢仍可能溢出。record_uuids 默认关闭，开启后在 start 读取一次处理器表。

## 真机验证和开销测量

下列命令用于有授权设备的原生 Linux 环境。A100 示例使用 CUDA 架构 80，按实际硬件替换。

```sh
cmake -S . -B build/gpu -DUVM_ROOT=/usr/src/nvidia-550.54.14 -DUVMSCOPE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=80
cmake --build build/gpu
./build/gpu/probe
./build/gpu/probe sync.trace 0 > sync.log
./build/gpu/probe poll.trace 500 > poll.log
python -m uvmscope summary poll.trace
python -m uvmscope objects poll.trace poll.log
```

1. 确认驱动、头文件版本和 /dev/nvidia-uvm-tools 权限。记录 GPU、CUDA、NUMA、页面大小、应用输入和队列参数。若报无法附加，确认 CUDA 已创建托管分配，检查工具节点和驱动版本。
2. 三种模式都要通过 PASS，采集应有合理事件、closed 和零丢失。检查样例的地址归属。再用两张支持并发托管访问的卡，对同一 ReadMostly 数组先读后写，观察副本快照与失效保留者。平台和策略可能阻止实际复制。
3. 固定输入，预热后交错重复独立进程，逐次更换文件名。分别比较 synchronized_ms 和 including_drain_ms。后者含终止消费，不含 start。用同口径的 traced / baseline − 1 报告开销分布，另报进程端到端时间、文件大小和丢失率。验证业务吞吐量时关闭采集。
4. 缩小队列并增加事件数，检查丢失是否可见。若旧驱动拒绝订阅或未授予 V2，保留错误，避免将空日志理解为无事件。

## 发布状态

临时项目名。Linux C++ 端已对 550.54.14 官方头文件编译并测试合成环形队列。双卡同步消费样例已在两张 A100 上测试。未实测后台轮询模式和真实致命故障。当前没有二进制格式、跨设备时钟校准或多驱动兼容性保证。

采集代码沿用本地 IPR、single、rmstudy、HOL 四个版本的队列与订阅实现。发布前需要确认代码权属、许可、署名与匿名审稿要求。尚未选定许可证。不要公开 build 目录或原始实验数据。
