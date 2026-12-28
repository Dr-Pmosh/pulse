"""Reads hardware state straight from the kernel (/sys, /proc). No root needed, no extra packages."""
import glob
import os
import re
import shutil

ROOT = os.environ.get("PULSE_SYSROOT", "")  # for testing with a fake /sys tree

# Interfaces that would double-count traffic (VPNs, containers, loopback)
SKIP_IFACE = re.compile(r"^(lo|ifb|dummy|sit|ip6tnl|veth|docker|br-|virbr|tun|tap|wg|tailscale|zt|vmnet|vboxnet)")


def p(path):
    return ROOT + path


def read(path, default=None):
    if not (ROOT and path.startswith(ROOT)):
        path = p(path)
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def read_num(path, default=None):
    v = read(path)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def net_counters():
    out = {}
    txt = read("/proc/net/dev", "")
    for line in txt.splitlines()[2:]:
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip()
        if SKIP_IFACE.match(name):
            continue
        f = rest.split()
        out[name] = (int(f[0]), int(f[8]))
    return out


def iface_kind(name):
    if os.path.isdir(p(f"/sys/class/net/{name}/wireless")) or name.startswith("wl"):
        return "Wi-Fi"
    if name.startswith(("en", "eth")):
        return "Cable"
    if name.startswith(("ww", "usb", "rndis")):
        return "Mobile / USB"
    return name


def default_iface():
    """Interface that currently carries the default route."""
    txt = read("/proc/net/route", "")
    for line in txt.splitlines()[1:]:
        f = line.split()
        if len(f) > 2 and f[1] == "00000000":
            return f[0]
    return None


def cpu_times():
    line = (read("/proc/stat", "") or "").splitlines()[0:1]
    if not line:
        return None
    f = [int(x) for x in line[0].split()[1:]]
    idle = f[3] + (f[4] if len(f) > 4 else 0)
    return sum(f), idle


def _hwmon(name):
    for d in glob.glob(p("/sys/class/hwmon/hwmon*")):
        if read(d + "/name") == name:
            return d
    return None


def cpu_temp():
    d = _hwmon("coretemp") or _hwmon("k10temp") or _hwmon("zenpower")  # Intel, AMD
    if d:
        temps = [read_num(f) for f in glob.glob(d + "/temp*_input")]
        temps = [t for t in temps if t]
        if temps:
            return round(max(temps) / 1000, 1)
    best = None
    for z in glob.glob(p("/sys/class/thermal/thermal_zone*")):
        t = read_num(z + "/temp")
        kind = read(z + "/type", "")
        if t is None:
            continue
        if kind == "x86_pkg_temp":
            return round(t / 1000, 1)
        best = max(best or 0, t)
    return round(best / 1000, 1) if best else None


def fan_rpm():
    d = _hwmon("thinkpad")
    if d:
        v = read_num(d + "/fan1_input")
        return int(v) if v is not None else None
    for f in glob.glob(p("/sys/class/hwmon/hwmon*/fan1_input")):
        v = read_num(f)
        if v is not None:
            return int(v)
    return None


def throttle_count():
    """Heat-throttle events. Every core reports the same package counter, so count each package once."""
    seen = {}
    for f in glob.glob(p("/sys/devices/system/cpu/cpu*/thermal_throttle/package_throttle_count")):
        pkg = read(os.path.dirname(os.path.dirname(f)) + "/topology/physical_package_id", "0")
        v = read_num(f)
        if v is not None and pkg not in seen:
            seen[pkg] = int(v)
    return sum(seen.values()) if seen else None


def mem_pct():
    info = {}
    for line in (read("/proc/meminfo", "") or "").splitlines():
        k, _, v = line.partition(":")
        info[k] = int(v.split()[0]) if v.split() else 0
    tot = info.get("MemTotal")
    if not tot:
        return None
    return round(100 * (tot - info.get("MemAvailable", 0)) / tot, 1)


def mem_total_gb():
    for line in (read("/proc/meminfo", "") or "").splitlines():
        if line.startswith("MemTotal"):
            return round(int(line.split()[1]) / 1024 / 1024, 1)
    return None


def on_ac():
    for d in glob.glob(p("/sys/class/power_supply/*")):
        if read(d + "/type") == "Mains":
            return read(d + "/online") == "1"
    return None


def batteries():
    out = []
    thinkpad = dmi("sys_vendor").lower().startswith("lenovo")
    for d in sorted(glob.glob(p("/sys/class/power_supply/BAT*"))):
        if read(d + "/present", "1") != "1":
            continue
        name = os.path.basename(d)
        volt = (read_num(d + "/voltage_min_design") or read_num(d + "/voltage_now") or 0) / 1e6
        full = read_num(d + "/energy_full")
        design = read_num(d + "/energy_full_design")
        now = read_num(d + "/energy_now")
        if full is None and read_num(d + "/charge_full") is not None:
            full = read_num(d + "/charge_full") * volt
            design = (read_num(d + "/charge_full_design") or 0) * volt
            now = (read_num(d + "/charge_now") or 0) * volt
        power = read_num(d + "/power_now")
        if power is None and read_num(d + "/current_now") is not None:
            power = read_num(d + "/current_now") * (read_num(d + "/voltage_now") or 0) / 1e6
        end = read_num(d + "/charge_control_end_threshold", read_num(d + "/charge_stop_threshold"))
        start = read_num(d + "/charge_control_start_threshold", read_num(d + "/charge_start_threshold"))
        wh = lambda v: round(v / 1e6, 1) if v else None
        b = {
            "name": name,
            "label": "Battery",
            "status": read(d + "/status", "Unknown"),
            "percent": read_num(d + "/capacity"),
            "full_wh": wh(full),
            "design_wh": wh(design),
            "now_wh": wh(now),
            "power_w": round(power / 1e6, 1) if power else 0.0,
            "cycles": int(read_num(d + "/cycle_count") or 0) or None,
            "model": read(d + "/model_name", ""),
            "maker": read(d + "/manufacturer", ""),
            "limit_end": int(end) if end is not None else None,
            "limit_start": int(start) if start is not None else None,
        }
        b["wear_pct"] = round(100 * (1 - full / design), 1) if full and design else None
        out.append(b)
    if len(out) > 1:  # two-battery ThinkPads have one inside and one at the back
        for i, b in enumerate(out):
            b["label"] = ({"BAT0": "Internal battery", "BAT1": "Rear battery"}.get(b["name"]) if thinkpad else None) or f"Battery {i + 1}"
    return out


def battery_overall():
    bats = batteries()
    if not bats:
        return None, 0.0
    now = sum(b["now_wh"] or 0 for b in bats)
    full = sum(b["full_wh"] or 0 for b in bats)
    pct = round(100 * now / full, 1) if full else bats[0]["percent"]
    return pct, round(sum(b["power_w"] or 0 for b in bats), 1)


def disk_usage(path="/"):
    try:
        u = shutil.disk_usage(path)
        return u.used, u.total, u.free
    except OSError:
        return None, None, None


def dmi(field):
    return read(f"/sys/class/dmi/id/{field}", "")


# ----------------------------------------------------------------- what computer is this
PLACEHOLDERS = {"none", "default string", "to be filled by o.e.m.", "system product name", "system version",
                "system manufacturer", "not applicable", "not specified", "o.e.m."}
MAKERS = (("lenovo", "Lenovo"), ("asus", "ASUS"), ("dell", "Dell"), ("hewlett", "HP"), ("hp", "HP"), ("acer", "Acer"),
          ("micro-star", "MSI"), ("apple", "Apple"), ("framework", "Framework"), ("gigabyte", "Gigabyte"))


def _maker_field(field):
    v = dmi(field).strip()
    return "" if v.lower() in PLACEHOLDERS else v


def model_name():
    """The name people know the computer by, e.g. 'Dell Latitude 1234'."""
    vendor = _maker_field("sys_vendor")
    maker = next((name for start, name in MAKERS if vendor.lower().startswith(start)), vendor)
    model = _maker_field("product_name")
    if maker == "Lenovo":  # Lenovo keeps the friendly name in the version field
        model = _maker_field("product_version") or model
    words = []
    for w in model.replace("_ASUSLaptop", "").replace("_", " ").split():  # ASUS repeats the model number
        if w not in words and w.lower() != maker.lower():
            words.append(w)
    return " ".join(filter(None, [maker, *words])) or "Unknown computer"


def machine():
    """What Pulse adapts to."""
    bats = batteries()
    chassis = int(read_num("/sys/class/dmi/id/chassis_type", 0))
    kind = ("laptop" if bats or chassis in (8, 9, 10, 11, 14, 30, 31, 32)
            else "desktop" if chassis in (3, 4, 5, 6, 7, 13, 15, 16, 35, 36) else "computer")
    return {"name": model_name(), "kind": kind, "battery": bool(bats),
            "charge_limit": any(b["limit_end"] is not None for b in bats), "fan": fan_rpm() is not None}


def thunderbolt_nvm():
    vals = [read(f) for f in glob.glob(p("/sys/bus/thunderbolt/devices/*/nvm_version"))]
    return [v for v in vals if v]
