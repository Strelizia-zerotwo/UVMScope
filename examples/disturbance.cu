#include <cuda_runtime.h>
#include <uvmscope/counters.hpp>
#include <uvmscope/invalidations.hpp>
#include <uvmscope/tracer.hpp>
#include <algorithm>
#include <chrono>
#include <iostream>
#include <memory>
#include <random>
#include <string>
#include <vector>

using Clock = std::chrono::steady_clock;
static void check(cudaError_t rc)
{
    if (rc != cudaSuccess) throw std::runtime_error(cudaGetErrorString(rc));
}

constexpr int pages = 256;
constexpr int stride = 1024;
__global__ void step(int *p) { if (p) ++p[0]; }

// Each GPU records the old value in its own allocation. Both results and the
// page must agree on the winner. No timer, shared log or inter-GPU barrier.
__global__ void race(int *p, int *old, int id)
{
    if (p && threadIdx.x == 0)
        old[blockIdx.x] = atomicCAS_system(p + blockIdx.x * stride, 0, id + 1);
}

static void increment(int device, int *p)
{
    check(cudaSetDevice(device));
    step<<<1,1>>>(p);
    check(cudaGetLastError());
    check(cudaDeviceSynchronize());
}

static double us(Clock::time_point a, Clock::time_point b)
{
    return std::chrono::duration<double, std::micro>(b - a).count();
}

static std::string field(const std::optional<NvU64> &x)
{
    return x ? std::to_string(*x) : "";
}

static void trial(bool concurrent, int round, int first, const std::string &mode, int **old,
                  uvmscope::Invalidations *cached)
{
    using namespace uvmscope;
    check(cudaSetDevice(0));
    const size_t bytes = (concurrent ? pages : 1) * 4096;
    int *p, *q;
    check(cudaMallocManaged(&p, bytes));
    check(cudaMallocManaged(&q, 4096));
    std::memset(p, 0, bytes);
    *q = 0;
    if (concurrent) {
        check(cudaMemAdvise(p, bytes, cudaMemAdviseSetReadMostly, 0));
        for (int device : {0,1}) {
            check(cudaSetDevice(device));
            check(cudaMemPrefetchAsync(p, bytes, device));
            check(cudaDeviceSynchronize());
        }
        check(cudaSetDevice(0));
    }

    std::string name = concurrent ? "race" : "serial";
    std::string file = name + "-" + std::to_string(round) + "-" + mode + ".trace";
    std::unique_ptr<Tracer> trace;
    std::unique_ptr<Counters> counts;
    std::unique_ptr<Invalidations> inv;
    CounterSample sample;
    auto setup = Clock::now();
    if (mode == "reuse") {
        cached->start();
    } else if (mode == "lean") {
        inv = std::make_unique<Invalidations>(10);
        inv->start();
    } else if (mode == "basic" || mode == "gpu") {
        counts = std::make_unique<Counters>(mode == "gpu" ? counters::gpu : counters::basic);
        counts->start();
    } else if (mode != "off" && mode != "repeat") {
        Config cfg;
        cfg.queue_log2 = 15;
        if (mode == "full") cfg.event_mask = events::full;
        else if (mode == "invalidate") cfg.event_mask = UVM_EVENT_ENABLE_READ_DUPLICATE_INVALIDATE;
        else if (mode == "replicas") cfg.event_mask = events::replicas;
        else if (mode == "policy") cfg.event_mask = events::policy;
        else if (mode != "core") throw std::runtime_error("unknown mode");
        trace = std::make_unique<Tracer>(file, cfg);
        trace->start();
    }
    auto begin = Clock::now();
    int a = 0, b = 0;
    if (concurrent) {
        for (int device : {first, 1-first}) {
            check(cudaSetDevice(device));
            race<<<pages,32>>>(p, old[device], device);
            check(cudaGetLastError());
        }
        for (int device : {first, 1-first}) {
            check(cudaSetDevice(device));
            check(cudaDeviceSynchronize());
        }
    } else {
        check(cudaMemAdvise(q, 4096, cudaMemAdviseSetPreferredLocation, cudaCpuDeviceId));
        check(cudaMemAdvise(q, 4096, cudaMemAdviseSetAccessedBy, 0));
        increment(0, q);
        for (int i = 0; i < 64; ++i) {
            increment(0, p);
            increment(1, p);
        }
        for (int i = 0; i < 32; ++i) {
            increment(0, p);
            ++*p;
        }
        a = *p;
        b = *q;
    }
    auto end = Clock::now();
    if (inv) {
        auto n = inv->stop();
        for (unsigned i = 0; i < n; ++i) (void)inv->at(i);
    }
    if (mode == "reuse") {
        unsigned n = cached->stop();
        if (n != (concurrent ? pages : 0)) throw std::runtime_error("unexpected invalidation count");
        bool seen[pages]{};
        for (unsigned i = 0; i < n; ++i) {
            auto row = cached->at(i);
            auto offset = row.address - reinterpret_cast<NvU64>(p);
            if (row.bytes != 4096 || offset >= bytes || offset % 4096 || seen[offset/4096])
                throw std::runtime_error("unexpected page or stale range");
            seen[offset/4096] = true;
        }
    }
    if (counts) sample = counts->stop();
    if (trace) trace->stop();
    auto stopped = Clock::now();
    if (inv) {
        FILE *fp = std::fopen(file.c_str(), "wx");
        if (!fp) throw std::runtime_error("cannot create deferred trace");
        inv->write(fp);
        if (std::fclose(fp)) throw std::runtime_error("cannot close deferred trace");
        inv.reset();
    }
    counts.reset();
    trace.reset();
    auto drained = Clock::now();
    std::string winners;
    if (concurrent) {
        int snapshots[2][pages];
        for (int device : {0,1}) {
            check(cudaSetDevice(device));
            check(cudaMemcpy(snapshots[device], old[device], sizeof(snapshots[device]), cudaMemcpyDeviceToHost));
        }
        for (int i = 0; i < pages; ++i) {
            int v = p[i*stride];
            if ((v != 1 && v != 2) || snapshots[v-1][i] != 0 || snapshots[2-v][i] != v)
                throw std::runtime_error("inconsistent system CAS");
            winners += char('0'+v-1);
        }
    } else if (a != 192 || b != 1) {
        throw std::runtime_error("incorrect serial result");
    }
    check(cudaFree(p));
    check(cudaFree(q));
    std::cout << name << ',' << round << ',' << first << ',' << mode << ','
              << us(begin,end) << ',' << us(setup,drained) << ',' << us(setup,stopped) << ','
              << field(sample.gpu_fault_callbacks) << ',' << field(sample.cpu_faults) << ','
              << field(sample.h2d_bytes) << ',' << field(sample.d2h_bytes) << ',' << winners << '\n';
}

int main(int argc, char **argv)
try {
    bool reuse = argc == 3 && std::string(argv[2]) == "reuse";
    if (argc > 3 || (argc == 3 && !reuse && std::string(argv[2]) != "focus"))
        throw std::invalid_argument("disturbance [rounds [focus|reuse]]");
    int rounds = argc >= 2 ? std::stoi(argv[1]) : 24;
    if (rounds < 2 || rounds > 200 || rounds % 2) throw std::invalid_argument("even rounds 2..200");
    int *old[2];
    for (int d : {0,1}) {
        check(cudaSetDevice(d));
        int supported;
        check(cudaDeviceGetAttribute(&supported, cudaDevAttrConcurrentManagedAccess, d));
        if (!supported) throw std::runtime_error("concurrent managed access required");
        check(cudaMalloc(&old[d], pages*sizeof(int)));
        step<<<1,1>>>(nullptr);
        race<<<1,32>>>(nullptr, nullptr, d);
        check(cudaDeviceSynchronize());
    }
    std::cout << "workload,round,first,mode,work_us,total_us,range_us,gpu_callbacks,cpu_faults,h2d,d2h,winners\n";
    std::mt19937 rng(47371);
    std::vector<std::string> modes = {"off","repeat","basic","gpu","replicas","policy","core","full"};
    if (argc == 3) modes = {"off","repeat","basic","lean","invalidate","replicas","full"};
    std::unique_ptr<uvmscope::Invalidations> cached;
    if (reuse) {
        modes = {"off","repeat","reuse","lean"};
        cached = std::make_unique<uvmscope::Invalidations>(10);
    }
    for (int r = -2; r < rounds; ++r) {
        for (bool concurrent : {bool(r%2), !bool(r%2)}) {
            std::shuffle(modes.begin(), modes.end(), rng);
            for (const auto &mode : modes) trial(concurrent, r, concurrent && r%2 ? 1 : 0, mode, old, cached.get());
        }
        std::cout.flush();
    }
    for (int d : {0,1}) {
        check(cudaSetDevice(d));
        check(cudaFree(old[d]));
    }
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
