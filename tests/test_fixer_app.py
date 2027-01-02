"""Tests for the Pulse side of the Laptop Fixer: problem solver, rescue kit, fix history/alerts, phone page.
Nothing real is touched: Home Assistant, Tailscale and the helper are replaced with fakes."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ["PULSE_DATA"] = os.path.join(TMP, "data")
os.environ["PULSE_CONFIG"] = os.path.join(TMP, "config")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pulse import fixer, homeserver, phone, store  # noqa: E402
from test_fixer import World, load_helper  # noqa: E402


def item(id, area, level, title, fix=None):
    return {"id": id, "area": area, "level": level, "title": title, "detail": "", "fix": fix, "fix_label": None, "explain": ""}


HEALTHY = {"ts": 1, "host": "computer", "verdict": "Everything looks fine", "level": "ok", "facts": {"ladder": [
    {"step": "Router answers", "state": "ok"}]}, "items": [item("internet", "Internet", "ok", "Internet connection works"),
                                                           item("dns", "Internet", "ok", "Website names work (DNS)")]}


class HelperExtras(unittest.TestCase):
    def setUp(self):
        self.h = load_helper()
        self.tmp = tempfile.mkdtemp()

    def test_hotel_wifi_login_is_recognised(self):
        World(self.h, self.tmp, internet=False)
        self.h.portal_state = lambda: "portal"
        items, facts = self.h.diag_network()
        bad = [i for i in items if i["level"] == "bad"]
        self.assertEqual(bad[0]["id"], "portal")
        self.assertEqual(bad[0]["fix"], "open_login")

    def test_ladder_points_at_the_broken_step(self):
        World(self.h, self.tmp, dns=False)
        _, facts = self.h.diag_network()
        states = {l["step"]: l["state"] for l in facts["ladder"]}
        self.assertEqual(states["Router answers"], "ok")
        self.assertEqual(states["Internet reachable"], "ok")
        self.assertEqual(states["Website names work (DNS)"], "bad")

    def test_ladder_skips_steps_after_a_failure(self):
        World(self.h, self.tmp, router=False, internet=False)
        _, facts = self.h.diag_network()
        states = {l["step"]: l["state"] for l in facts["ladder"]}
        self.assertEqual(states["Router answers"], "bad")
        self.assertEqual(states["Website names work (DNS)"], "skip")

    def test_watchdog_writes_status_for_phone_and_server(self):
        World(self.h, self.tmp, dns=False)
        self.h.ACTIONS["fix_dns"] = lambda _: (True, "Fixed")
        self.h.a_watchdog("")
        st = json.load(open(self.h.WATCH_STATE))
        self.assertTrue(st["last"]["ok"])


class SolverTests(unittest.TestCase):
    def test_internet_symptom_from_words(self):
        self.assertEqual(fixer.match_symptoms("websites won't open since the vpn")[0], "internet")
        self.assertEqual(fixer.match_symptoms("youtube keeps buffering, so slow")[0], "slownet")

    def test_one_website_down_is_not_your_fault(self):
        with mock.patch.object(fixer, "diagnose", return_value=HEALTHY), \
                mock.patch.object(fixer, "site_check", return_value={"site": "example.org", "found": True, "answers": False}), \
                mock.patch.object(fixer.network, "wifi", return_value={"signal": 80, "band": "5 GHz", "rate": "400 Mbit/s"}):
            r = fixer.solve("", "example.org won't open")
        self.assertIn("It's that website, not you", r["verdict"])
        self.assertEqual(r["extra"]["ladder"], HEALTHY["facts"]["ladder"])

    def test_weak_wifi_flagged_for_slow_internet(self):
        con = store.connect()
        with mock.patch.object(fixer, "diagnose", return_value=HEALTHY), \
                mock.patch.object(fixer.network, "wifi", return_value={"signal": 22, "band": "2.4 GHz", "rate": "54"}):
            r = fixer.solve("slownet", "", con)
        self.assertIn("Weak Wi-Fi", r["verdict"])
        self.assertIn("speed", r["extra"])


class GitHubButton(unittest.TestCase):
    def test_opens_only_the_pulse_page(self):
        from pulse import app
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "DB_PATH", os.path.join(tmp, "p.db")), \
                mock.patch.object(app.subprocess, "Popen") as popen, mock.patch.object(app, "refresh_checks"):
            con = store.connect()
            res = app.run_fixes(con, ["open:github", "open:https://example.com"])
            con.close()
        self.assertEqual([r["ok"] for r in res], [True, False])
        popen.assert_called_once()
        self.assertEqual(popen.call_args[0][0], ["xdg-open", "https://github.com/Dr-Pmosh/pulse"])


class KitTests(unittest.TestCase):
    def test_kit_is_complete_and_only_goes_to_listed_drives(self):
        src = tempfile.mkdtemp()
        os.makedirs(os.path.join(src, "helper"))
        open(os.path.join(src, "helper", "pulse-helper"), "w").write("x")
        usb = tempfile.mkdtemp()
        with mock.patch.object(fixer, "KIT_SRC", src), \
                mock.patch.object(fixer, "kit_targets", return_value=[{"path": usb, "name": "USB"}]):
            with self.assertRaises(ValueError):
                fixer.make_kit("/etc")
            r = fixer.make_kit(usb)
        root = os.path.join(usb, "Pulse rescue kit")
        self.assertTrue(r["ok"])
        for f in ("README - start here.txt", "Rescue this laptop.sh", "Check this laptop.sh", "Install Pulse.sh",
                  "pulse/helper/pulse-helper"):
            self.assertTrue(os.path.exists(os.path.join(root, f)), f)


class HistoryTests(unittest.TestCase):
    def test_events_go_to_logbook_and_alerts_and_retry_when_offline(self):
        con = store.connect()
        log = os.path.join(TMP, "watch.log")
        with open(log, "w") as f:
            f.write(json.dumps({"ts": 2000000000, "event": "repaired", "detail": "DNS fixed"}) + "\n")
        calls = []
        offline = {"on": True}

        def fake_ha(method, path, body=None, **kw):
            if offline["on"]:
                raise homeserver.HAError("Can't reach the server")
            calls.append((path, body))
        store.kv_set(con, "fix_sent_ts", 1999999999)
        with mock.patch.object(fixer, "WATCH_LOG", log), mock.patch.object(fixer, "WATCH_STATE", os.path.join(TMP, "none")), \
                mock.patch.object(homeserver, "status", return_value={"has_token": True}), \
                mock.patch.object(homeserver, "ha", side_effect=fake_ha):
            fixer.forward(con, store.load_settings())
            self.assertEqual(calls, [])  # server unreachable: nothing lost
            offline["on"] = False
            fixer.forward(con, store.load_settings())
            fixer.forward(con, store.load_settings())  # no duplicates
        paths = [c[0] for c in calls]
        self.assertEqual(paths, ["/api/services/logbook/log", "/api/services/notify/notify"])
        self.assertIn("DNS fixed", calls[0][1]["message"])

    def test_bad_alert_service_is_ignored(self):
        con = store.connect()
        log = os.path.join(TMP, "watch2.log")
        with open(log, "w") as f:
            f.write(json.dumps({"ts": 2100000000, "event": "failed", "detail": "x"}) + "\n")
        calls = []
        s = dict(store.load_settings(), alert_service="homeassistant.restart")
        store.kv_set(con, "fix_sent_ts", 2099999999)
        with mock.patch.object(fixer, "WATCH_LOG", log), mock.patch.object(fixer, "WATCH_STATE", os.path.join(TMP, "none")), \
                mock.patch.object(homeserver, "status", return_value={"has_token": True}), \
                mock.patch.object(homeserver, "ha", side_effect=lambda m, p, b=None, **k: calls.append(p)):
            fixer.forward(con, s)
        self.assertEqual(calls, ["/api/services/logbook/log"])


class PhoneTests(unittest.TestCase):
    def test_only_my_tailscale_account_gets_in(self):
        def ts(args, timeout=8):
            if args[0] == "whois":
                return json.dumps({"UserProfile": {"LoginName": "me@example.com" if args[2] == "100.64.0.2" else "other@x.com"}})
            return ""
        with mock.patch.object(phone, "_ts", side_effect=ts):
            self.assertTrue(phone.caller_is_owner("100.64.0.2", "me@example.com"))
            self.assertFalse(phone.caller_is_owner("100.64.0.9", "me@example.com"))
            self.assertFalse(phone.caller_is_owner("100.64.0.2", None))


if __name__ == "__main__":
    unittest.main()
