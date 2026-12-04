# Role A handoff

Start with [first.md](../traces/first.md) for the original hello trace. The six primary workload samples in `traces/` each have a `.kev`, the unedited Ubuntu `traceprinter` output and an `.expected.json` with event lines and independent workload measurements. [repeat-runs.json](../traces/repeat-runs.json) has the measurements from all 18 runs, three per mode. Give the detector the trace text. Use the expected JSON to check its findings.

## Reproduce a capture

The workload samples ran on QNX 8.0.0 for x86-64, built with QNX SDP 8.0 and `qcc -Vgcc_ntox86_64` (GCC 12.2.0). Ubuntu's QEMU 8.2.2 ran one vCPU, 1 GiB RAM and the existing instrumented IFS. The first hello trace came from KVM. The workload runs used TCG because the command sandbox had no `/dev/kvm`.

Use a licensed Ubuntu host with the SDK, QEMU, GNU Make and Python 3 with `pexpect`. The existing image was built in `~/qnx-vm` with `mkqnximage --type=qemu --arch=x86_64 --build`. The capture runner expects `output/ifs.bin` and the flat `output/disk-qemu` from that image layout. The guest needs a root serial shell and `tracelogger`, `base64` and `wc`.

```sh
source ~/qnx800/qnxsdp-env.sh
cd /mnt/QNX_project/tracedoctor
make -C workload
./capture/run.sh sched_latency
./capture/run.sh sched_latency --fixed
./capture/run.sh prio_inversion
./capture/run.sh prio_inversion --fixed
./capture/run.sh slow_ipc
./capture/run.sh slow_ipc --fixed
```

Set `QNX_VM` to use another image directory. The runner boots a disposable disk copy and transfers the workload and trace as base64 over serial. Use a clean, bootable disk image as the source when building a new setup. The runner defaults to TCG. Hosts with KVM access can set `QNX_ACCEL=kvm`. Each invocation creates a fresh directory under `traces/`, starts `tracelogger -w -s 2`, runs the workload a second into the capture, waits for the logger and checks the byte count on transfer. Ubuntu decodes the file with `traceprinter -f trace.kev -o trace.txt`.

On this VM, the sandbox could read the installed license configuration but the SDK tools stalled using it in place. A private writable copy of the existing activated configuration let both tools finish. Use these commands in the same shell after sourcing the SDK if you encounter that sandbox condition.

```sh
role_a_qnx_cfg=$(mktemp -d /tmp/qnx-license-config.XXXXXX)
cp -a "$QNX_CONFIGURATION/license" "$QNX_CONFIGURATION/qconfig" "$role_a_qnx_cfg/"
export QNX_CONFIGURATION="$role_a_qnx_cfg"
export QNX_CONFIGURATION_EXCLUSIVE="$role_a_qnx_cfg"
```

## What the workload traces show

| Interval from QNX events | Buggy, three runs | Fixed, three runs |
| --- | ---: | ---: |
| Periodic thread, first `THREADY` after `THNANOSLEEP` to `THRUNNING` | 42.07 to 45.00 ms | 12.25 to 44.05 µs |
| High-priority thread, `THMUTEX` to `THREADY` | 76.66 to 77.25 ms | 15.12 to 15.21 ms |
| IPC client, `THREPLY` to `THREADY` | 50.42 to 57.55 ms | 57.22 to 144.74 µs |

- Scheduling. The trace shows the priority-30 spinner dispatched while the priority-20 periodic thread waited READY in all three buggy runs. The fix lowers only the spinner to priority 10. The periodic thread checks six 10 ms deadlines and reports an aggregate. [Fixed run 2](../traces/sched_latency-fixed-2.expected.json) missed two deadlines despite a 12.25 µs first dispatch delay. Its later sleep-to-READY interval was 57.14 ms (TID 2, PID 995347, `0x1c811531a1` to `0x1c89f99053`), followed by a 1.76 ms dispatch delay. The reason for the late wakeup is unresolved. A separate run through `capture/run.sh` also missed three deadlines in fixed mode, with a 32.70 µs first dispatch delay.
- Inversion. The high thread's lock call and the low thread's unlock call carry the same `sync_p`. The code takes the mutex on low before releasing high. The unlock appears under low's running context, which also supports the ownership inference. Mid ran with low READY and high blocked in all buggy runs. With inheritance, low ran at priority 30 and mid first ran after high became READY.
- IPC. The server was already waiting in `THRECEIVE` for request 42. The client went straight to `THREPLY` in all six runs. Match the send, receive and reply using the request value and `rcvid` in the adjacent kernel and communication events. The fixed server enqueues the job and acknowledges it. Each run returns ACK 42 and completes job 42 once. Application completion took 50.43 to 57.57 ms in the buggy runs and 51.26 to 52.04 ms in the fixed runs. The change brings the acknowledgement forward while the job still takes about 50 ms.

All timing comes from this nested VM. Convert each trace's own cycle timestamps using its `TRACE_CYCLES_PER_SEC` header. Process creation and destruction bracket the measured workload in each run. The application summaries are separate from the trace and provide deadline and completion checks.

## Footage for C

[Priority inversion clip](../footage/priority-inversion.webm) shows the actual guest boot, both runs and the host transfer and decode. The silent clip runs 20.6 seconds with the idle waits trimmed. The workload reported `high_wait_us=76668` and `high_wait_us=15363` in these two recording runs. Use the [terminal recording](../footage/priority-inversion.cast) if you need the untrimmed output.

QNX documents the [thread-state labels](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.sat/topic/events_Thread_class.html), [wide capture options](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/tracelogger.html) and [cycle timestamp format](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/traceprinter.html).
