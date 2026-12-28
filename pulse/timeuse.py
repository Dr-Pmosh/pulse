"""Turns the recorded stretches (laptop) and ActivityWatch's sync files (Android phone) into the Time tab.

Phone data is only read, straight from the folder Syncthing fills; nothing is copied into Pulse.
"""
import bisect
import glob
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlparse

QUICK = 30       # a visit shorter than this is a "quick look"
LOOP_MIN = 5     # this many quick looks in a row is a loop
JOIN = 15        # seconds between stretches that still count as one visit
STALE = 12 * 3600  # phone data older than this has probably stopped arriving

VIDEO = re.compile(r"youtube|netflix|twitch|tiktok|vlc|celluloid|\bmpv\b|totem|jellyfin|plex|newpipe|libretube|disney|prime video", re.I)
PLAYER = re.compile(r"\s*[-\u2013\u2014|]\s*(YouTube|Netflix|Twitch|TikTok|VLC media player|mpv)\s*$", re.I)

BROWSERS = ("firefox", "chrome", "chromium", "brave", "vivaldi", "edge", "opera", "navigator", "vanadium", "fennec", "mull")
SUFFIX = re.compile(r"\s+[-—–]\s+(Mozilla Firefox|Firefox|Google Chrome|Chromium|Brave|Vivaldi|Opera|Microsoft Edge)$")
SITES = ("YouTube", "Facebook", "Instagram", "Reddit", "WhatsApp", "Telegram", "Gmail", "GitHub", "Twitch",
         "Netflix", "Wikipedia", "TikTok", "Claude", "Amazon", "LinkedIn", "Spotify", "Discord", "Pinterest")


# ----------------------------------------------------------------- naming
def is_browser(app):
    a = app.lower()
    return any(b in a for b in BROWSERS)


def app_name(app):
    a = app.rsplit(".", 1)[-1] if app.count(".") >= 2 else app  # org.gnome.Terminal -> Terminal
    a = re.sub(r"[-_]+", " ", a).strip()
    return a[:1].upper() + a[1:] if a else "Unknown"


def place(seg):
    """Where you were: the website for a browser, otherwise the program."""
    if seg.get("site"):
        return seg["site"]
    if not is_browser(seg["app"]):
        return app_name(seg["app"])
    parts = [p.strip() for p in re.split(r"\s+(?:[-—–|·]|/)\s+", SUFFIX.sub("", seg["title"] or "")) if p.strip()]
    for p in parts:
        for site in SITES:
            if p.lower() == site.lower() or p.lower().startswith(site.lower() + " "):
                return site
    return parts[-1][:60] if parts else app_name(seg["app"])


def rules(text):
    """'Video: youtube, netflix' lines -> [(name, pattern)]. The first line that matches wins."""
    out = []
    for line in (text or "").splitlines():
        name, _, words = line.partition(":")
        words = [re.escape(w.strip()) for w in words.split(",") if w.strip()]
        if name.strip() and words:
            out.append((name.strip()[:30], re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % "|".join(words), re.I)))
    return out


def theme_of(seg, rule_list):
    for text in (seg["place"], f"{seg['app']} {seg['title']}"):  # where you are beats words in a title
        for name, pattern in rule_list:
            if pattern.search(text):
                return name
    return "Other"


def video_title(seg):
    """The name of what was playing, or '' when only the app or home page was seen."""
    t = re.sub(r"^\(\d+\+?\)\s*", "", SUFFIX.sub("", seg["title"] or ""))  # "(2) YouTube"
    t = PLAYER.sub("", t).strip()
    return "" if not t or VIDEO.fullmatch(t) or t.lower() == seg["app"].lower() else t[:140]


def videos(segs, rule_text):
    """Time on video, sorted into kinds by the words in each title."""
    rl, kinds, titles = rules(rule_text), Counter(), Counter()
    for s in segs:
        if not (VIDEO.search(s["place"]) or VIDEO.search(s["app"])):
            continue
        t = video_title(s)
        words = f"{t} {s.get('artist', '')}"
        kind = next((name for name, pattern in rl if pattern.search(words)), "Other") if t else "No title seen"
        kinds[kind] += s["dur"]
        if t:
            titles[t, kind] += s["dur"]
    return {"kinds": [{"name": n, "seconds": sec} for n, sec in kinds.most_common()],
            "top": [{"name": t, "kind": k, "seconds": sec} for (t, k), sec in titles.most_common(15)]}


# ----------------------------------------------------------------- analysis
def visits(segs):
    """Merge back-to-back stretches in the same place: one 'time you went there'."""
    out = []
    for s in segs:
        last = out[-1] if out else None
        if last and last["place"] == s["place"] and last["device"] == s["device"] and s["ts"] - last["end"] <= JOIN:
            last["end"] = s["ts"] + s["dur"]
            last["dur"] += s["dur"]
            last["clicks"] += s["clicks"]
        else:
            out.append({**s, "end": s["ts"] + s["dur"]})
    return out


def loops(vs):
    """Runs of quick looks that go round the same places: the bored cycle."""
    out, run = [], []

    def flush():
        places = [v["place"] for v in run]
        if len(run) >= LOOP_MIN and 2 <= len(set(places)) < len(places) and len(set(places)) <= 6:
            out.append({"ts": run[0]["ts"], "dur": run[-1]["end"] - run[0]["ts"], "places": places})

    for v in vs:
        if run and (v["ts"] - run[-1]["end"] > JOIN or v["device"] != run[-1]["device"]):
            flush()
            run = []
        if v["dur"] <= QUICK:
            run.append(v)
        else:
            flush()
            run = []
    flush()
    return out


def hours(ts, dur):
    """Split a stretch at hour boundaries: yields (datetime, seconds)."""
    end = ts + dur
    while ts < end:
        d = datetime.fromtimestamp(ts)
        nxt = (d.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp()
        nxt = nxt if nxt > ts else ts + 3600  # clocks going back
        yield d, min(end, nxt) - ts
        ts = nxt


def clip(segs, start, end):
    out = []
    for s in segs:
        a, b = max(s["ts"], start), min(s["ts"] + s["dur"], end)
        if b > a:
            out.append({**s, "ts": a, "dur": b - a})
    return out


FOCUS = [("under 30 s", 30), ("30 s – 2 min", 120), ("2 – 10 min", 600), ("10 – 30 min", 1800), ("over 30 min", 10 ** 9)]


def summarize(segs, unlocks, pings, moods, rule_text, start, end, video_rules=""):
    rl = rules(rule_text)
    segs = sorted(clip(segs, start, end), key=lambda s: (s["device"], s["ts"]))
    for s in segs:
        s["place"] = place(s)
        s["theme"] = theme_of(s, rl)
    vs = visits(segs)

    def table(key, limit):
        acc = {}
        for s in segs:
            k = key(s)
            if k:
                a = acc.setdefault(k, {"name": k, "seconds": 0, "clicks": 0, "visits": 0, "themes": Counter()})
                a["seconds"] += s["dur"]
                a["clicks"] += s["clicks"]
                a["themes"][s["theme"]] += s["dur"]
        for v in vs:
            if key(v) in acc:
                acc[key(v)]["visits"] += 1
        rows = sorted(acc.values(), key=lambda a: -a["seconds"])[:limit]
        for a in rows:
            a["theme"] = a.pop("themes").most_common(1)[0][0]
        return rows

    themes = table(lambda s: s["theme"], 50)
    order = [n for n, _ in rl] + ["Other"]
    heat = [[0.0] * 24 for _ in range(7)]
    days = {}
    for s in segs:
        for d, sec in hours(s["ts"], s["dur"]):
            heat[d.weekday()][d.hour] += sec
            day = days.setdefault(d.strftime("%Y-%m-%d"), {})
            day[s["theme"]] = day.get(s["theme"], 0) + sec

    stretches = [{"name": n, "count": 0, "seconds": 0} for n, _ in FOCUS]
    for v in vs:
        b = next(i for i, (_, limit) in enumerate(FOCUS) if v["dur"] < limit)
        stretches[b]["count"] += 1
        stretches[b]["seconds"] += v["dur"]

    found = loops(vs)
    by_hour = [0] * 24
    routes = Counter()
    for lp in found:
        by_hour[datetime.fromtimestamp(lp["ts"]).hour] += 1
        cycle = list(dict.fromkeys(lp["places"]))[:4]
        i = cycle.index(min(cycle))  # the same circle started elsewhere is the same loop
        routes[" → ".join(cycle[i:] + cycle[:i])] += 1

    notes = {}
    by_time = sorted(vs, key=lambda v: v["ts"])
    starts = [v["ts"] for v in by_time]
    for p in pings:
        if not start <= p["ts"] < end:
            continue
        n = notes.setdefault(p["app"], {"app": p["app"], "count": 0, "pulled": 0})
        n["count"] += 1
        name = p["app"].lower()

        def match(v):
            return name in f"{v['app']} {v['place']}".lower() or v["app"].lower() in name

        i, j = bisect.bisect_right(starts, p["ts"]), bisect.bisect_right(starts, p["ts"] + 60)
        already = any(v["end"] > p["ts"] and match(v) for v in by_time[max(0, i - 2):i])  # one per device
        if not already and any(match(v) for v in by_time[i:j]):
            n["pulled"] += 1

    mood_rows = {}
    tags = sorted(moods, key=lambda m: m["ts"])
    for i, m in enumerate(tags):  # a tag lasts an hour, or until the next one
        a = max(m["ts"], start)
        b = min(m["ts"] + 3600, tags[i + 1]["ts"] if i + 1 < len(tags) else end, end)
        if b <= a:
            continue
        r = mood_rows.setdefault(m["mood"], {"mood": m["mood"], "tags": 0, "seconds": 0, "loops": 0})
        r["tags"] += 1
        r["seconds"] += sum(x["dur"] for x in clip(segs, a, b))
        r["loops"] += sum(1 for lp in found if a <= lp["ts"] < b)

    one_day = end - start <= 86400 + 3600
    return {
        "start": start, "end": end,
        "totals": {"seconds": sum(s["dur"] for s in segs), "clicks": sum(s["clicks"] for s in segs), "visits": len(vs),
                   "loops": len(found), "longest": max((v["dur"] for v in vs), default=0),
                   "pickups": {d: sum(1 for u in unlocks if u["device"] == d and start <= u["ts"] < end)
                               for d in ("laptop", "phone")}},
        "themes": themes, "theme_order": order,
        "places": table(lambda s: s["place"], 25),
        "titles": table(lambda s: SUFFIX.sub("", s["title"] or "")[:140], 40),
        "timeline": [{"ts": v["ts"], "dur": v["dur"], "theme": v["theme"], "place": v["place"], "device": v["device"]}
                     for v in vs][-3000:] if one_day else None,
        "days": None if one_day else [{"day": k, "themes": days[k]} for k in sorted(days)],
        "heat": heat, "focus": stretches,
        "loops": {"by_hour": by_hour, "routes": [{"route": r, "count": c} for r, c in routes.most_common(8)],
                  "seconds": sum(lp["dur"] for lp in found)},
        "notifications": sorted(notes.values(), key=lambda n: -n["count"])[:15],
        "moods": list(mood_rows.values()),
        "videos": videos(segs, video_rules),
    }


# ----------------------------------------------------------------- Android phone (ActivityWatch sync)
_cache = {}


def _read_sync_db(path):
    """All Android events in one ActivityWatch sync database, read from a private copy."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "sync.db")
        for suffix in ("", "-wal"):
            if os.path.exists(path + suffix):
                shutil.copyfile(path + suffix, copy + suffix)
        con = sqlite3.connect(copy)
        try:
            rows = con.execute("SELECT b.type, e.starttime, e.endtime, e.data FROM events e JOIN buckets b ON b.id=e.bucketrow "
                               "WHERE b.name LIKE 'aw-watcher-android%'").fetchall()
        finally:
            con.close()
    out = []
    for kind, a, b, data in rows:
        try:
            out.append((kind, a / 1e9, b / 1e9, json.loads(data)))
        except (TypeError, ValueError):
            continue
    return out


def phone_events(folder):
    """(events, newest file time). Files are only re-read when they change."""
    events, newest, seen = [], None, set()
    for path in glob.glob(os.path.join(os.path.expanduser(folder), "**", "sync.db"), recursive=True):
        try:
            st = os.stat(path)
            key = (st.st_mtime, st.st_size)
            if _cache.get(path, (None,))[0] != key:
                _cache[path] = (key, _read_sync_db(path))
        except (OSError, sqlite3.Error):
            continue
        for e in _cache[path][1]:
            ident = (e[0], e[1], e[2])
            if ident not in seen:  # the same phone can appear in more than one file
                seen.add(ident)
                events.append(e)
        if _cache[path][1]:
            newest = max(newest or 0, st.st_mtime)
    return events, newest


def phone_segments(events):
    """App sessions, cut up so a web page or video title is attached to the time it was on screen."""
    detail = sorted(((a, b, d, kind) for kind, a, b, d in events
                     if kind in ("web.tab.current", "media.playback") and b > a and d.get("state") != "paused"),
                    key=lambda x: x[0])
    segs, unlocks, first = [], [], 0
    for kind, a, b, d in sorted(events, key=lambda e: e[1]):
        if kind == "os.lockscreen.unlocks":
            unlocks.append({"ts": a, "device": "phone"})
        if kind != "currentwindow" or b <= a:
            continue
        app = d.get("app") or d.get("package") or "Unknown"
        package = d.get("package") or ""

        def piece(x, y, title="", site="", artist=""):
            if y - x >= 1:
                segs.append({"ts": x, "dur": y - x, "app": app, "title": title, "site": site, "artist": artist,
                             "clicks": 0, "device": "phone"})

        while first < len(detail) and detail[first][1] <= a:
            first += 1
        at = a
        for x, y, info, k in detail[first:]:
            if x >= b:
                break
            mine = (info.get("browser") if k == "web.tab.current" else info.get("package")) in (package, app)
            if not mine or y <= at:
                continue
            piece(at, max(at, x))
            host = (urlparse(info.get("url") or "").netloc or (info.get("url") or "").split("/")[0]).removeprefix("www.")
            piece(max(at, x), min(y, b), str(info.get("title") or "")[:300], host if k == "web.tab.current" else "",
                  str(info.get("artist") or "")[:100])
            at = min(y, b)
        piece(at, b)
    return segs, unlocks


def phone_last(events):
    """When the newest thing we know about the phone happened, or None without phone data."""
    return max((e[2] for e in events), default=None)


# ----------------------------------------------------------------- what the Time tab asks for
def period(name, now=None):
    today = datetime.fromtimestamp(now or time.time()).replace(hour=0, minute=0, second=0, microsecond=0)
    back = {"today": 0, "yesterday": 1, "week": 6, "month": 29}[name]
    start = today - timedelta(days=back)
    end = today if name == "yesterday" else today + timedelta(days=1)
    return start.timestamp(), end.timestamp()


def report(con, settings, name="today", device="all"):
    start, end = period(name)
    segs, unlocks, phone_at = [], [], None
    if device in ("all", "laptop"):
        segs += [{"ts": r[0], "dur": r[1], "app": r[2], "title": r[3], "clicks": r[4], "device": "laptop"}
                 for r in con.execute("SELECT ts, dur, app, title, clicks FROM focus WHERE ts>=? AND ts<?",
                                      (start - 86400, end))]
        unlocks += [{"ts": r[0], "device": "laptop"} for r in
                    con.execute("SELECT ts FROM unlocks WHERE ts>=? AND ts<?", (start, end))]
    events, phone_at = phone_events(settings["track_phone_dir"])
    if device in ("all", "phone"):
        p_segs, p_unlocks = phone_segments(events)
        segs += p_segs
        unlocks += p_unlocks
    pings = [{"ts": r[0], "app": r[1]} for r in con.execute("SELECT ts, app FROM pings WHERE ts>=? AND ts<?", (start, end))] \
        if device != "phone" else []
    moods = [{"ts": r[0], "mood": r[1]} for r in con.execute("SELECT ts, mood FROM moods WHERE ts>=? AND ts<?", (start - 3600, end))]
    out = summarize(segs, unlocks, pings, moods, settings["track_themes"], start, end, settings["track_videos"])
    out["phone_seen"] = phone_at
    out["phone_last"] = phone_last(events)
    out["phone_stale"] = bool(events) and time.time() - out["phone_last"] > STALE
    out["pulse_use"] = [{"what": r[0], "count": r[1]} for r in con.execute(
        "SELECT what, COUNT(*) FROM ui_use WHERE ts>=? GROUP BY what ORDER BY 2 DESC LIMIT 25", (start,))]
    mood = con.execute("SELECT ts, mood FROM moods ORDER BY ts DESC LIMIT 1").fetchone()
    out["mood"] = mood[1] if mood and time.time() - mood[0] < 3600 else None
    return out


def add_mood(con, mood):
    con.execute("INSERT INTO moods(ts, mood) VALUES(?,?)", (int(time.time()), mood))
    con.commit()


def note_use(con, what):
    con.execute("INSERT INTO ui_use(ts, what) VALUES(?,?)", (int(time.time()), what[:60]))
    con.commit()


def forget(con):
    """Delete everything the Time tab has recorded on this laptop."""
    for t in ("focus", "moods", "pings", "unlocks", "ui_use"):
        con.execute(f"DELETE FROM {t}")
    con.commit()
    con.execute("VACUUM")
