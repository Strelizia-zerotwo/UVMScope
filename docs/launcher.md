# 单进程 CUDA 启动器

使用 Linux 上 CMake 生成的 build04/uvmscope。构建目录和源码路径绑定，移动工程后重新配置。仅 pip 安装的 Python 包不含采集库。支持下列两种等价调用形式，程序名之后的参数原样传递。

```sh
./build04/uvmscope --set invalidate -o first.trace ./writers 16
./build04/uvmscope record --set fault -o second.trace ./app --app-option
```

可选 invalidate（默认）、replicas、fault、migration、policy、core、full。invalidate 直接使用轻量失效队列。其它模式通过原有事件跟踪器按需订阅。默认 65536 槽，--queue-log2 指定指数 1–21。只有末尾消费，长应用需要增大队列或改用库接口。省略 -o 会自动命名。目标文件已存在时拒绝覆盖。应用非零退出、未收到完整收尾标志、队列报告丢失等情况下不发布正式文件。写出文件含敏感地址，仅供本地使用。

通过 CUDA_INJECTION64_PATH 和 CUPTI 订阅两个托管分配 API 的回调，在第一次成功分配返回时启动，正常退出时收尾。程序需自行完成设备工作。启动器没有插入设备同步、回放、缓存清空或频率控制。没有自动划定 Kernel 区间，包含分配后的初始化、CPU 访问和校验。只支持直接启动目标进程。未覆盖子进程、已有 CUPTI 订阅者、上下文重建、显式 reset、HMM 普通分配或异常退出。对并发首次分配、退出时仍在运行的任务和析构阶段访问不保证完整性。采集可能影响时序。

## 功能验证

使用 A100、CUDA 12.4、驱动 550.54.14。旧版 probe 不传采集参数，fault 模式收到 512 条 GPU Fault、2 条 Replay。另用独立 nvcc 编译的 examples/writers.cu，不链接 UVMScope。每种模式 6 个进程，每进程 16 次双卡系统级 CAS，轮换首发卡。每轮 256 页，检查双方原子返回值和最终写入。可从新的空目录运行 tests/writers.py，两个参数依次为启动器与 writers 的绝对路径。

| 模式 | 首发卡先写成功的平均页面占比 | 争写阶段中位 μs |
|---|---:|---:|
| 无采集 | 68.75% | 668.64 |
| 无采集复测 | 64.58% | 664.34 |
| invalidate | 62.50% | 480.12 |
| full | 75.00% | 854.56 |

结果只描述该批次，不对运行时间差做加速或因果解释。每进程内的页面与迭代不能当成独立样本。首次 CAS 成功不是完整的页面权限历史。默认模式包含预取后的副本失效等事件，不可将事件数直接当成写竞争次数。

NCU 2024.1.1 在当前服务器账号下对 basic 和 launch__grid_size 都报 ERR_NVGPUCTRPERM，无有效 NCU 开销数据。tests/ncu_bench.py 供具备权限的环境复测，使用单个 touch Kernel、关闭时钟和缓存控制，分别报告程序内工作时间与整条命令时间。检测不到 pass 则拒绝生成有效比较。
