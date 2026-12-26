/*
 * One clock for the printer's computer, its two MCU boards and the filament box.
 *
 * It goes like the clock on the wall as long as the emulated processor finds time to
 * rest. When it is busy for longer without a break, the clock goes as much slower as this
 * computer is too slow. So the printer is in slow motion for that time. Otherwise the
 * MCUs, which are easy to emulate, would run ahead of the printer's software, and stop
 * because its commands come too late.
 *
 * It is a file in shared memory, made by clock.py. Only QEMU changes it, see clock.c.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef K3M_CLOCK_H
#define K3M_CLOCK_H

#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

struct shared_clock {
    uint32_t changes, pad;  /* odd while it is being written */
    int64_t wall, time;     /* ns: CLOCK_MONOTONIC and this clock at the last change */
    int64_t normal;         /* ns after that, from when on it goes slower */
    int64_t slow;           /* how much, 1000 = not at all */
};

static inline struct shared_clock *shared_clock_open(const char *path)
{
    int fd = open(path, O_RDWR);
    void *map = fd < 0 ? MAP_FAILED : mmap(NULL, sizeof(struct shared_clock),
                                           PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);

    if (fd >= 0) {
        close(fd);
    }
    return map == MAP_FAILED ? NULL : map;
}

static inline int64_t shared_clock_wall(void)
{
    struct timespec ts;

    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000000000LL + ts.tv_nsec;
}

/* Copies a state that belongs together. Returns how long ago it began. */
static inline int64_t shared_clock_read(struct shared_clock *c, struct shared_clock *copy)
{
    uint32_t changes;
    int64_t since;

    do {
        do {
            changes = __atomic_load_n(&c->changes, __ATOMIC_ACQUIRE);
        } while (changes & 1);
        copy->wall = __atomic_load_n(&c->wall, __ATOMIC_RELAXED);
        copy->time = __atomic_load_n(&c->time, __ATOMIC_RELAXED);
        copy->normal = __atomic_load_n(&c->normal, __ATOMIC_RELAXED);
        copy->slow = __atomic_load_n(&c->slow, __ATOMIC_RELAXED);
        since = shared_clock_wall() - copy->wall;
        __atomic_thread_fence(__ATOMIC_ACQUIRE);
    } while (changes != __atomic_load_n(&c->changes, __ATOMIC_RELAXED));
    return since > 0 ? since : 0;
}

/* The time in ns, "since" ns after a state began */
static inline int64_t shared_clock_after(const struct shared_clock *state, int64_t since)
{
    if (since > state->normal) {
        since = state->normal + (since - state->normal) * 1000 / state->slow;
    }
    return state->time + since;
}

/* The time now, in ns */
static inline int64_t shared_clock_ns(struct shared_clock *c)
{
    struct shared_clock now;
    int64_t since = shared_clock_read(c, &now);

    return shared_clock_after(&now, since);
}

/* How long to wait on the wall for "ns" on this clock, as it goes now */
static inline int64_t shared_clock_wait(struct shared_clock *c, int64_t ns)
{
    struct shared_clock now;
    int64_t since = shared_clock_read(c, &now), normal = now.normal - since;

    if (ns <= normal) {
        return ns;
    }
    normal = normal > 0 ? normal : 0;
    return normal + (ns - normal) * now.slow / 1000;
}

#endif
