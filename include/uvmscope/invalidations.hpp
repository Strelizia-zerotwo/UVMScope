#pragma once
#include "tracker.hpp"
#include "events.hpp"

namespace uvmscope {
struct Invalidation {
    NvU64 cpu_ns, address, bytes;
    unsigned retained_processor;
};

// For read-duplication invalidation only. Verified against the synchronous
// uvm_tools_record_read_duplicate_invalidate path in NVIDIA 550.54.14.
// Caller must quiesce participating CPU/GPU work before stop().
class Invalidations : private detail::Tracker {
    static constexpr NvU64 flag = UVM_EVENT_ENABLE_READ_DUPLICATE_INVALIDATE;
    UvmToolsEventControlData_V2 *control = nullptr;
    UvmEventEntry_V2 *queue = nullptr;
    unsigned capacity, first = 0, length = 0;
    bool active = false, ready = false;

    void release() noexcept
    {
        detach();
        if (control) munmap(control, sizeof(*control));
        if (queue) munmap(queue, capacity * sizeof(*queue));
        queue = nullptr;
        control = nullptr;
        active = ready = false;
    }

    const UvmEventEntry_V2 &entry(unsigned i) const
    {
        if (!ready || i >= length) throw std::out_of_range("no such invalidation");
        const auto &row = queue[(first+i) & (capacity-1)];
        if (row.eventData.eventType != UvmEventTypeReadDuplicateInvalidate)
            throw std::runtime_error("unexpected event type");
        return row;
    }

public:
    explicit Invalidations(unsigned queue_log2 = 12)
    {
        if (queue_log2 < 1 || queue_log2 > 21)
            throw std::invalid_argument("queue_log2 must be 1..21");
        capacity = 1u << queue_log2;
        try {
            openTools();
            queue = static_cast<UvmEventEntry_V2 *>(allocate(capacity * sizeof(*queue)));
            control = static_cast<UvmToolsEventControlData_V2 *>(allocate(sizeof(*control)));
            control->version = UvmToolsEventQueueVersion_V2;
            attach(queue, capacity, control);
        } catch (...) { release(); throw; }
    }
    ~Invalidations() { release(); }

    // Discard the previous stopped range. Never reset driver-owned put indices.
    void start()
    {
        if (!control || active) throw std::logic_error("invalid invalidation range");
        ready = false;
        first = __atomic_load_n(&control->put_behind, __ATOMIC_ACQUIRE);
        if (first >= capacity) throw std::runtime_error("invalid producer index");
        __atomic_store_n(&control->get_behind, first, __ATOMIC_RELEASE);
        __atomic_store_n(&control->get_ahead, first, __ATOMIC_RELEASE);
        UVM_TOOLS_EVENT_QUEUE_ENABLE_EVENTS_PARAMS p{};
        p.eventTypeFlags = flag;
        request(toolsFd, UVM_TOOLS_EVENT_QUEUE_ENABLE_EVENTS, p);
        active = true;
    }

    unsigned stop()
    {
        if (!active) throw std::logic_error("no active invalidation range");
        UVM_TOOLS_EVENT_QUEUE_DISABLE_EVENTS_PARAMS p{};
        p.eventTypeFlags = flag;
        try {
            request(toolsFd, UVM_TOOLS_EVENT_QUEUE_DISABLE_EVENTS, p);
            const auto end = __atomic_load_n(&control->put_behind, __ATOMIC_ACQUIRE);
            if (end >= capacity) throw std::runtime_error("invalid producer index");
            if (__atomic_load_n(&control->dropped[UvmEventTypeReadDuplicateInvalidate], __ATOMIC_RELAXED))
                throw std::runtime_error("invalidations dropped; discard range and increase capacity");
            length = (end - first) & (capacity-1);
            active = false;
            ready = true;
            return length;
        } catch (...) { release(); throw; }
    }

    Invalidation at(unsigned i) const
    {
        const auto &d = entry(i).eventData.readDuplicateInvalidate;
        return {d.timeStamp, d.address, d.size, unsigned(d.residentIndex)};
    }

    // Optional deferred export. Supply a fresh stream and check fclose.
    void write(FILE *out) const
    {
        if (!ready || !out) throw std::logic_error("no stopped invalidation range or output");
        std::fprintf(out, "uvmscope,2,v2,unknown,%u,0,%llu\n", capacity, detail::U64(flag));
        for (unsigned i = 0; i < length; ++i) detail::emit(out, entry(i));
        std::fprintf(out, "checkpoint,stop,0\nend,%u,0\n", length);
        if (std::ferror(out)) throw std::runtime_error("invalidation export failed");
    }
};
} // namespace uvmscope
