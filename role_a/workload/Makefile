CC = qcc
CFLAGS = -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror
PROGRAMS = sched_latency prio_inversion slow_ipc

all: $(PROGRAMS)

%: %.c common.h
	$(CC) $(CFLAGS) -o $@ $<

clean:
	rm -f $(PROGRAMS)

.PHONY: all clean
