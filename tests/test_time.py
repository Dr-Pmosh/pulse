import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pulse import store, timeuse, tracker  # noqa: E402

T = 1_750_000_000  # any fixed moment


def seg(ts, dur, app, title="", clicks=0, device="laptop"):
    return {"ts": ts, "dur": dur, "app": app, "title": title, "clicks": clicks, "device": device}


class Memory(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.executescript(store.SCHEMA)

    def rows(self):
        return self.con.execute("SELECT app, title, dur, clicks FROM focus ORDER BY ts").fetchall()


class Recorder(Memory):
    def test_one_row_per_window_with_clicks(self):
        r = tracker.Recorder(self.con)
        r.tick(T, ("firefox", "(3) Inbox"), clicks=1)
        r.tick(T + 10, ("firefox", "(4) Inbox"), clicks=2)   # only the unread count changed
        r.tick(T + 12, ("xed", "notes"))
        r.close(T + 20)
        self.assertEqual(self.rows(), [("firefox", "Inbox", 12, 3), ("xed", "notes", 8, 0)])

    def test_time_away_is_not_counted(self):
        r = tracker.Recorder(self.con)
        r.tick(T, ("xed", "a"))
        for t in range(1, 201):
            r.tick(T + t, ("xed", "a"), idle=max(0, t - 50))
        self.assertEqual(self.rows()[0][2], 50)
        r.tick(T + 201, ("xed", "a"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM unlocks").fetchone()[0], 2)

    def test_watching_a_video_is_not_away_and_sleep_is_cut(self):
        r = tracker.Recorder(self.con)
        for t in range(0, 301, 10):
            r.tick(T + t, ("vlc", "film"), idle=t, watching=True)
        r.tick(T + 4000, ("vlc", "film"))  # the laptop slept
        self.assertEqual(self.rows()[0][2], 300)

    def test_never_recorded(self):
        r = tracker.Recorder(self.con)
        r.tick(T, ("KeePassXC", "vault"), ignore="keepassxc")
        r.tick(T + 5, ("firefox", "x — Mozilla Firefox Private Browsing"))
        self.assertEqual(self.rows(), [])

    def test_notifications_keep_only_the_app_name(self):
        lines = ["method call time=1 member=Notify\n", '   string "Telegram"\n', "   uint32 0\n", '   string "icon"\n',
                 '   string "secret message"\n', "signal time=2 member=Other\n", '   string "no"\n']
        self.assertEqual(list(tracker.notification_apps(lines)), ["Telegram"])

    def test_player_must_match_the_window(self):
        self.assertTrue(tracker.same_program("firefox", "Firefox"))
        self.assertTrue(tracker.same_program("chromium", "Google-chrome"))
        self.assertFalse(tracker.same_program("rhythmbox", "firefox"))


class Analysis(unittest.TestCase):
    def test_place_and_theme(self):
        rl = timeuse.rules(store.DEFAULTS["track_themes"])
        s = seg(T, 5, "firefox", "How to fix a tap - YouTube — Mozilla Firefox")
        s["place"] = timeuse.place(s)
        self.assertEqual((s["place"], timeuse.theme_of(s, rl)), ("YouTube", "Video"))
        s = seg(T, 5, "org.gnome.Terminal", "~")
        s["place"] = timeuse.place(s)
        self.assertEqual((s["place"], timeuse.theme_of(s, rl)), ("Terminal", "Work & making"))

    def cycle(self):
        apps = ["thunderbird", "whatsapp", "steam"] * 2
        return [seg(T + i * 10, 10, a, clicks=1) for i, a in enumerate(apps)] + [seg(T + 60, 600, "xed", "essay")]

    def test_loop_visits_and_totals(self):
        out = timeuse.summarize(self.cycle(), [], [], [{"ts": T, "mood": "bored"}], "", T - 100, T + 3600)
        t = out["totals"]
        self.assertEqual((t["seconds"], t["clicks"], t["visits"], t["loops"], t["longest"]), (660, 6, 7, 1, 600))
        self.assertEqual(out["loops"]["routes"], [{"route": "Steam → Thunderbird → Whatsapp", "count": 1}])
        self.assertEqual(out["moods"][0]["loops"], 1)
        self.assertEqual(next(p for p in out["places"] if p["name"] == "Steam")["visits"], 2)
        self.assertAlmostEqual(sum(map(sum, out["heat"])), 660)

    def test_long_reading_is_not_a_loop(self):
        segs = [seg(T + i * 100, 100, a) for i, a in enumerate(["a", "b"] * 4)]
        self.assertEqual(timeuse.summarize(segs, [], [], [], "", T, T + 3600)["totals"]["loops"], 0)

    def test_notification_that_pulled_you_in(self):
        segs = [seg(T, 100, "xed"), seg(T + 100, 20, "telegram-desktop")]
        pings = [{"ts": T + 90, "app": "Telegram"}, {"ts": T + 105, "app": "Telegram"}]
        out = timeuse.summarize(segs, [], pings, [], "", T, T + 3600)
        self.assertEqual(out["notifications"], [{"app": "Telegram", "count": 2, "pulled": 1}])


def phone_db(path):
    """The layout ActivityWatch writes (aw-datastore): times are in nanoseconds."""
    os.makedirs(os.path.dirname(path))
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE buckets(id INTEGER PRIMARY KEY, name TEXT, type TEXT);"
                      "CREATE TABLE events(id INTEGER PRIMARY KEY, bucketrow INTEGER, starttime INTEGER, endtime INTEGER, data TEXT)")
    buckets = [("aw-watcher-android", "currentwindow"), ("aw-watcher-android-unlock", "os.lockscreen.unlocks"),
               ("aw-watcher-android-media", "media.playback"), ("aw-watcher-window_pc", "currentwindow")]
    con.executemany("INSERT INTO buckets(name, type) VALUES(?,?)", buckets)

    def add(bucket, start, dur, **data):
        con.execute("INSERT INTO events(bucketrow, starttime, endtime, data) VALUES(?,?,?,?)",
                    (bucket, int(start * 1e9), int((start + dur) * 1e9), json.dumps(data)))

    add(1, T, 100, app="YouTube", package="com.google.android.youtube")
    add(2, T, 0)
    add(3, T + 20, 50, app="YouTube", package="com.google.android.youtube", title="Cat video", state="playing")
    add(4, T, 999, app="not-the-phone")
    con.commit()
    con.close()


class Phone(unittest.TestCase):
    def test_reads_the_sync_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            phone_db(os.path.join(tmp, "phone", "abc", "sync.db"))
            events, seen = timeuse.phone_events(tmp)
            segs, unlocks = timeuse.phone_segments(events)
        self.assertIsNotNone(seen)
        self.assertEqual([(s["title"], round(s["dur"])) for s in segs], [("", 20), ("Cat video", 50), ("", 30)])
        self.assertEqual(len(unlocks), 1)
        out = timeuse.summarize(segs, unlocks, [], [], store.DEFAULTS["track_themes"], T - 10, T + 200)
        self.assertEqual((out["totals"]["visits"], out["totals"]["pickups"]["phone"], out["themes"][0]["name"]), (1, 1, "Video"))

    def test_no_folder(self):
        self.assertEqual(timeuse.phone_events("/nonexistent"), ([], None))


class Report(Memory):
    def test_report_and_forget(self):
        timeuse.add_mood(self.con, "bored")
        timeuse.note_use(self.con, "Tab: Time")
        settings = {**store.DEFAULTS, "track_phone_dir": "/nonexistent"}
        out = timeuse.report(self.con, settings, "week")
        self.assertEqual((out["mood"], out["pulse_use"]), ("bored", [{"what": "Tab: Time", "count": 1}]))
        self.con.commit()
        timeuse.forget(self.con)
        self.assertIsNone(timeuse.report(self.con, settings)["mood"])

    def test_tracking_is_off_until_asked(self):
        self.assertFalse(store.DEFAULTS["track_on"])


if __name__ == "__main__":
    unittest.main()
