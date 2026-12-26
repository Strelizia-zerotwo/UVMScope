#include <uvmscope/counters.hpp>
#include <uvmscope/invalidations.hpp>
#include <uvmscope/tracer.hpp>
#include <type_traits>

int main()
{
    using namespace uvmscope;
    static_assert(!std::is_copy_constructible_v<Counters>);
    static_assert(!std::is_copy_constructible_v<Invalidations>);
    static_assert(!std::is_copy_constructible_v<Tracer>);
    static_assert(counters::basic == 519);
    static_assert(events::replicas == 384);
    try { Counters x(0); return 1; } catch (const std::invalid_argument &) {}
    try { Counters x(1ull<<8); return 2; } catch (const std::invalid_argument &) {}
    try { Invalidations x(22); return 3; } catch (const std::invalid_argument &) {}
    try { Invalidations x(0); return 4; } catch (const std::invalid_argument &) {}
    return 0;
}
