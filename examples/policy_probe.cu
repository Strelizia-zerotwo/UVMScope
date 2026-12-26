#include <cuda_runtime.h>
#include <uvmscope/tracer.hpp>
#include <memory>
#include <iostream>

static void check(cudaError_t rc)
{
    if (rc != cudaSuccess) throw std::runtime_error(cudaGetErrorString(rc));
}

__global__ void increment(int *p) { if (p) ++p[0]; }

static void step(int device, int *p)
{
    check(cudaSetDevice(device));
    increment<<<1, 1>>>(p);
    check(cudaGetLastError());
    check(cudaDeviceSynchronize());
}

// Synchronized stimulus. This checks encoding and data, not natural ownership order.
int main(int argc, char **argv)
try {
    if (argc != 1 && argc != 3)
        throw std::invalid_argument("policy_probe [policy|extra|full|core new.trace]");
    using namespace uvmscope;
    Config cfg;
    cfg.queue_log2 = 17;
    if (argc == 3) {
        const std::string name(argv[1]);
        if (name == "policy") cfg.event_mask = events::policy;
        else if (name == "extra") cfg.event_mask = events::extra;
        else if (name == "full") cfg.event_mask = events::full;
        else if (name != "core") throw std::invalid_argument("invalid subscription");
    }
    for (int i : {1, 0}) {
        check(cudaSetDevice(i));
        check(cudaFree(nullptr));
        increment<<<1,1>>>(nullptr); // warmup
        check(cudaDeviceSynchronize());
    }
    constexpr size_t bytes = 4096;
    int *p, *q;
    check(cudaMallocManaged(&p, bytes));
    check(cudaMallocManaged(&q, bytes));
    *p = *q = 0;
    std::printf("managed=ping address=%p bytes=%zu\nmanaged=remote address=%p bytes=%zu\n",
                static_cast<void *>(p), bytes, static_cast<void *>(q), bytes);
    std::unique_ptr<Tracer> t;
    if (argc == 3) {
        t = std::make_unique<Tracer>(argv[2], cfg);
        t->start();
    }
    auto begin = std::chrono::steady_clock::now();
    check(cudaMemAdvise(q, bytes, cudaMemAdviseSetPreferredLocation, cudaCpuDeviceId));
    check(cudaMemAdvise(q, bytes, cudaMemAdviseSetAccessedBy, 0));
    step(0, q);
    for (int i = 0; i < 64; ++i) {
        step(0, p);
        step(1, p);
    }
    for (int i = 0; i < 32; ++i) {
        step(0, p);
        ++*p;
    }
    int a = *p, b = *q;
    auto end = std::chrono::steady_clock::now();
    if (t) t->stop();
    check(cudaFree(q));
    check(cudaFree(p));
    if (a != 192 || b != 1) throw std::runtime_error("data mismatch");
    std::cout << "PASS " << (argc == 3 ? argv[1] : "off") << " values=" << a << "," << b
              << " synchronized_us=" << std::chrono::duration<double, std::micro>(end-begin).count()
              << '\n';
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
