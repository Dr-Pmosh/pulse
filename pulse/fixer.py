"""Laptop Fixer: the Pulse side of diagnosis, repairs, backups, watchdog, peer rescue and the problem solver.

The real work happens in the admin helper (one standalone file, so it also works over SSH and from a
terminal when this window won't open). Diagnosis needs no password; repairs go through pkexec as usual.
"""
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

from . import homeserver, network, store

HELPER = os.environ.get("PULSE_HELPER") or "/usr/local/libexec/pulse-helper"
SNAP_INDEX = "/var/lib/pulse/snapshots.json"
WATCH_LOG = "/var/lib/pulse/watchdog.log"
WATCH_TIMER = "/etc/systemd/system/pulse-watchdog.timer"
RESCUE_MARK = "/etc/pulse/rescue-access"
HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$|^[0-9a-fA-F:]{2,39}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")

# Root actions the window may ask for (the helper re-checks everything itself).
ROOT_ACTIONS = re.compile(r"restart_network|wifi_on|fix_dns|fix_vpn_dns|flush_dns|sync_time|free_space|make_room|"
                          r"timeshift_slim|timeshift_drop_oldest|repair_packages|bluetooth_on|restart_printing|auto_fix|install_ai_tools|watchdog_set:(on|off)|"
                          r"rescue_access:(on|off)|undo:[0-9]{8}-[0-9]{6}-[0-9]{3}|restart_unit:[A-Za-z0-9@._-]+\.service")
USER_FIXES = {"restart_sound", "open_login", "empty_trash"}

LABELS = {"restart_network": "Restarting the network", "wifi_on": "Turning Wi-Fi on", "fix_dns": "Repairing DNS",
          "fix_vpn_dns": "Repairing VPN DNS", "free_space": "Freeing space", "make_room": "Making room",
          "timeshift_slim": "Changing Timeshift", "timeshift_drop_oldest": "Deleting the oldest snapshot", "repair_packages": "Repairing updates",
          "auto_fix": "Fixing the internet", "undo": "Undoing a change", "rescue_access": "Changing rescue access",
          "watchdog_set": "Changing the watchdog", "install_ai_tools": "Installing AI tools"}


def label(action):
    return LABELS.get(action.split(":")[0], "Fixing (waiting for password)")


def _sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


# ------------------------------------------------------------------ local diagnosis + backups
def diagnose():
    if not os.path.exists(HELPER):
        return {"error": "The Pulse helper isn't installed. Run the Pulse installer again."}
    rc, so, se = _sh(["python3", "-I", HELPER, "--json", "diagnose"], timeout=60)
    try:
        return json.loads(so)
    except ValueError:
        return {"error": (se or "Diagnosis failed").strip()[-300:]}


def backups():
    try:
        with open(SNAP_INDEX) as f:
            items = json.load(f)
    except (OSError, ValueError):
        items = []
    return list(reversed(items))


def watchdog():
    events = []
    try:
        with open(WATCH_LOG) as f:
            for line in f.read().splitlines()[-30:]:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return {"on": os.path.exists(WATCH_TIMER), "events": list(reversed(events))}


def rescue_status():
    mode = None
    try:
        with open(RESCUE_MARK) as f:
            mode = f.read().strip()
    except OSError:
        pass
    key = next((k for k in ("id_ed25519", "id_ecdsa", "id_rsa") if os.path.exists(os.path.expanduser(f"~/.ssh/{k}"))), None)
    return {"allowed": bool(mode), "mode": mode, "has_key": bool(key), "ssh": bool(shutil.which("ssh")),
            "tailscale": bool(shutil.which("tailscale")), "user": os.environ.get("USER") or ""}


def overview():
    return {"backups": backups()[:30], "watchdog": watchdog(), "rescue": rescue_status()}


def user_fix(action):
    if action == "open_login":  # a plain http page lets the hotel/cafe Wi-Fi show its login page
        try:
            subprocess.Popen(["xdg-open", "http://neverssl.com"], start_new_session=True)
            return True, "Opened the browser: accept the Wi-Fi's terms on the page that appears"
        except OSError:
            return False, "Open any website in your browser to get the login page"
    if action == "empty_trash":
        rc, _, err = _sh(["gio", "trash", "--empty"], timeout=300)
        return rc == 0, "Trash emptied" if rc == 0 else (err.strip() or "Couldn't empty the Trash")[:200]
    if action == "restart_sound":
        units = [u for u in ("pipewire", "pipewire-pulse", "wireplumber") if _sh(["systemctl", "--user", "cat", u])[0] == 0]
        if not units:
            rc, _, err = _sh(["pulseaudio", "-k"])
            return rc == 0, "Sound restarted" if rc == 0 else "Couldn't restart sound"
        rc, _, err = _sh(["systemctl", "--user", "restart", *units], timeout=30)
        return rc == 0, "Sound restarted" if rc == 0 else err.strip()[:200]
    return False, "Not allowed"


# ------------------------------------------------------------------ peer rescue
def peers(con):
    """Other computers you could rescue: your Tailscale devices first, then named devices on the home network."""
    out, seen = [], set()
    if shutil.which("tailscale"):
        rc, so, _ = _sh(["tailscale", "status", "--json"], timeout=8)
        try:
            j = json.loads(so)
            for p in (j.get("Peer") or {}).values():
                if (p.get("OS") or "").lower() not in ("linux", ""):
                    continue
                host = (p.get("DNSName") or "").rstrip(".") or (p.get("TailscaleIPs") or [""])[0]
                out.append({"name": p.get("HostName"), "host": host, "via": "Tailscale", "online": bool(p.get("Online"))})
                seen.add(host)
        except ValueError:
            pass
    for d in network.devices(con):
        if d["this"] or d["router"]:
            continue
        name = d["label"] or d["name"]
        if not name:
            continue
        host = d["ip"]
        if host not in seen:
            out.append({"name": name, "host": host, "via": "Home network", "online": d["online"]})
    return out


def _target(user, host):
    if not HOST_RE.match(host or "") or not USER_RE.match(user or ""):
        raise ValueError("Check the name: letters, numbers, dots and dashes only")
    return f"{user}@{host}"


SSH_OPTS = ["-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=10"]


def remote_check(user, host):
    """Diagnose another computer without a password (needs a rescue key or Tailscale SSH)."""
    t = _target(user, host)
    if not shutil.which("ssh"):
        return {"ok": False, "detail": "SSH isn't installed on this computer (package openssh-client)."}
    rc, so, se = _sh(["ssh", "-o", "BatchMode=yes", *SSH_OPTS, t, "python3", "-I", HELPER, "--json", "diagnose"], timeout=70)
    if rc == 0:
        try:
            return {"ok": True, "report": json.loads(so)}
        except ValueError:
            pass
    err = (se or so).strip()
    if "Permission denied" in err or "password" in err.lower():
        hint = "That computer wants a password. Use Fix it (asks for it), or set up a rescue key once."
    elif "No such file" in err or "not found" in err:
        hint = "Pulse isn't installed on that computer yet."
    elif "timed out" in err or "No route" in err or "Could not resolve" in err:
        hint = "Can't reach it. Is it switched on, on the same network or Tailscale, with rescue turned on?"
    else:
        hint = err.splitlines()[-1][:200] if err else "Couldn't connect"
    return {"ok": False, "detail": hint}


def _terminal(script):
    cmd = script + "; echo; read -p 'Done. Press Enter to close.'"
    for term in (["x-terminal-emulator", "-e", "bash", "-c", cmd], ["gnome-terminal", "--", "bash", "-c", cmd]):
        try:
            subprocess.Popen(term, start_new_session=True)
            return True
        except OSError:
            continue
    return False


def remote_fix(user, host):
    """Open a terminal that fixes the other computer. You type that computer's password once; no commands to type."""
    t = _target(user, host)
    script = (f"echo 'Rescuing {shlex.quote(host)}. Type the password of {shlex.quote(user)} on that computer when asked.'; echo; "
              f"ssh -t {' '.join(SSH_OPTS)} {shlex.quote(t)} sudo {HELPER} --text fix")
    return (True, "Opened a rescue window") if _terminal(script) else (False, "Couldn't open a terminal")


def setup_key(user, host):
    """One-time: make a rescue key here and copy it to the other computer (asks its password once)."""
    t = _target(user, host)
    script = ("test -f ~/.ssh/id_ed25519 || ssh-keygen -t ed25519 -N '' -C pulse-rescue -f ~/.ssh/id_ed25519; "
              f"echo; echo 'Copying the rescue key. Type the password of {shlex.quote(user)} on {shlex.quote(host)}.'; "
              f"ssh-copy-id {' '.join(SSH_OPTS)} -i ~/.ssh/id_ed25519.pub {shlex.quote(t)}")
    return (True, "Opened a window to set up the rescue key") if _terminal(script) else (False, "Couldn't open a terminal")


# ------------------------------------------------------------------ general problem solver
# Each symptom: which diagnosis areas matter, extra one-click fixes, and plain-language steps.
SYMPTOMS = {
    "internet": {"name": "No internet / websites won't open", "areas": ["Internet", "Wi-Fi", "VPN"], "ladder": True,
                 "fixes": [["auto_fix", "Fix the internet automatically", True], ["flush_dns", "Clear DNS memory", True],
                           ["restart_network", "Restart the network", True]],
                 "steps": ["Only one website fails? Type its name above (e.g. 'bbc.co.uk won't open'): Pulse tests that site.",
                           "Do other devices at home (phone on Wi-Fi) have internet? If not, restart the router: unplug 30 seconds.",
                           "Hotel, cafe or train Wi-Fi? Open any website; a login page should appear.",
                           "Using a VPN? Press Fix the internet; it repairs the VPN's DNS takeover.",
                           "Still stuck after the router restart? Call your internet provider: the problem is on their side."]},
    "slownet": {"name": "Internet is slow", "areas": ["Internet", "Wi-Fi", "VPN"], "ladder": True, "speed": True,
                "fixes": [["restart_network", "Reconnect", True]],
                "steps": ["Run a speed test (button below) and compare with your normal speed.",
                          "Weak Wi-Fi signal? Move closer to the router, or use a cable for big downloads.",
                          "Something downloading in the background? Usage → Internet per app shows who uses it.",
                          "Slow on every device at home? Restart the router; if it stays slow, call your provider."], "go": "history"},
    "wifi": {"name": "Wi-Fi won't connect or keeps dropping", "areas": ["Wi-Fi", "Internet"],
             "fixes": [["wifi_on", "Turn Wi-Fi on", True], ["restart_network", "Restart the network", True]],
             "steps": ["Check flight mode and the Wi-Fi key.",
                       "Move closer to the router; walls and floors weaken Wi-Fi a lot.",
                       "Forget the network and join again if the password changed."]},
    "slow": {"name": "Computer is slow or freezing", "areas": ["Memory", "Disk", "Services"], "fixes": [],
             "steps": ["Open Usage → Programs to see what uses the processor or memory, and End it.",
                       "Many browser tabs use a lot of memory; close the ones you don't need.",
                       "Hot laptop? Check Usage for temperature; dust in the fan slows everything down.",
                       "Restart once if it's been on for weeks."], "go": "usage"},
    "disk": {"name": "Disk full / 'no space left'", "areas": ["Disk"], "fixes": [["make_room", "Make room now", True],
             ["empty_trash", "Empty the Trash for good", False]],
             "steps": ["Clean-up shows your biggest files and duplicates; move them to the Trash or another drive.",
                       "Moving files to the Trash frees nothing until you empty it.",
                       "Full of Timeshift snapshots? If there are several, the list above offers to delete the oldest."], "go": "cleanup"},
    "updates": {"name": "Updates are stuck or failing", "areas": ["Updates", "Disk", "Internet"],
                "fixes": [["repair_packages", "Finish and repair updates", True]],
                "steps": ["Never switch off while updates install; wait for them to finish.",
                          "A full disk makes updates fail; free space first.",
                          "If the Update Manager shows a lock error, wait a few minutes: another update may be running."]},
    "battery": {"name": "Battery drains fast or won't charge", "areas": ["Battery"], "fixes": [],
                "steps": ["Checks → Battery mode: pick Saver for the longest battery.",
                          "A charge limit (Settings) stops charging at 80% on purpose; that's normal.",
                          "Try another socket and check the charger cable for damage."], "go": "checks"},
    "sound": {"name": "No sound", "areas": ["Services"], "fixes": [["restart_sound", "Restart sound", False]],
              "steps": ["Check the volume and mute key, and the output device in Sound settings.",
                        "Unplug and replug headphones or Bluetooth speakers."]},
    "bluetooth": {"name": "Bluetooth device won't connect", "areas": ["Services"],
                  "fixes": [["bluetooth_on", "Restart Bluetooth", True]],
                  "steps": ["Turn the device off and on, and put it in pairing mode.",
                            "Remove it from the Bluetooth list and pair again."]},
    "printer": {"name": "Printer won't print", "areas": ["Services", "Internet"],
                "fixes": [["restart_printing", "Restart printing", True]],
                "steps": ["Check the printer is on, has paper, and is on the same Wi-Fi.",
                          "Delete stuck jobs in the print queue, then print again."]},
    "frozen": {"name": "A program is frozen or crashing", "areas": ["Memory", "Services"], "fixes": [],
               "steps": ["Open Usage → Programs, find the program and press End.",
                         "If the whole screen is frozen: Ctrl + Alt + Esc restarts the desktop on Linux Mint (your apps keep running).",
                         "Crashes keep happening? Copy the report for AI below and ask."], "go": "live"},
}
KEYWORDS = {"internet": "internet online website websites site web dns browser page pages load google vpn tailscale offline open opens connection",
            "slownet": "slow slowly speed buffering lag lagging download downloads video stream streaming netflix youtube",
            "wifi": "wifi wi-fi wireless network connect signal drop router",
            "slow": "slow freeze freezing hang hot fan sluggish stuck performance laptop computer",
            "disk": "disk space full storage no space drive",
            "updates": "update upgrade apt install package dpkg lock broken",
            "battery": "battery charge charging drain power charger",
            "sound": "sound audio speaker volume headphone mute microphone mic",
            "bluetooth": "bluetooth earbuds airpods pair mouse keyboard",
            "printer": "print printer printing scan",
            "frozen": "crash crashes frozen not responding program app closes quits"}


def match_symptoms(text):
    words = set(re.findall(r"[a-z-]+", (text or "").lower()))
    scores = {k: len(words & set(v.split())) for k, v in KEYWORDS.items()}
    return [k for k, s in sorted(scores.items(), key=lambda x: -x[1]) if s][:3]


SITE_RE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:[a-z]{2,24}))\b", re.I)


def _resolve(name, timeout=5.0):
    res = []

    def go():
        try:
            res.append(socket.getaddrinfo(name, 443, proto=socket.IPPROTO_TCP)[0][4][0])
        except OSError:
            res.append(None)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout)
    return res[0] if res else None


def site_check(name):
    """Is it that website, or this computer? Look up the name, then knock on its door."""
    ip = _resolve(name)
    if not ip:
        return {"site": name, "found": False, "answers": False}
    t = time.perf_counter()
    try:
        socket.create_connection((ip, 443), timeout=5).close()
        return {"site": name, "found": True, "answers": True, "ms": round((time.perf_counter() - t) * 1000)}
    except OSError:
        return {"site": name, "found": True, "answers": False}


def speed_facts(con):
    rows = con.execute("SELECT ts, down_mbps, up_mbps, ping_ms FROM speedtests WHERE error IS NULL AND down_mbps IS NOT NULL "
                       "ORDER BY ts DESC LIMIT 20").fetchall()
    if not rows:
        return {"last": None}
    downs = sorted(r[1] for r in rows)
    return {"last": {"ts": rows[0][0], "down": rows[0][1], "up": rows[0][2], "ping": rows[0][3]},
            "usual": downs[len(downs) // 2]}


def solve(symptom, text="", con=None):
    keys = [symptom] if symptom in SYMPTOMS else (match_symptoms(text) or ["internet", "slow"])
    d = diagnose()
    if d.get("error"):
        return {"error": d["error"]}
    areas = {a for k in keys for a in SYMPTOMS[k]["areas"]}
    related = [i for i in d["items"] if i["area"] in areas]
    problems = [i for i in related if i["level"] in ("bad", "warn")]
    guides = [{"key": k, "name": SYMPTOMS[k]["name"], "steps": SYMPTOMS[k]["steps"], "go": SYMPTOMS[k].get("go"),
               "fixes": [{"action": a, "label": l, "root": r} for a, l, r in SYMPTOMS[k]["fixes"]]} for k in keys]
    extra = {}
    if any(SYMPTOMS[k].get("ladder") for k in keys):
        extra["ladder"] = (d.get("facts") or {}).get("ladder")
        w = network.wifi()
        if w:
            extra["wifi"] = w
            sig = w.get("signal")
            if isinstance(sig, (int, float)) and sig < 40:
                problems.append({"id": "signal", "area": "Wi-Fi", "level": "warn", "title": f"Weak Wi-Fi signal ({sig}%)",
                                 "detail": "Move closer to the router or remove obstacles; weak signal makes the internet slow and drop.",
                                 "fix": None, "fix_label": None, "explain": ""})
    if any(SYMPTOMS[k].get("speed") for k in keys) and con is not None:
        sp = speed_facts(con)
        extra["speed"] = sp
        if sp["last"] and sp.get("usual") and sp["last"]["down"] < 0.4 * sp["usual"]:
            problems.append({"id": "speed", "area": "Internet", "level": "warn",
                             "title": f"Internet is much slower than usual ({sp['last']['down']:.0f} vs {sp['usual']:.0f} Mbps)",
                             "detail": "Restart the router; if it stays slow on every device, it's your provider.",
                             "fix": None, "fix_label": None, "explain": ""})
    m = SITE_RE.search(text or "")
    if m and not m.group(1).lower().endswith((".conf", ".service", ".sh", ".py")):
        sc = site_check(m.group(1).lower())
        extra["site"] = sc
        net_ok = not any(i["level"] == "bad" and i["area"] in ("Internet", "Wi-Fi") for i in d["items"])
        if net_ok and sc["found"] and sc["answers"]:
            sc["verdict"] = f"{sc['site']} answers fine from here. Try reloading, another browser, or clearing that site's cookies."
        elif net_ok:
            sc["verdict"] = f"Your internet works, but {sc['site']} " + ("doesn't exist or can't be found. Check the spelling."
                                                                       if not sc["found"] else "isn't answering. It's that website, not you.")
        else:
            sc["verdict"] = f"{sc['site']} can't be reached because this computer's internet has a problem (see above)."
    if problems:
        verdict = problems[0]["title"]
    elif extra.get("site"):
        verdict = extra["site"]["verdict"]
    else:
        verdict = "Pulse found nothing wrong here" + (" (internet, disk, memory, services checked)" if symptom != "internet" else "")
    return {"verdict": verdict, "extra": extra, "level": "bad" if any(p["level"] == "bad" for p in problems) else "warn" if problems else "ok",
            "problems": problems, "checked": related, "guides": guides, "matched": keys, "report": d}


def ai_report(question, d):
    """Plain text for an AI, without names or addresses."""
    lines = [f"Computer problem (Linux Mint, {sensors.model_name()}). Explain simply and suggest safe fixes.", "",
             f"What the person says: {question or '(not described)'}", "", f"Pulse diagnosis: {d.get('verdict')}"]
    for i in d.get("items", []):
        lines.append(f"- [{i['level'].upper()}] {i['area']}: {i['title']}" + (f" — {i['detail']}" if i.get("detail") and i["level"] != "ok" else ""))
    f = d.get("facts") or {}
    if f.get("resolv"):
        r = f["resolv"]
        lines.append(f"DNS setup: resolv.conf {'-> ' + r['link'] if r.get('link') else 'is a plain file'}, "
                     f"{len(r.get('servers') or [])} server(s){', set by Tailscale' if r.get('managed_by_vpn') else ''}")
    if f.get("tailscale"):
        lines.append(f"Tailscale state: {f['tailscale']}")
    return "\n".join(lines)


# ------------------------------------------------------------------ rescue kit (USB stick or offline copy)
APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT_SRC = os.path.join(APP_DIR, "kit")  # full Pulse source, put there by the installer
KIT_README = """PULSE RESCUE KIT
================

Use this when a computer has no internet and Pulse can't help (or isn't installed).
Nothing here needs the internet.

1. FIX A LAPTOP (even one without Pulse)
   Open a Terminal (Menu > Terminal). Type   bash   and a space,
   drag the file "Rescue this laptop.sh" from this folder into the Terminal,
   press Enter and type your password.
   It checks the internet, Wi-Fi, DNS, VPN, disk, memory, services and updates,
   fixes what it can by itself, and asks before anything else.
   Every change is backed up first.

2. ONLY LOOK, CHANGE NOTHING
   Same, with "Check this laptop.sh". No password needed.

3. INSTALL OR REINSTALL PULSE
   Same, with "Install Pulse.sh".

IF EVEN THE TERMINAL STEPS FAIL: the two classic DNS fixes, typed exactly:
   sudo tailscale set --accept-dns=false
   sudo ln -sf ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf && sudo systemctl restart systemd-resolved

From your phone (Tailscale app on, same account): open http://<laptop name>:8484
or SSH to the computer with Termius/JuiceSSH and type:   sudo pulse-rescue
"""
KIT_SCRIPTS = {
    "Rescue this laptop.sh": '#!/bin/sh\n# Pulse rescue: check and fix this computer (asks for your password)\n'
                              'cd "$(dirname "$0")" && exec sudo /usr/bin/python3 -I pulse/helper/pulse-helper --text fix\n',
    "Check this laptop.sh": '#!/bin/sh\n# Pulse rescue: only look, change nothing\n'
                             'cd "$(dirname "$0")" && exec /usr/bin/python3 -I pulse/helper/pulse-helper --text check\n',
    "Install Pulse.sh": '#!/bin/sh\n# Install or reinstall Pulse from this stick (works offline if the computer already has Python)\n'
                        'cd "$(dirname "$0")/pulse" && exec bash install.sh\n',
}


def kit_targets():
    from . import dupes
    out = [d for d in dupes.drives() if d["writable"] and not d["same"]]
    out.append({"path": os.path.expanduser("~"), "name": "This computer's home folder (offline copy)", "home": True})
    return out


def make_kit(dest):
    allowed = {t["path"] for t in kit_targets()}
    if dest not in allowed:
        raise ValueError("Pick one of the listed drives")
    if not os.path.isdir(KIT_SRC):
        raise ValueError("The rescue kit files are missing. Install Pulse 1.10 or newer again.")
    root = os.path.join(dest, "Pulse rescue kit")
    os.makedirs(root, exist_ok=True)
    shutil.copytree(KIT_SRC, os.path.join(root, "pulse"), dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git", "*.run"))
    with open(os.path.join(root, "README - start here.txt"), "w") as f:
        f.write(KIT_README)
    for name, body in KIT_SCRIPTS.items():
        p = os.path.join(root, name)
        with open(p, "w") as f:
            f.write(body)
        try:
            os.chmod(p, 0o755)
        except OSError:
            pass  # USB sticks (FAT) can't mark files runnable; "bash <file>" works anyway
    try:
        os.sync()
    except AttributeError:
        pass
    return {"ok": True, "detail": f"Rescue kit saved to {root}", "path": root}


# ------------------------------------------------------------------ fix history on the home server + phone alerts
WATCH_STATE = "/var/lib/pulse/watchdog-state.json"
FIX_ACTIONS = re.compile(r"^(restart_network|wifi_on|fix_dns|fix_vpn_dns|flush_dns|sync_time|free_space|make_room|timeshift_|"
                         r"repair_packages|bluetooth_on|restart_printing|auto_fix|restart_unit|undo|rescue_)")
ALERT_EVENTS = {"repaired", "failed", "paused", "problem"}


def host_slug():
    return re.sub(r"[^a-z0-9_]", "_", socket.gethostname().lower())[:40] or "laptop"


def _watch_events_since(ts):
    out = []
    try:
        with open(WATCH_LOG) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("ts", 0) > ts:
                    out.append(e)
    except OSError:
        pass
    return out


def pending_events(con):
    """New watchdog events and fixes done in this window since the last successful send."""
    since = store.kv_get(con, "fix_sent_ts", int(time.time()) - 3600)
    evs = [{"ts": e["ts"], "kind": e["event"], "text": e["detail"], "source": "watchdog"} for e in _watch_events_since(since)]
    rows = con.execute("SELECT ts, action, ok, detail FROM actions WHERE ts>? ORDER BY ts", (since,)).fetchall()
    for ts, action, ok, detail in rows:
        if FIX_ACTIONS.match(action):
            evs.append({"ts": ts, "kind": "repaired" if ok else "failed", "text": f"{action}: {detail}", "source": "you"})
    return sorted(evs, key=lambda e: e["ts"]), since


def forward(con, settings):
    """Called by the background recorder every minute. Sends new events to Home Assistant's logbook (shared
    fix history for all computers), updates this computer's health sensor there, and sends phone alerts.
    If the server can't be reached (e.g. the internet is down), nothing is lost: it retries next minute."""
    if not homeserver.status()["has_token"]:
        return
    evs, since = pending_events(con)
    host = socket.gethostname()
    try:
        for e in evs:
            if settings.get("fix_history_server", True):
                who = "watchdog" if e["source"] == "watchdog" else "you"
                homeserver.ha("POST", "/api/services/logbook/log",
                              {"name": f"Pulse {host}", "message": f"[{e['kind']}, by {who}] {e['text']}"[:250]})
            if settings.get("fix_alerts_phone", True) and e["source"] == "watchdog" and e["kind"] in ALERT_EVENTS:
                svc = settings.get("alert_service") or "notify.notify"
                if re.fullmatch(r"notify\.[a-z0-9_]+", svc):
                    title = {"repaired": "fixed itself", "failed": "couldn't fix itself", "paused": "keeps breaking",
                             "problem": "has a problem"}[e["kind"]]
                    homeserver.ha("POST", f"/api/services/notify/{svc.split('.', 1)[1]}",
                                  {"title": f"{host} {title}", "message": e["text"][:200]})
            store.kv_set(con, "fix_sent_ts", e["ts"])
        try:
            with open(WATCH_STATE) as f:
                last = json.load(f).get("last") or {}
        except (OSError, ValueError):
            last = {}
        if last:
            homeserver.ha("POST", f"/api/states/sensor.pulse_{host_slug()}", {
                "state": "ok" if last.get("ok") else "problem",
                "attributes": {"friendly_name": f"{host} health (Pulse)", "verdict": last.get("title"),
                               "checked": datetime.fromtimestamp(last.get("ts", 0), timezone.utc).isoformat(),
                               "icon": "mdi:laptop" if last.get("ok") else "mdi:laptop-off"}})
    except homeserver.HAError:
        return


def history(days=30):
    """Fix history from every computer, read back from Home Assistant's logbook."""
    if not homeserver.status()["has_token"]:
        return {"connected": False, "items": []}
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        rows = homeserver.ha("GET", f"/api/logbook/{start}", timeout=15) or []
    except homeserver.HAError as e:
        return {"connected": True, "error": str(e), "items": []}
    items = []
    for r in rows:
        name = r.get("name") or ""
        if name.startswith("Pulse "):
            try:
                ts = int(datetime.fromisoformat(r["when"].replace("Z", "+00:00")).timestamp())
            except (KeyError, ValueError):
                continue
            m = re.match(r"\[(\w+), by (\w+)\] (.*)", r.get("message") or "")
            items.append({"ts": ts, "host": name[6:], "kind": m.group(1) if m else "info",
                          "by": m.group(2) if m else "", "text": m.group(3) if m else r.get("message")})
    items.sort(key=lambda x: -x["ts"])
    return {"connected": True, "items": items[:200]}


# ------------------------------------------------------------------ phone access (page + SSH over Tailscale)
def phone_status():
    from . import phone
    rc, so, _ = _sh(["systemctl", "--user", "is-active", "pulse-phone.service"])
    m = phone.me() if shutil.which("tailscale") else None
    names = sorted(n for n in (m["names"] if m else set()) if n and "." in n) or sorted(n for n in (m["names"] if m else set()) if n)
    return {"on": so.strip() == "active", "tailscale": bool(shutil.which("tailscale")), "up": bool(m),
            "url": f"http://{names[0]}:{phone.PORT}" if names else (f"http://{m['ip']}:{phone.PORT}" if m else None),
            "ssh_name": names[0] if names else None, "user": os.environ.get("USER") or ""}


def phone_set(on):
    rc, _, err = _sh(["systemctl", "--user", "enable" if on else "disable", "--now", "pulse-phone.service"], timeout=30)
    if rc != 0:
        return False, (err.strip() or "Couldn't change it")[:200]
    return True, "Phone rescue page is on" if on else "Phone rescue page is off"
