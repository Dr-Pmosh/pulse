"""Live view: everything the laptop is doing right now, measured between two calls (about a second apart)."""
import glob
import os
import pwd
import signal
import time

from . import sensors

CLK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
MY_UID = os.getuid()
_prev = {}
_users = {}


def _read(path):
    for base in ((sensors.ROOT, "") if sensors.ROOT else ("",)):
        try:
            with open(base + path) as f:
                return f.read()
        except OSError:
            continue
    return ""


def _cpu_lines():
    out = {}
    for line in _read("/proc/stat").splitlines():
        if line.startswith("cpu"):
            f = line.split()
            vals = list(map(int, f[1:]))
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            out[f[0]] = (sum(vals), idle)
    return out


def _disk_io():
    rd = wr = 0
    for line in _read("/proc/diskstats").splitlines():
        f = line.split()
        if len(f) > 9 and (f[2].startswith(("nvme", "mmcblk")) and "p" not in f[2][4:] or
                           f[2][:2] in ("sd", "vd") and not f[2][-1].isdigit()):
            rd += int(f[5]) * 512
            wr += int(f[9]) * 512
    return rd, wr


def _net():
    return sensors.net_counters()


def _gpu():
    for card in sorted(glob.glob(sensors.ROOT + "/sys/class/drm/card[0-9]")):
        cur = sensors.read_num(card[len(sensors.ROOT):] + "/gt_act_freq_mhz") or sensors.read_num(card[len(sensors.ROOT):] + "/gt_cur_freq_mhz")
        mx = sensors.read_num(card[len(sensors.ROOT):] + "/gt_max_freq_mhz")
        if cur is not None and mx:
            return {"mhz": cur, "max_mhz": mx, "pct": round(100 * cur / mx)}
        busy = sensors.read_num(card[len(sensors.ROOT):] + "/device/gpu_busy_percent")  # AMD
        if busy is not None:
            return {"mhz": None, "max_mhz": None, "pct": round(busy)}
    return None


def _temps():
    out = []
    for hw in glob.glob(sensors.ROOT + "/sys/class/hwmon/hwmon*"):
        name = _read(hw[len(sensors.ROOT):] + "/name").strip()
        for t in sorted(glob.glob(hw + "/temp*_input")):
            v = sensors.read_num(t[len(sensors.ROOT):])
            if v is None:
                continue
            label = _read(t[len(sensors.ROOT):].replace("_input", "_label")).strip() or name
            out.append({"name": label if name in label else f"{label}", "src": name, "c": round(v / 1000, 1)})
    return out


def _procs():
    procs = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as fh:
                st = fh.read()
        except OSError:
            continue
        try:
            name = st[st.index("(") + 1:st.rindex(")")]
            f = st[st.rindex(")") + 2:].split()
            ticks = int(f[11]) + int(f[12])
            rss = int(f[21]) * PAGE
        except (ValueError, IndexError):
            continue
        try:
            uid = os.stat(f"/proc/{d}").st_uid
        except OSError:
            uid = -1
        procs[int(d)] = (name, ticks, rss, uid)
    return procs


def _user(uid):
    if uid not in _users:
        try:
            _users[uid] = pwd.getpwuid(uid).pw_name
        except KeyError:
            _users[uid] = str(uid)
    return _users[uid]


def snapshot():
    now = time.time()
    cur = {"t": now, "cpu": _cpu_lines(), "disk": _disk_io(), "net": _net(), "procs": _procs()}
    prev = _prev.get("s")
    _prev["s"] = cur
    if not prev or now - prev["t"] < 0.2:
        time.sleep(0.5)
        return snapshot()
    dt = now - prev["t"]

    def pct(k):
        a, b = cur["cpu"].get(k), prev["cpu"].get(k)
        if not a or not b or a[0] <= b[0]:
            return 0.0
        return round(100 * (1 - (a[1] - b[1]) / (a[0] - b[0])), 1)

    cores = sorted((k for k in cur["cpu"] if k != "cpu"), key=lambda k: int(k[3:]))
    freqs = [sensors.read_num(f"/sys/devices/system/cpu/{c}/cpufreq/scaling_cur_freq") for c in cores]
    rx = sum(v[0] for v in cur["net"].values()) - sum(v[0] for k, v in prev["net"].items() if k in cur["net"])
    tx = sum(v[1] for v in cur["net"].values()) - sum(v[1] for k, v in prev["net"].items() if k in cur["net"])

    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        mem[k] = int(v.split()[0]) * 1024 if v.split() else 0
    total_ticks = (cur["cpu"]["cpu"][0] - prev["cpu"]["cpu"][0]) or 1
    ncpu = len(cores) or 1
    plist = []
    for pid, (name, ticks, rss, uid) in cur["procs"].items():
        p = prev["procs"].get(pid)
        cpu = (ticks - p[1]) / total_ticks * 100 * ncpu if p and p[0] == name else 0.0
        plist.append({"pid": pid, "name": name, "cpu": round(cpu, 1), "mem": rss, "user": _user(uid), "mine": uid == MY_UID})
    plist.sort(key=lambda p: (-p["cpu"], -p["mem"]))
    bat_pct, power = sensors.battery_overall()
    return {
        "t": now,
        "cpu": {"total": pct("cpu"), "cores": [{"pct": pct(c), "mhz": round(f / 1000) if f else None} for c, f in zip(cores, freqs)]},
        "temps": _temps(), "cpu_temp": sensors.cpu_temp(), "fan": sensors.fan_rpm(),
        "mem": {"total": mem.get("MemTotal", 0), "used": mem.get("MemTotal", 0) - mem.get("MemAvailable", 0),
                "cache": mem.get("Cached", 0) + mem.get("Buffers", 0),
                "swap_total": mem.get("SwapTotal", 0), "swap_used": mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)},
        "disk": {"read": max(0, (cur["disk"][0] - prev["disk"][0]) / dt), "write": max(0, (cur["disk"][1] - prev["disk"][1]) / dt)},
        "net": {"rx": max(0, rx / dt), "tx": max(0, tx / dt)},
        "gpu": _gpu(), "power_w": power if sensors.on_ac() is False else None, "on_ac": sensors.on_ac(), "bat_pct": bat_pct,
        "procs": plist[:60], "nprocs": len(plist),
    }


def end_process(pid, force=False):
    """Only your own programs, never system ones."""
    try:
        if os.stat(f"/proc/{int(pid)}").st_uid != MY_UID or int(pid) == os.getpid():
            return False, "Pulse can only end your own programs."
        os.kill(int(pid), signal.SIGKILL if force else signal.SIGTERM)
        return True, "Program ended" if force else "Asked the program to close"
    except (OSError, ValueError) as e:
        return False, str(e)
