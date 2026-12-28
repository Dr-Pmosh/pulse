"""Video kinds, the warning when phone data stops, and the nudge out of a loop."""
import sqlite3
import time
import unittest
from unittest import mock

from pulse import checks, store, timeuse, tracker

T = 1_750_000_000  # any fixed moment
RULES = store.DEFAULTS["track_videos"]


def seg(app, title="", dur=60, **more):
    s = {"ts": T, "dur": dur, "app": app, "title": title, "clicks": 0, "device": "laptop", **more}
    s["place"] = timeuse.place(s)
    return s


class Kinds(unittest.TestCase):
    def test_sorted_by_title_and_channel(self):
        out = timeuse.videos([
            seg("firefox", "How to repair a bicycle chain - YouTube — Mozilla Firefox", 300),
            seg("firefox", "(2) YouTube — Mozilla Firefox", 30),
            seg("vlc", "holiday clip.mp4 - VLC media player", 50),
            seg("YouTube", "Evening set", 100, device="phone", artist="Lofi Radio"),
            seg("Xed", "youtube ideas.txt", 500),  # writing about video isn't watching it
        ], RULES)
        self.assertEqual({k["name"]: k["seconds"] for k in out["kinds"]},
                         {"How-to": 300, "Music": 100, "Other": 50, "No title seen": 30})
        self.assertEqual(out["top"][0], {"name": "How to repair a bicycle chain", "kind": "How-to", "seconds": 300})

    def test_phone_video_keeps_its_channel(self):
        events = [("currentwindow", T, T + 100, {"app": "YouTube", "package": "com.google.android.youtube"}),
                  ("media.playback", T, T + 100, {"package": "com.google.android.youtube", "title": "Set 4", "artist": "Music Hall"})]
        segs, _ = timeuse.phone_segments(events)
        self.assertEqual(segs[0]["artist"], "Music Hall")


class PhoneWarning(unittest.TestCase):
    def check(self, events):
        with mock.patch.object(timeuse, "phone_events", return_value=(events, None)):
            return checks.check_phone(None, {"track_phone_dir": "unused"})

    def test_quiet_without_a_phone(self):
        self.assertEqual(self.check([]), [])

    def test_warns_only_when_old(self):
        now = time.time()
        self.assertEqual(self.check([("currentwindow", now - 100, now - 50, {})])[0]["level"], "ok")
        self.assertEqual(self.check([("currentwindow", now - 90000, now - 86400, {})])[0]["level"], "warn")


class Nudge(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.con.executescript(store.SCHEMA)

    def hop(self, start, apps, each=10):
        for i, app in enumerate(apps):
            self.con.execute("INSERT INTO focus(ts, dur, app, title, clicks) VALUES(?,?,?,'',0)", (start + i * each, each, app))
        return start + len(apps) * each

    def test_once_while_going_round_then_quiet(self):
        now = self.hop(T, ["steam", "thunderbird", "xed", "steam", "thunderbird", "xed"])
        nudger = tracker.Nudger()
        self.assertIn("Steam \u2192 Thunderbird \u2192 Xed", nudger.message(self.con, now))
        self.assertIsNone(nudger.message(self.con, now + 2))

    def test_not_once_you_have_settled(self):
        now = self.hop(T, ["steam", "thunderbird", "steam", "thunderbird", "steam"])
        self.assertIsNone(tracker.Nudger().message(self.con, now + 40))

    def test_not_for_ordinary_switching(self):
        now = self.hop(T, ["steam", "thunderbird", "steam"])
        self.assertIsNone(tracker.Nudger().message(self.con, now))


if __name__ == "__main__":
    unittest.main()
