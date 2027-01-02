"""A full drive: Pulse must still open, and the helper must dig the computer out. Nothing real is touched."""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from pulse import collector, store
from test_fixer import load_helper

GB = 10 ** 9


class Guard(unittest.TestCase):
    def setUp(self):
        self.h = h = load_helper()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = lambda n: os.path.join(self.tmp.name, n)
        h.RESERVE, h.RESERVE_SIZE = p("reserve"), 4096
        h.SNAP_DIR, h.SNAP_INDEX, h.WATCH_LOG = p("snaps"), p("snaps.json"), p("watch.log")
        h.TS_CONF, h.TS_DIR, h.TS_APPS = p("timeshift.json"), p("timeshift"), p("flatpak")
        self.free, self.calls, self.blocks_help = 50 * GB, [], True
        h.free_bytes = lambda: self.free
        h.a_free_space = lambda _: (self.calls.append("tidy"), (True, ""))[1]
        h.release_reserved_blocks = self.blocks
        real = h.reserve_release

        def release():
            n = real()
            if n:
                self.calls.append("reserve")
                self.free += GB // 2
            return n
        h.reserve_release = release

    def blocks(self):
        self.calls.append("blocks")
        if self.blocks_help:
            self.free += 14 * GB
        return self.blocks_help

    def log(self):
        try:
            return [json.loads(l)["event"] for l in open(self.h.WATCH_LOG)]
        except OSError:
            return []

    def test_roomy_sets_space_aside(self):
        self.h.disk_guard({}, 1000)
        self.assertEqual(os.path.getsize(self.h.RESERVE), 4096)
        self.assertEqual((self.calls, self.log()), ([], []))

    def test_full_gives_it_back_first(self):
        st = {}
        self.h.disk_guard(st, 1000)
        self.free = 0
        self.h.disk_guard(st, 1120)
        self.assertEqual(self.calls, ["reserve", "tidy", "blocks"])
        self.assertFalse(os.path.exists(self.h.RESERVE))
        self.assertEqual(self.log(), ["repaired"])

    def test_still_full_does_not_hammer(self):
        st, self.blocks_help = {}, False
        self.free = 0
        for t in (1000, 1120, 1240):
            self.h.disk_guard(st, t)
        self.assertEqual(self.calls, ["tidy", "blocks"])
        self.assertEqual(self.log(), ["failed"])
        self.h.disk_guard(st, 3000)
        self.assertEqual(len(self.log()), 2)

    def test_low_warns_once_and_keeps_the_reserve(self):
        st = {}
        self.h.disk_guard(st, 1000)
        self.free = 5 * GB
        self.h.disk_guard(st, 1120)
        self.h.disk_guard(st, 1240)
        self.assertEqual((self.calls, self.log()), (["tidy"], ["problem"]))
        self.assertTrue(os.path.exists(self.h.RESERVE))

    def timeshift(self, names, exclude=("/root/**",)):
        for n in names:
            os.makedirs(os.path.join(self.h.TS_DIR, n))
        os.makedirs(self.h.TS_APPS, exist_ok=True)
        with open(self.h.TS_CONF, "w") as f:
            json.dump({"schedule_daily": "true", "exclude": list(exclude)}, f)

    def test_timeshift_slim_keeps_other_settings_and_can_be_undone(self):
        self.timeshift(["2026-01-01_10-00-00"])
        with mock.patch.object(self.h, "readf", lambda *a: ""):
            self.assertTrue(self.h.a_timeshift_slim("")[0])
            self.assertEqual(self.h.ts_bulky(), [])
        cfg = json.load(open(self.h.TS_CONF))
        self.assertEqual(cfg["exclude"], ["/root/**", self.h.TS_APPS + "/**"])
        self.assertEqual(cfg["schedule_daily"], "true")
        with mock.patch.object(self.h, "run", lambda *a, **k: (True, "")):
            self.h.a_undo(json.load(open(self.h.SNAP_INDEX))[0]["id"])
        self.assertEqual(json.load(open(self.h.TS_CONF))["exclude"], ["/root/**"])

    def test_last_snapshot_is_never_deleted(self):
        self.timeshift(["2026-01-01_10-00-00"])
        with mock.patch.object(self.h, "run") as run:
            self.assertFalse(self.h.a_timeshift_drop_oldest("")[0])
        run.assert_not_called()

    def test_only_the_oldest_snapshot_is_deleted(self):
        self.timeshift(["2026-02-01_10-00-00", "2026-01-01_10-00-00"])

        def run(cmd, timeout=0):
            self.assertEqual(cmd[:4], ["timeshift", "--delete", "--snapshot", "2026-01-01_10-00-00"])
            os.rmdir(os.path.join(self.h.TS_DIR, cmd[3]))
            return True, ""
        with mock.patch.object(self.h, "run", run), mock.patch.object(self.h, "have", lambda c: True), \
                mock.patch.object(self.h, "out_of", lambda *a, **k: (1, "")):
            self.assertTrue(self.h.a_timeshift_drop_oldest("")[0])
        self.assertEqual(self.h.ts_snapshots(), ["2026-02-01_10-00-00"])

    def test_guard_never_touches_snapshots(self):
        self.timeshift(["2026-01-01_10-00-00", "2026-02-01_10-00-00"])
        self.free, self.blocks_help = 0, False
        self.h.disk_guard({}, 1000)
        self.assertEqual(len(self.h.ts_snapshots()), 2)


class Lite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target, value in ((store, {"DATA_DIR": self.tmp.name, "DB_PATH": os.path.join(self.tmp.name, "pulse.db")}),):
            for k, v in value.items():
                p = mock.patch.object(target, k, v)
                p.start()
                self.addCleanup(p.stop)
        run = os.path.join(self.tmp.name, "run")
        os.mkdir(run)
        p = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run})
        p.start()
        self.addCleanup(p.stop)

    def test_opens_from_memory_with_the_old_data(self):
        con = store.connect()
        store.kv_set(con, "hello", 5)
        con.close()
        real = store._open

        def broken(path):
            if path == store.DB_PATH:
                raise sqlite3.OperationalError("disk I/O error")
            return real(path)
        with mock.patch.object(store, "_open", broken), mock.patch.object(store, "drive_full", lambda e=None: True):
            con = store.connect()
        self.assertTrue(con.lite)
        self.assertEqual(store.kv_get(con, "hello"), 5)
        con.close()

    def test_other_errors_are_not_hidden(self):
        with mock.patch.object(store, "_open", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.OperationalError):
                store.connect()

    def test_warning_is_rare_unless_it_gets_worse(self):
        with mock.patch.object(collector, "_warned", [0, 0]):
            self.assertIsNone(collector.space_warning(50 * GB, 100_000))
            self.assertIn("8.0 GB", collector.space_warning(8 * GB, 100_000)[0])
            self.assertIsNone(collector.space_warning(7 * GB, 100_060))
            self.assertIsNotNone(collector.space_warning(3 * GB, 100_120))
            self.assertIsNone(collector.space_warning(None, 100_180))


if __name__ == "__main__":
    unittest.main()
