"""Projector tab.

Smart (Android-based) projector over Wi-Fi with adb: remote control, apps, open links, send videos,
see its screen, install apps. Nothing leaves your home network.
Cable (HDMI) "projector mode": mirror/extend, no sleep, no pop-ups, sound to the projector - and back.
"""
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from . import network, store

# adb may live in ~/.local/bin (platform-tools downloaded by hand); make sure Pulse finds it
_LB = os.path.expanduser("~/.local/bin")
if os.path.isdir(_LB) and _LB not in os.environ.get("PATH", "").split(":"):
    os.environ["PATH"] = _LB + ":" + os.environ.get("PATH", "")

PORT = 5555
KEYS = {"power": 26, "home": 3, "back": 4, "up": 19, "down": 20, "left": 21, "right": 22, "ok": 23,
        "vol_up": 24, "vol_down": 25, "mute": 164, "menu": 82, "play": 85, "next": 87, "prev": 88,
        "settings": 176, "input": 178}
# Not offered: software sleep/wake (223/224). On some projectors (e.g. the Gimbal 5) they leave the
# speaker silent until a restart.
VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".wmv"}
AUDIO = {".mp3", ".flac", ".m4a", ".ogg", ".wav", ".opus"}
IMAGE = {".jpg", ".jpeg", ".png", ".webp", ".gif"}


def sh(cmd, timeout=15, binary=False):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, text=not binary)
        return r.returncode, r.stdout if binary else r.stdout.strip(), (r.stderr.decode(errors="replace") if binary else r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, b"" if binary else "", str(e)


def host(con):
    return store.kv_get(con, "projector_host") or ""


def _serial(h):
    return h if ":" in h else f"{h}:{PORT}"


def _valid_host(h):
    h = (h or "").strip()
    return h if re.fullmatch(r"[A-Za-z0-9.\-]{1,100}(:\d{2,5})?", h) else None


def set_host(con, h):
    h = _valid_host(h)
    if h is None:
        raise ValueError("That doesn't look like an address (e.g. 192.168.1.50)")
    store.kv_set(con, "projector_host", h)
    con.commit()
    return connect(h)


def _my_ip():
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(("192.0.2.1", 9))  # no packet is sent; just picks the Wi-Fi/LAN address
        ip = sk.getsockname()[0]
        sk.close()
        return ip
    except OSError:
        return None


def find(con):
    """Look for devices on your network that accept adb over Wi-Fi (port 5555).

    Checks devices adb is already connected to, devices from the network scan, and then every address
    on the home network (x.x.x.1-254), so a projector the scan hasn't seen yet still shows up.
    """
    known = network.devices(con)
    me = _my_ip()
    skip = {d["ip"] for d in known if d["this"] or d["router"]} | {me}
    ips = []
    if shutil.which("adb"):
        _, out, _ = sh(["adb", "devices"])
        ips += re.findall(r"^(\d+\.\d+\.\d+\.\d+):%d\s" % PORT, out, re.M)
    ips += [d["ip"] for d in known if d["ip"]]
    if me and re.fullmatch(r"(10|172|192)\.\d+\.\d+\.\d+", me):
        base = me.rsplit(".", 1)[0]
        ips += [f"{base}.{i}" for i in range(1, 255)]
    ips = [ip for ip in dict.fromkeys(ips) if ip not in skip]

    def probe(ip):
        try:
            socket.create_connection((ip, PORT), timeout=0.8).close()
            return ip
        except OSError:
            return None
    with ThreadPoolExecutor(64) as ex:
        hits = [ip for ip in ex.map(probe, ips) if ip]
    names = {d["ip"]: d["label"] or d["name"] or d["vendor"] or "" for d in known}
    return [{"ip": ip, "name": names.get(ip) or "Android device (adb on)"} for ip in hits]


def connect(h):
    if not shutil.which("adb"):
        return {"ok": False, "detail": "Install the phone tools first (button below)."}
    rc, out, err = sh(["adb", "connect", _serial(h)], timeout=10)
    text = (out + " " + err).lower()
    if "connected" in text and "cannot" not in text and "failed" not in text:
        return {"ok": True, "detail": "Connected. If the projector asks “Allow debugging?”, choose Always allow."}
    return {"ok": False, "detail": (out or err or "No answer")[:200]}


def _state(serial):
    rc, out, _ = sh(["adb", "devices"])
    for line in out.splitlines()[1:]:
        f = line.split()
        if len(f) >= 2 and f[0] == serial:
            return f[1]
    return None


def _shell(serial, *args, timeout=15):
    # adb joins the words into one command line on the projector, so quote each one
    return sh(["adb", "-s", serial, "shell", " ".join(shlex.quote(str(a)) for a in args)], timeout=timeout)


def status(con):
    h = host(con)
    out = {"host": h, "adb": bool(shutil.which("adb")), "scrcpy": bool(shutil.which("scrcpy")),
           "cast": bool(shutil.which("gnome-network-displays")), "state": None, "hdmi": hdmi_status(con)}
    if not h or not out["adb"]:
        return out
    serial = _serial(h)
    st = _state(serial)
    if st is None:
        connect(h)
        st = _state(serial)
    out["state"] = st or "offline"
    if st != "device":
        return out
    g = lambda p: _shell(serial, "getprop", p)[1]
    out.update(maker=g("ro.product.manufacturer").title(), model=g("ro.product.model"), android=g("ro.build.version.release"))
    _, power, _ = _shell(serial, "dumpsys", "power")
    m = re.search(r"mWakefulness=(\w+)", power)
    out["awake"] = (m.group(1) == "Awake") if m else None
    _, win, _ = _shell(serial, "dumpsys", "window")
    m = re.search(r"mCurrentFocus=Window\{\S+ \S+ ([\w.]+)/", win) or re.search(r"mFocusedApp=.*? ([\w.]+)/", win)
    out["app"] = m.group(1) if m else None
    _, size, _ = _shell(serial, "wm", "size")
    m = re.findall(r"(\d+x\d+)", size)
    out["screen"] = m[-1] if m else None
    _, df, _ = _shell(serial, "df", "-k", "/data")
    rows = [l.split() for l in df.splitlines()[1:] if len(l.split()) >= 4]
    if rows and rows[-1][1].isdigit():
        out["storage_total"], out["storage_free"] = int(rows[-1][1]) * 1024, int(rows[-1][3]) * 1024
    _, temps, _ = _shell(serial, "cat", "/sys/class/thermal/thermal_zone0/temp")
    if temps.strip().lstrip("-").isdigit():
        t = int(temps.strip())
        out["temp"] = round(t / 1000 if t > 1000 else t, 1)
    _, up, _ = _shell(serial, "cat", "/proc/uptime")
    if up:
        try:
            out["uptime"] = int(float(up.split()[0]))
        except ValueError:
            pass
    return out


def _ready(con):
    h = host(con)
    if not h:
        raise ValueError("Set up the projector first.")
    serial = _serial(h)
    if _state(serial) != "device":
        connect(h)
        if _state(serial) != "device":
            raise ValueError("The projector isn't answering. Is it on and on the same Wi-Fi?")
    return serial


def key(con, name):
    if name not in KEYS:
        raise ValueError("Unknown button")
    serial = _ready(con)
    rc, _, err = _shell(serial, "input", "keyevent", str(KEYS[name]), timeout=8)
    return {"ok": rc == 0, "detail": err[:200]}


def text(con, value):
    serial = _ready(con)
    value = str(value)[:500]
    esc = value.replace("%", "").replace(" ", "%s")
    rc, _, err = _shell(serial, "input", "text", esc)
    return {"ok": rc == 0, "detail": err[:200]}


def apps(con):
    serial = _ready(con)
    _, out, _ = _shell(serial, "pm", "list", "packages", "-3")
    pk = sorted(l[8:] for l in out.splitlines() if l.startswith("package:"))
    common = {"com.google.android.youtube.tv": "YouTube", "com.google.android.youtube": "YouTube",
              "com.netflix.ninja": "Netflix", "com.netflix.mediaclient": "Netflix", "org.videolan.vlc": "VLC",
              "com.amazon.avod.thirdpartyclient": "Prime Video", "com.disney.disneyplus": "Disney+",
              "org.xbmc.kodi": "Kodi", "com.spotify.tv.android": "Spotify", "com.spotify.music": "Spotify",
              "com.android.chrome": "Chrome", "org.mozilla.firefox": "Firefox", "com.plexapp.android": "Plex",
              "org.jellyfin.androidtv": "Jellyfin", "com.stremio.one": "Stremio", "is.xyz.mpv": "mpv"}

    def nice(p):
        if p in common:
            return common[p]
        part = [x for x in p.split(".") if x not in ("com", "org", "net", "android", "tv", "app", "apps", "www")]
        return (part[-1] if part else p).replace("_", " ").title()
    return [{"id": p, "name": nice(p)} for p in pk]


def launch(con, pkg):
    if not re.fullmatch(r"[A-Za-z0-9_.]{2,200}", pkg or ""):
        raise ValueError("Unknown app")
    serial = _ready(con)
    for cat in ("android.intent.category.LEANBACK_LAUNCHER", "android.intent.category.LAUNCHER"):
        rc, out, err = _shell(serial, "monkey", "-p", pkg, "-c", cat, "1")
        if rc == 0 and "No activities found" not in out + err:
            return {"ok": True, "detail": "Opening"}
    return {"ok": False, "detail": "That app can't be opened from outside."}


def open_link(con, url):
    url = (url or "").strip()
    if not re.fullmatch(r"https?://[^\s'\"<>]{3,2000}", url):
        raise ValueError("Paste a web link starting with http:// or https://")
    serial = _ready(con)
    rc, out, err = _shell(serial, "am", "start", "-a", "android.intent.action.VIEW", "-d", url)
    ok = rc == 0 and "Error" not in out + err
    return {"ok": ok, "detail": "Opening on the projector" if ok else (err or out)[:200]}


def screenshot(con):
    serial = _ready(con)
    rc, png, _ = sh(["adb", "-s", serial, "exec-out", "screencap", "-p"], timeout=15, binary=True)
    return png if rc == 0 and png[:4] == b"\x89PNG" else None


def mirror(con):
    serial = _ready(con)
    if not shutil.which("scrcpy"):
        raise ValueError("Install the phone tools first.")
    subprocess.Popen(["scrcpy", "-s", serial, "--window-title", "Projector", "--max-size", "1280"], start_new_session=True)
    return {"ok": True, "detail": "The projector's screen opens in a window; you can click and type in it."}


def power(con, what):
    serial = _ready(con)
    if what == "reboot":
        rc, _, err = sh(["adb", "-s", serial, "reboot"])
        return {"ok": rc == 0, "detail": "Restarting the projector" if rc == 0 else err}
    raise ValueError("Use the projector's own remote for standby")


def send(con, name, rfile, length, job=None, play=True, folder=None):
    """Receive a file from the page, push it to the projector, and open it (or install it for .apk)."""
    serial = _ready(con)
    name = os.path.basename(name or "file").replace("/", "_")[:150] or "file"
    ext = os.path.splitext(name)[1].lower()
    folder = folder or ("/sdcard/Movies" if ext in VIDEO else "/sdcard/Music" if ext in AUDIO else "/sdcard/Pictures" if ext in IMAGE else "/sdcard/Download")
    with tempfile.TemporaryDirectory(prefix="pulse-proj-") as td:
        local = os.path.join(td, name)
        left = length
        with open(local, "wb") as f:
            while left > 0:
                chunk = rfile.read(min(4 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            raise ValueError("The file didn't arrive completely")
        if ext == ".apk" and not folder.endswith(MUSIC_DIR_NAME):
            rc, out, err = sh(["adb", "-s", serial, "install", "-r", local], timeout=600)
            ok = rc == 0 and "Success" in out
            return {"ok": ok, "detail": "App installed on the projector" if ok else (err or out)[-200:]}
        _shell(serial, "mkdir", "-p", folder)
        dest = f"{folder}/{name}"
        rc, out, err = sh(["adb", "-s", serial, "push", local, dest], timeout=3600)
        if rc != 0:
            return {"ok": False, "detail": (err or out)[-200:]}
    _shell(serial, "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", "file://" + dest)
    if play and ext in VIDEO | AUDIO | IMAGE:
        mime = ("video" if ext in VIDEO else "audio" if ext in AUDIO else "image") + "/*"
        _shell(serial, "am", "start", "-a", "android.intent.action.VIEW", "-d", "file://" + dest, "-t", mime)
        return {"ok": True, "detail": f"Sent to {folder.split('/')[-1]} and opening it"}
    return {"ok": True, "detail": f"Sent to {folder.split('/')[-1]} on the projector"}


def cast():
    if not shutil.which("gnome-network-displays"):
        raise ValueError("Install wireless display first.")
    subprocess.Popen(["gnome-network-displays"], start_new_session=True)
    return {"ok": True, "detail": "Pick the projector in the window that opens. On the projector, open its Screen mirroring / Miracast app first."}


# ------------------------------------------------------------------ HDMI projector mode
GS = [("org.cinnamon.desktop.session", "idle-delay", "uint32 0"),
      ("org.cinnamon.settings-daemon.plugins.power", "sleep-display-ac", "0"),
      ("org.cinnamon.settings-daemon.plugins.power", "sleep-display-battery", "0"),
      ("org.cinnamon.settings-daemon.plugins.power", "sleep-inactive-ac-timeout", "0"),
      ("org.cinnamon.settings-daemon.plugins.power", "sleep-inactive-battery-timeout", "0"),
      ("org.cinnamon.desktop.screensaver", "lock-enabled", "false"),
      ("org.cinnamon.desktop.notifications", "display-notifications", "false")]


def _outputs():
    rc, out, _ = sh(["xrandr", "--query"])
    outs = []
    for line in out.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)( primary)?", line)
        if m:
            outs.append({"name": m.group(1), "connected": m.group(2) == "connected", "primary": bool(m.group(3)),
                         "internal": bool(re.match(r"(eDP|LVDS|DSI)", m.group(1)))})
    return outs


def _hdmi_sink():
    rc, out, _ = sh(["pactl", "list", "short", "sinks"])
    for line in out.splitlines():
        f = line.split()
        if len(f) > 1 and "hdmi" in f[1].lower():
            return f[1]
    return None


def hdmi_status(con):
    outs = _outputs() if shutil.which("xrandr") else []
    ext = [o["name"] for o in outs if o["connected"] and not o["internal"]]
    return {"external": ext, "on": bool(store.kv_get(con, "projmode_saved")), "layout": store.kv_get(con, "projmode_layout")}


def hdmi_on(con, layout):
    if layout not in ("mirror", "extend", "only"):
        raise ValueError("Unknown layout")
    outs = _outputs()
    ext = next((o["name"] for o in outs if o["connected"] and not o["internal"]), None)
    lap = next((o["name"] for o in outs if o["internal"]), None)
    if not ext:
        raise ValueError("No projector cable found. Plug in the HDMI cable and turn the projector on.")
    saved = store.kv_get(con, "projmode_saved") or {}
    if not saved:
        for schema, k, _ in GS:
            rc, v, _ = sh(["gsettings", "get", schema, k])
            if rc == 0:
                saved[f"{schema} {k}"] = v
        rc, v, _ = sh(["pactl", "get-default-sink"])
        saved["sink"] = v if rc == 0 else None
    cmd = ["xrandr", "--output", ext, "--auto"]
    if lap:
        cmd += {"mirror": ["--same-as", lap], "extend": ["--right-of", lap], "only": []}[layout]
        cmd += ["--output", lap] + (["--off"] if layout == "only" else ["--auto"])
    rc, _, err = sh(cmd)
    if rc != 0:
        return {"ok": False, "detail": err[:200]}
    for schema, k, v in GS:
        sh(["gsettings", "set", schema, k, v.split(" ")[-1]])
    sink = _hdmi_sink()
    if sink:
        sh(["pactl", "set-default-sink", sink])
    store.kv_set(con, "projmode_saved", saved)
    store.kv_set(con, "projmode_layout", layout)
    con.commit()
    return {"ok": True, "detail": "Projector mode on: no sleep, no pop-ups" + (", sound on the projector" if sink else "")}


def hdmi_off(con):
    saved = store.kv_get(con, "projmode_saved") or {}
    outs = _outputs()
    lap = next((o["name"] for o in outs if o["internal"]), None)
    cmd = ["xrandr"]
    if lap:
        cmd += ["--output", lap, "--auto", "--primary"]
    for o in outs:
        if not o["internal"] and o["connected"]:
            cmd += ["--output", o["name"], "--auto"] + (["--right-of", lap] if lap else [])
    sh(cmd)
    for key_, val in saved.items():
        if key_ == "sink":
            if val:
                sh(["pactl", "set-default-sink", val])
            continue
        schema, k = key_.split(" ", 1)
        sh(["gsettings", "set", schema, k, val.split(" ", 1)[1] if val.startswith("uint32 ") else val])
    store.kv_set(con, "projmode_saved", None)
    store.kv_set(con, "projmode_layout", None)
    con.commit()
    return {"ok": True, "detail": "Back to normal: sleep, pop-ups and sound restored"}


# ------------------------------------------------------------------ background music
MUSIC_DIR_NAME = "Pulse Background"
MUSIC_DIR = "/sdcard/Music/" + MUSIC_DIR_NAME
PLAYLIST = "pulse-background.m3u"
_SAFE_NAME = re.compile(r"^[^/\\\x00]{1,150}$")


def _home_app(serial):
    _, out, _ = _shell(serial, "cmd", "package", "resolve-activity", "--brief", "-a", "android.intent.action.MAIN",
                       "-c", "android.intent.category.HOME")
    line = out.strip().splitlines()[-1] if out.strip() else ""
    return line.split("/")[0] if "/" in line else None


def _uid_map(serial):
    _, out, _ = _shell(serial, "pm", "list", "packages", "-U")
    m = {}
    for l in out.splitlines():
        r = re.match(r"package:(\S+) uid:(\d+)", l)
        if r:
            m.setdefault(int(r.group(2)), r.group(1))
    return m


def _playing(serial):
    """Apps making sound right now (from Android's own audio list)."""
    _, out, _ = _shell(serial, "dumpsys", "audio")
    uids = {int(u) for u in re.findall(r"u/pid:(\d+)/\d+ .*?state:started", out)}
    uids |= {int(u) for u in re.findall(r"uid:(\d+).*?state:started", out)}
    m = _uid_map(serial) if uids else {}
    return sorted({m[u] for u in uids if u in m})


def _muted(serial, pkg):
    _, out, _ = _shell(serial, "appops", "get", pkg, "PLAY_AUDIO")
    return "ignore" in out or "deny" in out


def _volume(serial):
    _, out, _ = _shell(serial, "cmd", "media_session", "volume", "--stream", "3", "--get")
    m = re.search(r"volume is (\d+) in range \[(\d+)\.\.(\d+)\]", out)
    return {"now": int(m.group(1)), "max": int(m.group(3))} if m else None


# The user's own home-screen music app (plays one file on the home screen and in system apps).
MENU_FILE = "/sdcard/Music/wii-menu.ogg"
MENU_BACKUP = "/sdcard/Music/wii-menu.original.ogg"


def _menu_pkg(serial):
    """The installed home-screen music app, found by its name so no one's app ID is written here."""
    _, out, _ = _shell(serial, "pm", "list", "packages", "wiimusic")
    ids = [l[len("package:"):].strip() for l in out.splitlines() if l.startswith("package:")]
    return next((i for i in ids if re.fullmatch(r"[\w.]+\.wiimusic", i)), None)


def _menu(serial, con):
    pkg = _menu_pkg(serial)
    if not pkg:
        return None
    _, out, _ = _shell(serial, "dumpsys", "package", pkg)
    if "versionName=" not in out:
        return None
    ver = re.search(r"versionName=(\S+)", out).group(1)
    _, ls, _ = _shell(serial, "ls", "-l", MENU_FILE, MENU_BACKUP)
    size = lambda f: next((int(l.split()[4]) for l in ls.splitlines() if l.rstrip().endswith(f) and len(l.split()) > 4 and l.split()[4].isdigit()), None)
    return {"id": pkg, "version": ver, "size": size(MENU_FILE), "backup": size(MENU_BACKUP) is not None,
            "song": store.kv_get(con, "projector_menu_song"), "muted": _muted(serial, pkg)}


def menu_use(con, name):
    """Make one of your songs the home-screen music (the original is kept so it can be restored)."""
    if not _SAFE_NAME.match(name or "") or name in (".", ".."):
        raise ValueError("Unknown song")
    serial = _ready(con)
    if not _menu(serial, con):
        raise ValueError("The home-screen music app isn't on the projector")
    src = f"{MUSIC_DIR}/{name}"
    _shell(serial, "sh", "-c", f"[ -f {shlex.quote(MENU_BACKUP)} ] || cp {shlex.quote(MENU_FILE)} {shlex.quote(MENU_BACKUP)}")
    note = ""
    if name.lower().endswith(".ogg"):
        rc, _, err = _shell(serial, "sh", "-c", f"cp {shlex.quote(src)} {shlex.quote(MENU_FILE + '.new')} && mv {shlex.quote(MENU_FILE + '.new')} {shlex.quote(MENU_FILE)}")
    else:
        with tempfile.TemporaryDirectory(prefix="pulse-proj-") as td:
            local, ogg = os.path.join(td, "in" + os.path.splitext(name)[1]), os.path.join(td, "out.ogg")
            rc, _, err = sh(["adb", "-s", serial, "pull", src, local], timeout=300)
            if rc != 0:
                return {"ok": False, "detail": err[-200:]}
            if shutil.which("ffmpeg"):  # the music app expects Ogg; convert here on the laptop
                rc, _, err = sh(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", local, "-vn", "-map_metadata", "-1",
                                 "-c:a", "libvorbis", "-q:a", "6", ogg], timeout=600)
                if rc != 0:
                    return {"ok": False, "detail": "Couldn't convert the song: " + err[-150:]}
            else:
                ogg, note = local, " (not converted: install ffmpeg if it doesn't play)"
            rc, _, err = sh(["adb", "-s", serial, "push", ogg, MENU_FILE + ".new"], timeout=300)
            if rc == 0:
                rc, _, err = _shell(serial, "mv", MENU_FILE + ".new", MENU_FILE)
    if rc != 0:
        return {"ok": False, "detail": err[-200:]}
    store.kv_set(con, "projector_menu_song", name)
    return {"ok": True, "detail": f"“{name}” is now the home-screen music{note}. If you still hear the old one, restart the projector."}


def menu_restore(con):
    serial = _ready(con)
    rc, _, err = _shell(serial, "sh", "-c", f"[ -f {shlex.quote(MENU_BACKUP)} ] && cp {shlex.quote(MENU_BACKUP)} {shlex.quote(MENU_FILE)}")
    if rc != 0:
        return {"ok": False, "detail": "No original saved (it's only saved the first time you change the song)."}
    store.kv_set(con, "projector_menu_song", None)
    return {"ok": True, "detail": "Original home-screen music is back. If you still hear the other one, restart the projector."}


def music_status(con):
    serial = _ready(con)
    _, out, _ = _shell(serial, "ls", "-l", MUSIC_DIR + "/")
    songs = []
    for l in out.splitlines():
        f = l.split(None, 7)
        if len(f) == 8 and f[0].startswith("-") and f[4].isdigit() and f[7] != PLAYLIST:
            songs.append({"name": f[7], "size": int(f[4])})
    home = _home_app(serial)
    playing = _playing(serial)
    names = {a["id"]: a["name"] for a in apps(con)}
    menu = _menu(serial, con)
    menu_id = menu["id"] if menu else None
    if menu:
        names[menu_id] = "Home-screen music (Wii Menu Music)"
    sources = []
    for p in dict.fromkeys(([menu_id] if menu else []) + ([home] if home and (not menu or home in playing) else []) + playing):
        sources.append({"id": p, "name": names.get(p) or ("Home screen" if p == home else p.split(".")[-1].title()),
                        "home": p == home, "playing": p in playing, "muted": menu["muted"] if p == menu_id else _muted(serial, p)})
    return {"songs": sorted(songs, key=lambda x: x["name"].lower()), "sources": sources, "volume": _volume(serial),
            "vlc": "org.videolan.vlc" in names, "menu": menu}


def music_upload(con, name, rfile, length):
    if os.path.splitext(name or "")[1].lower() not in AUDIO:
        raise ValueError("Only music files (mp3, flac, m4a, ogg, wav, opus)")
    return send(con, name, rfile, length, play=False, folder=MUSIC_DIR)


def music_play(con, shuffle=True):
    import random
    serial = _ready(con)
    songs = [s["name"] for s in music_status(con)["songs"]]
    if not songs:
        raise ValueError("Add some songs first.")
    if shuffle:
        random.shuffle(songs)
    with tempfile.TemporaryDirectory(prefix="pulse-proj-") as td:
        pl = os.path.join(td, PLAYLIST)
        with open(pl, "w") as f:
            f.write("#EXTM3U\n" + "\n".join(songs * 20) + "\n")  # repeated, so it keeps playing for hours
        rc, out, err = sh(["adb", "-s", serial, "push", pl, f"{MUSIC_DIR}/{PLAYLIST}"], timeout=60)
        if rc != 0:
            return {"ok": False, "detail": (err or out)[-200:]}
    uri = "file://" + MUSIC_DIR.replace(" ", "%20") + "/" + PLAYLIST
    cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", uri, "-t", "audio/x-mpegurl"]
    if music_status(con)["vlc"]:
        cmd += ["-p", "org.videolan.vlc"]
    rc, out, err = _shell(serial, *cmd)
    ok = rc == 0 and "Error" not in out + err
    return {"ok": ok, "detail": f"Playing {len(songs)} songs" + (" in random order" if shuffle else "") if ok else
            "No music app could open it. Install VLC on the projector and try again."}


def music_stop(con):
    serial = _ready(con)
    _shell(serial, "input", "keyevent", "86")
    return {"ok": True, "detail": "Music stopped"}


def music_delete(con, name):
    if not _SAFE_NAME.match(name or "") or name in (".", ".."):
        raise ValueError("Unknown song")
    serial = _ready(con)
    rc, _, err = _shell(serial, "rm", "-f", f"{MUSIC_DIR}/{name}")
    return {"ok": rc == 0, "detail": "Removed" if rc == 0 else err[:200]}


def app_sound(con, pkg, on):
    if not re.fullmatch(r"[A-Za-z0-9_.]{2,200}", pkg or ""):
        raise ValueError("Unknown app")
    serial = _ready(con)
    rc, _, err = _shell(serial, "appops", "set", pkg, "PLAY_AUDIO", "allow" if on else "ignore")
    return {"ok": rc == 0, "detail": ("Sound back on" if on else "Silenced. Turn it back on any time.") if rc == 0 else err[:200]}


def set_volume(con, level):
    serial = _ready(con)
    level = max(0, min(100, int(level)))
    rc, _, err = _shell(serial, "cmd", "media_session", "volume", "--stream", "3", "--set", str(level))
    return {"ok": rc == 0, "detail": "" if rc == 0 else err[:200]}
