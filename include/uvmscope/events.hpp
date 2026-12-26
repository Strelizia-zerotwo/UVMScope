#pragma once
#include <uvm_ioctl.h>
#include <cstdio>
#include <stdexcept>

namespace uvmscope::detail {
using U64 = unsigned long long;

template<class Mask>
inline void processors(FILE *out, const Mask &mask)
{
    unsigned base = 0;
    bool first = true;
    for (NvU64 bits : mask) {
        while (bits) {
            std::fprintf(out, "%s%u", first ? "" : "|", base + __builtin_ctzll(bits));
            first = false;
            bits &= bits - 1;
        }
        base += 64;
    }
    std::fputc('\n', out);
}

inline void emit(FILE *out, const UvmEventEntry_V2 &entry)
{
    const auto &e = entry.eventData;
    switch (e.eventType) {
    case UvmEventTypeCpuFault: {
        const auto &d = e.cpuFault;
        std::fprintf(out, "cpu_fault,%llu,0x%llx,%u,%u,%u,0x%llx\n",
            U64(d.timeStamp), U64(d.address), unsigned(d.accessType),
            unsigned(d.pid), unsigned(d.threadId), U64(d.pc));
        break;
    }
    case UvmEventTypeFatalFault: {
        const auto &d = e.fatalFault;
        // For a CPU fatal fault the driver does not supply a fault type.
        std::fprintf(out, "fatal_fault,%llu,0x%llx,%u,%u,", U64(d.timeStamp),
            U64(d.address), unsigned(d.processorIndex), unsigned(d.accessType));
        if (d.processorIndex) std::fprintf(out, "%u", unsigned(d.faultType));
        std::fprintf(out, ",%u\n", unsigned(d.reason));
        break;
    }
    case UvmEventTypeThrashingDetected: {
        const auto &d = e.thrashing;
        std::fprintf(out, "thrashing,%llu,0x%llx,%llu,", U64(d.timeStamp), U64(d.address), U64(d.size));
        processors(out, d.processors);
        break;
    }
    case UvmEventTypeThrottlingStart: {
        const auto &d = e.throttlingStart;
        std::fprintf(out, "throttle_start,%llu,0x%llx,%u\n",
            U64(d.timeStamp), U64(d.address), unsigned(d.processorIndex));
        break;
    }
    case UvmEventTypeThrottlingEnd: {
        const auto &d = e.throttlingEnd;
        std::fprintf(out, "throttle_end,%llu,0x%llx,%u\n",
            U64(d.timeStamp), U64(d.address), unsigned(d.processorIndex));
        break;
    }
    case UvmEventTypeMapRemote: {
        const auto &d = e.mapRemote;
        std::fprintf(out, "map_remote,%llu,0x%llx,%llu,%u,%u,%u,%llu\n",
            U64(d.timeStamp), U64(d.address), U64(d.size), unsigned(d.srcIndex),
            unsigned(d.dstIndex), unsigned(d.mapRemoteCause), U64(d.timeStampGpu));
        break;
    }
    case UvmEventTypeGpuFault: {
        const auto &d = e.gpuFault;
        std::fprintf(out, "fault,%llu,0x%llx,%llu,%u,%u,%u,%u,%u,%u,%u\n",
            U64(d.timeStamp), U64(d.address), U64(d.timeStampGpu), unsigned(d.batchId),
            unsigned(d.gpuIndex), unsigned(d.clientType), unsigned(d.faultType),
            unsigned(d.accessType), unsigned(d.gpcId), unsigned(d.clientId));
        break;
    }
    case UvmEventTypeGpuFaultReplay: {
        const auto &d = e.gpuFaultReplay;
        std::fprintf(out, "replay,%llu,%llu,%u,%u,%u\n", U64(d.timeStamp),
            U64(d.timeStampGpu), unsigned(d.batchId), unsigned(d.gpuIndex), unsigned(d.clientType));
        break;
    }
    case UvmEventTypeMigration: {
        const auto &d = e.migration;
        std::fprintf(out, "migration,%llu,0x%llx,%llu,%u,%u,%u,%llu,%llu\n",
            U64(d.beginTimeStamp), U64(d.address), U64(d.migratedBytes), unsigned(d.srcIndex),
            unsigned(d.dstIndex), unsigned(d.migrationCause), U64(d.beginTimeStampGpu),
            U64(d.endTimeStampGpu));
        break;
    }
    case UvmEventTypeReadDuplicate: {
        const auto &d = e.readDuplicate;
        std::fprintf(out, "duplicate,%llu,0x%llx,%llu,", U64(d.timeStamp), U64(d.address), U64(d.size));
        processors(out, d.processors);
        break;
    }
    case UvmEventTypeReadDuplicateInvalidate: {
        const auto &d = e.readDuplicateInvalidate;
        std::fprintf(out, "invalidate,%llu,0x%llx,%llu,%u\n",
            U64(d.timeStamp), U64(d.address), U64(d.size), unsigned(d.residentIndex));
        break;
    }
    default:
        throw std::runtime_error("unexpected UVM event type or incompatible ABI");
    }
}

// Single consumer. Release each chunk only after copying its fields to stdio.
inline unsigned drain(FILE *out, const UvmEventEntry_V2 *queue,
                      UvmToolsEventControlData_V2 &control, unsigned capacity)
{
    auto read = __atomic_load_n(&control.get_behind, __ATOMIC_RELAXED);
    const auto write = __atomic_load_n(&control.put_behind, __ATOMIC_ACQUIRE);
    if (read >= capacity || write >= capacity)
        throw std::runtime_error("invalid UVM queue indices");
    unsigned n = 0;
    while (read != write) {
        emit(out, queue[read]);
        read = (read + 1) & (capacity - 1);
        if (++n % 256 == 0 || read == write) {
            if (std::ferror(out))
                throw std::runtime_error("trace write error");
            __atomic_store_n(&control.get_behind, read, __ATOMIC_RELEASE);
            __atomic_store_n(&control.get_ahead, read, __ATOMIC_RELEASE);
        }
    }
    return n;
}
} // namespace uvmscope::detail
