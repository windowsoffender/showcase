/* iOS 8 compatibility helpers shared by the Showcase binaries.
 *
 * clock_gettime(CLOCK_MONOTONIC) only exists from iOS 10; mach_absolute_time
 * is available on every iOS release and is the same clock underneath. */
#ifndef SHOWCASE_COMPAT_H
#define SHOWCASE_COMPAT_H

#include <stdint.h>
#include <mach/mach_time.h>

static inline uint64_t sc_monotonic_nanos(void) {
    static mach_timebase_info_data_t info;
    static int have_info;
    if (!have_info) {
        mach_timebase_info(&info);
        if (info.denom == 0) { info.numer = 1; info.denom = 1; }
        have_info = 1;
    }
    uint64_t ticks = mach_absolute_time();
    /* 32x32 -> 64 without overflowing: numer/denom are small on Apple silicon. */
    uint64_t whole = ticks / info.denom;
    uint64_t part = ticks % info.denom;
    return whole * info.numer + (part * info.numer) / info.denom;
}

#endif /* SHOWCASE_COMPAT_H */
