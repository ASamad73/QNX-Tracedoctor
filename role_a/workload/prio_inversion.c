#include "common.h"
#include <semaphore.h>

static pthread_mutex_t lock;
static sem_t high_gate, mid_gate;
static int64_t wait_ns;

static void gate(int result, const char *operation)
{
    if (result == -1)
        check(errno, operation);
}

static void *low(void *unused)
{
    (void)unused;
    name_thread("low");
    check(pthread_mutex_lock(&lock), "low lock");
    // High preempts low here and blocks on the mutex before mid is released.
    gate(sem_post(&high_gate), "release high");
    gate(sem_post(&mid_gate), "release mid");
    work(15 * MS);
    check(pthread_mutex_unlock(&lock), "low unlock");
    return NULL;
}

static void *high(void *unused)
{
    (void)unused;
    name_thread("high");
    gate(sem_wait(&high_gate), "wait high");
    int64_t before = now(CLOCK_MONOTONIC);
    check(pthread_mutex_lock(&lock), "high lock");
    wait_ns = now(CLOCK_MONOTONIC) - before;
    check(pthread_mutex_unlock(&lock), "high unlock");
    return NULL;
}

static void *mid(void *unused)
{
    (void)unused;
    name_thread("mid");
    gate(sem_wait(&mid_gate), "wait mid");
    work(60 * MS);
    return NULL;
}

int main(int argc, char **argv)
{
    int fixed = fixed_mode(argc, argv);
    pthread_mutexattr_t attr;
    check(pthread_mutexattr_init(&attr), "mutexattr init");
    check(pthread_mutexattr_setprotocol(&attr, fixed ? PTHREAD_PRIO_INHERIT : PTHREAD_PRIO_NONE),
          "mutex protocol");
    check(pthread_mutex_init(&lock, &attr), "mutex init");
    check(pthread_mutexattr_destroy(&attr), "mutexattr destroy");
    gate(sem_init(&high_gate, 0, 0), "init high gate");
    gate(sem_init(&mid_gate, 0, 0), "init mid gate");

    pthread_t waiter = start(30, high, NULL);
    pthread_t load = start(20, mid, NULL);
    pthread_t owner = start(10, low, NULL);
    check(pthread_join(waiter, NULL), "join high");
    check(pthread_join(load, NULL), "join mid");
    check(pthread_join(owner, NULL), "join low");
    printf("pid=%d mutex=%p high_wait_us=%" PRId64 "\n",
           getpid(), (void *)&lock, wait_ns / 1000);

    gate(sem_destroy(&high_gate), "destroy high gate");
    gate(sem_destroy(&mid_gate), "destroy mid gate");
    check(pthread_mutex_destroy(&lock), "mutex destroy");
    return 0;
}
