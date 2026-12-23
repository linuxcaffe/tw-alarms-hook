#!/usr/bin/env python3
"""on-modify_zz-alarms.py: check alarm: and turn a time into a date (tw-alarms)

An offset (-15min, due-1h) stays as typed and follows the date; 5pm or 20min becomes a date and time.
Refuses an alarm that would ring while the task is hidden (before wait, after until).
zz: after time-defaults, so the dates it compares are the final ones.
"""
import sys

lines = sys.stdin.read().splitlines()
raw = lines[1]
args = next((a for a in sys.argv[1:] if a.startswith('args:')), '')
if '"alarm"' not in raw and ' alarm:' not in args:  # the usual case: nothing imported
    print(raw)
    sys.exit(0)

import json
import os


def load():
    from importlib.machinery import SourceFileLoader
    from importlib.util import module_from_spec, spec_from_loader
    here = os.path.dirname(os.path.realpath(__file__))
    task_dir = os.environ.get('TW_TASK_DIR') or os.path.expanduser('~/.task')
    path = next(p for p in (os.path.join(here, 'alarms'), os.path.join(task_dir, 'scripts', 'alarms'))
                if os.path.isfile(p))
    loader = SourceFileLoader('alarms', path)
    module = module_from_spec(spec_from_loader('alarms', loader))
    loader.exec_module(module)
    return module


task = json.loads(raw)
note = None
# Taskwarrior replaces a bare alarm:due by the date (before time-defaults) or, typed before due:,
# by nothing; what was meant is in the command line
for word in args.split(' -- ', 1)[0].split():
    if word in ('alarm:due', 'alarm:scheduled', 'alarm:sched'):
        task['alarm'] = word[6:]
if task.get('alarm'):
    try:
        alarms = load()
        try:
            note = alarms.hook(task, json.loads(lines[0]))
        except alarms.Refused as e:
            print(f'alarms: {e}')
            sys.exit(1)
    except Exception as e:  # never stop the user's command over our own trouble
        print(f'alarms: {e}', file=sys.stderr)
print(json.dumps(task))
if note:
    print(f'alarms: {note}')
