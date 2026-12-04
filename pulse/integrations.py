"""Other open-source apps Pulse works with: KDE Connect (phone without a cable) and BleachBit (app caches)."""
import os
import re
import shutil
import subprocess
import threading
import time

# BleachBit cleaners that only remove caches (never history, cookies, passwords or the Trash)
SAFE_CLEANERS = ["firefox.cache", "chromium.cache", "google_chrome.cache", "brave.cache", "opera.cache",
                 "thunderbird.cache", "thumbnails.cache", "system.cache"]
BROWSERS = ["firefox", "chrome", "chromium", "brave", "opera", "thunderbird"]

clean_state = {"running": False}


def sh(cmd, timeout=20):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LANG": "C", "LC_ALL": "C"})
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


# ------------------------------------------------------------------ KDE Connect
def kdeconnect():
    if not shutil.which("kdeconnect-cli"):
        return {"installed": False}
    devices = []
    _, out, _ = sh(["kdeconnect-cli", "-l", "--id-name-only"])
    _, reach, _ = sh(["kdeconnect-cli", "-a", "--id-only"])
    _, paired, _ = sh(["kdeconnect-cli", "--list-paired", "--id-only"])
    reach, paired = set(reach.split()), set(paired.split())
    for line in out.splitlines():
        if " " in line.strip():
            did, name = line.strip().split(" ", 1)
            devices.append({"id": did, "name": name, "online": did in reach, "paired": did in paired})
    return {"installed": True, "devices": devices}


def kdeconnect_action(did, action):
    if action == "open":
        for app in (["kdeconnect-app"], ["kdeconnect-settings"]):
            if shutil.which(app[0]):
                subprocess.Popen(app, start_new_session=True)
                return True, "KDE Connect opened"
        return False, "KDE Connect isn't installed"
    devs = {d["id"]: d for d in kdeconnect().get("devices", [])}
    if did not in devs or not devs[did]["online"]:
        return False, "That phone isn't reachable. Is KDE Connect open on it, on the same Wi-Fi?"
    if action == "ring":
        rc, _, err = sh(["kdeconnect-cli", "-d", did, "--ring"])
        return rc == 0, "Ringing your phone" if rc == 0 else err.strip()[:200]
    if action == "ping":
        rc, _, err = sh(["kdeconnect-cli", "-d", did, "--ping-msg", "Hello from Pulse"])
        return rc == 0, "Message sent" if rc == 0 else err.strip()[:200]
    if action == "pair":
        rc, _, err = sh(["kdeconnect-cli", "-d", did, "--pair"])
        return rc == 0, "Accept the request on your phone" if rc == 0 else err.strip()[:200]
    return False, "Unknown action"


# ------------------------------------------------------------------ BleachBit
def _cleaners():
    _, out, _ = sh(["bleachbit", "--list"], timeout=60)
    have = set(out.split())
    return [c for c in SAFE_CLEANERS if c in have]


def _size(text):
    m = re.search(r"Disk space (?:to be )?recovered:\s*([\d.,]+)\s*([kKMGT]?)(i?)B", text)
    if not m:
        return 0
    mult = (1024 if m.group(3) else 1000) ** " KMGT".index(m.group(2).upper() or " ")
    return int(float(m.group(1).replace(",", "")) * mult)


def running_browsers():
    out = []
    for b in BROWSERS:
        if subprocess.run(["pgrep", "-x", b], capture_output=True).returncode == 0:
            out.append(b.title() if b != "chrome" else "Chrome")
    return out


def caches_status():
    s = dict(clean_state)
    s["installed"] = bool(shutil.which("bleachbit"))
    if s["installed"] and not s["running"]:
        s["browsers_open"] = running_browsers()
    return s


def caches_run(do_clean):
    if not shutil.which("bleachbit"):
        return {"error": "BleachBit isn't installed"}
    if clean_state.get("running"):
        return {"error": "Already busy"}
    if do_clean and running_browsers():
        return {"error": "Close " + ", ".join(running_browsers()) + " first, then try again."}
    clean_state.clear()
    clean_state.update(running=True, mode="clean" if do_clean else "preview")

    def job():
        try:
            cl = _cleaners()
            rc, out, err = sh(["bleachbit", "--clean" if do_clean else "--preview", *cl], timeout=900)
            key = "freed" if do_clean else "size"
            clean_state.update({key: _size(out + err), "ts": int(time.time()), "error": None if rc == 0 else (err or out)[-200:]})
        finally:
            clean_state["running"] = False

    threading.Thread(target=job, daemon=True).start()
    return caches_status()


# ------------------------------------------------------------------ where apps connect + OpenSnitch
OWNERS = {"1e100.net": "Google", "googleusercontent.com": "Google", "google.com": "Google", "googleapis.com": "Google",
          "gvt1.com": "Google", "youtube.com": "YouTube", "amazonaws.com": "Amazon (AWS)", "cloudfront.net": "Amazon",
          "akamaitechnologies.com": "Akamai", "akamaiedge.net": "Akamai", "akamai.net": "Akamai",
          "fbcdn.net": "Facebook", "facebook.com": "Facebook", "mozilla.com": "Mozilla", "mozilla.org": "Mozilla",
          "mozilla.net": "Mozilla", "cloudflare.com": "Cloudflare", "spotify.com": "Spotify", "scdn.co": "Spotify",
          "ubuntu.com": "Ubuntu", "canonical.com": "Ubuntu", "linuxmint.com": "Linux Mint", "microsoft.com": "Microsoft",
          "azure.com": "Microsoft", "msedge.net": "Microsoft", "valvesoftware.com": "Steam", "steamcontent.com": "Steam",
          "telegram.org": "Telegram", "whatsapp.net": "WhatsApp", "apple.com": "Apple", "icloud.com": "Apple",
          "github.com": "GitHub", "fastly.net": "Fastly", "hetzner.com": "Hetzner", "your-server.de": "Hetzner",
          "anthropic.com": "Anthropic", "discord.gg": "Discord", "discord.com": "Discord"}


def domain(host):
    parts = host.lower().rstrip(".").split(".")
    if len(parts) < 2:
        return host
    d = ".".join(parts[-3:] if len(parts) >= 3 and len(parts[-1]) == 2 and len(parts[-2]) <= 3 else parts[-2:])
    return d


def resolve_missing(con, limit=60):
    import socket
    from concurrent.futures import ThreadPoolExecutor
    ips = [r[0] for r in con.execute("SELECT DISTINCT ip FROM app_peers WHERE host IS NULL LIMIT ?", (limit,))]
    if not ips:
        return
    socket.setdefaulttimeout(2)

    def look(ip):
        try:
            return socket.gethostbyaddr(ip)[0]
        except OSError:
            return ""

    with ThreadPoolExecutor(16) as ex:
        for ip, h in zip(ips, ex.map(look, ips)):
            con.execute("UPDATE app_peers SET host=? WHERE ip=?", (h, ip))
    con.commit()


def connections(con, days=7):
    resolve_missing(con)
    since = int(time.time()) - days * 86400
    rows = con.execute("SELECT app, ip, host, first_seen, last_seen FROM app_peers WHERE last_seen>=? ORDER BY last_seen DESC",
                       (since,)).fetchall()
    first_ever = {a: f for a, f in con.execute("SELECT app, MIN(first_seen) FROM app_peers GROUP BY app")}
    apps = {}
    for app, ip, host, first, last in rows:
        a = apps.setdefault(app, {"app": app, "places": {}, "last": last, "new_app": first_ever[app] > time.time() - 86400})
        d = domain(host) if host else "unknown address"
        p = a["places"].setdefault(d, {"name": d, "owner": OWNERS.get(d, ""), "count": 0, "last": last,
                                       "new": True})
        p["count"] += 1
        p["new"] = p["new"] and first > time.time() - 86400 and first_ever[app] < first - 3600
    out = []
    for a in sorted(apps.values(), key=lambda x: -len(x["places"])):
        a["places"] = sorted(a["places"].values(), key=lambda p: (-p["count"], p["name"]))
        out.append(a)
    return out


def opensnitch():
    installed = bool(shutil.which("opensnitchd"))
    active = installed and subprocess.run(["systemctl", "is-active", "--quiet", "opensnitch"]).returncode == 0
    return {"installed": installed, "running": active, "ui": bool(shutil.which("opensnitch-ui"))}


def open_opensnitch():
    if not shutil.which("opensnitch-ui"):
        return False, "OpenSnitch isn't installed"
    subprocess.Popen(["opensnitch-ui"], start_new_session=True)
    return True, "OpenSnitch opened"
