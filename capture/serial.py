import base64
import os
from pathlib import Path
import shlex
import shutil
import sys
from tempfile import TemporaryDirectory

import pexpect


def command(guest, line):
    guest.sendline(b'printf "\\n__begin\\n"; ' + line.encode() + b'; printf "\\n__status=%d\\n" $?')
    guest.expect(rb'\r+\n__begin\r+\n')
    guest.expect(rb'\r+\n__status=([0-9]+)\r+\n')
    output = guest.before.replace(b'\r', b'').strip()
    if guest.match[1] != b'0':
        raise RuntimeError(f"Guest command failed: {line}\n{output[-2000:]!r}")
    guest.expect_exact(b'# ')
    return output


def upload(guest, source, destination):
    encoded = base64.b64encode(source.read_bytes()).decode()
    command(guest, f': > {destination}.b64')
    for offset in range(0, len(encoded), 720):
        command(guest, f'echo {encoded[offset:offset+720]} >> {destination}.b64')
    command(guest, f'base64 -d {destination}.b64 > {destination}')


def capture(guest, scenario, output, flags):
    guest.expect_exact(b'Startup complete', timeout=75)
    for line in guest.before.replace(b'\r', b'').splitlines():
        if line.startswith(b'---> Starting ') and b'sshd' not in line:
            print(line.decode(), flush=True)
    print('Startup complete', flush=True)
    guest.sendline()
    guest.expect_exact(b'# ')
    print(command(guest, 'uname -a').decode(), flush=True)
    program = f'/tmp/{scenario}'
    upload(guest, Path('workload') / scenario, program)
    upload(guest, Path('capture/target.sh'), '/tmp/capture.sh')
    command(guest, f'chmod +x {program}')
    trace = '/dev/shmem/workload.kev'
    line = f'sh /tmp/capture.sh {trace} {program}'
    if flags:
        line += f' {shlex.quote(flags)}'
    print(line, flush=True)
    summary = command(guest, line)
    print(summary.decode(), flush=True)
    (output / 'workload.log').write_bytes(summary + b'\n')
    length = int(command(guest, f'wc -c < {trace}'))
    body = command(guest, f'base64 {trace}')
    data = base64.b64decode(b''.join(body.splitlines()), validate=True)
    if len(data) != length or not data.startswith(b'TRACE_HEADER_BEGIN::'):
        raise ValueError('Invalid trace transfer')
    (output / 'trace.kev').write_bytes(data)
    print(f'Transferred {length} bytes to {output / "trace.kev"}', flush=True)


def main():
    scenario, output, flags = sys.argv[1:]
    vm = Path(os.environ.get('QNX_VM', str(Path.home() / 'qnx-vm'))) / 'output'
    accel = os.environ.get('QNX_ACCEL', 'tcg')
    cpu = 'host' if accel == 'kvm' else 'max'
    with TemporaryDirectory(prefix='trace-doctor-') as temporary:
        disk = Path(temporary) / 'disk-qemu'
        shutil.copyfile(vm / 'disk-qemu', disk)
        guest = pexpect.spawn('qemu-system-x86_64', [
            '-accel', accel, '-cpu', cpu, '-smp', '1', '-m', '1G',
            '-kernel', str(vm / 'ifs.bin'), '-drive', f'file={disk},format=raw,if=ide',
            '-nic', 'none', '-display', 'none', '-serial', 'stdio',
        ], timeout=45)
        guest.delaybeforesend = 0.004
        try:
            capture(guest, scenario, Path(output), flags)
        finally:
            guest.close(force=True)


if __name__ == '__main__':
    main()
