"""Internet use per app (estimate, no admin rights needed).

Every 15 seconds Pulse asks Linux how many bytes each open connection has moved (`ss -ti`)
and which of *your* programs owns it. Traffic it can't pin on an app (video calls, some
YouTube traffic which uses UDP, system services) is shown as "Other".
"""
import ipaddress
import os
import re
import subprocess
import threading
import time

USERS = re.compile(r'users:\(\("([^"]+)",pid=(\d+)')
RX = re.compile(r"bytes_received:(\d+)")
TX = re.compile(r"bytes_acked:(\d+)")

FRIENDLY = {
    "firefox": "Firefox", "firefox-bin": "Firefox", "librewolf": "LibreWolf", "chrome": "Google Chrome",
    "chromium": "Chromium", "chromium-browser": "Chromium", "brave": "Brave", "opera": "Opera",
    "vivaldi-bin": "Vivaldi", "msedge": "Edge", "thunderbird": "Thunderbird", "spotify": "Spotify",
    "steam": "Steam", "discord": "Discord", "Discord": "Discord", "telegram-desktop": "Telegram",
    "Telegram": "Telegram", "signal-desktop": "Signal", "code": "VS Code", "transmission-gtk": "Transmission",
    "qbittorrent": "qBittorrent", "vlc": "VLC", "mintupdate": "Update Manager", "mintinstall": "Software Manager",
    "flatpak": "Flatpak updates", "python3": "Python programs (incl. Pulse speed tests)", "claude": "Claude Code",
    "node": "Node.js programs", "zoom": "Zoom", "teams": "Teams", "slack": "Slack", "dropbox": "Dropbox",
    "nextcloud": "Nextcloud", "syncthing": "Syncthing", "ssh": "SSH", "git": "Git", "wget": "wget", "curl": "curl",
}


def friendly(pid, comm, cache):
    if pid in cache:
        return cache[pid]
    name = comm
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            first = f.read().split(b"\0")[0].decode(errors="replace")
        if first:
            name = os.path.basename(first.split(" ")[0]) or comm
    except OSError:
        pass
    label = FRIENDLY.get(name) or FRIENDLY.get(comm) or name[:40]
    cache[pid] = label
    return label


def public_ip(addr):
    """'1.2.3.4:443' or '[2a00::1]:443' -> '1.2.3.4' if it's on the internet, else None."""
    host = addr.rsplit(":", 1)[0].strip("[]").split("%")[0]
    if host.startswith("::ffff:"):
        host = host[7:]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    return str(ip) if ip.is_global else None


ACCURATE_FILE = "/var/lib/pulse/appnet.json"  # written by the optional NetHogs service (counts everything)


class Accurate:
    """Reads the NetHogs totals and turns them into per-minute amounts per app."""

    def __init__(self):
        self.prev, self.started = {}, None
        self.names = {}

    def label(self, prog, uid):
        base = os.path.basename(prog.split(" ")[0]) if prog.startswith("/") else prog.split(" ")[0]
        if prog.startswith("unknown"):
            return "Not linked to an app"
        name = FRIENDLY.get(base) or base[:40]
        return name if uid in (str(os.getuid()), "") else f"System: {name}"

    def take(self):
        """{app: [rx, tx]} since the last call, or None if accurate mode is off or stale."""
        try:
            import json
            with open(ACCURATE_FILE) as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        if time.time() - d.get("ts", 0) > 180:
            return None
        if d.get("started") != self.started:  # service restarted: start counting from here
            self.started, self.prev = d.get("started"), {}
            first = True
        else:
            first = False
        out = {}
        for a in d.get("apps", []):
            key = (a["prog"], a["uid"])
            prx, ptx = self.prev.get(key, (0, 0))
            self.prev[key] = (a["rx"], a["tx"])
            if first:
                continue
            drx, dtx = max(0, a["rx"] - prx), max(0, a["tx"] - ptx)
            if drx or dtx:
                o = out.setdefault(self.label(*key), [0, 0])
                o[0] += drx
                o[1] += dtx
        return out


def accurate_on():
    try:
        return time.time() - os.path.getmtime(ACCURATE_FILE) < 180
    except OSError:
        return False


class Sampler:
    def __init__(self):
        self.prev = None
        self.names = {}
        self.pending = {}
        self.peers = {}  # app -> set of internet addresses it talked to
        self.lock = threading.Lock()

    def sample(self):
        try:
            out = subprocess.run(["ss", "-tinpH", "state", "established"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return
        cur, key, app = {}, None, None
        for line in out.splitlines():
            if line and not line[0].isspace():
                f = line.split()
                key = " ".join(f[2:4]) if len(f) >= 4 else None
                m = USERS.search(line)
                app = friendly(int(m.group(2)), m.group(1), self.names) if m else None
            elif key and app:
                rx, tx = RX.search(line), TX.search(line)
                cur[key] = (app, int(rx.group(1)) if rx else 0, int(tx.group(1)) if tx else 0)
                key = None
        with self.lock:
            for k, (app, _, _) in cur.items():
                ip = public_ip(k.split(" ")[1])
                if ip:
                    self.peers.setdefault(app, set()).add(ip)
        if self.prev is not None:  # skip the very first look: those bytes happened before Pulse started
            with self.lock:
                for k, (app, rx, tx) in cur.items():
                    prx, ptx = self.prev.get(k, (None, 0, 0))[1:]
                    drx, dtx = (rx - prx, tx - ptx) if k in self.prev and rx >= prx else (rx, tx)
                    if drx or dtx:
                        p = self.pending.setdefault(app, [0, 0])
                        p[0] += drx
                        p[1] += max(0, dtx)
        self.prev = cur
        if len(self.names) > 5000:
            self.names.clear()

    def take(self):
        with self.lock:
            out, self.pending = self.pending, {}
        return out

    def take_peers(self):
        with self.lock:
            out, self.peers = self.peers, {}
        return out

    def run_forever(self, every=15):
        while True:
            self.sample()
            time.sleep(every)
