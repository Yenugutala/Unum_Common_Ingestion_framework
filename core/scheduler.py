"""In-process scheduler standing in for Control-M."""
import datetime as dt
import json

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from . import warehouse as wh

_sched = None


def build_trigger(frequency, start_time):
    h, m = start_time.hour, start_time.minute
    return {"Every 2 minutes (demo)": {"type": "interval", "minutes": 2},
            "Hourly": {"type": "cron", "minute": m},
            "Every 6 hours": {"type": "cron", "hour": f"{h % 6}-23/6", "minute": m},
            "Daily": {"type": "cron", "hour": h, "minute": m},
            "Continuous (CDC stream)": {"type": "interval", "seconds": 20}}[frequency]


def _trigger(spec):
    t = dict(spec)
    kind = t.pop("type")
    return IntervalTrigger(**t) if kind == "interval" else CronTrigger(**t)


def preview(spec, n=3):
    trig, out, prev, now = _trigger(spec), [], None, dt.datetime.now().astimezone()
    for _ in range(n):
        prev = trig.get_next_fire_time(prev, prev or now)
        out.append(prev)
    return out


def start():
    global _sched
    if _sched is None:
        _sched = BackgroundScheduler(job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120})
        _sched.start()
        for row in wh.df("SELECT object_key, schedule FROM ctl.source_registry WHERE active").itertuples():
            register(row.object_key, json.loads(row.schedule)["trigger"])
    return _sched


def register(key, trigger_spec):
    from .adapters import run_object
    start().add_job(run_object, _trigger(trigger_spec), args=[key], id=key, replace_existing=True)


def next_run(key):
    job = start().get_job(key)
    return job.next_run_time if job else None


def pause(key, paused):
    (start().pause_job if paused else start().resume_job)(key)
