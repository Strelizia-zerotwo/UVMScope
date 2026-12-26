#include <uvmscope/tracer.hpp>
#include <iostream>

int main()
{
    uvmscope::Tracer inactive("unused");
    try { inactive.stop(); return 1; } catch (const std::logic_error &) {}
    UvmEventEntry_V2 queue[8]{};
    UvmToolsEventControlData_V2 ctrl{};
    ctrl.get_behind = 6;
    ctrl.put_behind = 3;
    auto &fault = queue[6].eventData.gpuFault;
    fault.eventType = UvmEventTypeGpuFault;
    fault.address = 0x1000;
    fault.clientType = 1;
    fault.clientId = 7;
    fault.gpcId = 3;
    fault.gpuIndex = 9;
    fault.batchId = 15;
    auto &copy = queue[7].eventData.migration;
    copy.eventType = UvmEventTypeMigration;
    copy.address = 0x1000;
    copy.migratedBytes = 8192;
    copy.dstIndex = 9;
    auto &dup = queue[0].eventData.readDuplicate;
    dup.eventType = UvmEventTypeReadDuplicate;
    dup.processors[0] = 514;
    dup.size = 4096;
    dup.address = 0x1000;
    auto &inv = queue[1].eventData.readDuplicateInvalidate;
    inv.eventType = UvmEventTypeReadDuplicateInvalidate;
    inv.residentIndex = 9;
    inv.size = 4096;
    inv.address = 0x1000;
    auto &replay = queue[2].eventData.gpuFaultReplay;
    replay.eventType = UvmEventTypeGpuFaultReplay;
    replay.gpuIndex = 9;
    replay.clientType = 1;
    replay.batchId = 15;
    auto *f = std::tmpfile();
    if (!f || uvmscope::detail::drain(f, queue, ctrl, 8) != 5 ||
        ctrl.get_behind != 3 || ctrl.get_ahead != 3 ||
        uvmscope::detail::drain(f, queue, ctrl, 8)) return 2;
    std::rewind(f);
    char buf[512]{};
    auto size = std::fread(buf, 1, sizeof(buf), f);
    std::fclose(f);
    if (std::string(buf, size) !=
        "fault,0,0x1000,0,15,9,1,0,0,3,7\n"
        "migration,0,0x1000,8192,0,9,0,0,0\n"
        "duplicate,0,0x1000,4096,1|9\n"
        "invalidate,0,0x1000,4096,9\n"
        "replay,0,0,15,9,1\n") return 3;
    UvmEventEntry_V2 extra[8]{};
    auto &cpu = extra[3].eventData.cpuFault;
    cpu.eventType = UvmEventTypeCpuFault;
    cpu.address = 4096;
    cpu.timeStamp = 2;
    cpu.pc = 0xabcdef1234567890ULL;
    cpu.pid = 23;
    cpu.threadId = 37;
    cpu.accessType = 2;
    auto &fatal = extra[4].eventData.fatalFault;
    fatal.eventType = UvmEventTypeFatalFault;
    fatal.processorIndex = 9;
    fatal.address = 4096;
    fatal.faultType = 6;
    fatal.accessType = 1;
    fatal.reason = 7;
    auto &thrash = extra[5].eventData.thrashing;
    thrash.eventType = UvmEventTypeThrashingDetected;
    thrash.address = 4096;
    thrash.size = 4096;
    thrash.processors[0] = 513;
    auto &start = extra[6].eventData.throttlingStart;
    start.eventType = UvmEventTypeThrottlingStart;
    start.timeStamp = 3;
    start.processorIndex = 9;
    start.address = 4096;
    auto &end = extra[7].eventData.throttlingEnd;
    end.eventType = UvmEventTypeThrottlingEnd;
    end.timeStamp = 12;
    end.processorIndex = 9;
    end.address = 4096;
    auto &remote = extra[0].eventData.mapRemote;
    remote.eventType = UvmEventTypeMapRemote;
    remote.address = 4096;
    remote.size = 4096;
    remote.srcIndex = 9;
    remote.dstIndex = 1;
    remote.mapRemoteCause = 2;
    remote.timeStampGpu = 42;
    extra[1].eventData.fatalFault = fatal;
    extra[1].eventData.fatalFault.processorIndex = 0;
    ctrl.put_behind = 2;
    f = std::tmpfile();
    if (!f || uvmscope::detail::drain(f, extra, ctrl, 8) != 7) return 4;
    std::rewind(f);
    char out[512]{};
    size = std::fread(out, 1, sizeof(out), f);
    std::fclose(f);
    if (std::string(out, size) !=
        "cpu_fault,2,0x1000,2,23,37,0xabcdef1234567890\n"
        "fatal_fault,0,0x1000,9,1,6,7\n"
        "thrashing,0,0x1000,4096,0|9\n"
        "throttle_start,3,0x1000,9\n"
        "throttle_end,12,0x1000,9\n"
        "map_remote,0,0x1000,4096,9,1,2,42\n"
        "fatal_fault,0,0x1000,0,1,,7\n") return 5;
    std::cout << "uvmscope,2,v2,synthetic,8,0," << uvmscope::events::full << "\n"
              << buf << out << "checkpoint,stop,0\nend,12,0\n";
}
