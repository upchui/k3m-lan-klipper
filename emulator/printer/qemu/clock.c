/*
 * Lets QEMU's virtual clock follow the shared clock, and tells that one when the
 * processor is busy. See clock.h.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "qemu/osdep.h"
#include "qapi/error.h"
#include "qemu/timer.h"
#include "system/cpu-timers.h"
#include "clock.h"
#include "rv1106.h"

#define BREAK (10 * SCALE_MS)       /* it should have a break after this time */
#define FOREVER INT64_MAX

static struct shared_clock *shared;
static bool real_time;

static int64_t clock_now(void)
{
    return shared_clock_ns(shared);
}

static int64_t clock_wait(int64_t ns)
{
    return shared_clock_wait(shared, ns);
}

/*
 * How much too slow this computer is, 1000 = fast enough. Emulating the printer's
 * processor needs about 4 GHz. A laptop that saves power can be at 1 GHz, and that
 * changes all the time. Each step of the loop has to wait for the one before, 4 cycles.
 */
static int64_t measure(void)
{
    int64_t best = INT64_MAX;
    uint32_t x = 1;

    for (int i = 0; i < 3; i++) {
        int64_t start = shared_clock_wall();
        for (int j = 0; j < 5000; j++) {
            x = x * 1664525 + 1013904223;
            asm volatile("" : "+r" (x));
        }
        best = MIN(best, shared_clock_wall() - start);
    }
    return MIN(MAX(best * 1000 / 5000, 1000), 10000);
}

/* The thread of the only processor comes here before and after each break, and
 * from time to time while it works */
static void clock_busy(bool busy)
{
    static int64_t measured, called, slow = 1000;
    struct shared_clock last;
    int64_t since = shared_clock_read(shared, &last), wall = last.wall + since;
    int64_t normal = busy && !real_time ? BREAK : FOREVER;

    /* It never rests for that long: its Linux has a timer that is faster */
    if (real_time && called && wall - called > 150 * SCALE_MS) {
        fprintf(stderr, "emulator: the printer stood still for %.2f s\n", (wall - called) / 1e9);
    }
    called = wall;
    if (last.normal != FOREVER && normal != FOREVER) {
        if (wall - measured < 250 * SCALE_MS) {
            return;                             /* nothing new */
        }
        normal = MAX(last.normal - since, 0);   /* is still busy */
    }
    if (normal != FOREVER && wall - measured >= 250 * SCALE_MS) {
        slow = (3 * slow + measure()) / 4;
        measured = wall;
    }
    __atomic_store_n(&shared->changes, shared->changes | 1, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&shared->wall, wall, __ATOMIC_RELAXED);
    __atomic_store_n(&shared->time, shared_clock_after(&last, since), __ATOMIC_RELAXED);
    __atomic_store_n(&shared->normal, normal, __ATOMIC_RELAXED);
    __atomic_store_n(&shared->slow, slow, __ATOMIC_RELAXED);
    __atomic_store_n(&shared->changes, shared->changes + 1, __ATOMIC_RELEASE);
    if (since > last.normal) {
        /* Whoever waits for a timer has reckoned with a slower clock */
        qemu_clock_notify(QEMU_CLOCK_VIRTUAL);
    }
}

/* For a tunnel: the Klipper at its other end has a clock of its own */
void rv1106_clock_set_real_time(bool on)
{
    real_time = on;
}

void rv1106_clock_open(const char *path)
{
    shared = shared_clock_open(path);
    if (!shared) {
        error_setg_errno(&error_fatal, errno, "no clock at %s", path);
        return;
    }
    clock_busy(false);
    machine_clock = clock_now;
    machine_clock_wait = clock_wait;
    machine_cpu_busy = clock_busy;
}
