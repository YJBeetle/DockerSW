"""Real Wine startup boundary: attach must not create a host when none exists.

Run only inside an isolated container, or after its owned host has stopped.
This gate never stops processes, retries startup, or cleans someone else's host.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time


def inventory(timeout=10):
    result = subprocess.run(['ps', '-eo', 'pid,ppid,comm'], capture_output=True,
                            text=True, check=True, timeout=timeout)
    rows = []
    for line in result.stdout.splitlines()[1:]:
        pid, parent, name = line.strip().split(None, 2)
        if Path(name).name.casefold() in ('sldworks.exe', 'python.exe', 'pythonw.exe', 'swclid'):
            rows.append({'pid': int(pid), 'parent': int(parent), 'name': name})
    return {'raw': result.stdout, 'relevant': rows}


def verify(directory, cli, endpoint, *, wait_for_exit=False):
    directory.mkdir(parents=True, exist_ok=True)
    report = directory / 'attach-refusal.json'
    proof = {'completed': False, 'success': False, 'endpoint': endpoint,
             'startup_calls': 0, 'events': [], 'observed_sw_processes': [],
             'cleanup_performed': False}
    with report.open('x', encoding='utf-8'):
        pass

    def save():
        report.write_text(json.dumps(proof, ensure_ascii=False, indent=2) + '\n')

    def call(name, arguments, timeout):
        command = [cli, '--endpoint', endpoint, *arguments]
        stdout, stderr = directory / (name + '.stdout'), directory / (name + '.stderr')
        row = {'name': name, 'command': command}
        proof['events'].append(row)
        save()
        with stdout.open('xb') as out, stderr.open('xb') as err:
            result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=err, timeout=timeout)
        row.update(exit_code=result.returncode,
                   stdout_sha256=hashlib.sha256(stdout.read_bytes()).hexdigest(),
                   stderr_sha256=hashlib.sha256(stderr.read_bytes()).hexdigest())
        save()
        return result.returncode, json.loads(stdout.read_text(encoding='utf-8'))

    def require_stopped(name):
        code, value = call(name, ['--request-timeout', '2', 'daemon', 'status', '--json'], 10)
        if code == 0 or value.get('success') is not False or value.get('error', {}).get('code') != 'ConnectionRefusedError':
            raise AssertionError('Endpoint is not proven stopped: ' + name)

    monitor_stop = threading.Event()
    monitor_errors = []

    def monitor():
        while not monitor_stop.is_set():
            try:
                rows = inventory()['relevant']
                sw = [row for row in rows if Path(row['name']).name.casefold() == 'sldworks.exe']
                if sw:
                    proof['observed_sw_processes'].append(sw)
            except Exception as exc:
                monitor_errors.append(str(exc))
                return
            monitor_stop.wait(.1)

    thread = None
    save()
    try:
        proof['before'] = inventory()
        save()
        # The visible daemon's socket can close before its Wine processes exit.
        # Only the isolated post-smoke invocation may wait for this transition.
        if wait_for_exit and proof['before']['relevant']:
            started = time.monotonic()
            deadline = started + 30
            proof['exiting'] = proof['before']['relevant']
            print('Waiting up to 30s for visible host exit:', proof['exiting'], flush=True)
            try:
                while proof['before']['relevant']:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    time.sleep(min(.5, remaining))
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    proof['before'] = inventory(timeout=min(10, remaining))
            finally:
                proof['exit_wait_seconds'] = time.monotonic() - started
                save()
        if proof['before']['relevant']:
            raise AssertionError('Pre-existing SW/Windows Python process; no startup attempted')
        require_stopped('status-before')
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        proof['startup_calls'] = 1
        started = time.monotonic()
        code, value = call('attach-existing', ['daemon', 'start', '--attach-existing',
                           '--startup-timeout', '120', '--json'], 150)
        proof['startup_seconds'] = time.monotonic() - started
        if code == 0 or value.get('success') is not False or value.get('error', {}).get('code') != 'ExistingHostNotFound':
            raise AssertionError('Expected nonzero ExistingHostNotFound JSON')
        if value.get('cleanup_errors'):
            raise AssertionError('Startup returned cleanup errors')
        require_stopped('status-after')
    except Exception as exc:
        proof['first_failure'] = {'type': type(exc).__name__, 'message': str(exc)}
    finally:
        monitor_stop.set()
        if thread is not None:
            thread.join(timeout=12)
        try:
            proof['after'] = inventory()
            if proof['after']['relevant']:
                raise AssertionError('SW/Windows daemon processes remained')
            if proof['observed_sw_processes'] or monitor_errors:
                raise AssertionError('SW appeared during refusal, or process observation failed')
        except Exception as exc:
            proof.setdefault('first_failure', {'type': type(exc).__name__, 'message': str(exc)})
        proof['monitor_errors'] = monitor_errors
        proof['completed'] = True
        proof['success'] = 'first_failure' not in proof
        save()
    if not proof['success']:
        raise AssertionError(proof['first_failure'])
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--wait-for-exit', action='store_true',
                        help='Allow up to 30s for the preceding visible smoke host to exit')
    parser.add_argument('--cli-command', default='/usr/local/bin/swcli')
    parser.add_argument('--endpoint', default=os.environ.get('SWCLI_ENDPOINT', '127.0.0.1:18495'))
    args = parser.parse_args()
    verify(args.output_dir, args.cli_command, args.endpoint, wait_for_exit=args.wait_for_exit)


if __name__ == '__main__':
    main()
