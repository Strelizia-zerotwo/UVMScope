// CUDA tool entry point used by CUDA_INJECTION64_PATH, in the launched process only.
#include <cupti.h>
#include <uvmscope/invalidations.hpp>
#include <uvmscope/tracer.hpp>
#include <memory>

namespace {
pid_t owner;
std::once_flag first_alloc;
CUpti_SubscriberHandle subscription;
struct Session {
    std::string file;
    std::unique_ptr<uvmscope::Invalidations> invalidations;
    std::unique_ptr<uvmscope::Tracer> events;
};
Session *session = nullptr;

void finish() noexcept
{
    if (getpid() != owner || !session) return;
    std::unique_ptr<Session> s(session);
    session = nullptr;
    try {
        if (s->events) s->events->stop();
        else {
            s->invalidations->stop();
            FILE *f = std::fopen(s->file.c_str(), "wx");
            if (!f) throw std::runtime_error("cannot create trace");
            try { s->invalidations->write(f); }
            catch (...) { std::fclose(f); throw; }
            if (std::fclose(f)) throw std::runtime_error("trace close failed");
        }
        FILE *marker = std::fopen((s->file + ".done").c_str(), "wx");
        if (marker) std::fclose(marker);
    } catch (const std::exception &e) {
        std::fprintf(stderr, "UVMScope stop failed: %s\n", e.what());
    }
}

void begin() noexcept
{
    try {
        using namespace uvmscope;
        auto s = std::make_unique<Session>();
        s->file = std::getenv("UVMSCOPE_OUTPUT");
        std::string set = std::getenv("UVMSCOPE_SET");
        Config cfg;
        cfg.queue_log2 = std::stoul(std::getenv("UVMSCOPE_LOG2"));
        if (set == "invalidate") {
            s->invalidations = std::make_unique<Invalidations>(cfg.queue_log2);
            s->invalidations->start();
        } else {
            if (set == "fault") cfg.event_mask = UVM_EVENT_ENABLE_GPU_FAULT | UVM_EVENT_ENABLE_GPU_FAULT_REPLAY;
            else if (set == "migration") cfg.event_mask = UVM_EVENT_ENABLE_MIGRATION;
            else if (set == "replicas") cfg.event_mask = events::replicas;
            else if (set == "policy") cfg.event_mask = events::policy;
            else if (set == "full") cfg.event_mask = events::full;
            else if (set != "core") throw std::invalid_argument("unknown section set");
            s->events = std::make_unique<Tracer>(s->file, cfg);
            s->events->start();
        }
        if (std::atexit(finish)) throw std::runtime_error("atexit registration failed");
        session = s.release();
    } catch (const std::exception &e) {
        std::fprintf(stderr, "UVMScope start failed: %s\n", e.what());
    }
}

void CUPTIAPI callback(void *, CUpti_CallbackDomain domain, CUpti_CallbackId, const void *data)
{
    if (getpid() != owner) return;
    const auto *info = static_cast<const CUpti_CallbackData *>(data);
    if (info->callbackSite != CUPTI_API_EXIT || !info->functionReturnValue) return;
    if (domain == CUPTI_CB_DOMAIN_DRIVER_API) {
        if (*static_cast<const CUresult *>(info->functionReturnValue) != CUDA_SUCCESS) return;
    } else if (*static_cast<const cudaError_t *>(info->functionReturnValue) != cudaSuccess) return;
    std::call_once(first_alloc, begin);
}
} // namespace

extern "C" int InitializeInjection()
{
    if (!std::getenv("UVMSCOPE_OUTPUT") || !std::getenv("UVMSCOPE_SET") ||
        !std::getenv("UVMSCOPE_LOG2") || !std::getenv("UVMSCOPE_PID") ||
        std::atol(std::getenv("UVMSCOPE_PID")) != getpid()) return 1;
    owner = getpid();
    auto status = cuptiSubscribe(&subscription, callback, nullptr);
    if (status == CUPTI_SUCCESS)
        status = cuptiEnableCallback(1, subscription, CUPTI_CB_DOMAIN_DRIVER_API, CUPTI_DRIVER_TRACE_CBID_cuMemAllocManaged);
    if (status == CUPTI_SUCCESS)
        status = cuptiEnableCallback(1, subscription, CUPTI_CB_DOMAIN_RUNTIME_API, CUPTI_RUNTIME_TRACE_CBID_cudaMallocManaged_v6000);
    if (status != CUPTI_SUCCESS)
        std::fprintf(stderr, "UVMScope CUPTI registration failed (%d)\n", int(status));
    return 1;
}
