// Standalone CUDA application. No profiler headers or library dependency.
#include <cuda_runtime.h>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <chrono>
constexpr int pages = 256;
constexpr int stride = 1024;
static void check(cudaError_t rc) {
    if (rc != cudaSuccess) throw std::runtime_error(cudaGetErrorString(rc));
}
__global__ void attempt(int *p, int id, int *old) {
    if (p && threadIdx.x == 0) old[blockIdx.x] = atomicCAS_system(p + blockIdx.x * stride, 0, id+1);
}
int main(int argc, char **argv) try {
    int rounds = argc == 2 ? std::atoi(argv[1]) : 16;
    if (rounds < 1 || rounds > 128) return 2;
    int *old[2], *p;
    for (int d = 0; d < 2; ++d) {
        check(cudaSetDevice(d));
        int ok;
        check(cudaDeviceGetAttribute(&ok, cudaDevAttrConcurrentManagedAccess, d));
        if (!ok) throw std::runtime_error("requires concurrent managed access");
        check(cudaMalloc(&old[d], sizeof(int)*pages));
        attempt<<<1,1>>>(nullptr,d,nullptr);
        check(cudaDeviceSynchronize());
    }
    for (int r=0; r<rounds; ++r) {
        size_t bytes = pages*stride*sizeof(int);
        check(cudaSetDevice(0));
        check(cudaMallocManaged(&p,bytes));
        for (int j=0; j<pages; ++j) p[j*stride] = 0;
        check(cudaMemAdvise(p,bytes,cudaMemAdviseSetReadMostly,0));
        for (int d=0; d<2; ++d) {
            check(cudaSetDevice(d));
            check(cudaMemPrefetchAsync(p,bytes,d));
            check(cudaDeviceSynchronize());
        }
        auto start = std::chrono::steady_clock::now();
        for (int i=0; i<2; ++i) {
            int d = (r+i)%2;
            check(cudaSetDevice(d));
            attempt<<<pages,32>>>(p,d,old[d]);
            check(cudaGetLastError());
        }
        for (int i=0; i<2; ++i) {
            check(cudaSetDevice((r+i)%2));
            check(cudaDeviceSynchronize());
        }
        auto end = std::chrono::steady_clock::now();
        int prev[2][pages], wins=0;
        for (int d=0; d<2; ++d) {
            check(cudaSetDevice(d));
            check(cudaMemcpy(prev[d],old[d],sizeof(prev[d]),cudaMemcpyDeviceToHost));
        }
        for (int i=0; i<pages; ++i) {
            int v = p[i*stride];
            if ((v!=1 && v!=2) || prev[v-1][i]!=0 || prev[2-v][i]!=v)
                throw std::runtime_error("inconsistent atomics");
            wins += v==1;
        }
        std::printf("%d,%d,%d,%.3f\n",r,r%2,wins,std::chrono::duration<double,std::micro>(end-start).count());
        check(cudaFree(p));
    }
    for (int d=0; d<2; ++d) {
        check(cudaSetDevice(d));
        check(cudaFree(old[d]));
    }
    return 0;
} catch(const std::exception &e) {
    std::fprintf(stderr,"%s\n",e.what());
    return 1;
}
