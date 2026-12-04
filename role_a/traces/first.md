# First capture for B

[first.kev](first.kev) came from `/data/hello-1795373038.kev` on the original QNX 8.0.0 guest. I read the committed QNX6 inode from the disk without mounting it, then booted a separate disk copy and transferred the guest file over serial with `base64`. The two copies matched byte for byte. The original stayed attached to its guest.

[first.txt](first.txt) is the Ubuntu SDK output from `traceprinter -f traces/first.kev -o traces/first.txt`. The x86-64 QNX target build of `traceprinter` decoded the same file successfully as well.

| Line in first.txt | Evidence |
| --- | --- |
| 8771 | `t:0x4beff51e60 CPU:00 PROCESS :PROCCREATE_NAME` gives PID `593938`, parent PID `581634` and name `proc/boot/hello-qnx` on the following lines. |
| 8791 | `t:0x4beff5476c` puts PID `593938`, TID `1` in `THREADY`. |
| 8798 | `t:0x4beff58066` puts the same thread in `THRUNNING`. |

The timestamp difference is `0x38fa` (14,586 cycles). The header gives `TRACE_CYCLES_PER_SEC:: 2609871047`, so the interval is about 5.59 µs. This is one dispatch interval on the nested KVM guest.

Raw SHA-256 is `1fd6f677890182c1d35bcecb83a1e33caa2ca752669de0635bee3bc8b63211e8`
