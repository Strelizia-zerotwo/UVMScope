#include <cuda_runtime.h>
#include <uvmscope/tracer.hpp>
#include <memory>
#include <iostream>

static void check(cudaError_t rc)
{
    if (rc != cudaSuccess) throw std::runtime_error(cudaGetErrorString(rc));
}

__global__ void touch(int *p)
{
    p[blockIdx.x * 1024 + threadIdx.x] += 1;
}

int main(int argc, char **argv)
try {
    if (argc > 3) throw std::invalid_argument("probe [new.trace [poll_us]]");
    check(cudaFree(nullptr));
    int *p = nullptr;
    constexpr size_t bytes = 1024 * 4096;
    check(cudaMallocManaged(&p, bytes));
    for (int i = 0; i < 1024 * 1024; ++i) p[i] = 0;
    std::printf("managed=probe address=%p bytes=%zu\n", static_cast<void *>(p), bytes);
    std::unique_ptr<uvmscope::Tracer> tracer;
    if (argc >= 2) {
        uvmscope::Config cfg;
        cfg.queue_log2 = 19;
        if (argc == 3) cfg.poll_us = std::stoul(argv[2]);
        tracer = std::make_unique<uvmscope::Tracer>(argv[1], cfg);
        tracer->start();
    }
    auto begin = std::chrono::steady_clock::now();
    touch<<<1024, 128>>>(p);
    check(cudaGetLastError());
    check(cudaDeviceSynchronize());
    auto synced = std::chrono::steady_clock::now();
    if (tracer) {
        tracer->checkpoint("touch");
        tracer->stop();
    }
    auto end = std::chrono::steady_clock::now();
    using Ms = std::chrono::duration<double, std::milli>;
    for (int i = 0; i < 1024 * 1024; ++i)
        if (p[i] != int(i % 1024 < 128)) throw std::runtime_error("data mismatch");
    check(cudaFree(p));
    std::cout << "PASS synchronized_ms=" << Ms(synced - begin).count()
              << " including_drain_ms=" << Ms(end - begin).count() << '\n';
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
