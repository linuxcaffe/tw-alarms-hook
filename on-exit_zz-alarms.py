#!/usr/bin/env python3
"""on-exit_zz-alarms.py: after a change that touches an alarm, run `alarms arm` (tw-alarms)

zz: after recurrence's on-exit, which may just have made the next instance. Acts on the tasks this
command changed; what no hook sees (sync, reboots) is the tick timer's job.
"""
import sys

changed = sys.stdin.read()
if not changed.strip():
    sys.exit(0)

import os

known = ''
if '"alarm"' not in changed:  # an alarm just removed, or a task whose date another's alarm follows?
    base = os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state')
    try:
        with open(os.path.join(base, 'tw-alarms', 'state.json')) as f:
            known = f.read()
    except OSError:
        sys.exit(0)
    import re
    if not any(u[:8] in known for u in re.findall(r'"uuid":"([0-9a-f-]{36})"', changed)):
        sys.exit(0)

import subprocess
here = os.path.dirname(os.path.realpath(__file__))
task_dir = os.environ.get('TW_TASK_DIR') or os.path.expanduser('~/.task')
for path in (os.path.join(here, 'alarms'), os.path.join(task_dir, 'scripts', 'alarms')):
    if os.path.isfile(path):
        try:
            r = subprocess.run([sys.executable, path, 'arm'], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=20)
            if r.returncode:
                print(r.stderr.strip())
        except Exception as e:
            print(f'alarms: {e}')
        break
sys.exit(0)
