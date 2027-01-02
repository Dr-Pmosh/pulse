"""Background collector. Wakes once a minute, writes one small row, goes back to sleep.

Runs as a systemd *user* service at very low priority. No pop-ups, with one exception: a drive about to fill up.
"""
import os
import sqlite3
import threading
import time

from . import appnet, fixer, network, rollup, sensors, speedtest, store, tracker

INTERVAL = 60
LOW_SPACE = 10 * 10 ** 9
WARN_AGAIN = 6 * 3600
_warned = [0, 0]  # when, and how much was free


def space_warning(free, now):
    """The one pop-up the recorder may show: (title, text) when the drive is about to fill up, else None."""
    if free is None or free >= LOW_SPACE:
        return None
    worse = free < _warned[1] / 2
    if now - _warned[0] < WARN_AGAIN and not worse:
        return None
    _warned[:] = [now, free]
    return (f"Your drive is almost full: {free / 1e9:.1f} GB left",
            "Programs stop working when it runs out. Open \"Fix my laptop\" from the menu to make room.")


def record_speedtest(con, res):
    iface = sensors.default_iface()
    con.execute(
        "INSERT OR REPLACE INTO speedtests(ts, down_mbps, up_mbps, ping_ms, server, iface, bytes_used, error, jitter_ms, loaded_ms) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (int(time.time()), res["down_mbps"], res["up_mbps"], res["ping_ms"], res["server"],
         sensors.iface_kind(iface) if iface else None, res["bytes_used"], res["error"], res.get("jitter_ms"), res.get("loaded_ms")),
    )
    con.commit()


def snapshot_slow(con, now):
    """Battery health + disk usage, once an hour."""
    for b in sensors.batteries():
        con.execute("INSERT OR REPLACE INTO battery VALUES(?,?,?,?,?,?)",
                    (now, b["name"], b["wear_pct"], b["cycles"], b["full_wh"], b["design_wh"]))
    used, total, _ = sensors.disk_usage("/")
    if used is not None:
        con.execute("INSERT OR REPLACE INTO disk VALUES(?,?,?)", (now, used, total))
    con.commit()


def prune(con, keep_days):
    cutoff = int(time.time()) - keep_days * 86400
    for t in ("samples", "net_iface", "app_net", "focus", "unlocks", "pings", "moods", "ui_use"):
        con.execute(f"DELETE FROM {t} WHERE ts < ?", (cutoff,))
    con.execute("DELETE FROM app_peers WHERE last_seen < ?", (int(time.time()) - 90 * 86400,))
    con.commit()


def speedtest_due(con, settings):
    if not settings["speedtest_enabled"] or not sensors.default_iface():
        return False
    if not settings["speedtest_on_battery"] and sensors.on_ac() is False:
        return False
    last = con.execute("SELECT MAX(ts) FROM speedtests").fetchone()[0] or 0
    return time.time() - last >= settings["speedtest_every_hours"] * 3600


def main():
    try:
        os.nice(19)
    except OSError:
        pass
    while True:  # a full drive must not stop the recorder: wait in memory, then carry on
        con = store.connect()
        try:
            record(con)
        except sqlite3.OperationalError as e:
            if not con.lite and not store.drive_full(e):
                raise
            time.sleep(5)
        finally:
            con.close()


def record(con):
    """Record until something fails, or until the drive has room again after running from memory."""
    prev_net = sensors.net_counters()
    prev_cpu = sensors.cpu_times()
    prev_thr = sensors.throttle_count()
    last_slow = last_prune = 0
    speed_thread = None
    last_lan = 0
    sampler = appnet.Sampler()
    accurate = appnet.Accurate()
    threading.Thread(target=sampler.run_forever, daemon=True).start()
    time.sleep(INTERVAL - time.time() % INTERVAL)

    while True:
        now = int(time.time())
        settings = store.load_settings()
        warning = space_warning(sensors.disk_usage("/")[2], now)
        if warning:
            try:
                tracker.notify(*warning)
            except Exception:
                pass
        if con.lite and not store.drive_full():
            store.forget_memory_copy()
            return

        net = sensors.net_counters()
        rx = tx = 0
        rows = []
        for name, (r, t) in net.items():
            pr, pt = prev_net.get(name, (r, t))
            dr = r - pr if r >= pr else r  # counter reset (reboot / driver reload)
            dt = t - pt if t >= pt else t
            if dr or dt:
                rows.append((now, name, dr, dt))
            rx += dr
            tx += dt
        prev_net = net

        cpu = sensors.cpu_times()
        cpu_pct = None
        if cpu and prev_cpu and cpu[0] > prev_cpu[0]:
            cpu_pct = round(100 * (1 - (cpu[1] - prev_cpu[1]) / (cpu[0] - prev_cpu[0])), 1)
        prev_cpu = cpu

        thr = sensors.throttle_count()
        thr_d = (thr - prev_thr) if thr is not None and prev_thr is not None and thr >= prev_thr else 0
        prev_thr = thr

        bat_pct, power = sensors.battery_overall()
        ac = sensors.on_ac()
        con.execute(
            "INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (now, rx, tx, cpu_pct, sensors.cpu_temp(), sensors.fan_rpm(), bat_pct,
             None if ac else power, None if ac is None else int(ac), sensors.mem_pct(), thr_d),
        )
        con.executemany("INSERT INTO net_iface VALUES(?,?,?,?)",
                        [(ts, sensors.iface_kind(n), r, t) for ts, n, r, t in rows])
        apps = sampler.take()
        exact = accurate.take()  # NetHogs numbers win when accurate mode is on
        if exact is not None:
            apps = exact
        con.executemany("INSERT INTO app_net VALUES(?,?,?,?)", [(now, a, r, t) for a, (r, t) in apps.items()])
        con.executemany("INSERT INTO app_peers(app, ip, first_seen, last_seen) VALUES(?,?,?,?) "
                        "ON CONFLICT(app, ip) DO UPDATE SET last_seen=excluded.last_seen",
                        [(a, ip, now, now) for a, ips in sampler.take_peers().items() for ip in ips])
        con.commit()

        if now - last_slow >= 3600:
            snapshot_slow(con, now)
            try:
                rollup.update(con)
            except Exception:
                pass
            last_slow = now
        if settings["lan_autoscan"] and now - last_lan >= 1800:
            last_lan = now
            try:
                if network.on_home_network(con):
                    network.scan(con)
            except Exception:
                pass
        try:  # Laptop Fixer: share fix history with the home server and send phone alerts
            fixer.forward(con, settings)
        except Exception:
            pass
        if now - last_prune >= 86400:
            prune(con, settings["keep_days"])
            last_prune = now

        if (speed_thread is None or not speed_thread.is_alive()) and speedtest_due(con, settings):
            def job(mb=settings["speedtest_max_mb"]):
                c = store.connect()
                record_speedtest(c, speedtest.run(mb))
                c.close()
            speed_thread = threading.Thread(target=job, daemon=True)
            speed_thread.start()

        time.sleep(max(5, INTERVAL - time.time() % INTERVAL))


if __name__ == "__main__":
    main()
