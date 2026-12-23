"""Runs the real task with the real hooks on scratch data; systemd, notify-send and paplay are fakes."""
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FAKE = '''#!/bin/sh
echo "$(basename "$0") $*" >> "$FAKE_LOG"
[ -e "$FAKE_LOG.fail-$(basename "$0")" ] && { echo "fake failure" >&2; exit 1; }
exit 0
'''


class Box:
    def __init__(self, tmp):
        self.dir, self.log = tmp, tmp / 'log'
        td = tmp / 'task'
        for d in ('hooks', 'config', 'scripts'):
            (td / d).mkdir(parents=True)
        (tmp / 'bin').mkdir()
        for name in ('systemd-run', 'systemctl', 'notify-send', 'paplay'):
            p = tmp / 'bin' / name
            p.write_text(FAKE)
            p.chmod(0o755)
        # as installed: hooks in hooks/, the script in scripts/
        for h in REPO.glob('on-*.py'):
            shutil.copy(h, td / 'hooks')
        shutil.copy(REPO / 'alarms', td / 'scripts')
        shutil.copy(REPO / 'alarm.rc', td / 'config')
        (td / 'rc').write_text(f'data.location={td}\nhooks.location={td}/hooks\nconfirmation=no\n'
                               f'recurrence=no\nuda.rtemplate.type=string\n'
                               f'include {td}/config/alarm.rc\n')
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(('TW_', 'TASK'))}
        self.env.update(TW_TASK_DIR=str(td), TASKRC=str(td / 'rc'), XDG_STATE_HOME=str(tmp / 'state'),
                        FAKE_LOG=str(self.log), PATH=f"{tmp / 'bin'}:{os.environ['PATH']}")
        self.td = td

    def sh(self, *cmd):
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL)

    def task(self, *args, ok=True):
        r = self.sh('task', *args)
        assert (r.returncode == 0) == ok, r.stdout + r.stderr
        return r.stdout + r.stderr

    def alarms(self, *args):
        return self.sh(str(self.td / 'scripts' / 'alarms'), *args)

    def get(self, n=0, *args):
        return json.loads(self.sh('task', 'rc.hooks=off', 'rc.verbose=nothing', *args, 'export').stdout)[n]

    def calls(self, name=''):
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        return [l for l in lines if l.startswith(name)]

    @property
    def state(self):
        return json.loads((self.dir / 'state/tw-alarms/state.json').read_text())

    def make_due(self):
        """Pretend time has passed: the one alarm, and the state, move into the past."""
        past = datetime.now().replace(microsecond=0) - timedelta(seconds=30)
        u = self.get()['uuid']
        self.sh('task', 'rc.hooks=off', u, 'modify', f'alarm:{past.isoformat()}')
        (self.dir / 'state/tw-alarms/state.json').write_text(
            json.dumps({'set': {u: int(past.timestamp())}, 'timer': None}))
        self.log.unlink(missing_ok=True)


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def local(t):
    return datetime.strptime(t + '+0000', '%Y%m%dT%H%M%SZ%z').astimezone().replace(tzinfo=None)


def day(n):
    return (datetime.now() + timedelta(days=n)).strftime('%Y-%m-%d')


# What was typed, what is stored

@pytest.mark.parametrize('typed,want', [
    ('tomorrow+9h', f'{day(1)}T09:00:00'),
    (f'{day(3)}T15:30', f'{day(3)}T15:30:00'),
    ('tomorrow', f'{day(1)}T09:00:00'),            # a day alone gets alarm.time
    (f'{day(2)}T00:00', f'{day(2)}T00:00:00'),     # midnight typed is midnight meant
])
def test_fixed_times(box, typed, want):
    out = box.task('add', 'x', f'alarm:{typed}')
    assert box.get()['alarm'] == want
    assert 'alarms: alarm ' in out


def test_length_counts_from_now(box):
    box.task('add', 'tea', 'alarm:20min')
    assert abs((datetime.fromisoformat(box.get()['alarm']) - datetime.now()).total_seconds() - 1200) < 10


@pytest.mark.parametrize('typed,secs', [('-15min', -900), ('due-1h', -3600), ('due+10min', 600), ('due', 0),
                                        ('due-PT5M', -300)])
def test_offset_is_kept_and_counts_from_due(box, typed, secs):
    box.task('add', 'x', f'alarm:{typed}', f'due:{day(2)}T12:00')   # alarm first: order doesn't matter
    t = box.get()
    assert t['alarm'] == typed
    assert box.state['set'][t['uuid']] == int(local(t['due']).timestamp()) + secs


def test_offset_from_scheduled(box):
    box.task('add', 'x', f'sched:{day(2)}T12:00', 'alarm:-1h')
    t = box.get()
    assert box.state['set'][t['uuid']] == int(local(t['scheduled']).timestamp()) - 3600


@pytest.mark.parametrize('bad', ['garbage', 'fri 3pm', 'due-tomorrow', 'rc.hooks=on', '1230', '-x'])
def test_refused(box, bad):
    assert 'alarms:' in box.task('add', 'x', f'alarm:{bad}', ok=False)
    assert box.sh('task', 'rc.hooks=off', 'rc.verbose=nothing', 'export').stdout.strip() in ('[]', '[\n]')


def test_past_time_is_noted_and_not_set(box):
    assert 'will not ring' in box.task('add', 'x', f'alarm:{day(-1)}T10:00')
    assert box.state['set'] == {}


def test_text_that_mentions_alarm_is_left_alone(box):
    box.task('add', 'fix the "alarm" code')
    assert 'alarm' not in box.get()


# Only while the task is visible

def test_not_before_wait(box):
    out = box.task('add', 'x', f'wait:{day(5)}', f'alarm:{day(3)}T10:00', ok=False)
    assert 'before wait' in out
    box.task('add', 'x', f'wait:{day(3)}', f'alarm:{day(3)}T10:00')


def test_not_after_until(box):
    out = box.task('add', 'x', f'until:{day(3)}', f'alarm:{day(5)}T10:00', ok=False)
    assert 'after until' in out
    box.task('add', 'x', f'until:{day(5)}', f'alarm:{day(3)}T10:00')


def test_offset_is_guarded_too(box):
    box.task('add', 'x', f'due:{day(5)}T12:00', f'wait:{day(4)}T00:00', 'alarm:-2d', ok=False)


@pytest.mark.parametrize('dates,change', [
    (f'alarm:{day(4)}T10:00', f'wait:{day(6)}'),
    (f'alarm:{day(4)}T10:00', f'until:{day(3)}'),
    (f'due:{day(5)}T12:00 until:{day(6)} alarm:due+1h', f'due:{day(5)}T23:30'),
])
def test_a_date_change_cant_strand_an_alarm(box, dates, change):
    box.task('add', 'x', *dates.split())
    before = box.get()
    assert 'hidden' in box.task('1', 'modify', *change.split(), ok=False)
    assert box.get() == before
    box.task('1', 'modify', *change.split(), 'alarm:')


def test_an_old_clash_doesnt_block_other_edits(box):
    box.task('add', 'x', f'alarm:{day(3)}T10:00')
    box.sh('task', 'rc.hooks=off', '1', 'modify', f'until:{day(2)}')
    box.task('1', 'modify', 'project:home')
    box.task('1', 'done')


def test_a_recurrence_instance_is_never_refused(box):
    box.task('add', 'x', 'rtemplate:abc', f'due:{day(5)}T12:00', f'wait:{day(4)}T00:00', 'alarm:-2d')


# Recurring (the real recurrence-overhaul hook)

RECUR = REPO.parent / 'tw-recurrence_overhaul-hook'


@pytest.fixture
def rbox(box):
    if not (RECUR / 'on-exit_recurrence.py').is_file():
        pytest.skip('needs ../tw-recurrence_overhaul-hook')
    for f in RECUR.glob('*recurrence*.py'):
        shutil.copy(f, box.td / 'hooks')
    (box.td / 'hooks' / 'on-modify_recurrence.py').symlink_to('on-add_recurrence.py')
    shutil.copy(RECUR / 'recurrence.rc', box.td / 'config')
    with open(box.td / 'rc', 'a') as f:
        f.write(f'include {box.td}/config/recurrence.rc\n')
    return box


def test_each_instance_counts_from_its_own_due(rbox):
    rbox.task('add', 'Pills', 'r:daily', f'due:{day(1)}T08:00', 'alarm:-10min')
    for n in (1, 2):
        due = datetime.fromisoformat(f'{day(n)}T08:00')
        assert list(rbox.state['set'].values()) == [int(due.timestamp()) - 600]
        rbox.task(rbox.get(0, 'status:pending')['uuid'], 'done')


def test_fixed_time_on_a_template_becomes_an_offset(rbox):
    out = rbox.task('add', 'Bins', 'r:weekly', f'due:{day(2)}T08:00', f'alarm:{day(1)}T20:30')
    assert rbox.get(0, 'status:recurring')['alarm'] == 'due-690min'
    assert rbox.get(0, 'status:pending')['alarm'] == 'due-690min'
    assert 'for each one' in out


def test_alarm_given_to_a_template_later(rbox):
    rbox.task('add', 'Bins', 'r:weekly', f'due:{day(2)}T08:00')
    rbox.task(rbox.get(0, 'status:recurring')['uuid'], 'modify', f'alarm:{day(2)}T07:00')
    assert rbox.get(0, 'status:recurring')['alarm'] == 'due-1h'


def test_template_guardrail(rbox):
    out = rbox.task('add', 'x', 'r:daily', f'due:{day(1)}T08:00', 'rwait:due-2h', 'alarm:-3h', ok=False)
    assert 'before wait' in out
    rbox.task('add', 'x', 'r:daily', f'due:{day(1)}T08:00', 'rwait:due-2h', 'alarm:-1h')


def test_expired_instance_is_followed_without_a_command(rbox):
    rbox.task('add', 'Pills', 'r:daily', f'due:{day(1)}T08:00', 'runtil:due+20h', 'alarm:-10min')
    first = rbox.get(0, 'status:pending')
    soon = (datetime.utcnow() + timedelta(seconds=2)).strftime('%Y-%m-%dT%H:%M:%SZ')
    r = rbox.sh('task', 'rc.hooks=off', first['uuid'], 'modify', f'due:{soon}', f'until:{soon}')
    assert r.returncode == 0, r.stderr
    time.sleep(3.2)
    assert rbox.alarms('ring').returncode == 0
    rbox.alarms('ring')
    assert first['uuid'] not in rbox.state['set'] and len(rbox.state['set']) == 1


def test_says_that_an_undone_one_holds_up_the_next(rbox):
    out = rbox.task('add', 'Pills', 'r:daily', f'due:{day(1)}T08:00', 'alarm:-10min')
    assert 'waits until this one is done' in out
    out = rbox.task('add', 'Pills', 'r:daily', f'due:{day(1)}T08:00', 'runtil:due+20h', 'alarm:-10min')
    assert 'waits' not in out


# Setting the timer

def test_one_timer_for_the_first_alarm(box):
    box.task('add', 'later', f'alarm:{day(3)}T10:00')
    box.task('add', 'sooner', f'alarm:{day(2)}T10:00')
    first = int(datetime.fromisoformat(f'{day(2)}T10:00').timestamp())
    assert box.state['timer'] == first
    assert f'--on-calendar=@{first}' in box.calls('systemd-run')[-1]
    assert any('stop' in c for c in box.calls('systemctl'))


def test_timer_follows_due(box):
    box.task('add', 'x', f'due:{day(2)}T12:00', 'alarm:-1h')
    was = box.state['timer']
    box.task('1', 'modify', f'due:{day(3)}T12:00')
    assert box.state['timer'] - was > 80000


@pytest.mark.parametrize('how', [('done',), ('delete',), ('modify', 'alarm:')])
def test_cancelled(box, how):
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    box.task('1', *how)
    assert box.state == {'set': {}, 'timer': None}


def test_other_tasks_dont_wake_it(box):
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    n = len(box.calls())
    box.task('add', 'plain')
    box.task('list', 'rc.verbose=nothing')
    assert len(box.calls()) == n


def test_waiting_task_still_has_its_alarm(box):
    box.task('add', 'x', f'wait:{day(1)}', f'alarm:{day(2)}T10:00')
    assert len(box.state['set']) == 1


def test_a_failing_task_doesnt_cancel_everything(box):
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    before = box.state
    box.env['TASKRC'] = '/nonexistent/rc'
    assert box.alarms('arm').returncode == 1
    assert box.state == before


def test_no_timer_doesnt_stop_the_command(box):
    Path(f'{box.log}.fail-systemd-run').touch()
    assert "couldn't set the timer" in box.task('add', 'x', f'alarm:{day(2)}T10:00')
    assert box.get()['description'] == 'x'


# Ringing

def test_rings_once(box):
    box.task('add', 'Feed <the> cat & dog', f'alarm:{day(2)}T10:00')
    box.make_due()
    assert box.alarms('ring').returncode == 0
    assert box.alarms('ring').returncode == 0
    assert len(box.calls('notify-send')) == 1 and 'Feed <the> cat & dog' in box.calls('notify-send')[0]
    assert len(box.calls('paplay')) == 3
    assert box.state['set'] == {}


def test_done_task_doesnt_ring(box):
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    box.make_due()
    box.sh('task', 'rc.hooks=off', '1', 'done')
    box.alarms('ring')
    assert not box.calls('notify-send')


def test_failed_notification_is_tried_again_quietly(box):
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    box.make_due()
    fail = Path(f'{box.log}.fail-notify-send')
    fail.touch()
    assert box.alarms('ring').returncode == 1
    assert len(box.state['set']) == 1 and not box.calls('paplay')
    fail.unlink()
    assert box.alarms('ring').returncode == 0
    assert box.state['set'] == {} and box.calls('paplay')


def test_own_command_gets_the_text_unharmed(box):
    out = box.dir / 'out'
    (box.td / 'local.rc').write_text(f'alarm.cmd = printf %s "$ALARM_DESCRIPTION" > {out}\n')
    box.task('add', '--', 'x $(touch pwned) "q" `id`')
    box.task('1', 'modify', f'alarm:{day(2)}T10:00')
    box.make_due()
    box.alarms('ring')
    assert out.read_text() == 'x $(touch pwned) "q" `id`'
    assert not box.calls('notify-send')


@pytest.mark.parametrize('sound,plays', [('silent', 0), ('no-such-sound', 3)])
def test_sound(box, sound, plays):
    (box.td / 'local.rc').write_text(f'alarm.sound = {sound}\n')
    box.alarms('test')
    assert len(box.calls('paplay')) == plays


def test_off_on_this_station(box):
    (box.td / 'local.rc').write_text('alarm.clock = off\n')
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    assert not box.calls()


def test_list(box):
    box.task('add', 'Dentist', f'alarm:{day(2)}T10:00')
    assert 'Dentist' in box.alarms().stdout
