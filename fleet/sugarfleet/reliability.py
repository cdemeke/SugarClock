"""Firmware reporting from received heartbeats, independent of OTA acknowledgments."""

from itertools import groupby
from statistics import median

from .rollouts import version as version_tuple
from .util import now_epoch

DAY = 86400
LONG_GAP = 1800
MILLIS_WRAP = (1 << 32) // 1000


def possible_restart(previous, uptime, elapsed):
    # Firmware reports unsigned 32-bit millis() in seconds. A wrap near
    # day 49 can look like a restart. Allow for network/clock jitter.
    if previous + elapsed + 60 >= MILLIS_WRAP and uptime < previous:
        if abs(previous + elapsed - MILLIS_WRAP - uptime) <= 60:
            return False
    return uptime < previous or uptime + 60 < elapsed


def clock_stats(samples, start, now, step, last, prior_at):
    """Use only the latest uninterrupted run of one firmware version."""
    intervals = []
    restarts = 0
    for (a, first), (b, second) in zip(samples, samples[1:]):
        intervals.append(b - a)
        restarts += possible_restart(first, second, b - a)
    # Entire blocks only, counting backwards from now. A ping exactly on
    # the left edge belongs to the preceding block, never both.
    blocks = max(0, (now - start) // step)
    covered = len({(now - t) // step for t, _ in samples if now - t < blocks * step})
    ongoing = now - last >= LONG_GAP
    crossing = prior_at is not None and samples[0][0] - prior_at >= LONG_GAP
    return dict(
        checkins=len(samples),
        blocks=blocks,
        covered=covered,
        typical_seconds=median(intervals) if intervals else None,
        restarts=restarts if intervals else None,
        long_gaps=sum(gap >= LONG_GAP for gap in intervals)
        + int(ongoing)
        + int(crossing),
        ongoing=ongoing,
    )


def snapshot(db, minutes, now=None):
    now = now if now is not None else now_epoch()
    started = db.execute(
        "SELECT applied_at FROM schema_migrations WHERE version='0010_firmware_checkins.sql'"
    ).fetchone()[0]
    since = max(started, now - DAY)
    clocks = []
    # Start from inventory, not pings. A clock that goes silent must still
    # contribute empty blocks even when it has no samples in the last day.
    for d in db.execute(
        "SELECT id, firmware_version, first_seen, last_checkin_at FROM devices "
        "WHERE retired_at IS NULL AND blocked_at IS NULL AND last_checkin_at BETWEEN ? AND ?",
        (now - 7 * DAY, now),
    ):
        start = max(since, d["first_seen"])
        samples = []
        for at, version, uptime in db.execute(
            "SELECT observed_at, version, uptime_seconds FROM firmware_checkins "
            "WHERE device_id=? AND observed_at BETWEEN ? AND ? ORDER BY observed_at DESC",
            (d["id"], since, now),
        ):
            if version != d["firmware_version"]:
                if samples:
                    start = samples[-1][0]
                break
            samples.append((at, uptime))
        samples.reverse()
        # If a switch happened across the day boundary, don't score the
        # time between the rolling cutoff and first sight of this build.
        prior_at = None
        if samples and start == since:
            prior = db.execute(
                "SELECT version, observed_at FROM firmware_checkins WHERE device_id=? AND observed_at<? "
                "ORDER BY observed_at DESC LIMIT 1",
                (d["id"], since),
            ).fetchone()
            if prior and prior[0] != d["firmware_version"]:
                start = samples[0][0]
            elif prior:
                prior_at = prior[1]
        clocks.append(
            dict(
                id=d["id"],
                version=d["firmware_version"],
                last=d["last_checkin_at"],
                **clock_stats(
                    samples, start, now, minutes * 60, d["last_checkin_at"], prior_at
                )
            )
        )
    return dict(started=started, since=since, now=now, minutes=minutes, clocks=clocks)


def comparisons(db, minutes, now=None):
    """One latest observed upgrade per clock. No post-upgrade contact requirement."""
    now = now if now is not None else now_epoch()
    step = minutes * 60
    pairs = []
    pending = 0
    insufficient = 0
    # Run only on demand. Stream one device at a time in primary key order.
    devices = db.execute(
        "SELECT id FROM devices WHERE blocked_at IS NULL AND retired_at IS NULL"
    )
    for (device_id,) in devices:
        history = db.execute(
            "SELECT observed_at,version FROM firmware_checkins "
            "WHERE device_id=? AND observed_at BETWEEN ? AND ? ORDER BY observed_at DESC",
            (device_id, now - 30 * DAY, now),
        )
        runs = groupby(history, lambda row: row[1])
        latest = next(runs, None)
        if not latest:
            continue
        new, after_rows = latest
        after = [r[0] for r in after_rows]
        found = None
        for old, before_rows in runs:
            before = [r[0] for r in before_rows]
            try:
                is_upgrade = version_tuple(new) > version_tuple(old)
            except ValueError:
                is_upgrade = False
            if is_upgrade:
                found = (old, new, before, after)
                break
            new, after = old, before
        if not found:
            continue
        old, new, before, after = found
        at = after[-1]
        if before[-1] > at - DAY or before[0] < at - DAY:
            insufficient += 1
            continue
        if at + DAY > now:
            pending += 1
            continue
        # The first ping on the new firmware defines the transition. Exclude
        # it so even a clock that disappears immediately can score zero.
        pairs.append(
            dict(
                id=device_id,
                previous=old,
                version=new,
                at=at,
                before=len({(at - t - 1) // step for t in before if t >= at - DAY}),
                after=len({(t - at - 1) // step for t in after if at < t <= at + DAY}),
            )
        )
    return dict(
        pairs=pairs, pending=pending, insufficient=insufficient, blocks=DAY // step
    )
