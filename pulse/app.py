"""Pulse window + local API.

The API listens on 127.0.0.1 only, on a random port, and every request must carry a
random secret created when the window opens. Other websites and other users can't use it.
"""
import glob
import ipaddress
import json
import os
import re
import platform
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import VERSION, updater, ai, appnet, checks, fixer, homeserver, integrations, jobs, live, smart, collector, dupes, network, rollup, sensors, speedtest, store, timeuse, toolbox, tracker

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
TOKEN = secrets.token_urlsafe(24)
HELPER = checks.HELPER
LAST_HIT = [time.time()]
CHECK_LOCK = threading.Lock()

USER_ACTIONS = {
    "open:github": ["xdg-open", f"https://github.com/{updater.REPO}"],
    "open:mintupdate": ["mintupdate"],
    "open:baobab": ["baobab", "/"],
    "open:baobab-home": ["baobab", os.path.expanduser("~")],
    "open:timeshift-launcher": ["timeshift-launcher"],
    "open:cinnamon-settings startup": ["cinnamon-settings", "startup"],
}
TERMINAL_ACTIONS = {"terminal:fwupdmgr update": "fwupdmgr update"}

UNITS = {"minute": "%Y-%m-%d %H:%M", "hour": "%Y-%m-%d %H", "day": "%Y-%m-%d", "month": "%Y-%m"}
SERIES = {"cpu_temp", "cpu_pct", "bat_pct", "power_w", "mem_pct", "fan"}


# ----------------------------------------------------------------- helpers
def floor_dt(dt, unit):
    if unit == "minute":
        return dt.replace(second=0, microsecond=0)
    if unit == "hour":
        return dt.replace(minute=0, second=0, microsecond=0)
    if unit == "day":
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)
    return dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_dt(dt, unit):
    from datetime import timedelta
    if unit == "minute":
        return dt + timedelta(minutes=1)
    if unit == "hour":
        return (dt + timedelta(hours=1, minutes=5)).replace(minute=0)
    if unit == "day":
        return (dt + timedelta(days=1, hours=3)).replace(hour=0)
    return (dt.replace(day=28) + timedelta(days=5)).replace(day=1)


def bucket_list(start, end, unit):
    out = []
    dt = floor_dt(datetime.fromtimestamp(start), unit)
    while dt.timestamp() < end and len(out) < 2000:
        out.append((dt.strftime(UNITS[unit]), int(dt.timestamp())))
        dt = next_dt(dt, unit)
    return out


def series(con, metric, start, end, unit):
    fmt = UNITS[unit]
    keys = bucket_list(start, end, unit)
    key_sql = f"strftime('{fmt}', ts, 'unixepoch', 'localtime')"
    if unit != "minute" and (metric == "net" or metric in SERIES):
        b = rollup.buckets(con, start, end, unit)
        if metric == "net":
            pts = [{"t": t, "a": b[k]["rx"] if k in b else 0, "b": b[k]["tx"] if k in b else 0,
                    "n": b[k]["n"] if k in b else 0} for k, t in keys]
        else:
            pts = []
            for k, t in keys:
                acc = b.get(k, {}).get(metric)
                pts.append({"t": t, "avg": acc[0] / acc[1], "max": acc[2], "min": acc[3]} if acc and acc[1] else
                           {"t": t, "avg": None, "max": None, "min": None})
            return {"unit": unit, "points": pts}
        by_if = con.execute("SELECT iface, SUM(rx), SUM(tx) FROM net_iface WHERE ts>=? AND ts<? GROUP BY iface ORDER BY 2 DESC",
                            (start, end)).fetchall()
        return {"unit": unit, "points": pts, "by_iface": [{"name": r[0], "rx": r[1], "tx": r[2]} for r in by_if]}
    if metric == "net":
        rows = con.execute(f"SELECT {key_sql} k, SUM(rx), SUM(tx), COUNT(*) FROM samples WHERE ts>=? AND ts<? GROUP BY k",
                           (start, end)).fetchall()
        m = {r[0]: r[1:] for r in rows}
        pts = [{"t": t, "a": (m.get(k) or (0, 0, 0))[0] or 0, "b": (m.get(k) or (0, 0, 0))[1] or 0,
                "n": (m.get(k) or (0, 0, 0))[2]} for k, t in keys]
        by_if = con.execute("SELECT iface, SUM(rx), SUM(tx) FROM net_iface WHERE ts>=? AND ts<? GROUP BY iface ORDER BY 2 DESC",
                            (start, end)).fetchall()
        return {"unit": unit, "points": pts, "by_iface": [{"name": r[0], "rx": r[1], "tx": r[2]} for r in by_if]}
    if metric == "speed":
        rows = con.execute("SELECT ts, down_mbps, up_mbps, ping_ms, iface, error, jitter_ms, loaded_ms FROM speedtests "
                           "WHERE ts>=? AND ts<? ORDER BY ts", (start, end)).fetchall()
        return {"unit": unit, "tests": [{"t": r[0], "down": r[1], "up": r[2], "ping": r[3], "iface": r[4], "error": r[5],
                                         "jitter": r[6], "loaded": r[7]} for r in rows]}
    if metric == "disk":
        rows = con.execute("SELECT ts, used, total FROM disk WHERE ts>=? AND ts<? ORDER BY ts", (start, end)).fetchall()
        return {"unit": unit, "points": [{"t": r[0], "a": r[1], "b": r[2]} for r in rows]}
    if metric in SERIES:
        rows = con.execute(f"SELECT {key_sql} k, AVG({metric}), MAX({metric}), MIN({metric}) FROM samples "
                           f"WHERE ts>=? AND ts<? AND {metric} IS NOT NULL GROUP BY k", (start, end)).fetchall()
        m = {r[0]: r[1:] for r in rows}
        return {"unit": unit, "points": [{"t": t, "avg": m[k][0], "max": m[k][1], "min": m[k][2]} if k in m else
                                         {"t": t, "avg": None, "max": None, "min": None} for k, t in keys]}
    raise ValueError("unknown metric")


def apps(con, start, end):
    rows = con.execute("SELECT app, SUM(rx), SUM(tx) FROM app_net WHERE ts>=? AND ts<? GROUP BY app ORDER BY SUM(rx)+SUM(tx) DESC",
                       (start, end)).fetchall()
    tot = con.execute("SELECT SUM(rx), SUM(tx) FROM samples WHERE ts>=? AND ts<?", (start, end)).fetchone()
    first = con.execute("SELECT MIN(ts) FROM app_net").fetchone()[0]
    items = [{"app": r[0], "rx": r[1] or 0, "tx": r[2] or 0} for r in rows]
    if len(items) > 12:
        rest = items[12:]
        items = items[:12] + [{"app": "Other apps", "rx": sum(i["rx"] for i in rest), "tx": sum(i["tx"] for i in rest)}]
    other_rx = max(0, (tot[0] or 0) - sum(i["rx"] for i in items))
    other_tx = max(0, (tot[1] or 0) - sum(i["tx"] for i in items))
    if items and (other_rx or other_tx):
        items.append({"app": "Not linked to an app", "rx": other_rx, "tx": other_tx, "other": True})
    return {"items": items, "since": first, "accurate": appnet.accurate_on()}


FIX_NAMES = {"install_phone_tools": "Installing phone tools", "install_kdeconnect": "Installing KDE Connect",
             "install_bleachbit": "Installing BleachBit", "install_opensnitch": "Installing OpenSnitch",
             "install_tlp": "Installing TLP", "install_nethogs": "Setting up accurate app tracking",
             "smart": "Reading drive health", "smart_dump": "Reading drive health", "apt_clean": "Cleaning package cache"}


def fix_label(acts):
    a = acts[0] if acts else ""
    if a.startswith("smart_test"):
        return "Starting drive test"
    if a.startswith("tlp_mode"):
        return "Changing battery mode"
    if fixer.ROOT_ACTIONS.fullmatch(a):
        return fixer.label(a)
    return FIX_NAMES.get(a.split(":")[0], "Applying changes (waiting for password)")


def power_status():
    mode = None
    try:
        with open("/etc/tlp.d/50-pulse.conf") as f:
            first = f.readline()
        mode = first.split(":", 1)[1].strip() if first.startswith("# pulse-mode:") else None
    except OSError:
        pass
    import shutil
    return {"tlp": bool(shutil.which("tlp-stat")), "mode": mode, "accurate_net": appnet.accurate_on(),
            "accurate_installed": os.path.exists("/etc/systemd/system/pulse-nethogs.service")}


def extra_jobs():
    """Long tasks that keep their own progress: duplicate scan, cache clean, drive self-test."""
    out = []
    d = dupes.status()
    if d.get("running"):
        out.append({"id": "dupes", "kind": "dupes", "label": "Finding copies", "state": "running",
                    "progress": d["hashed"] / d["to_hash"] if d.get("to_hash") else None,
                    "detail": f"{d.get('files', 0):,} files looked at", "cancel": "/api/dupes/cancel"})
    c = integrations.caches_status()
    if c.get("running"):
        out.append({"id": "caches", "kind": "caches", "label": "Clearing app caches" if c.get("mode") == "clean" else "Measuring caches",
                    "state": "running", "progress": None, "detail": ""})
    try:
        c2 = store.connect()
        for disk in smart.details(c2)["disks"]:
            t = disk["test"]
            if t.get("running"):
                out.append({"id": "smart-" + disk["dev"], "kind": "smarttest", "label": f"Drive test ({disk['model'] or disk['dev']})",
                            "state": "running", "progress": (t.get("percent") or 0) / 100, "detail": t.get("kind") or ""})
        c2.close()
    except Exception:
        pass
    return out


def find_update(force=False):
    return updater.status(store.load_settings(), force)


def install_update():
    """Get the newer Pulse (from GitHub, or the file already in Downloads) and run it in a terminal."""
    u = find_update()["update"]
    if not u:
        return {"ok": False, "detail": "Pulse is already up to date"}
    if u["source"] == "github":
        try:
            f = updater.download(u)
        except Exception as e:
            return {"ok": False, "detail": f"Couldn't download Pulse {u['version']}: {e}"}
    else:
        f = os.path.join(updater.DL_DIR, u["file"])
    app = os.path.expanduser("~/.local/share/pulse-app/bin/pulse")
    cmd = (f"echo 'Updating Pulse to {u['version']}. It asks for your password once.'; echo; "
           f"if bash {json.dumps(f)}; then echo; echo 'Pulse {u['version']} is installed. Reopening Pulse...'; "
           f"kill {os.getpid()} 2>/dev/null; sleep 1; setsid -f {json.dumps(app)} >/dev/null 2>&1; sleep 2; "
           f"else echo; echo 'The update did not finish. Pulse still works; try again later.'; read -p 'Press Enter to close.'; fi")
    try:
        subprocess.Popen(["x-terminal-emulator", "-e", "bash", "-c", cmd], start_new_session=True)
    except OSError:
        return {"ok": False, "detail": f"Couldn't open a terminal. Run: bash {f}"}
    return {"ok": True, "detail": "The installer opened in a terminal. Type your password there."}


def safe_local_url(url):
    """Only open web pages on the home network (router, home server)."""
    m = re.match(r"^https?://([A-Za-z0-9.-]+)(:\d+)?(/[^\s]*)?$", url or "")
    if not m:
        return False
    host = m.group(1).lower()
    if host.endswith((".local", ".lan", ".ts.net")) or "." not in host:  # .ts.net: Tailscale names
        return True
    if host == homeserver.host_port(store.load_settings().get("server_host"))[0].lower():
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")  # Tailscale addresses


def period_start(kind):
    now = datetime.now()
    if kind == "today":
        return int(floor_dt(now, "day").timestamp())
    return int(floor_dt(now, "month").timestamp())


def summary(con):
    last = con.execute("SELECT ts, cpu_temp, fan, cpu_pct, mem_pct FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
    usage = {}
    for k in ("today", "month"):
        r = con.execute("SELECT SUM(rx), SUM(tx) FROM samples WHERE ts>=?", (period_start(k),)).fetchone()
        usage[k] = {"rx": r[0] or 0, "tx": r[1] or 0}
    sp = con.execute("SELECT ts, down_mbps, up_mbps, ping_ms, error FROM speedtests ORDER BY ts DESC LIMIT 1").fetchone()
    used, total, free = sensors.disk_usage("/")
    bat_pct, _ = sensors.battery_overall()
    f = store.kv_get(con, "findings")
    if not f or time.time() - f["ts"] > 3 * 3600:
        threading.Thread(target=refresh_checks, daemon=True).start()
    return {
        "collector_age": int(time.time() - last[0]) if last else None,
        "now": {"cpu_temp": sensors.cpu_temp(), "fan": sensors.fan_rpm(), "mem_pct": sensors.mem_pct(),
                "cpu_pct": last[3] if last else None, "on_ac": sensors.on_ac(), "bat_pct": bat_pct,
                "batteries": sensors.batteries(), "disk": {"used": used, "total": total, "free": free}},
        "usage": usage,
        "speed": dict(zip(("ts", "down", "up", "ping", "error"), sp)) if sp else None,
        "findings": f,
        "checking": CHECK_LOCK.locked(),
        "lite": con.lite or store.drive_full(),
        "settings": store.load_settings(),
        "machine": sensors.machine(),
        "ack": store.kv_get(con, "ack", {}),
    }


def refresh_checks():
    if not CHECK_LOCK.acquire(blocking=False):
        return
    try:
        c = store.connect()
        checks.run_all(c)
        c.close()
    finally:
        CHECK_LOCK.release()


def graphics():
    rc, so, _ = checks.sh(["lspci"])
    return [re.sub(r" \(rev \w+\)$", "", l.split(": ", 1)[1]) for l in so.splitlines()
            if re.search(r"(VGA compatible|3D|Display) controller: ", l)]


def hardware():
    osr = dict(l.split("=", 1) for l in (sensors.read("/etc/os-release", "") or "").splitlines() if "=" in l)
    cpu = next((l.split(":", 1)[1].strip() for l in (sensors.read("/proc/cpuinfo", "") or "").splitlines()
                if l.startswith("model name")), platform.processor())
    return {
        "version": VERSION,
        "model": sensors.model_name(),
        "graphics": graphics(),
        "bios": sensors.dmi("bios_version") + " (" + sensors.dmi("bios_date") + ")",
        "cpu": cpu, "ram_gb": sensors.mem_total_gb(),
        "os": osr.get("PRETTY_NAME", "Linux").strip('"'), "kernel": platform.release(),
        "disks": checks.list_disks(), "batteries": sensors.batteries(),
        "thunderbolt_nvm": sensors.thunderbolt_nvm(),
    }


def report(con):
    """Plain-text health summary to paste into an AI chat. No serial numbers, names, IPs or MACs."""
    hw = hardware()
    f = store.kv_get(con, "findings") or {"items": []}
    s = summary(con)
    lines = ["Pulse computer report (personal details removed)", "",
             f"Model: {hw['model']} | BIOS {hw['bios']}", f"CPU: {hw['cpu']} | RAM: {hw['ram_gb']} GB",
             f"Graphics: {', '.join(hw['graphics']) or '?'}",
             f"System: {hw['os']} | kernel {hw['kernel']}"]
    for d in hw["disks"]:
        lines.append(f"Drive: {d.get('model') or '?'} {d.get('size')} ({'HDD' if d.get('rota') in (True, '1', 1) else 'SSD'})")
    for b in hw["batteries"]:
        lines.append(f"{b['label']}: {b['percent']}%, health {100 - (b['wear_pct'] or 0):.0f}%, "
                     f"{b['cycles'] or '?'} cycles, charge limit {b['limit_end']}%")
    if hw["thunderbolt_nvm"]:
        lines.append("Thunderbolt firmware (NVM): " + ", ".join(hw["thunderbolt_nvm"]))
    lines += ["", f"Internet this month: {s['usage']['month']['rx'] / 1e9:.1f} GB down, {s['usage']['month']['tx'] / 1e9:.1f} GB up"]
    if s["speed"]:
        lines.append(f"Last speed test: {s['speed']['down']} Mbps down / {s['speed']['up']} up / {s['speed']['ping']} ms ping")
    lines += ["", "Findings:"]
    for i in f["items"]:
        lines.append(f"- [{i['level'].upper()}] {i['area']}: {i['title']}" + (f" — {i['detail']}" if i["detail"] else ""))
    return "\n".join(lines)


def run_fixes(con, actions):
    known = {i["fix"]["action"]: i["fix"] for i in (store.kv_get(con, "findings") or {"items": []})["items"] if i.get("fix")}
    known.setdefault("smart", {"action": "smart", "root": True})
    for a in ("install_phone_tools", "install_kdeconnect", "install_bleachbit", "install_opensnitch", "opensnitch_on", "opensnitch_off"):
        known.setdefault(a, {"action": a, "root": True})
    known.setdefault("open:github", {"action": "open:github", "root": False})
    known.setdefault("open:baobab-home", {"action": "open:baobab-home", "root": False})
    for a, root in (("apt_clean", True), ("vacuum_journal", True), ("clear_thumbnails", False)):  # Home's "Clean now"
        known.setdefault(a, {"action": a, "root": root})
    s = store.load_settings()
    known.setdefault(f"battery_limit:{s['battery_limit']}", {"action": f"battery_limit:{s['battery_limit']}", "root": True})
    results = []
    import re as _re
    for a in actions:  # drive tests: only real drive names, only these three commands
        if _re.fullmatch(r"smart_dump|smart_test:(short|long):[a-z0-9]+|smart_abort:[a-z0-9]+|tlp_mode:(saver|balanced|performance)|tlp_report|accurate_net:(on|off)", a):
            known.setdefault(a, {"action": a, "root": True})
        if fixer.ROOT_ACTIONS.fullmatch(a):  # Laptop Fixer repairs (the helper checks them again)
            known.setdefault(a, {"action": a, "root": True})
        if a in fixer.USER_FIXES:
            known.setdefault(a, {"action": a, "root": False})
    root_actions = [a for a in actions if a in known and known[a]["root"]]
    if root_actions:
        try:
            r = subprocess.run(["pkexec", HELPER, *root_actions], capture_output=True, text=True, timeout=900)
            res = json.loads(r.stdout) if r.stdout.strip().startswith("[") else \
                [{"action": a, "ok": False, "detail": "Cancelled or password not accepted"} for a in root_actions]
        except (OSError, subprocess.TimeoutExpired) as e:
            res = [{"action": a, "ok": False, "detail": str(e)} for a in root_actions]
        for x in res:
            if x["action"] == "smart" and x["ok"]:
                store.kv_set(con, "smart_last", {"ts": int(time.time()), "disks": json.loads(x["detail"])})
                x["detail"] = "Drive health read"
            results.append(x)
    for a in actions:
        if a in root_actions:
            continue
        if a in fixer.USER_FIXES:
            ok, msg = fixer.user_fix(a)
            results.append({"action": a, "ok": ok, "detail": msg})
        elif a == "clear_thumbnails":
            import shutil
            shutil.rmtree(os.path.expanduser("~/.cache/thumbnails"), ignore_errors=True)
            results.append({"action": a, "ok": True, "detail": "Thumbnail cache cleared"})
        elif a in USER_ACTIONS:
            try:
                subprocess.Popen(USER_ACTIONS[a], start_new_session=True)
                results.append({"action": a, "ok": True, "detail": "Opened"})
            except OSError:
                results.append({"action": a, "ok": False, "detail": "That program isn't installed"})
        elif a in TERMINAL_ACTIONS:
            cmd = TERMINAL_ACTIONS[a] + "; echo; read -p 'Done. Press Enter to close.'"
            try:
                subprocess.Popen(["x-terminal-emulator", "-e", "bash", "-c", cmd], start_new_session=True)
                results.append({"action": a, "ok": True, "detail": "Opened in a terminal"})
            except OSError:
                results.append({"action": a, "ok": False, "detail": "Couldn't open a terminal"})
        else:
            results.append({"action": a, "ok": False, "detail": "Not allowed"})
    for x in results:
        store.log_action(con, x["action"], x["ok"], x["detail"])
    threading.Thread(target=refresh_checks, daemon=True).start()
    return results


# ----------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "Pulse"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self):
        host = self.headers.get("Host", "")
        if host != f"127.0.0.1:{self.server.server_port}":
            self._send(403, {"error": "bad host"})
            return False
        if self.path.startswith("/api/") and not secrets.compare_digest(self.headers.get("X-Pulse-Token", ""), TOKEN):
            self._send(403, {"error": "bad token"})
            return False
        LAST_HIT[0] = time.time()
        return True

    def do_GET(self):
        if not self._guard():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if not u.path.startswith("/api/"):
            name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            path = os.path.realpath(os.path.join(WEB, name))
            if not path.startswith(os.path.realpath(WEB)) or not os.path.isfile(path):
                return self._send(404, {"error": "not found"})
            ctype = {"html": "text/html", "js": "text/javascript", "css": "text/css", "svg": "image/svg+xml", "png": "image/png"}.get(
                path.rsplit(".", 1)[-1], "application/octet-stream")
            with open(path, "rb") as f:
                return self._send(200, f.read(), ctype if ctype == "image/png" else ctype + "; charset=utf-8")
        con = store.connect()
        try:
            if u.path == "/api/time":
                name, device = q.get("range", "today"), q.get("device", "all")
                if name not in ("today", "yesterday", "week", "month") or device not in ("all", "laptop", "phone"):
                    return self._send(400, {"error": "bad range"})
                out = timeuse.report(con, store.load_settings(), name, device)
                out["tracker"] = tracker.status()
                return self._send(200, out)
            if u.path == "/api/summary":
                return self._send(200, summary(con))
            if u.path == "/api/series":
                unit = q.get("unit", "hour")
                if unit not in UNITS:
                    return self._send(400, {"error": "bad unit"})
                return self._send(200, series(con, q.get("metric", "net"), int(q["start"]), int(q["end"]), unit))
            if u.path == "/api/apps":
                return self._send(200, apps(con, int(q["start"]), int(q["end"])))
            if u.path == "/api/drives":
                return self._send(200, dupes.drives())
            if u.path == "/api/dupes":
                return self._send(200, dupes.status())
            if u.path == "/api/connections":
                return self._send(200, {"apps": integrations.connections(con, int(q.get("days", 7))),
                                        "opensnitch": integrations.opensnitch()})
            if u.path == "/api/power":
                return self._send(200, power_status())
            if u.path == "/api/dupes/thumb":
                img = dupes.thumb(q.get("path", ""))
                return self._send(200, img, "image/jpeg") if img else self._send(404, {"error": "no preview"})
            if u.path == "/api/smart":
                return self._send(200, smart.details(con))
            if u.path == "/api/live":
                return self._send(200, live.snapshot())
            if u.path == "/api/jobs":
                return self._send(200, jobs.listing(extra_jobs()))
            if u.path == "/api/kdeconnect":
                return self._send(200, integrations.kdeconnect())
            if u.path == "/api/caches":
                return self._send(200, integrations.caches_status())
            if u.path == "/api/toolbox":
                return self._send(200, toolbox.everything())
            if u.path == "/api/network":
                return self._send(200, network.overview(con, store.load_settings()))
            if u.path == "/api/update":
                return self._send(200, find_update())
            if u.path == "/api/server":
                out = homeserver.status()
                if out["has_token"]:
                    try:
                        out.update(homeserver.overview())
                    except homeserver.HAError as e:
                        out.update({"connected": False, "error": str(e)})
                return self._send(200, out)
            if u.path == "/api/fixer":
                return self._send(200, fixer.overview())
            if u.path == "/api/fixer/diagnose":
                with jobs.track("diagnose", "Checking this computer"):
                    return self._send(200, fixer.diagnose())
            if u.path == "/api/fixer/history":
                return self._send(200, fixer.history())
            if u.path == "/api/fixer/kit":
                return self._send(200, fixer.kit_targets())
            if u.path == "/api/fixer/phone":
                return self._send(200, fixer.phone_status())
            if u.path == "/api/fixer/peers":
                return self._send(200, fixer.peers(con))
            if u.path == "/api/ai":
                return self._send(200, ai.status())
            if u.path == "/api/hardware":
                return self._send(200, hardware())
            if u.path == "/api/report":
                return self._send(200, {"text": report(con)})
            if u.path == "/api/history":
                rows = con.execute("SELECT ts, action, ok, detail FROM actions ORDER BY ts DESC LIMIT 100").fetchall()
                return self._send(200, [{"ts": r[0], "action": r[1], "ok": bool(r[2]), "detail": r[3]} for r in rows])
            return self._send(404, {"error": "not found"})
        except (KeyError, ValueError) as e:
            return self._send(400, {"error": str(e)})
        finally:
            con.close()

    def do_POST(self):
        if not self._guard():
            return
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 100_000)
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "bad json"})
        con = store.connect()
        try:
            if self.path == "/api/time/on":
                ok, msg = tracker.set_on(bool(body.get("on")))
                store.log_action(con, "time_tracking", ok, msg)
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/time/mood":
                mood = str(body.get("mood", ""))
                if mood not in tracker.MOODS:
                    return self._send(400, {"error": "unknown mood"})
                timeuse.add_mood(con, mood)
                return self._send(200, {"ok": True})
            if self.path == "/api/time/use":
                what = str(body.get("what", ""))
                if what and store.load_settings()["track_on"]:
                    timeuse.note_use(con, what)
                return self._send(200, {"ok": True})
            if self.path == "/api/time/forget":
                timeuse.forget(con)
                store.log_action(con, "time_forget", True, "Recorded time deleted")
                return self._send(200, {"ok": True})
            if self.path == "/api/checks/run":
                refresh_checks()
                return self._send(200, store.kv_get(con, "findings"))
            if self.path == "/api/fix":
                acts = [a for a in body.get("actions", []) if isinstance(a, str)][:20]
                with jobs.track("fix", fix_label(acts)):
                    return self._send(200, run_fixes(con, acts))
            if self.path == "/api/speedtest":
                def st(job):
                    res = speedtest.run(store.load_settings()["speedtest_max_mb"], progress=job.update)
                    c = store.connect()
                    collector.record_speedtest(c, res)
                    c.close()
                    return res
                return self._send(200, jobs.start("speedtest", "Speed test", st).as_dict())
            if self.path == "/api/ack":
                ack = store.kv_get(con, "ack", {})
                fid, level = str(body.get("id", ""))[:80], body.get("level")
                if level in ("info", "warn", "bad"):
                    ack[fid] = level
                else:
                    ack.pop(fid, None)
                store.kv_set(con, "ack", ack)
                return self._send(200, ack)
            if self.path == "/api/dupes/scan":
                return self._send(200, dupes.start(str(body.get("path", "~")), int(body.get("min_size", 1_000_000)),
                                                   bool(body.get("hidden"))))
            if self.path == "/api/dupes/cancel":
                return self._send(200, dupes.cancel())
            if self.path == "/api/dupes/move":
                paths = [p for p in body.get("paths", []) if isinstance(p, str)][:5000]
                dest = str(body.get("dest", ""))

                def mv(job):
                    res = dupes.move(paths, dest, job)
                    c = store.connect()
                    store.log_action(c, "move_to_drive", True, f"{res['moved']} files to {res['folder']}")
                    c.close()
                    return res
                return self._send(200, jobs.start("move", f"Moving {len(paths)} file(s) to {os.path.basename(dest)}", mv).as_dict())
            if self.path == "/api/dupes/reveal":
                p = str(body.get("path", ""))
                if p not in dupes.known_paths() or not os.path.exists(p):
                    return self._send(400, {"error": "File not found"})
                try:
                    subprocess.Popen(["nemo", p], start_new_session=True)  # opens the folder with the file selected
                except OSError:
                    subprocess.Popen(["xdg-open", os.path.dirname(p)], start_new_session=True)
                return self._send(200, {"ok": True})
            if self.path == "/api/dupes/trash":
                res = dupes.trash([p for p in body.get("paths", []) if isinstance(p, str)][:5000])
                if res.get("trashed"):
                    store.log_action(con, "trash_duplicates", True, f"{res['trashed']} files, {res['freed']} bytes to Trash")
                return self._send(200, res)
            if self.path == "/api/toolbox/action":
                kind, ident, act = str(body.get("kind")), str(body.get("id", "")), str(body.get("action", ""))
                ok, msg = (toolbox.android_action(ident, act) if kind == "android" else
                           toolbox.iphone_action(ident, act) if kind == "iphone" else (False, "Unknown"))
                store.log_action(con, f"phone:{act}", ok, msg)
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/jobs/cancel":
                return self._send(200, jobs.cancel(int(body.get("id", 0))) or {})
            if self.path == "/api/live/end":
                ok, msg = live.end_process(body.get("pid"), bool(body.get("force")))
                if ok:
                    store.log_action(con, "end_program", True, f"pid {body.get('pid')}")
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/opensnitch/open":
                ok, msg = integrations.open_opensnitch()
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/kdeconnect":
                ok, msg = integrations.kdeconnect_action(str(body.get("id", "")), str(body.get("action", "")))
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/caches":
                res = integrations.caches_run(bool(body.get("clean")))
                if body.get("clean") and not res.get("error"):
                    store.log_action(con, "clear_app_caches", True, "BleachBit cache clean started")
                return self._send(200, res)
            if self.path == "/api/network/scan":
                def scan(job):
                    job.update(0.1, "Asking every address on your network…")
                    c = store.connect()
                    try:
                        return network.scan(c)
                    finally:
                        c.close()
                return self._send(200, jobs.start("netscan", "Checking who's connected", scan).as_dict())
            if self.path == "/api/network/label":
                network.label(con, str(body.get("mac", ""))[:17].lower(), str(body.get("label", "")))
                return self._send(200, {"ok": True})
            if self.path == "/api/open":
                url = str(body.get("url", ""))
                if not safe_local_url(url):
                    return self._send(400, {"error": "Only home-network pages can be opened"})
                subprocess.Popen(["xdg-open", url], start_new_session=True)
                return self._send(200, {"ok": True})
            if self.path == "/api/update":
                res = install_update()
                store.log_action(con, "update", res["ok"], res["detail"])
                return self._send(200, res)
            if self.path == "/api/update/check":
                return self._send(200, find_update(force=True))
            if self.path == "/api/server/connect":
                res = homeserver.connect(str(body.get("token", "")))
                store.log_action(con, "server_connect", res["ok"], res["detail"])
                return self._send(200, res)
            if self.path == "/api/server/disconnect":
                store.log_action(con, "server_disconnect", True, "Home Assistant key removed")
                return self._send(200, homeserver.disconnect())
            if self.path == "/api/server/call":
                ent = body.get("entity_id")
                res = homeserver.call(str(body.get("domain", "")), str(body.get("service", "")),
                                      str(ent) if ent is not None else None)
                store.log_action(con, f"server:{body.get('domain')}.{body.get('service')}", res["ok"],
                                 f"{ent or 'server'}: {res['detail']}")
                return self._send(200, res)
            if self.path == "/api/fixer/solve":
                with jobs.track("solve", "Looking into the problem"):
                    return self._send(200, fixer.solve(str(body.get("symptom", "")), str(body.get("text", ""))[:2000], con))
            if self.path == "/api/fixer/remote":
                act, user, host = str(body.get("action", "")), str(body.get("user", "")), str(body.get("host", "")).strip()
                try:
                    if act == "check":
                        with jobs.track("remote", f"Checking {host}"):
                            res = fixer.remote_check(user, host)
                    elif act in ("fix", "key"):
                        ok, msg = (fixer.remote_fix if act == "fix" else fixer.setup_key)(user, host)
                        res = {"ok": ok, "detail": msg}
                    else:
                        return self._send(400, {"error": "unknown action"})
                except ValueError as e:
                    return self._send(200, {"ok": False, "detail": str(e)})
                store.log_action(con, f"rescue_{act}", res["ok"], f"{host}: {res.get('detail') or 'checked'}")
                return self._send(200, res)
            if self.path == "/api/fixer/kit":
                dest = str(body.get("path", ""))
                try:
                    with jobs.track("kit", "Making the rescue kit"):
                        res = fixer.make_kit(dest)
                except (ValueError, OSError) as e:
                    res = {"ok": False, "detail": str(e)[:300]}
                store.log_action(con, "rescue_kit", res["ok"], res["detail"])
                return self._send(200, res)
            if self.path == "/api/fixer/phone":
                ok, msg = fixer.phone_set(bool(body.get("on")))
                store.log_action(con, "phone_access", ok, msg)
                return self._send(200, {"ok": ok, "detail": msg})
            if self.path == "/api/fixer/report":
                d = fixer.diagnose()
                return self._send(200, {"text": fixer.ai_report(str(body.get("text", ""))[:2000], d)})
            if self.path == "/api/ai/key":
                res = ai.save_key(str(body.get("key", "")))
                store.log_action(con, "ai_key", res["ok"], res["detail"])
                return self._send(200, res)
            if self.path == "/api/ai/setup":
                return self._send(200, jobs.start("aisetup", "Setting up AI help", ai.setup).as_dict())
            if self.path == "/api/ai/ask":
                q = str(body.get("text", ""))[:2000]
                with jobs.track("ai", "Asking the AI"):
                    d = fixer.diagnose()
                    res = ai.ask(fixer.ai_report(q, d))
                store.log_action(con, "ai_ask", res.get("ok", False), q[:200])
                return self._send(200, res)
            if self.path == "/api/settings":
                return self._send(200, store.save_settings(body))
            return self._send(404, {"error": "not found"})
        except (sqlite3.OperationalError, OSError) as e:
            if not store.drive_full(e):
                raise
            return self._send(507, {"error": "The drive is full, so that couldn't be saved. Open Fix it and press Make room now."})
        finally:
            con.close()


def open_window(url):
    try:
        import gi
        from gi.repository import GLib
        GLib.set_prgname("pulse")  # must happen before GTK starts: the panel matches the icon by this name
        GLib.set_application_name("Pulse")
        gi.require_version("Gtk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import Gtk, WebKit2
    except (ImportError, ValueError):
        return False
    Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
    Gtk.Window.set_default_icon_name("pulse-laptop-dashboard")
    win = Gtk.Window(title="Pulse")
    win.set_default_size(1180, 820)
    win.set_wmclass("pulse", "Pulse")
    try:
        win.set_icon_from_file(os.path.join(WEB, "png", "256.png"))
    except Exception:
        win.set_icon_name("pulse-laptop-dashboard")
    if store.drive_full():  # keep the window's own files in memory
        view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
    else:
        view = WebKit2.WebView()
    try:
        from gi.repository import Gdk
        view.set_background_color(Gdk.RGBA(0.06, 0.07, 0.07, 1))  # no white flash on open
    except Exception:
        pass
    view.get_settings().set_enable_developer_extras(bool(os.environ.get("PULSE_DEV")))
    view.load_uri(url)
    win.add(view)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    Gtk.main()
    return True


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PULSE_PORT", 0))), Handler)
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/#t={TOKEN}"
    if len(sys.argv) > 2 and sys.argv[1] == "--cleanup":  # from Nemo's right-click "Find duplicates here"
        from urllib.parse import quote
        url += "&scan=" + quote(sys.argv[2])
    if "--fix" in sys.argv[1:] or store.drive_full():  # "Fix my laptop", or a full drive: straight to Fix it
        url += "&view=fix"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if os.environ.get("PULSE_NO_WINDOW"):
        print(url, flush=True)
        srv_wait()
    elif not open_window(url):
        webbrowser.open(url)
        srv_wait(idle_exit=1800)


def srv_wait(idle_exit=None):
    while True:
        time.sleep(30)
        if idle_exit and time.time() - LAST_HIT[0] > idle_exit:
            sys.exit(0)


if __name__ == "__main__":
    main()
