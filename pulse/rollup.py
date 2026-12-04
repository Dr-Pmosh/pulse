"""Hourly summaries so long-range charts (months, a year) load instantly.

Raw per-minute rows are still kept; this table just stores one pre-added row per hour.
"""
import time
from datetime import datetime

METRICS = ("cpu_temp", "cpu_pct", "bat_pct", "power_w", "mem_pct", "fan")

_cols = ", ".join(f"{m}_s REAL, {m}_n INTEGER, {m}_max REAL, {m}_min REAL" for m in METRICS)
SCHEMA = f"CREATE TABLE IF NOT EXISTS hourly(k TEXT PRIMARY KEY, ts INTEGER, rx INTEGER, tx INTEGER, n INTEGER, {_cols})"
KEY = "strftime('%Y-%m-%d %H', ts, 'unixepoch', 'localtime')"


def hour_start(ts=None):
    return int(datetime.fromtimestamp(ts or time.time()).replace(minute=0, second=0, microsecond=0).timestamp())


def update(con):
    """Summarise every finished hour that isn't summarised yet. Cheap when up to date."""
    con.execute(SCHEMA)
    last = con.execute("SELECT MAX(ts) FROM hourly").fetchone()[0]
    since = hour_start(last) if last else 0  # redo the last stored hour in case it was partial
    until = hour_start()
    if since >= until:
        return
    aggs = ", ".join(f"SUM({m}), COUNT({m}), MAX({m}), MIN({m})" for m in METRICS)
    rows = con.execute(f"SELECT {KEY} k, MIN(ts), SUM(rx), SUM(tx), COUNT(*), {aggs} FROM samples "
                       f"WHERE ts>=? AND ts<? GROUP BY k", (since, until)).fetchall()
    marks = ",".join("?" * (5 + 4 * len(METRICS)))
    con.executemany(f"INSERT OR REPLACE INTO hourly VALUES({marks})", rows)
    con.commit()


def buckets(con, start, end, unit):
    """Per-bucket totals for unit hour/day/month: finished hours from the summary table,
    the current hour straight from the raw rows. Returns {key: dict}."""
    update(con)
    cut = {"hour": 13, "day": 10, "month": 7}[unit]  # length of "YYYY-MM-DD HH" / "YYYY-MM-DD" / "YYYY-MM"
    now_h = hour_start()
    out = {}

    def add(k, rx, tx, n, vals):
        b = out.setdefault(k[:cut], {"rx": 0, "tx": 0, "n": 0, **{m: [0.0, 0, None, None] for m in METRICS}})
        b["rx"] += rx or 0
        b["tx"] += tx or 0
        b["n"] += n or 0
        for i, m in enumerate(METRICS):
            s, c, mx, mn = vals[i * 4:i * 4 + 4]
            if c:
                acc = b[m]
                acc[0] += s
                acc[1] += c
                acc[2] = mx if acc[2] is None else max(acc[2], mx)
                acc[3] = mn if acc[3] is None else min(acc[3], mn)

    first_full = start if start == hour_start(start) else hour_start(start + 3600)
    last_full = max(first_full, min(now_h, hour_start(end)))
    cols = ", ".join(f"{m}_s, {m}_n, {m}_max, {m}_min" for m in METRICS)
    for r in con.execute(f"SELECT k, rx, tx, n, {cols} FROM hourly WHERE ts>=? AND ts<?", (first_full, last_full)):
        add(r[0], r[1], r[2], r[3], r[4:])
    aggs = ", ".join(f"SUM({m}), COUNT({m}), MAX({m}), MIN({m})" for m in METRICS)
    for a, b in ((start, min(first_full, end)), (max(start, last_full), end)):  # partial hours at the edges
        if a >= b:
            continue
        for r in con.execute(f"SELECT {KEY} k, SUM(rx), SUM(tx), COUNT(*), {aggs} FROM samples "
                             f"WHERE ts>=? AND ts<? GROUP BY k", (a, b)):
            add(r[0], r[1], r[2], r[3], r[4:])
    return out
