#ifndef WORKLOAD_COMMON_H
#define WORKLOAD_COMMON_H

#include <errno.h>
#include <inttypes.h>
#include <pthread.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#define MS INT64_C(1000000)

static inline void check(int error, const char *operation)
{
    if (error) {
        fprintf(stderr, "%s: %s\n", operation, strerror(error));
        exit(EXIT_FAILURE);
    }
}

static inline int64_t now(clockid_t clock)
{
    struct timespec ts;
    if (clock_gettime(clock, &ts) == -1) {
        perror("clock_gettime");
        exit(EXIT_FAILURE);
    }
    return ts.tv_sec * INT64_C(1000000000) + ts.tv_nsec;
}

static inline void sleep_until(int64_t ns)
{
    struct timespec ts = {ns / 1000000000, ns % 1000000000};
    check(clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &ts, NULL),
          "clock_nanosleep");
}

static inline void work(int64_t duration)
{
    int64_t end = now(CLOCK_THREAD_CPUTIME_ID) + duration;
    do {
        for (volatile unsigned i = 0; i < 50000; ++i) {}
    } while (now(CLOCK_THREAD_CPUTIME_ID) < end);
}

static inline void name_thread(const char *name)
{
    check(pthread_setname_np(pthread_self(), name), "pthread_setname_np");
}

static inline pthread_t start(int priority, void *(*entry)(void *), void *arg)
{
    pthread_attr_t attr;
    struct sched_param param = {.sched_priority = priority};
    pthread_t thread;
    check(pthread_attr_init(&attr), "pthread_attr_init");
    check(pthread_attr_setschedpolicy(&attr, SCHED_FIFO), "setschedpolicy");
    check(pthread_attr_setschedparam(&attr, &param), "setschedparam");
    check(pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED), "setinheritsched");
    check(pthread_create(&thread, &attr, entry, arg), "pthread_create");
    check(pthread_attr_destroy(&attr), "pthread_attr_destroy");
    return thread;
}

static inline int fixed_mode(int argc, char **argv)
{
    if (argc == 1)
        return 0;
    if (argc == 2 && strcmp(argv[1], "--fixed") == 0)
        return 1;
    fprintf(stderr, "usage: %s [--fixed]\n", argv[0]);
    exit(EXIT_FAILURE);
}

#endif
