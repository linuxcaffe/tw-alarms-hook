- Project: https://github.com/linuxcaffe/tw-alarms-hook
- Issues:  https://github.com/linuxcaffe/tw-alarms-hook/issues

# tw-alarms

Give a task an `alarm:` and your computer rings at that time, whether or not Taskwarrior is running.

**Status: 0.2.0.** Linux with systemd, and Android (Termux) with Fossify Clock
(tried with 1.6.0 on Android 10).

```
task add Tea alarm:4min
task add Dentist due:2027-01-08T14:00 alarm:-1h
task add Pills r:daily due:tomorrow+8h until:due+20h alarm:due
```

## What you can type

| | Rings |
|---|---|
| `alarm:5pm`, `alarm:tomorrow+9h`, `alarm:fri+15h`, `alarm:2027-01-08T13:00` | then |
| `alarm:20min` | 20 minutes from now |
| `alarm:tomorrow` | that day at `alarm.time` (09:00) |
| `alarm:-15min`, `alarm:due-15min` | 15 minutes before due (`-15min`: before scheduled, without a due date) |
| `alarm:due`, `alarm:wait+10min`, `alarm:until-1d` | at, after or before that date: `due`, `sched`, `wait`, `until`, `start`, `entry`, or a date field of your own |
| `alarm:start+25min` | 25 minutes after you start the task |
| `alarm:12.due-1h`, `alarm:12.end+45min` | counted from another task's date |
| `alarm:` | not at all |

Taskwarrior itself reads the times, so what works in `task calc` works here. An offset is kept as
typed and follows the date when it moves. Anything else is stored as a local date and time.

Another task is stored by its short UUID (`1a2b3c4d.due-1h`), because IDs change. If its date moves, so
does the alarm; if that task is deleted, the alarm is off.

An alarm must ring while the task is visible: one before `wait` or after `until` is refused, and so is
a change to a date that would leave the alarm there. One gap: when *another* task's date moves, the
alarms that follow it move too, unchecked.

## After it rang

Once its time has passed, `alarm:` becomes `rang` and its indicator in reports changes from ⏰ to 🕘 (Taskwarrior
2.7; 2.6 shows ⏰ for both). It means the time has passed, not that you dismissed it: the clocks don't tell.
A desktop marks it as it rings, a phone at its next check, so within about 15 minutes.

What the alarm was is kept in `alarmed:`. Move the date it counts from, and it's back: with `alarm:due-1h`,
`task 12 modify due:tomorrow+9h` sets it again. A new `alarm:` replaces it, and `alarm:` clears both.

Coming from 0.1.0, `tw -u` keeps your `alarm.rc`: copy the three `uda.` lines on `rang` and `alarmed` from
`alarm.rc.new` beside it, or the 🕘 doesn't show (the rest works without).

The mark is an ordinary change made in the background, so it can be the first thing `task undo` offers.

## Install

`tw -I alarms`, with [awesome-taskwarrior](https://github.com/linuxcaffe/awesome-taskwarrior), or
`bash alarms.install`. Then `alarms test` should make a noise.

**A phone** that shares `~/.task` (gittw) gets the files by sync. It needs Termux with Termux:API,
[Fossify Clock](https://github.com/FossifyOrg/Clock), and once: `alarms setup fossify`. If the phone
runs only chosen hooks (`mobilize hooks --set`), add `zz-alarms` to them.

Removing keeps `alarm.rc`, so your settings and the field survive.

## Recurring tasks

Made for [recurrence-overhaul](https://github.com/linuxcaffe/tw-recurrence_overhaul-hook). Each
instance counts from its own dates. A fixed time on a recurring task becomes an offset
(`due:thu+8h alarm:wed+20h` is stored as `due-12h`), so every instance can use it.

The next instance appears when this one is done or expires. So a daily task you don't tick off has no
alarm tomorrow, unless it expires: `until:due+20h`. The hook warns when you set such an alarm, and the
desktop notification says it again.

## The `alarms` command

`alarms` lists what's coming, `alarms test` makes the noise, `alarms setup desktop`, `fossify` or `off`
chooses who rings on this machine. `alarms arm` and `alarms ring` are for the
hook and the timers.

## Settings

In `~/.task/config/alarm.rc`; a line in `~/.task/local.rc` wins, for one machine. See the comments there:
`alarm.time`, `alarm.clock`, `alarm.sound`, `alarm.cmd`.

## How it works

- **on-add, on-modify:** check the value and store it.
- **on-exit:** when an alarm changed, set one systemd user timer for the first alarm ahead.
- **That timer** runs `alarms ring`: a notification that stays until you close it, the sound three
  times, `alarm:rang` on the task, and the next timer.
- **`tw-alarms-tick.timer`,** every 10 minutes: sets the timer again after a reboot, picks up tasks that
  came in by sync, makes a missing recurring instance, and retries an alarm that couldn't be shown.

**On Android,** Fossify Clock does the waiting and the ringing (`alarm.clock = fossify` in the phone's
`local.rc`). It takes an hour and a minute but no date, so alarms are handed over up to a day ahead, and
cancelled again if the task is done or its alarm moves. One set the day before is set again after midnight, by
the regular check, because Fossify may otherwise move it a day on. They ring on the whole minute, never early.
`alarm.sound = Ripple` names one of the phone's own alarm sounds. The regular check is a Termux job, every
15 minutes at best. Android may drop it, so each run puts it back if it's gone.

The list of set alarms is per machine: `~/.local/state/tw-alarms/state.json`.

## Limits

- A sleeping computer rings when it wakes; the notification then says what time it was set for.
- An alarm synced in from another machine is seen at the next check, up to 10 minutes later (15 or more on a phone). If its time
  has already passed by then, it doesn't ring here.
- `alarm` is text to Taskwarrior: `alarm.before:tomorrow` doesn't work, `alarms` lists them in order.
- With `verbose=nothing`, Taskwarrior hides what the hooks say, but a refused alarm is still refused.

## Try it without installing

`./try.sh task add Tea alarm:1min` uses scratch data, but really rings. `./try.sh --clean` cleans up.

Tests: `python3 -m pytest -q tests`

MIT License
