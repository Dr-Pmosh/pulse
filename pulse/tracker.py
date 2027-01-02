"""Time tracking on this laptop: which window is in front, for how long, and how many clicks.

Off until you turn it on in the Time tab. Runs as its own small service (pulse-activity) and writes
only to Pulse's local database. It never listens to the keyboard: it counts mouse/touchpad clicks,
asks X how long you've been idle, and reads the front window's title. From notifications it keeps
only the app's name, never the message.
"""
import ctypes
import json
import os
import re
import select
import sqlite3
import subprocess
import threading
import time

from . import store, timeuse

SERVICE = "pulse-activity.service"
IDLE_AFTER = 120       # seconds without input before you count as away (unless a video is playing)
MAX_GAP = 30           # a longer silence between ticks means the laptop slept
MOODS = ("bored", "working", "relaxing")
NUDGE_AGAIN = 30 * 60  # after a nudge, stay quiet this long


def ignored(app, title, ignore):
    """True for windows that must never be recorded."""
    text = f"{app} {title}".lower()
    if "private browsing" in text:
        return True
    return any(w and w in text for w in (x.strip().lower() for x in ignore.split(",")))


def clean_title(title):
    title = re.sub(r"^\(\d+\+?\)\s*", "", title or "")     # "(3) WhatsApp" -> "WhatsApp"
    return re.sub(r"^[\u2800-\u28ff●•*]+\s*", "", title)[:300]  # spinners and "unsaved" dots


class Recorder:
    """Turns once-a-second observations into one database row per stretch on a window."""

    def __init__(self, con):
        self.con = con
        self.key = self.row = None
        self.start = self.last = 0
        self.clicks = 0
        self.saved = 0
        self.away = True  # so the first window counts as "came back"

    def close(self, end):
        if self.row is None:
            return
        dur = max(0.0, end - self.start)
        if dur < 1 and not self.clicks:
            self.con.execute("DELETE FROM focus WHERE rowid=?", (self.row,))
        else:
            self.con.execute("UPDATE focus SET dur=?, clicks=? WHERE rowid=?", (dur, self.clicks, self.row))
        self.con.commit()
        self.key = self.row = None

    def tick(self, now, window, clicks=0, idle=0, watching=False, locked=False, ignore=""):
        """window is (app, title) or None."""
        if self.last and now - self.last > MAX_GAP:  # suspended
            self.close(self.last)
            self.away = True
        self.last = now
        if locked or (idle >= IDLE_AFTER and not watching):
            self.close(now - idle)
            self.away = True
            return
        if window is None or ignored(window[0], window[1], ignore):
            self.close(now)
            return
        if self.away:
            self.con.execute("INSERT INTO unlocks(ts, device) VALUES(?, 'laptop')", (now,))
            self.con.commit()
            self.away = False
        key = (window[0], clean_title(window[1]))
        if key != self.key:
            self.close(now)
            self.key, self.start, self.clicks = key, now, 0
            self.row = self.con.execute("INSERT INTO focus(ts, dur, app, title, clicks) VALUES(?,0,?,?,0)",
                                        (now, *key)).lastrowid
            self.saved = 0
        self.clicks += clicks
        if now - self.saved >= 5 or clicks:
            self.con.execute("UPDATE focus SET dur=?, clicks=? WHERE rowid=?", (now - self.start, self.clicks, self.row))
            self.con.commit()
            self.saved = now


# ----------------------------------------------------------------- the nudge
def current_loop(con, now):
    """The places you're hopping round at this moment, or None."""
    segs = [{"ts": r[0], "dur": r[1], "app": r[2], "title": r[3], "clicks": r[4], "device": "laptop"}
            for r in con.execute("SELECT ts, dur, app, title, clicks FROM focus WHERE ts>=? ORDER BY ts", (now - 600,))]
    for s in segs:
        s["place"] = timeuse.place(s)
    found = timeuse.loops(timeuse.visits(segs))
    if found and now - (found[-1]["ts"] + found[-1]["dur"]) <= 6:  # still going
        return list(dict.fromkeys(found[-1]["places"]))[:4]
    return None


class Nudger:
    def __init__(self):
        self.last = 0

    def message(self, con, now):
        if now - self.last < NUDGE_AGAIN:
            return None
        places = current_loop(con, now)
        if not places:
            return None
        self.last = now
        return " \u2192 ".join(places) + ", round and round. Pick one thing, or take a short break."


# ----------------------------------------------------------------- X11
class _Cookie(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("cookie", ctypes.c_uint), ("data", ctypes.c_void_p)]


class _RawEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("extension", ctypes.c_int), ("evtype", ctypes.c_int),
                ("time", ctypes.c_ulong), ("deviceid", ctypes.c_int), ("sourceid", ctypes.c_int),
                ("detail", ctypes.c_int), ("flags", ctypes.c_int)]


class _EventMask(ctypes.Structure):
    _fields_ = [("deviceid", ctypes.c_int), ("mask_len", ctypes.c_int), ("mask", ctypes.POINTER(ctypes.c_ubyte))]


class _SaverInfo(ctypes.Structure):
    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("event_mask", ctypes.c_ulong)]


_ERRORS = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
RAW_BUTTON_PRESS = 15


class X11:
    def __init__(self):
        P, U, I, L = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long
        ip, up = ctypes.POINTER(I), ctypes.POINTER(U)
        self.x = x = ctypes.CDLL("libX11.so.6")
        self.xi = xi = ctypes.CDLL("libXi.so.6")
        self.xss = xss = ctypes.CDLL("libXss.so.1")
        for lib, name, res, args in (
                (x, "XOpenDisplay", P, [ctypes.c_char_p]), (x, "XDefaultRootWindow", U, [P]),
                (x, "XInternAtom", U, [P, ctypes.c_char_p, I]), (x, "XFree", I, [P]),
                (x, "XGetWindowProperty", I, [P, U, U, L, L, I, U, up, ip, up, up, ctypes.POINTER(P)]),
                (x, "XSelectInput", I, [P, U, L]), (x, "XPending", I, [P]), (x, "XNextEvent", I, [P, P]),
                (x, "XConnectionNumber", I, [P]), (x, "XFlush", I, [P]),
                (x, "XQueryExtension", I, [P, ctypes.c_char_p, ip, ip, ip]),
                (x, "XGetEventData", I, [P, P]), (x, "XFreeEventData", None, [P, P]),
                (xi, "XIQueryVersion", I, [P, ip, ip]), (xi, "XISelectEvents", I, [P, U, P, I]),
                (xss, "XScreenSaverAllocInfo", ctypes.POINTER(_SaverInfo), []),
                (xss, "XScreenSaverQueryInfo", I, [P, U, ctypes.POINTER(_SaverInfo)])):
            f = getattr(lib, name)
            f.restype, f.argtypes = res, args
        self.dpy = x.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("No X display")
        self._on_error = _ERRORS(lambda d, e: 0)  # a window can vanish while we read it
        x.XSetErrorHandler(self._on_error)
        self.root = x.XDefaultRootWindow(self.dpy)
        self.atoms = {n: x.XInternAtom(self.dpy, n.encode(), 0)
                      for n in ("_NET_ACTIVE_WINDOW", "_NET_WM_NAME", "WM_NAME", "WM_CLASS")}
        x.XSelectInput(self.dpy, self.root, 1 << 22)  # PropertyChangeMask: wake on window switch

        op, ev, err = I(), I(), I()
        if not x.XQueryExtension(self.dpy, b"XInputExtension", ctypes.byref(op), ctypes.byref(ev), ctypes.byref(err)):
            raise RuntimeError("No XInput extension")
        self.xi_opcode = op.value
        major, minor = I(2), I(2)
        xi.XIQueryVersion(self.dpy, ctypes.byref(major), ctypes.byref(minor))
        bits = (ctypes.c_ubyte * 4)()
        bits[RAW_BUTTON_PRESS >> 3] |= 1 << (RAW_BUTTON_PRESS & 7)  # clicks only, no keyboard events
        mask = _EventMask(1, len(bits), bits)  # 1 = all master devices
        xi.XISelectEvents(self.dpy, self.root, ctypes.byref(mask), 1)
        x.XFlush(self.dpy)
        self.saver = xss.XScreenSaverAllocInfo()
        self.event = (ctypes.c_long * 24)()

    def wait(self, timeout):
        """Sleep until something happens or the timeout passes. Returns the number of clicks."""
        if not self.x.XPending(self.dpy):
            select.select([self.x.XConnectionNumber(self.dpy)], [], [], timeout)
        clicks = 0
        while self.x.XPending(self.dpy):
            self.x.XNextEvent(self.dpy, self.event)
            c = ctypes.cast(self.event, ctypes.POINTER(_Cookie)).contents
            if c.type == 35 and c.extension == self.xi_opcode and self.x.XGetEventData(self.dpy, self.event):
                if c.evtype == RAW_BUTTON_PRESS:
                    button = ctypes.cast(c.data, ctypes.POINTER(_RawEvent)).contents.detail
                    clicks += button not in (4, 5, 6, 7)  # those are scrolling
                self.x.XFreeEventData(self.dpy, self.event)
        return clicks

    def _prop(self, win, atom):
        kind, fmt, n, rest, data = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        if self.x.XGetWindowProperty(self.dpy, win, self.atoms[atom], 0, 1024, 0, 0, ctypes.byref(kind),
                                     ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(rest), ctypes.byref(data)):
            return None
        if not data.value:
            return None
        try:
            if fmt.value == 32:
                return list((ctypes.c_ulong * n.value).from_address(data.value))
            return ctypes.string_at(data.value, n.value) if fmt.value == 8 else None
        finally:
            self.x.XFree(data)

    def window(self):
        """(app, title) of the window in front, or None (e.g. the desktop)."""
        win = self._prop(self.root, "_NET_ACTIVE_WINDOW")
        if not win or not win[0]:
            return None
        cls = [p for p in (self._prop(win[0], "WM_CLASS") or b"").split(b"\0") if p]
        name = self._prop(win[0], "_NET_WM_NAME") or self._prop(win[0], "WM_NAME") or b""
        if not cls:
            return None
        return cls[-1].decode("utf-8", "replace"), name.decode("utf-8", "replace")

    def idle(self):
        self.xss.XScreenSaverQueryInfo(self.dpy, self.root, self.saver)
        return self.saver.contents.idle / 1000


# ----------------------------------------------------------------- desktop services
def _gdbus(dest, path, method, *args):
    try:
        r = subprocess.run(["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", method, *args],
                           capture_output=True, text=True, timeout=3)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def screen_locked():
    return "true" in _gdbus("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver", "org.cinnamon.ScreenSaver.GetActive")


def notify(title, body):
    text = lambda v: json.dumps(v, ensure_ascii=False)  # gdbus reads a JSON string as a string
    _gdbus("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications.Notify",
           text("Pulse"), "0", text("pulse-laptop-dashboard"), text(title), text(body), "[]", "{}", "10000")


def same_program(player, app):
    """Does this media player's bus name belong to the window in front?"""
    player, app = player.lower(), app.lower()
    if player.startswith("chromium"):
        return any(w in app for w in ("chrom", "brave", "vivaldi", "edge"))
    return player in app or app.replace("-", "") in player


def playing(app):
    """Is the program in front playing something? Then a still mouse means watching, not away."""
    names = _gdbus("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames")
    for name in re.findall(r"'(org\.mpris\.MediaPlayer2\.[^']+)'", names):
        if same_program(name.split(".")[3], app) and "Playing" in _gdbus(
                name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get",
                "org.mpris.MediaPlayer2.Player", "PlaybackStatus"):
            return True
    return False


def notification_apps(lines):
    """App names from `dbus-monitor` output. Everything else in a notification is thrown away."""
    expect = False
    for line in lines:
        if line.startswith("method call"):
            expect = "member=Notify" in line
        elif expect:
            m = re.match(r'\s+string "(.*)"$', line.rstrip("\n"))
            expect = False
            if m and m.group(1):
                yield m.group(1)[:80]


def watch_notifications():
    rule = "type='method_call',interface='org.freedesktop.Notifications',member='Notify'"
    while True:
        try:
            p = subprocess.Popen(["dbus-monitor", "--session", rule], stdout=subprocess.PIPE, text=True,
                                 errors="replace", stderr=subprocess.DEVNULL)
            con = store.connect()
            for app in notification_apps(p.stdout):
                s = store.load_settings()
                if s["track_on"] and app != "Pulse" and not ignored(app, "", s["track_ignore"]):  # not our own nudge
                    con.execute("INSERT INTO pings(ts, app) VALUES(?,?)", (time.time(), app))
                    con.commit()
            con.close()
        except OSError:
            pass
        time.sleep(60)


# ----------------------------------------------------------------- on / off
def _systemctl(*args):
    try:
        r = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


def status():
    return {"on": store.load_settings()["track_on"], "running": _systemctl("is-active", SERVICE)[1] == "active",
            "wayland": os.environ.get("XDG_SESSION_TYPE") == "wayland"}


def set_on(on):
    store.save_settings({"track_on": bool(on)})
    rc, _, err = _systemctl("enable" if on else "disable", "--now", SERVICE)
    if rc != 0:
        store.save_settings({"track_on": False})
        return False, (err or "Couldn't change it")[:200]
    return True, "Time tracking is on" if on else "Time tracking is off"


def main():
    try:
        os.nice(10)
    except OSError:
        pass
    x = X11()  # fails without a display; systemd tries again in 30 seconds
    con = store.connect()
    rec = Recorder(con)
    threading.Thread(target=watch_notifications, daemon=True).start()
    settings, checked, locked, watching, asked = store.load_settings(), 0, False, False, 0
    reopened = time.time()
    nudger, looked = Nudger(), 0
    while True:
        clicks = x.wait(1.0)
        now = time.time()
        if now - checked >= 5:
            settings, checked = store.load_settings(), now
        if not settings["track_on"]:
            try:
                rec.close(now)
            except sqlite3.OperationalError as e:
                if not store.drive_full(e):
                    raise
                rec.key = rec.row = None
            rec.away = True
            continue
        window, idle = x.window(), x.idle()
        if idle < 5:
            locked = watching = False
        elif now - asked >= 5:  # only ask the desktop while you're not touching anything
            asked = now
            locked = screen_locked()
            watching = idle >= IDLE_AFTER - 10 and window is not None and playing(window[0])
        try:
            if con.lite and now - reopened >= 60 and not store.drive_full():
                raise sqlite3.OperationalError("disk is full")  # there's room again: back to the real database
            rec.tick(now, window, clicks, idle, watching, locked, settings["track_ignore"])
        except sqlite3.OperationalError as e:
            if not con.lite and not store.drive_full(e):
                raise
            con.close()
            con, reopened = store.connect(), now
            rec = Recorder(con)
            continue
        if settings["track_nudge"] and now - looked >= 3:
            looked = now
            body = nudger.message(con, now)
            if body:
                notify("Going round in circles?", body)


if __name__ == "__main__":
    main()
