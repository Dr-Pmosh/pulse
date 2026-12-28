"""Health, security and tune-up checks.

Each check returns findings:
  {id, area, level: ok|info|warn|bad, title, detail, fix?: {action, label, safe, root}}
"safe" fixes are the only ones the "Fix the safe things" button will touch.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import time

from . import sensors, store, timeuse

HELPER = "/usr/local/libexec/pulse-helper"
GB = 1024 ** 3


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


def have(cmd):
    return shutil.which(cmd) is not None


def F(id, area, level, title, detail="", fix=None):
    return {"id": id, "area": area, "level": level, "title": title, "detail": detail, "fix": fix}


def fix(action, label, safe=True, root=True):
    return {"action": action, "label": label, "safe": safe, "root": root}


def dir_size(path):
    total = 0
    for dp, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- battery
def check_battery(con, settings):
    out = []
    bats = sensors.batteries()
    if not bats:
        if sensors.machine()["kind"] == "desktop":
            return []
        return [F("bat-none", "Battery", "info", "No battery found", "Running on mains power only.")]
    for b in bats:
        w = b["wear_pct"]
        cyc = f", {b['cycles']} charge cycles" if b["cycles"] else ""
        if w is None:
            continue
        if w >= 35:
            out.append(F(f"bat-wear-{b['name']}", "Battery", "bad", f"{b['label']} is worn out ({w:.0f}% capacity lost)",
                         f"Holds {b['full_wh']} Wh of its original {b['design_wh']} Wh{cyc}. Replacement batteries are usually easy to find."))
        elif w >= 20:
            out.append(F(f"bat-wear-{b['name']}", "Battery", "warn", f"{b['label']} is ageing ({w:.0f}% capacity lost)",
                         f"Holds {b['full_wh']} of {b['design_wh']} Wh{cyc}. Still fine; keep an eye on it."))
        else:
            out.append(F(f"bat-wear-{b['name']}", "Battery", "ok", f"{b['label']} is healthy ({100 - w:.0f}% of original capacity)",
                         f"{b['full_wh']} of {b['design_wh']} Wh{cyc}."))
    limits = [b["limit_end"] for b in bats if b["limit_end"] is not None]
    target = settings["battery_limit"]
    if limits and max(limits) > target:
        many = len(bats) > 1
        out.append(F("bat-limit", "Battery", "info", f"Stop charging at {target}% to make the {'batteries' if many else 'battery'} last longer",
                     "A battery kept at 100% all day wears out faster. This computer can stop charging at a set level. "
                     "You can change the level in Settings, or set it back to 100% before a trip.",
                     fix(f"battery_limit:{target}", f"Limit to {target}%")))
    elif limits:
        out.append(F("bat-limit", "Battery", "ok", f"Charging stops at {max(limits)}%", "Good for battery lifespan."))
    return out


# ---------------------------------------------------------------- heat
def check_heat(con, settings):
    out = []
    week = int(time.time()) - 7 * 86400
    now_t = sensors.cpu_temp()
    row = con.execute("SELECT ts, cpu_temp FROM samples WHERE ts>? AND cpu_temp IS NOT NULL ORDER BY cpu_temp DESC LIMIT 1", (week,)).fetchone()
    hot = con.execute("SELECT COUNT(*) FROM samples WHERE ts>? AND cpu_temp>=95", (week,)).fetchone()[0] or 0
    if row:
        peak, when = row[1], time.strftime("%a %-d %b, %H:%M", time.localtime(row[0]))
        if peak >= 95:
            out.append(F("heat", "Temperature", "bad" if hot >= 30 else "warn",
                         f"Got very hot this week: {peak:.0f} °C on {when}",
                         f"{hot} minute(s) at 95 °C or more; the limit is 100 °C. Cleaning the fan and replacing the "
                         "thermal paste usually lowers peaks, most on an older machine."))
        elif peak >= 87:
            out.append(F("heat", "Temperature", "info", f"Ran warm at times this week (peak {peak:.0f} °C, {when})",
                         "Normal under heavy load. Worth a fan clean if it happens often."))
        else:
            out.append(F("heat", "Temperature", "ok", f"Temperature is fine (peak {peak:.0f} °C this week)", ""))
    mins = con.execute("SELECT COUNT(*) FROM samples WHERE ts>? AND throttle>0 AND cpu_temp>=85", (week,)).fetchone()[0] or 0
    if mins >= 30:
        out.append(F("throttle", "Temperature", "warn", f"Slowed down by heat for {mins} minutes this week",
                     "The processor slows itself to cool down. " +
                     ("Many ThinkPads do this too early; a fan clean and the open-source tool 'throttled' usually fix it."
                      if "ThinkPad" in sensors.model_name() else "A fan clean and clear air vents usually help.")))
    elif mins > 0:
        out.append(F("throttle", "Temperature", "info", f"Slowed down by heat for {mins} minutes this week",
                     "Normal now and then under heavy load. Worth a look only if it keeps growing."))
    fan = sensors.fan_rpm()
    if fan == 0 and now_t and now_t > 80:
        out.append(F("fan", "Temperature", "bad", "Fan isn't spinning while the computer is hot",
                     "The fan may be stuck or broken."))
    return out


# ---------------------------------------------------------------- disk + drive
def list_disks():
    rc, so, _ = sh(["lsblk", "-J", "-d", "-o", "NAME,MODEL,SIZE,ROTA,TYPE,TRAN"])
    rc2, sizes, _ = sh(["lsblk", "-dnbo", "NAME,SIZE"])
    empty = {l.split()[0] for l in sizes.splitlines() if len(l.split()) == 2 and l.split()[1] == "0"}
    try:
        return [d for d in json.loads(so)["blockdevices"] if d.get("type") == "disk"
                and not d["name"].startswith(("zram", "loop")) and d["name"] not in empty]
    except (ValueError, KeyError):
        return []


def check_disk(con, settings):
    out = []
    used, total, free = sensors.disk_usage("/")
    if total:
        pct = 100 * used / total
        msg = f"{human(free)} free of {human(total)}"
        lvl = "bad" if pct > 92 else "warn" if pct > 85 else "ok"
        title = {"bad": "Disk is almost full", "warn": "Disk is getting full", "ok": "Plenty of disk space"}[lvl]
        out.append(F("disk-space", "Drive", lvl, title, msg,
                     fix("open:baobab", "See what's using space", safe=False, root=False) if lvl != "ok" else None))

    from . import smart as smartmod
    smart = smartmod.load(con)
    if not smart:
        out.append(F("smart", "Drive", "info", "Drive health hasn't been checked yet",
                     "Reads the drive's built-in health report (wear, errors, temperature). Takes a few seconds.",
                     fix("smart", "Check drive health")))
    else:
        out.extend(smart_findings(smart))

    if have("systemctl"):
        rc, so, _ = sh(["systemctl", "is-enabled", "fstrim.timer"])
        if so.strip() not in ("enabled", "static") and any(d.get("rota") in (False, "0", 0) for d in list_disks()):
            out.append(F("trim", "Drive", "warn", "SSD maintenance (TRIM) is switched off",
                         "TRIM keeps an SSD fast over time. Turning it on runs it once a week.",
                         fix("enable_fstrim", "Turn on")))
        elif so.strip() in ("enabled", "static"):
            out.append(F("trim", "Drive", "ok", "SSD weekly maintenance (TRIM) is on", ""))
    return out


def smart_findings(smart):
    out = []
    age = int((time.time() - smart.get("ts", 0)) / 86400)
    when = "today" if age == 0 else "yesterday" if age == 1 else f"{age} days ago"
    for d in smart.get("disks", []):
        j = d.get("data") or {}
        name = j.get("model_name") or d.get("dev")
        passed = (j.get("smart_status") or {}).get("passed")
        nv = j.get("nvme_smart_health_information_log")
        if passed is None and not nv and not j.get("ata_smart_attributes") and not d.get("error"):
            continue  # nothing to judge (card reader, USB stick)
        bits = []
        lvl = "ok"
        if nv:
            used = nv.get("percentage_used")
            if used is not None:
                bits.append(f"{used}% worn")
                lvl = "bad" if used >= 90 else "warn" if used >= 70 else lvl
            if nv.get("media_errors"):
                bits.append(f"{nv['media_errors']} media errors")
                lvl = "bad"
            if nv.get("critical_warning"):
                lvl = "bad"
                bits.append("critical warning flag set")
            if nv.get("available_spare") is not None and nv.get("available_spare_threshold") is not None \
                    and nv["available_spare"] <= nv["available_spare_threshold"]:
                lvl = "bad"
            if nv.get("data_units_written"):
                bits.append(f"{nv['data_units_written'] * 512000 / 1e12:.1f} TB written in total")
        else:
            for a in (j.get("ata_smart_attributes") or {}).get("table", []):
                if a.get("id") in (5, 187, 197, 198) and a.get("raw", {}).get("value"):
                    lvl = "warn" if lvl == "ok" else lvl
                    bits.append(f"{a['name']}: {a['raw']['value']}")
                if a.get("id") in (177, 231, 233) and a.get("value") is not None:
                    bits.append(f"{100 - a['value']}% worn" if a["id"] != 233 else f"wear indicator {a['value']}")
        if passed is False:
            lvl = "bad"
        hours = (j.get("power_on_time") or {}).get("hours")
        if hours:
            bits.append(f"{hours:,} hours powered on")
        title = {"ok": f"Drive is healthy ({name})", "warn": f"Drive shows early warning signs ({name})",
                 "bad": f"Drive may be failing – back up now ({name})"}[lvl]
        if d.get("error"):
            lvl, title, bits = "info", f"Couldn't read health of {d.get('dev')}", [d["error"]]
        out.append(F(f"smart-{d.get('dev')}", "Drive", lvl, title,
                     "; ".join(bits) + f". Checked {when}.", fix("smart", "Check again", safe=False)))
    return out


# ---------------------------------------------------------------- updates + firmware
def check_updates(con, settings):
    out = []
    if have("apt"):
        # Simulate the upgrade instead of "apt list --upgradable": the simulation skips held and
        # phased (slowly rolled-out) updates, the same ones Update Manager hides.
        rc, so, _ = sh(["apt-get", "-s", "-o", "Debug::NoLocking=1", "dist-upgrade"], timeout=60)
        if rc == 0:
            pkgs = [l.split()[1] for l in so.splitlines() if l.startswith("Inst ")]
        else:
            rc, so, _ = sh(["apt", "list", "--upgradable"], timeout=30)
            pkgs = [l.split("/")[0] for l in so.splitlines() if "/" in l and "upgradable" in l]
        n = len(pkgs)
        if n:
            out.append(F("updates", "Updates", "warn" if n > 20 else "info", f"{n} software update{'s' if n > 1 else ''} waiting",
                         "Updates fix security holes and bugs. Install them from Update Manager (press Refresh there). "
                         + ("Waiting: " + ", ".join(pkgs[:6]) + ("…" if n > 6 else "") + "."),
                         fix("open:mintupdate", "Open Update Manager", safe=False, root=False)))
        else:
            out.append(F("updates", "Updates", "ok", "Software is up to date", ""))
    rc, so, _ = sh(["dpkg-query", "-W", "-f=${Package} ${Status}\n", "linux-image-[0-9]*"])
    kernels = [l for l in so.splitlines() if "install ok installed" in l]
    if len(kernels) > 3:
        out.append(F("kernels", "Updates", "info", f"{len(kernels)} old system versions (kernels) are installed",
                     "Each takes ~300 MB. Remove old ones in Update Manager → View → Linux kernels (keep the newest two).",
                     fix("open:mintupdate", "Open Update Manager", safe=False, root=False)))
    if os.path.exists("/etc/systemd/system/timers.target.wants/mintupdate-automation-upgrade.timer"):
        out.append(F("autoupdate", "Updates", "ok", "Automatic updates are on", ""))
    elif have("mintupdate"):
        out.append(F("autoupdate", "Updates", "info", "Automatic updates are off",
                     "Update Manager → Edit → Preferences → Automation → turn on 'Apply updates automatically'.",
                     fix("open:mintupdate", "Open Update Manager", safe=False, root=False)))
    if have("fwupdmgr"):
        rc, so, _ = sh(["fwupdmgr", "get-updates", "--json"], timeout=40)
        try:
            devs = json.loads(so).get("Devices", [])
        except ValueError:
            devs = []
        names = [d.get("Name", "device") for d in devs if d.get("Releases")]
        if names:
            tb = "ThinkPad" in sensors.model_name() and any("thunderbolt" in n.lower() for n in names)
            out.append(F("firmware", "Updates", "bad" if tb else "warn", "Firmware updates available: " + ", ".join(names),
                         ("Install the Thunderbolt one soon: some ThinkPads have a known bug that can permanently kill the "
                          "Thunderbolt/USB-C port. " if tb else "") +
                         "Plug in the charger first. A terminal opens and asks before installing anything.",
                         fix("terminal:fwupdmgr update", "Install in terminal", safe=False, root=False)))
        elif rc == 0 or "No updates" in so:
            if bios_covered():
                out.append(F("firmware", "Updates", "ok", "Firmware is up to date",
                             "Based on the last firmware list download."))
            else:
                date = sensors.dmi("bios_date")
                out.append(F("firmware", "Updates", "ok", "No firmware updates found, but the BIOS can't be checked",
                             "Linux's firmware service has no BIOS listed for this computer. " +
                             (f"Yours is dated {date} (month/day/year). " if date else "") +
                             "Look on the maker's support website for a newer one."))
    return out


def bios_covered():
    """Does the Linux firmware service (LVFS) carry BIOS updates for this computer?"""
    _, so, _ = sh(["fwupdmgr", "get-devices", "--json"], timeout=40)
    try:
        devs = json.loads(so).get("Devices", [])
    except ValueError:
        return False
    return any(d.get("Name") in ("System Firmware", "BIOS") and "supported" in d.get("Flags", []) for d in devs)


# ---------------------------------------------------------------- security
def listening_ports(ss_output):
    """{'tcp 8080': {'program', …}} for ports other devices could reach. Linux only names your own programs."""
    ports = {}
    for line in ss_output.splitlines():
        f = line.split()
        if len(f) < 5:
            continue
        host, _, port = f[4].rpartition(":")
        host = host.split("%")[0].strip("[]").removeprefix("::ffff:")  # IPv4 address written the IPv6 way
        if host.startswith("127.") or host in ("::1", "localhost") or "%lo:" in f[4]:
            continue  # only this computer can reach it
        ports.setdefault(f"{f[0]} {port}", set()).update(re.findall(r'\("([^"]+)",pid=', line))
    return ports


def describe_ports(ports, programs):
    """'app (tcp 1, udp 2); not named: tcp 3'"""
    groups = {}
    for p in ports:
        groups.setdefault(" + ".join(sorted(programs[p])), []).append(p)
    parts = [f"{name} ({', '.join(ps)})" for name, ps in sorted(groups.items()) if name]
    if "" in groups:
        parts.append("run by the system or another user, so Pulse can't see the name: " + ", ".join(groups[""]))
    return "; ".join(parts)


def check_security(con, settings):
    out = []
    ufw_conf = sensors.read("/etc/ufw/ufw.conf", "") or ""
    if have("ufw") or ufw_conf:
        if re.search(r"^ENABLED=yes", ufw_conf, re.M):
            out.append(F("firewall", "Security", "ok", "Firewall is on", ""))
        else:
            out.append(F("firewall", "Security", "warn", "Firewall is off",
                         "Turning it on blocks incoming connections; everything you do online keeps working.",
                         fix("enable_firewall", "Turn on")))
    rc, so, _ = sh(["lsblk", "-rno", "TYPE"])
    if "crypt" in so:
        out.append(F("encryption", "Security", "ok", "Disk is encrypted", "If the computer is stolen, your files can't be read."))
    elif rc == 0:
        out.append(F("encryption", "Security", "info", "Disk is not encrypted",
                     "If the computer is stolen, files can be read. This can only be turned on when reinstalling Mint. "
                     "Encrypting your home folder or a vault (e.g. with Vaults/gocryptfs) is a lighter option."))
    if have("systemctl"):
        rc, so, _ = sh(["systemctl", "is-active", "ssh"])
        if so.strip() == "active" and os.path.exists("/etc/pulse/rescue-access"):
            out.append(F("ssh", "Security", "ok", "Remote rescue is on (SSH)",
                         "Your other computers can fix this one from the home network or Tailscale. Turn it off in Fix it."))
        elif so.strip() == "active":
            out.append(F("ssh", "Security", "warn", "Remote login (SSH) is switched on",
                         "Lets other computers log in to this computer. Turn it off unless you use it.",
                         fix("disable_ssh", "Turn off", safe=False)))
    rc, so, _ = sh(["ss", "-Hltunp"])
    programs = listening_ports(so)
    def temporary(p):  # random high UDP ports opened by apps for outgoing traffic
        proto, port = p.split()
        return proto == "udp" and port.isdigit() and 32768 <= int(port) <= 60999
    open_ports = sorted(p for p in programs if not p.endswith((" 5353", " 68", " 546")) and not temporary(p))
    def known(p):  # well-known, expected programs
        port = int(p.split()[1]) if p.split()[1].isdigit() else 0
        if 1714 <= port <= 1764:
            return "KDE Connect (phone link)"
        return {631: "printer sharing (CUPS)", 22000: "Syncthing", 21027: "Syncthing discovery", 8384: "Syncthing"}.get(port)
    names = sorted({known(p) for p in open_ports if known(p)})
    unknown = [p for p in open_ports if not known(p)]
    if unknown:
        out.append(F("ports", "Security", "info", f"{len(unknown)} unknown network port(s) open to other devices",
                     "Programs listening for connections from your network: " + describe_ports(unknown, programs) +
                     ". Fine if you know what they are; when the firewall is on, it blocks them unless you've allowed them." +
                     (f" Also open, expected: {', '.join(names)}." if names else "")))
    elif names:
        out.append(F("ports", "Security", "ok", "Only expected programs accept connections",
                     "Open to devices on your home network: " + ", ".join(names) + "."))
    ts = sensors.read("/etc/timeshift/timeshift.json")
    try:
        cfg = json.loads(ts) if ts else {}
    except ValueError:
        cfg = {}
    sched = any(str(cfg.get(k)).lower() == "true" for k in ("schedule_monthly", "schedule_weekly", "schedule_daily", "schedule_hourly", "schedule_boot"))
    if sched:
        out.append(F("snapshots", "Security", "ok", "System snapshots (Timeshift) are scheduled",
                     "If an update breaks something, you can roll back."))
    else:
        out.append(F("snapshots", "Security", "warn", "System snapshots (Timeshift) are not set up",
                     "Snapshots let you undo a bad update or setting change. Takes 2 minutes to set up.",
                     fix("open:timeshift-launcher", "Open Timeshift", safe=False, root=False)))
    return out


# ---------------------------------------------------------------- cleanup + tune-up
def check_tuneup(con, settings):
    out = []
    apt_cache = sum(os.path.getsize(f) for f in glob.glob("/var/cache/apt/archives/*.deb") if os.path.isfile(f))
    if apt_cache > 300 * 1024 ** 2:
        out.append(F("aptcache", "Clean-up", "info", f"{human(apt_cache)} of old installer files",
                     "Leftover download copies of updates. Safe to delete.", fix("apt_clean", "Clean")))
    rc, so, _ = sh(["journalctl", "--disk-usage"])
    m = re.search(r"take up ([\d.]+)([KMGT])", so)
    if m:
        size = float(m.group(1)) * {"K": 1024, "M": 1024 ** 2, "G": GB, "T": GB * 1024}[m.group(2)]
        if size > 500 * 1024 ** 2:
            out.append(F("journal", "Clean-up", "info", f"System logs use {human(size)}",
                         "Old logs can be trimmed to 200 MB.", fix("vacuum_journal", "Trim")))
    thumbs = os.path.expanduser("~/.cache/thumbnails")
    ts = dir_size(thumbs) if os.path.isdir(thumbs) else 0
    if ts > 300 * 1024 ** 2:
        out.append(F("thumbs", "Clean-up", "info", f"Picture previews cache uses {human(ts)}",
                     "Thumbnails get rebuilt when needed. Safe to clear.", fix("clear_thumbnails", "Clear", root=False)))
    trash = os.path.expanduser("~/.local/share/Trash/files")
    tsz = dir_size(trash) if os.path.isdir(trash) else 0
    if tsz > GB:
        out.append(F("trash", "Clean-up", "info", f"Trash holds {human(tsz)}",
                     "Empty it from the file manager when you're sure you don't need anything in it."))
    if not have("tlp") and sensors.batteries():
        out.append(F("tlp", "Tune-up", "info", "Longer battery life with TLP",
                     "TLP is a well-known open-source power manager that works on most laptops. "
                     "Typically adds 30–60 minutes of battery life.",
                     fix("install_tlp", "Install TLP", safe=False)))
    autostart = glob.glob(os.path.expanduser("~/.config/autostart/*.desktop"))
    enabled = []
    for f in autostart:
        txt = sensors.read(f, "") or ""
        if "Hidden=true" in txt or "X-GNOME-Autostart-enabled=false" in txt:
            continue
        m = re.search(r"^Name=(.+)$", txt, re.M)
        enabled.append(m.group(1) if m else os.path.basename(f))
    if len(enabled) > 6:
        out.append(F("startup", "Tune-up", "info", f"{len(enabled)} apps start when you log in",
                     "Fewer startup apps = faster login. Review in Menu → Startup Applications: " + ", ".join(enabled[:12]),
                     fix("open:cinnamon-settings startup", "Open Startup Applications", safe=False, root=False)))
    row = con.execute("SELECT AVG(mem_pct), COUNT(*) FROM samples WHERE ts>?", (int(time.time()) - 86400,)).fetchone()
    if row[1] and row[1] > 60 and row[0] and row[0] > 85:
        out.append(F("memory", "Tune-up", "warn", f"Memory is often nearly full (average {row[0]:.0f}% today)",
                     "Close unused browser tabs, or add memory if this computer allows it."))
    return out


# ---------------------------------------------------------------- internet speed
def check_speed(con, settings):
    rows = con.execute("SELECT ts, down_mbps, up_mbps, ping_ms FROM speedtests WHERE error IS NULL AND down_mbps IS NOT NULL "
                       "ORDER BY ts DESC LIMIT 60").fetchall()
    if len(rows) < 6:
        if not rows:
            return [F("speed", "Internet", "info", "No speed tests yet",
                      f"The first one runs automatically (every {settings['speedtest_every_hours']} h while plugged in).")]
        return [F("speed", "Internet", "ok", f"Latest speed: {rows[0][1]:.0f} Mbps down / {rows[0][2] or 0:.0f} up",
                  "Pulse needs a few more tests before it can spot changes.")]
    import statistics as st
    recent = st.median(r[1] for r in rows[:3])
    usual = st.median(r[1] for r in rows[3:])
    if usual and recent < usual * 0.6:
        return [F("speed", "Internet", "warn", f"Internet is slower than usual ({recent:.0f} vs normally {usual:.0f} Mbps)",
                  "Based on the last 3 tests. Could be the provider, the router, or Wi-Fi signal where the computer is.")]
    if usual and recent > usual * 1.5:
        return [F("speed", "Internet", "info", f"Internet got faster ({recent:.0f} vs normally {usual:.0f} Mbps)", "")]
    if usual and rows[0][1] < usual * 0.6:  # one slow test isn't a trend, but don't call it normal
        return [F("speed", "Internet", "info", f"The last speed test was slow ({rows[0][1]:.0f} vs normally {usual:.0f} Mbps)",
                  "Just one test so far, so it may be a blip. Run another; if it stays slow, try closer to the router.")]
    return [F("speed", "Internet", "ok", f"Internet speed is normal (about {usual:.0f} Mbps down)", "")]


def check_phone(con, settings):
    """ActivityWatch can stop syncing without saying so; only for people who have phone data."""
    last = timeuse.phone_last(timeuse.phone_events(settings["track_phone_dir"])[0])
    if last is None:
        return []
    if time.time() - last <= timeuse.STALE:
        return [F("phone-data", "Pulse", "ok", "Phone data is arriving", "")]
    when = time.strftime("%a %-d %b, %H:%M", time.localtime(last))
    return [F("phone-data", "Pulse", "warn", "Your phone's data has stopped arriving",
              f"The newest is from {when}. On the phone, open ActivityWatch, go to Sync Settings and turn sync off and on. "
              "If that doesn't help, check Syncthing is running on the phone and here.")]


CHECKS = [check_battery, check_heat, check_disk, check_speed, check_updates, check_security, check_tuneup, check_phone]


def run_all(con):
    settings = store.load_settings()
    findings = []
    for c in CHECKS:
        try:
            findings.extend(c(con, settings))
        except Exception as e:
            findings.append(F(f"err-{c.__name__}", "Pulse", "info", f"A check couldn't run ({c.__name__})", str(e)[:200]))
    store.kv_set(con, "findings", {"ts": int(time.time()), "items": findings})
    return findings
