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
        for name in ('systemd-run', 'systemctl', 'notify-send', 'paplay', 'am', 'termux-job-scheduler'):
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
        (tmp / 'home').mkdir()
        self.env.update(HOME=str(tmp / 'home'), TW_TASK_DIR=str(td), TASKRC=str(td / 'rc'), XDG_STATE_HOME=str(tmp / 'state'), ALARMS_PAUSE='0',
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


# Any date, of this task or another

def alarm_at(box, desc):
    u = json.loads(box.sh('task', 'rc.hooks=off', 'rc.verbose=nothing', f'description:{desc}', 'export').stdout)[0]['uuid']
    return box.state['set'].get(u)


def ts(n, clock):
    return int(datetime.fromisoformat(f'{day(n)}T{clock}').timestamp())


@pytest.mark.parametrize('typed,want', [
    ('wait', (2, '06:00')), ('wait+10min', (2, '06:10')), ('until-1d', (8, '20:00')), ('sched-1h', (4, '08:00')),
    ('edate+1h', (3, '12:00')), ('due', (5, '12:00')),
])
def test_offset_from_any_date(box, typed, want):
    with open(box.td / 'rc', 'a') as f:
        f.write('uda.edate.type=date\n')
    box.task('add', 'x', f'alarm:{typed}' if typed != 'edate+1h' else 'pri:', f'wait:{day(2)}T06:00', f'due:{day(5)}T12:00',
             f'until:{day(9)}T20:00', f'sched:{day(4)}T09:00', f'edate:{day(3)}T11:00', f'alarm:{typed}')
    assert box.get()['alarm'] == typed
    assert alarm_at(box, 'x') == ts(*want)


def test_offset_from_start(box):
    box.task('add', 'x', 'alarm:start+25min')
    assert box.state['set'] == {}
    box.task('1', 'start')
    assert abs(alarm_at(box, 'x') - time.time() - 1500) < 10


@pytest.mark.parametrize('typed', ['1.due-1h', '1.due'])
def test_another_tasks_date_is_followed(box, typed):
    box.task('add', 'Meeting', f'due:{day(3)}T14:00')
    out = box.task('add', 'Print', f'alarm:{typed}')
    uuid = box.get(0, 'description:Meeting')['uuid']
    assert box.get(0, 'description:Print')['alarm'] == typed.replace('1.', uuid[:8] + '.', 1)
    assert "follows due of 'Meeting'" in out
    early = 3600 if '-' in typed else 0
    assert alarm_at(box, 'Print') == ts(3, '14:00') - early
    box.task('1', 'modify', f'due:{day(4)}T16:00')
    assert alarm_at(box, 'Print') == box.state['timer'] == ts(4, '16:00') - early
    box.task('1', 'delete')
    assert alarm_at(box, 'Print') is None


def test_after_another_task_is_done(box):
    box.task('add', 'Wash')
    assert 'none yet' in box.task('add', 'Dry', 'alarm:1.end+45min')
    box.task('1', 'done')
    assert abs(alarm_at(box, 'Dry') - time.time() - 2700) < 10


@pytest.mark.parametrize('bad', ['77.due-1h', '1.project-1h', '1.nonsense'])
def test_bad_reference_is_refused(box, bad):
    box.task('add', 'Meeting', f'due:{day(3)}T14:00')
    box.task('add', 'Print', f'alarm:{bad}', ok=False)


def test_alarm_in_a_filter_is_not_taken_for_the_new_value(box):
    box.task('add', 'x', f'due:{day(3)}T14:00', 'alarm:-1h')
    box.task('alarm:-1h', 'modify', 'project:home')
    box.task('alarm:due', 'or', '1', 'modify', 'project:work')
    assert box.get()['alarm'] == '-1h' and box.get()['project'] == 'work'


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
    assert {**box.get(), 'urgency': 0} == {**before, 'urgency': 0}   # urgency drifts by the second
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


def test_template_can_count_from_wait(rbox):
    rbox.task('add', 'x', 'r:daily', f'due:{day(1)}T08:00', 'rwait:due-2h', 'alarm:wait+5min')
    assert list(rbox.state['set'].values()) == [int(datetime.fromisoformat(f'{day(1)}T06:05').timestamp())]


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
    assert 'WARNING' in out
    out = rbox.task('add', 'Pills', 'r:daily', f'due:{day(1)}T08:00', 'runtil:due+20h', 'alarm:-10min')
    assert 'WARNING' not in out
    template = [x for x in json.loads(rbox.sh('task', 'rc.hooks=off', 'rc.verbose=nothing', 'export').stdout)
                if x.get('runtil')][0]['uuid']
    assert 'WARNING' not in rbox.task(template, 'modify', 'project:health')
    assert 'WARNING' in rbox.task(template, 'modify', 'runtil:')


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
    assert box.state == {'set': {}, 'timer': None, 'refs': [], 'handed': {}}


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


def test_notification_says_the_next_one_waits(box):
    box.task('add', 'Pills', 'rtemplate:abc', f'alarm:{day(2)}T10:00')
    box.make_due()
    box.alarms('ring')
    assert 'no alarm for the next one' in box.log.read_text()


# Fossify Clock (a fake am)

@pytest.fixture
def fbox(box):
    (box.td / 'local.rc').write_text('alarm.clock = fossify\n')
    (box.td / 'hooks' / 'on-exit_zz-alarms.py').unlink()   # its arm works in the background; ring is the same work
    return box


def soon(**ahead):
    return (datetime.now() + timedelta(**ahead)).replace(second=0, microsecond=0)


def test_fossify_set_once(fbox):
    at = soon(hours=3)
    fbox.task('add', 'Dentist', f'alarm:{at.isoformat()}')
    assert fbox.alarms('ring').returncode == 0 and fbox.alarms('ring').returncode == 0
    [call] = fbox.calls('am')
    assert f'HOUR {at.hour} ' in call and f'MINUTES {at.minute} ' in call and 'SKIP_UI true' in call
    assert f"Dentist [{fbox.get()['uuid'][:8]} {at:%H:%M}]" in call and 'RINGTONE' not in call


def test_fossify_waits_until_a_day_before(fbox):
    fbox.task('add', 'x', f'alarm:{soon(hours=25).isoformat()}')
    fbox.alarms('ring')
    assert not fbox.calls('am') and len(fbox.state['set']) == 1


@pytest.mark.parametrize('change,left', [('done', 0), ('modify alarm:', 0), ('modify alarm:5h', 1)])
def test_fossify_cancel(fbox, change, left):
    fbox.task('add', 'x', f'alarm:{soon(hours=3).isoformat()}')
    fbox.alarms('ring')
    tag = list(fbox.state['handed'].values())[0][2]
    fbox.task('1', *change.split())
    fbox.alarms('ring')
    calls = fbox.calls('am')
    assert 'DISMISS_ALARM' in calls[1] and calls[1].endswith(tag)
    assert len(calls) == 2 + left == 2 + len(fbox.state['handed'])


def test_fossify_never_early_nor_the_current_minute(fbox):
    fbox.task('add', 'x', 'alarm:20s')
    fbox.alarms('ring')
    when, minute, _ = list(fbox.state['handed'].values())[0]
    assert minute >= when and minute % 60 == 0 and minute > time.time()
    assert f'{datetime.fromtimestamp(minute):%H:%M}' in fbox.alarms().stdout


def test_fossify_failure_is_tried_again(fbox):
    fbox.task('add', 'x', f'alarm:{soon(hours=3).isoformat()}')
    fail = Path(f'{fbox.log}.fail-am')
    fail.touch()
    assert fbox.alarms('ring').returncode == 1 and fbox.state['handed'] == {}
    fail.unlink()
    assert fbox.alarms('ring').returncode == 0 and len(fbox.state['handed']) == 1


@pytest.mark.parametrize('sound', ['silent', 'file', 'no-such'])
def test_fossify_sound(fbox, sound):
    f = fbox.dir / 'my.ogg'
    f.touch()
    want = {'silent': 'RINGTONE silent', 'file': f'RINGTONE file://{f}', 'no-such': None}[sound]
    (fbox.td / 'local.rc').write_text(f"alarm.clock = fossify\nalarm.sound = {f if sound == 'file' else sound}\n")
    fbox.alarms('test')
    [call] = fbox.calls('am')
    assert want in call if want else 'RINGTONE' not in call


def test_fossify_from_the_hook(box):
    (box.td / 'local.rc').write_text('alarm.clock = fossify\n')
    box.task('add', 'x', f'alarm:{soon(hours=3).isoformat()}')
    for _ in range(100):
        if box.calls('am'):
            break
        time.sleep(0.1)
    assert len(box.calls('am')) == 1 and not box.calls('systemd-run')


# Setting up a station

def test_setup_desktop_and_stop(box):
    units = box.dir / 'home/.config/systemd/user'
    box.task('add', 'x', f'alarm:{day(2)}T10:00')
    r = box.alarms('setup')
    assert r.returncode == 0 and 'the desktop rings' in r.stdout
    assert f'"{box.td}/scripts/alarms" ring' in (units / 'tw-alarms-tick.service').read_text()
    assert any('enable --now tw-alarms-tick.timer' in c for c in box.calls('systemctl'))
    assert len(box.state['set']) == 1 and box.state['timer']
    assert box.alarms('setup', 'stop').returncode == 0
    assert not list(units.iterdir()) and box.state['timer'] is None and len(box.state['set']) == 1
    assert not (box.td / 'local.rc').exists()


def test_setup_fossify_schedules_the_job_and_puts_it_back(box):
    (box.td / 'local.rc').write_text('gittw.device = s5\nalarm.clock = off   # for now\nalarm.sound = Ripple\n')
    assert box.alarms('setup', 'fossify').returncode == 0
    assert (box.td / 'local.rc').read_text() == 'gittw.device = s5\nalarm.sound = Ripple\nalarm.clock = fossify\n'
    job = box.dir / 'home/.termux/alarms-job'
    assert os.access(job, os.X_OK) and subprocess.run(['sh', '-n', job]).returncode == 0
    box.log.unlink()
    box.alarms('ring')          # the fake never lists a job, as if Android had dropped it
    assert any('--job-id 7303 --script' in c for c in box.calls('termux-job-scheduler'))
    fake = box.dir / 'bin/termux-job-scheduler'
    fake.write_text(FAKE.replace('exit 0', 'echo "Pending Job 7303: x (periodic: 900000ms)"'))
    box.log.unlink()
    box.alarms('ring')
    assert box.calls('termux-job-scheduler') == ['termux-job-scheduler --pending']


def test_setup_off_cancels_on_the_phone(box):
    box.alarms('setup', 'fossify')
    box.task('rc.hooks=off', 'add', 'x', f'alarm:{soon(hours=3).isoformat()}')
    box.alarms('ring')
    assert box.alarms('setup', 'off').returncode == 0
    assert 'DISMISS_ALARM' in box.calls('am')[-1] and box.state['handed'] == {}
    assert not (box.dir / 'home/.termux/alarms-job').exists()


@pytest.mark.parametrize('args', [('setup', 'loud'), ('list', 'x'), ('nonsense',)])
def test_usage(box, args):
    assert box.alarms(*args).returncode == 2


# The installer, from this folder (a fake curl)

@pytest.fixture
def ibox(box):
    home = box.dir / 'home'
    curl = box.dir / 'bin/curl'
    curl.write_text(f'#!/bin/sh\n[ -e "$FAKE_LOG.no-net" ] && [ "${{2##*/}}" = README.md ] && exit 22\ncp "{REPO}/${{2##*/}}" "$4"\n')
    curl.chmod(0o755)
    for k in ('TW_TASK_DIR', 'TASKRC'):
        del box.env[k]
    (home / '.task/config').mkdir(parents=True)
    (home / '.taskrc').write_text('data.location=~/.task\nconfirmation=no\ninclude ~/.task/config/included.rc\n')
    (home / '.task/config/included.rc').write_text('# included\n')
    box.home, box.td = home, home / '.task'
    return box


def installer(box, what):
    return box.sh('bash', str(REPO / 'alarms.install'), what)


def test_install_use_update_remove(ibox):
    r = installer(ibox, 'install')
    assert r.returncode == 0, r.stdout + r.stderr
    inc = ibox.td / 'config/included.rc'
    assert inc.read_text().count('include ~/.task/config/alarm.rc') == 1
    assert 'alarms: alarm Fri' in ibox.task('add', 'Tea', 'alarm:fri+15h')
    was = ibox.state
    assert was['timer'] and 'Tea' in ibox.alarms().stdout

    # tw -u: remove, install; the user's settings and the alarms survive
    rc = ibox.td / 'config/alarm.rc'
    rc.write_text(rc.read_text() + 'alarm.sound = silent\n')
    assert installer(ibox, 'remove').returncode == 0
    assert not list((ibox.td / 'hooks').iterdir()) and not (ibox.td / 'scripts/alarms').exists()
    assert ibox.task('list')                                   # task still starts
    assert installer(ibox, 'install').returncode == 0
    assert 'alarm.sound = silent' in rc.read_text() and (ibox.td / 'config/alarm.rc.new').exists()
    assert ibox.state == was and inc.read_text().count('alarm.rc') == 1
    manifest = (ibox.td / 'config/.tw_manifest').read_text().splitlines()
    assert len(manifest) == 6 and all(Path(l.split('|')[2]).is_file() for l in manifest)

    installer(ibox, 'remove')
    assert (ibox.td / 'config/.tw_manifest').read_text() == '' == (ibox.td / 'config/.tw_wrappers').read_text()


def test_a_failed_download_installs_nothing(ibox):
    Path(f'{ibox.log}.no-net').touch()
    assert installer(ibox, 'install').returncode != 0
    assert not (ibox.td / 'config/alarm.rc').exists() and not (ibox.td / 'config/.tw_manifest').exists()


def test_meta_matches_the_files():
    meta = dict(l.split('=', 1) for l in (REPO / 'alarms.meta').read_text().splitlines() if '=' in l and l[0] != '#')
    import hashlib
    sums = [hashlib.sha256((REPO / f.split(':')[0]).read_bytes()).hexdigest() for f in meta['files'].split(',')]
    assert meta['checksums'].split(',') == sums
    assert f"VERSION=\"{meta['version']}\"" in (REPO / 'alarms.install').read_text()
    assert f"VERSION = '{meta['version']}'" in (REPO / 'alarms').read_text()
