#include "common.h"
#include <semaphore.h>

static int channel;
static int fixed;
static int accepted_id;
static int completed_id;
static int completion_count;
static int64_t complete_ns;
static sem_t queued;

static int syscall_result(int result, const char *operation)
{
    if (result == -1)
        check(errno, operation);
    return result;
}

static void complete_job(void)
{
    work(50 * MS);
    completed_id = accepted_id;
    ++completion_count;
    complete_ns = now(CLOCK_MONOTONIC);
}

static void *worker(void *unused)
{
    (void)unused;
    name_thread("worker");
    syscall_result(sem_wait(&queued), "wait for queued job");
    complete_job();
    return NULL;
}

static void *server(void *unused)
{
    (void)unused;
    name_thread("server");
    int id;
    int rcvid = syscall_result(MsgReceive(channel, &id, sizeof id, NULL), "MsgReceive");
    if (rcvid == 0) {
        fputs("Unexpected pulse\n", stderr);
        exit(EXIT_FAILURE);
    }
    accepted_id = id;
    if (fixed)
        syscall_result(sem_post(&queued), "queue job");
    else
        complete_job();
    syscall_result(MsgReply(rcvid, 0, &id, sizeof id), "MsgReply");
    return NULL;
}

int main(int argc, char **argv)
{
    const int use_worker = fixed_mode(argc, argv);
    fixed = use_worker;
    name_thread("client");
    channel = syscall_result(ChannelCreate(0), "ChannelCreate");
    int coid = syscall_result(ConnectAttach(0, 0, channel, _NTO_SIDE_CHANNEL, 0),
                              "ConnectAttach");

    pthread_t background;
    if (use_worker) {
        syscall_result(sem_init(&queued, 0, 0), "init queue");
        background = start(10, worker, NULL);
    }
    pthread_t handler = start(25, server, NULL);
    struct sched_param client_priority = {.sched_priority = 20};
    check(pthread_setschedparam(pthread_self(), SCHED_FIFO, &client_priority),
          "set client scheduling");
    int request = 42;
    int reply = 0;
    int64_t sent = now(CLOCK_MONOTONIC);
    syscall_result(MsgSend(coid, &request, sizeof request, &reply, sizeof reply), "MsgSend");
    int64_t returned = now(CLOCK_MONOTONIC);

    check(pthread_join(handler, NULL), "join server");
    if (use_worker) {
        check(pthread_join(background, NULL), "join worker");
        syscall_result(sem_destroy(&queued), "destroy queue");
    }
    syscall_result(ConnectDetach(coid), "ConnectDetach");
    syscall_result(ChannelDestroy(channel), "ChannelDestroy");

    printf("pid=%d request=%d ack=%d completed=%d completions=%d ack_us=%" PRId64
           " completion_us=%" PRId64 "\n",
           getpid(), request, reply, completed_id, completion_count, (returned - sent) / 1000,
           (complete_ns - sent) / 1000);
    return reply == request && completed_id == request && completion_count == 1
        ? EXIT_SUCCESS : EXIT_FAILURE;
}
