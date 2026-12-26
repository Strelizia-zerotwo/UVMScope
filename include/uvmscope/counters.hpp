#pragma once
#include "tracker.hpp"
#include <optional>

namespace uvmscope {
namespace counters {
inline constexpr NvU64 gpu = NvU64(1) << UvmCounterNameGpuPageFaultCount;
inline constexpr NvU64 cpu = NvU64(1) << UvmCounterNameCpuPageFaultCount;
inline constexpr NvU64 h2d = NvU64(1) << UvmCounterNameBytesXferHtD;
inline constexpr NvU64 d2h = NvU64(1) << UvmCounterNameBytesXferDtH;
inline constexpr NvU64 basic = gpu | cpu | h2d | d2h;
}

struct CounterSample {
    std::optional<NvU64> gpu_fault_callbacks, cpu_faults, h2d_bytes, d2h_bytes;
};

// Aggregate, single-process UVM counters. No event queue or event timestamps.
// Construct once before the measured region. stop() does not synchronize CUDA.
class Counters : private detail::Tracker {
    static constexpr size_t bytes = UVM_TOTAL_COUNTERS * sizeof(NvU64);
    NvU64 *values = nullptr;
    const NvU64 mask;
    bool active = false;

    void release() noexcept
    {
        detach();
        if (values) munmap(values, bytes);
        values = nullptr;
        active = false;
    }
    std::optional<NvU64> read(unsigned id) const
    {
        if (!(mask & (NvU64(1) << id))) return std::nullopt;
        return __atomic_load_n(values + id, __ATOMIC_ACQUIRE);
    }

public:
    explicit Counters(NvU64 selection = counters::basic) : mask(selection)
    {
        if (!mask || (mask & ~counters::basic))
            throw std::invalid_argument("unsupported counter selection");
        try {
            openTools();
            values = static_cast<NvU64 *>(allocate(bytes));
            attach(nullptr, 0, values);
        } catch (...) { release(); throw; }
    }
    ~Counters() { release(); }

    void start()
    {
        if (active || !values) throw std::logic_error("counter tracker unavailable or active");
        // The previous disable has quiesced all counter writers.
        std::memset(values, 0, bytes);
        UVM_TOOLS_ENABLE_COUNTERS_PARAMS enable{};
        enable.counterTypeFlags = mask;
        request(toolsFd, UVM_TOOLS_ENABLE_COUNTERS, enable);
        active = true;
    }

    CounterSample stop()
    {
        if (!active) throw std::logic_error("no active counter range");
        UVM_TOOLS_DISABLE_COUNTERS_PARAMS disable{};
        disable.counterTypeFlags = mask;
        try { request(toolsFd, UVM_TOOLS_DISABLE_COUNTERS, disable); }
        catch (...) { release(); throw; }
        active = false;
        return {read(UvmCounterNameGpuPageFaultCount), read(UvmCounterNameCpuPageFaultCount),
                read(UvmCounterNameBytesXferHtD), read(UvmCounterNameBytesXferDtH)};
    }
};
} // namespace uvmscope
