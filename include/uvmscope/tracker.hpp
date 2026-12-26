#pragma once
#include <uvm_ioctl.h>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <dirent.h>
#include <fcntl.h>
#include <stdexcept>
#include <string>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

namespace uvmscope::detail {
// Close the driver tracker before freeing user buffers in either derived class.
class Tracker {
protected:
    int toolsFd = -1, uvmFd = -1;
    Tracker() = default;
    Tracker(const Tracker &) = delete;
    Tracker &operator=(const Tracker &) = delete;
    void openTools()
    {
        toolsFd = open("/dev/nvidia-uvm-tools", O_RDWR | O_CLOEXEC);
        if (toolsFd < 0)
            throw std::runtime_error(std::string("/dev/nvidia-uvm-tools: ") + std::strerror(errno));
    }
    void detach() noexcept
    {
        if (toolsFd >= 0) close(toolsFd);
        if (uvmFd >= 0) close(uvmFd);
        toolsFd = uvmFd = -1;
    }
    static void *allocate(std::size_t size)
    {
        void *result = mmap(nullptr, size, PROT_READ | PROT_WRITE,
                            MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (result == MAP_FAILED)
            throw std::runtime_error(std::string("mmap: ") + std::strerror(errno));
        return result;
    }

    template<class T>
    static void request(int fd, unsigned long cmd, T &params)
    {
        if (ioctl(fd, cmd, &params) < 0)
            throw std::runtime_error("UVM ioctl " + std::to_string(cmd) + ": " + std::strerror(errno));
        if (params.rmStatus != NV_OK)
            throw std::runtime_error("UVM ioctl " + std::to_string(cmd) +
                                     " returned status " + std::to_string(params.rmStatus));
    }

    void attach(void *queue, unsigned capacity, void *control)
    {
        DIR *directory = opendir("/proc/self/fd");
        if (!directory)
            throw std::runtime_error("cannot inspect our own CUDA file descriptors");
        try {
            for (dirent *entry = readdir(directory); entry; entry = readdir(directory)) {
                char *end = nullptr;
                long fd = std::strtol(entry->d_name, &end, 10);
                if (*end || fd < 0)
                    continue;
                const std::string link = std::string("/proc/self/fd/") + entry->d_name;
                char target[128]{};
                const auto size = readlink(link.c_str(), target, sizeof(target) - 1);
                if (size < 0 || std::strcmp(target, "/dev/nvidia-uvm"))
                    continue;
                UVM_TOOLS_INIT_EVENT_TRACKER_PARAMS params{};
                params.queueBuffer = reinterpret_cast<NvU64>(queue);
                params.queueBufferSize = capacity;
                params.controlBuffer = reinterpret_cast<NvU64>(control);
                params.allProcessors = capacity == 0 ? 1 : 0;
                params.uvmFd = static_cast<NvU32>(fd);
                params.requestedVersion = UvmToolsEventQueueVersion_V2;
                if (ioctl(toolsFd, UVM_TOOLS_INIT_EVENT_TRACKER, &params) == 0 &&
                    params.rmStatus == NV_OK && params.grantedVersion == UvmToolsEventQueueVersion_V2) {
                    uvmFd = fcntl(static_cast<int>(fd), F_DUPFD_CLOEXEC, 0);
                    if (uvmFd < 0)
                        throw std::runtime_error("cannot retain UVM fd");
                    break;
                }
                if (params.rmStatus == NV_OK && params.grantedVersion != 0)
                    throw std::runtime_error("driver did not grant the V2 event queue");
            }
        } catch (...) {
            closedir(directory);
            throw;
        }
        closedir(directory);
        if (uvmFd < 0)
            throw std::runtime_error("unable to attach event tracker to this process's CUDA UVM VA space");
    }
};
}
