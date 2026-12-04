#include "common.h"

enum { RELEASES = 6 };
static int64_t begin;
static int64_t response[RELEASES];

static void *periodic(void *unused)
{
    (void)unused;
    name_thread("periodic");
    for (int i = 0; i < RELEASES; ++i) {
        int64_t release = begin + (30 + i * 20) * MS;
        sleep_until(release);
        work(MS);
        response[i] = now(CLOCK_MONOTONIC) - release;
    }
    return NULL;
}

static void *spinner(void *unused)
{
    (void)unused;
    name_thread("spinner");
    sleep_until(begin + 10 * MS);
    work(60 * MS);
    return NULL;
}

int main(int argc, char **argv)
{
    int fixed = fixed_mode(argc, argv);
    begin = now(CLOCK_MONOTONIC) + 100 * MS;
    pthread_t task = start(20, periodic, NULL);
    pthread_t load = start(fixed ? 10 : 30, spinner, NULL);
    check(pthread_join(task, NULL), "join periodic");
    check(pthread_join(load, NULL), "join spinner");

    int missed = 0;
    int64_t worst = 0;
    for (int i = 0; i < RELEASES; ++i) {
        missed += response[i] > 10 * MS;
        if (worst < response[i])
            worst = response[i];
    }
    printf("pid=%d releases=%d deadline_us=10000 missed=%d worst_response_us=%" PRId64 "\n",
           getpid(), RELEASES, missed, worst / 1000);
    return 0;
}
