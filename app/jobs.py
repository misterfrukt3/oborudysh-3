"""Local-only queue. 'Delivered' means visible in the simulated inbox, never a network call."""

from . import bot_queue, rental, reports, safety, stock, talk, tasks, work
from .access import expire, maintenance, rights
from .directory import summary_tick, sync
from .registration import reminders


def deliver(c, *, local_reviewer=None):
    if maintenance(c):
        return
    if local_reviewer is None and (not c.demo or c.one("SELECT 1 FROM test_owner")):
        return
    for job in c.all(
        "SELECT * FROM outbox WHERE delivered IS NULL AND discarded IS NULL AND (? IS NULL OR recipient=?) ORDER BY id LIMIT 200",
        local_reviewer,
        local_reviewer,
    ):
        if not tasks.before_delivery(c, job):
            continue
        recipient = c.user(job["recipient"])
        if (
            job["staff_only"]
            and not rights(c, recipient)["admin" if job["staff_only"] == 2 else "senior"]
        ):
            c.sql("UPDATE outbox SET discarded=? WHERE id=?", c.now, job["id"])
        else:
            c.sql("UPDATE outbox SET delivered=? WHERE id=?", c.now, job["id"])
        c.changed()


def tick(c):
    expire(c)
    if c.operations:
        from .bot_ops_safety import tick as safe_backup

        safe_backup(c, enabled=True)
    else:
        safety.tick(c)
    talk.tick(c)
    if maintenance(c):
        return
    if not c.links and c.one("SELECT next_check FROM sync_state")[0] <= c.now:
        sync(c, scheduled=True)
    rental.tick(c)
    stock.tick(c)
    work.tick(c)
    tasks.tick(c)
    reports.tick(c)
    reminders(c)
    summary_tick(c)
    bot_queue.notices(c)
    deliver(c)
    c.sql("DELETE FROM sessions WHERE expires<=?", c.wall)
