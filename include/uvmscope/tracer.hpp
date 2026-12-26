#pragma once
#include "events.hpp"
#include "tracker.hpp"
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <exception>
#include <fcntl.h>
#include <fstream>
#include <mutex>
#include <string>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <thread>
#include <unistd.h>

namespace uvmscope {
namespace events {
inline constexpr NvU64 replicas = UVM_EVENT_ENABLE_READ_DUPLICATE | UVM_EVENT_ENABLE_READ_DUPLICATE_INVALIDATE;
inline constexpr NvU64 core = UVM_EVENT_ENABLE_GPU_FAULT | UVM_EVENT_ENABLE_GPU_FAULT_REPLAY |
    UVM_EVENT_ENABLE_READ_DUPLICATE | UVM_EVENT_ENABLE_READ_DUPLICATE_INVALIDATE |
    UVM_EVENT_ENABLE_MIGRATION;
inline constexpr NvU64 cpu_fault = UVM_EVENT_ENABLE_CPU_FAULT;
inline constexpr NvU64 fatal_fault = UVM_EVENT_ENABLE_FATAL_FAULT;
inline constexpr NvU64 thrashing = UVM_EVENT_ENABLE_THRASHING_DETECTED;
inline constexpr NvU64 throttle_start = UVM_EVENT_ENABLE_THROTTLING_START;
inline constexpr NvU64 throttle_end = UVM_EVENT_ENABLE_THROTTLING_END;
inline constexpr NvU64 map_remote = UVM_EVENT_ENABLE_MAP_REMOTE;
inline constexpr NvU64 policy = thrashing | throttle_start | throttle_end | map_remote;
inline constexpr NvU64 extra = policy | cpu_fault | fatal_fault;
inline constexpr NvU64 full = core | extra;
}

struct Config {
    unsigned queue_log2 = 16;
    unsigned poll_us = 0;
    bool record_uuids = false;
    NvU64 event_mask = events::core; // Existing clients retain their five subscriptions.
};

// One session, controlled by one application thread. Call stop before CUDA teardown.
class Tracer : private detail::Tracker {
    const std::string path;
    const Config cfg;
    unsigned capacity = 0;
    UvmEventEntry_V2 *queue = nullptr;
    UvmToolsEventControlData_V2 *control = nullptr;
    FILE *out = nullptr;
    bool started = false;
    detail::U64 count = 0;
    std::mutex mutex;
    std::thread worker;
    std::atomic<bool> done{false};
    std::exception_ptr failure;

    void recordProcessors()
    {
        NvProcessorUuid uuids[UVM_MAX_PROCESSORS_V2]{};
        UVM_TOOLS_GET_PROCESSOR_UUID_TABLE_PARAMS table{};
        table.tablePtr = reinterpret_cast<NvU64>(uuids);
        table.count = UVM_MAX_PROCESSORS_V2;
        request(uvmFd, UVM_TOOLS_GET_PROCESSOR_UUID_TABLE, table);
        static_assert(sizeof(NvProcessorUuid) == 16);
        if (table.count > UVM_MAX_PROCESSORS_V2 || table.version != UvmToolsEventQueueVersion_V2)
            throw std::runtime_error("unexpected UVM processor table");
        for (unsigned i = 0; i < table.count; ++i) {
            const auto *uuid = reinterpret_cast<const unsigned char *>(&uuids[i]);
            bool present = false;
            for (unsigned byte = 0; byte < sizeof(uuids[i]); ++byte)
                present |= uuid[byte] != 0;
            if (!present && i)
                continue;
            std::fprintf(out, "processor,%u,", i);
            for (unsigned byte = 0; byte < sizeof(uuids[i]); ++byte)
                std::fprintf(out, "%02x", unsigned(uuid[byte]));
            std::fputc('\n', out);
        }
    }

    void closeResources() noexcept
    {
        done = true;
        if (worker.joinable()) worker.join();
        detach();
        if (control) munmap(control, sizeof(*control));
        if (queue) munmap(queue, capacity * sizeof(*queue));
        if (out) std::fclose(out);
        control = nullptr;
        queue = nullptr;
        out = nullptr;
    }

    void consume()
    {
        if (failure) std::rethrow_exception(failure);
        count += detail::drain(out, queue, *control, capacity);
    }

    void poll()
    {
        while (!done) {
            {
                std::lock_guard<std::mutex> lock(mutex);
                try { consume(); }
                catch (...) { failure = std::current_exception(); return; }
            }
            std::this_thread::sleep_for(std::chrono::microseconds(cfg.poll_us));
        }
    }

    void syncFile()
    {
        if (std::fflush(out) || std::ferror(out))
            throw std::runtime_error("failed to flush trace");
    }

    detail::U64 snapshot(const std::string &label, bool final)
    {
        if (!out) throw std::logic_error("no active trace");
        std::lock_guard<std::mutex> lock(mutex);
        UVM_TOOLS_FLUSH_EVENTS_PARAMS flush{};
        request(uvmFd, UVM_TOOLS_FLUSH_EVENTS, flush);
        if (final) {
            UVM_TOOLS_EVENT_QUEUE_DISABLE_EVENTS_PARAMS disable{};
            disable.eventTypeFlags = cfg.event_mask;
            request(toolsFd, UVM_TOOLS_EVENT_QUEUE_DISABLE_EVENTS, disable);
        }
        consume();
        detail::U64 total = 0;
        unsigned i = 0;
        for (const auto &counter : control->dropped) {
            detail::U64 lost = __atomic_load_n(&counter, __ATOMIC_RELAXED);
            if (final && lost) std::fprintf(out, "drop,%u,%llu\n", i, lost);
            total += lost;
            ++i;
        }
        std::fprintf(out, "checkpoint,%s,%llu\n", label.c_str(), total);
        if (final) std::fprintf(out, "end,%llu,%llu\n", count, total);
        syncFile();
        return total;
    }

public:
    explicit Tracer(const std::string &filename, Config config = {}) : path(filename), cfg(config) {}
    Tracer(const Tracer &) = delete;
    Tracer &operator=(const Tracer &) = delete;
    ~Tracer() { closeResources(); } // No footer for an abandoned capture.

    void start()
    {
        if (started) throw std::logic_error("Tracer is single-use");
        if (cfg.queue_log2 < 1 || cfg.queue_log2 > 21 || cfg.poll_us > 1000000)
            throw std::invalid_argument("queue_log2 must be 1..21 and poll_us <= 1000000");
        if (!cfg.event_mask || (cfg.event_mask & ~events::full))
            throw std::invalid_argument("empty or unsupported UVM event mask");
        started = true;
        capacity = 1u << cfg.queue_log2;
        try {
            openTools();
            queue = static_cast<UvmEventEntry_V2 *>(allocate(capacity * sizeof(*queue)));
            control = static_cast<UvmToolsEventControlData_V2 *>(allocate(sizeof(*control)));
            control->version = UvmToolsEventQueueVersion_V2;
            attach(queue, capacity, control);
            out = std::fopen(path.c_str(), "wx");
            if (!out) throw std::runtime_error(std::string("create trace: ") + std::strerror(errno));
            std::string version;
            std::ifstream("/sys/module/nvidia/version") >> version;
            std::fprintf(out, "uvmscope,2,v2,%s,%u,%u,%llu\n", version.empty() ? "unknown" : version.c_str(),
                         capacity, cfg.poll_us, detail::U64(cfg.event_mask));
            if (cfg.record_uuids) recordProcessors();
            syncFile();
            UVM_TOOLS_EVENT_QUEUE_ENABLE_EVENTS_PARAMS enable{};
            enable.eventTypeFlags = cfg.event_mask;
            request(toolsFd, UVM_TOOLS_EVENT_QUEUE_ENABLE_EVENTS, enable);
            if (cfg.poll_us) worker = std::thread(&Tracer::poll, this);
        } catch (...) { closeResources(); throw; }
    }

    void checkpoint(const std::string &label)
    {
        if (label.empty() || label.find_first_of(",\"\r\n") != std::string::npos ||
            label.find('\0') != std::string::npos)
            throw std::invalid_argument("invalid checkpoint label");
        try {
            if (snapshot(label, false))
                throw std::runtime_error("UVM records dropped");
        } catch (...) { closeResources(); throw; }
    }

    void stop()
    {
        try {
            done = true;
            if (worker.joinable()) worker.join();
            auto dropped = snapshot("stop", true);
            auto result = std::fclose(out);
            out = nullptr;
            closeResources();
            if (result) throw std::runtime_error("trace close failed");
            if (dropped) throw std::runtime_error("UVM records dropped");
        } catch (...) { closeResources(); throw; }
    }
};
} // namespace uvmscope
