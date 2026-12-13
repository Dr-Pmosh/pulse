"""Tests for the Laptop Fixer in the admin helper. Run:  python3 -m unittest discover -s tests

Nothing here touches the real system: every probe and command is replaced with a fake.
"""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load_helper():
    path = os.path.join(HERE, "..", "helper", "pulse-helper")
    loader = importlib.machinery.SourceFileLoader("pulse_helper", path)
    spec = importlib.util.spec_from_loader("pulse_helper", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class World:
    """A pretend laptop: set what works and what doesn't."""

    def __init__(self, h, tmp, **kw):
        self.h, self.tmp = h, tmp
        self.nm = kw.get("nm", True)
        self.route = kw.get("route", ("wlp3s0", "192.168.1.1"))
        self.router = kw.get("router", True)
        self.internet = kw.get("internet", True)
        self.dns = kw.get("dns", True)
        self.rfkill = kw.get("rfkill", [{"type": "wlan", "soft": "unblocked", "hard": "unblocked"}])
        self.tailscale = kw.get("tailscale")  # None = not installed
        self.ran = []
        self.resolv = os.path.join(tmp, "resolv.conf")
        self.stub = os.path.join(tmp, "stub-resolv.conf")
        with open(self.stub, "w") as f:
            f.write("nameserver 127.0.0.53\n")
        with open(self.resolv, "w") as f:
            f.write(kw.get("resolv_text", "nameserver 127.0.0.53\n"))
        self._apply()

    def _apply(self):
        h, w = self.h, self
        h.RESOLV, h.STUB = self.resolv, self.stub
        h.SNAP_DIR = os.path.join(self.tmp, "snaps")
        h.SNAP_INDEX = os.path.join(self.tmp, "snaps.json")
        h.WATCH_LOG = os.path.join(self.tmp, "watch.log")
        h.WATCH_STATE = os.path.join(self.tmp, "watch-state.json")
        h.unit_active = lambda u: w.nm if u == "NetworkManager" else True
        h.unit_exists = lambda u: True
        h.default_route = lambda: w.route if w.route else (None, None)
        h.ping_ok = lambda ip: w.router
        h.tcp_ok = lambda ip, port=443, timeout=2.5: w.router if ip == "192.168.1.1" else w.internet
        h.system_resolves = lambda name=None, timeout=5: w.dns
        h.dns_query = lambda server, name=None, timeout=2: w.internet
        h.wait_for = lambda check, seconds: check()
        h.tailscale_state = lambda: w.tailscale
        h.have = lambda cmd: cmd in ("rfkill", "nmcli", "resolvectl") or (cmd == "tailscale" and w.tailscale is not None)
        h._resolved_usable = lambda: True

        def out_of(cmd, timeout=10):
            if cmd[:2] == ["rfkill", "-J"]:
                return 0, json.dumps({"rfkilldevices": w.rfkill})
            if cmd[:2] == ["systemctl", "--failed"]:
                return 0, ""
            if cmd[0] == "pgrep":
                return 1, ""
            return 0, ""
        h.out_of = out_of

        def run(cmd, timeout=600):
            w.ran.append(cmd)
            if cmd[:3] == ["systemctl", "restart", "NetworkManager"]:
                w.nm = True
            if cmd[:2] == ["rfkill", "unblock"]:
                w.rfkill = [dict(d, soft="unblocked") for d in w.rfkill]
            if cmd[:3] == ["tailscale", "set", "--accept-dns=false"]:
                w.tailscale_dns_off = True
            return True, ""
        h.run = run


class DiagnoseTests(unittest.TestCase):
    def setUp(self):
        self.h = load_helper()
        self.tmp = tempfile.mkdtemp()

    def net(self, **kw):
        World(self.h, self.tmp, **kw)
        items, facts = self.h.diag_network()
        bad = [i for i in items if i["level"] == "bad"]
        return bad, items, facts

    def test_all_good(self):
        bad, items, _ = self.net()
        self.assertEqual(bad, [])
        self.assertTrue(any(i["id"] == "dns" and i["level"] == "ok" for i in items))

    def test_the_vpn_dns_incident(self):
        # Tailscale put 100.100.100.100 in resolv.conf and then went away: internet works, names don't.
        bad, _, _ = self.net(dns=False, resolv_text="nameserver 100.100.100.100\nsearch tail1234.ts.net\n",
                             tailscale={"state": "Stopped", "peers": []})
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["fix"], "fix_vpn_dns")
        self.assertIn("Tailscale", bad[0]["detail"])

    def test_plain_dns_broken(self):
        bad, _, _ = self.net(dns=False)
        self.assertEqual(bad[0]["fix"], "fix_dns")

    def test_wifi_flight_mode(self):
        bad, _, _ = self.net(route=None, rfkill=[{"type": "wlan", "soft": "blocked", "hard": "unblocked"}])
        self.assertEqual(bad[0]["fix"], "wifi_on")

    def test_wifi_hardware_switch_has_no_software_fix(self):
        bad, _, _ = self.net(route=None, rfkill=[{"type": "wlan", "soft": "unblocked", "hard": "blocked"}])
        self.assertIsNone(bad[0]["fix"])

    def test_network_service_stopped(self):
        bad, _, _ = self.net(nm=False, route=None)
        self.assertEqual(bad[0]["fix"], "restart_network")

    def test_not_connected(self):
        bad, _, _ = self.net(route=None)
        self.assertEqual(bad[0]["id"], "net-link")

    def test_router_dead(self):
        bad, _, _ = self.net(router=False, internet=False)
        self.assertEqual(bad[0]["id"], "router")

    def test_provider_down_is_not_blamed_on_laptop(self):
        bad, _, _ = self.net(internet=False)
        self.assertEqual(bad[0]["id"], "internet")
        self.assertIsNone(bad[0]["fix"])


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.h = load_helper()
        self.tmp = tempfile.mkdtemp()

    def test_fix_dns_backs_up_then_restores_standard_setup_and_undo_puts_it_back(self):
        w = World(self.h, self.tmp, dns=False, resolv_text="nameserver 100.100.100.100\n")
        orig = open(w.resolv).read()

        def resolves_after_fix(name=None, timeout=5):
            return os.path.islink(w.resolv)
        self.h.system_resolves = resolves_after_fix
        ok, msg = self.h.a_fix_dns("")
        self.assertTrue(ok, msg)
        self.assertTrue(os.path.islink(w.resolv))
        idx = json.load(open(self.h.SNAP_INDEX))
        self.assertEqual(len(idx), 1)
        self.assertEqual(idx[0]["files"], [w.resolv])
        # snapshot folder is private
        self.assertEqual(os.stat(self.h.SNAP_DIR).st_mode & 0o777, 0o700)
        ok, msg = self.h.a_undo(idx[0]["id"])
        self.assertTrue(ok, msg)
        self.assertFalse(os.path.islink(w.resolv))
        self.assertEqual(open(w.resolv).read(), orig)
        idx = json.load(open(self.h.SNAP_INDEX))
        self.assertTrue(idx[0]["undone"])
        self.assertEqual(len(idx), 2)  # undo made its own backup, so undo can be undone

    def test_fix_dns_emergency_fallback(self):
        w = World(self.h, self.tmp, dns=False)
        calls = {"n": 0}

        def resolves(name=None, timeout=5):  # standard setup doesn't help; emergency file does
            return "Pulse Laptop Fixer" in open(w.resolv).read() if not os.path.islink(w.resolv) else False
        self.h.system_resolves = resolves
        ok, msg = self.h.a_fix_dns("")
        self.assertTrue(ok, msg)
        self.assertIn("nameserver 192.168.1.1", open(w.resolv).read())
        self.assertIn("emergency", msg)

    def test_vpn_fix_turns_off_tailscale_dns_and_records_undo(self):
        w = World(self.h, self.tmp, dns=False, resolv_text="nameserver 100.100.100.100\n",
                  tailscale={"state": "Stopped", "peers": []})
        self.h.system_resolves = lambda name=None, timeout=5: os.path.islink(w.resolv)
        ok, msg = self.h.a_fix_vpn_dns("")
        self.assertTrue(ok, msg)
        self.assertIn(["tailscale", "set", "--accept-dns=false"], w.ran)
        idx = json.load(open(self.h.SNAP_INDEX))
        first = idx[0]["id"]
        m = json.load(open(os.path.join(self.h.SNAP_DIR, first, "manifest.json")))
        self.assertEqual(m["undo"], [["tailscale", "set", "--accept-dns=true"]])
        w.ran.clear()
        self.h.a_undo(first)
        self.assertIn(["tailscale", "set", "--accept-dns=true"], w.ran)

    def test_undo_rejects_bad_ids(self):
        World(self.h, self.tmp)
        self.assertFalse(self.h.a_undo("../../etc")[0])
        self.assertFalse(self.h.a_undo("")[0])

    def test_restart_unit_only_failed_and_valid_names(self):
        World(self.h, self.tmp)
        self.assertFalse(self.h.a_restart_unit("foo; rm -rf /")[0])
        self.assertFalse(self.h.a_restart_unit("cups.service")[0])  # not failed

    def test_auto_fix_walks_the_ladder(self):
        w = World(self.h, self.tmp, nm=False, route=None)

        def restart(_):
            w.nm, w.route = True, ("wlp3s0", "192.168.1.1")
            return True, "Network restarted and connected"
        self.h.ACTIONS["restart_network"] = restart
        d, done = self.h.auto_fix(log=lambda *a: None)
        self.assertEqual([x["action"] for x in done], ["restart_network"])
        self.assertNotEqual(d["level"], "bad")

    def test_watchdog_repairs_at_most_three_times_an_hour(self):
        w = World(self.h, self.tmp, dns=False)
        n = {"fix": 0}

        def fix(_):
            n["fix"] += 1
            return False, "still broken"
        self.h.ACTIONS["fix_dns"] = fix
        for _ in range(6):
            self.h.a_watchdog("")
        self.assertEqual(n["fix"], 3)
        log = open(self.h.WATCH_LOG).read()
        self.assertIn("paused", log)

    def test_json_mode_refuses_root_actions_without_root(self):
        self.assertIn("diagnose", self.h.NO_ROOT_NEEDED)
        self.assertNotIn("fix_dns", self.h.NO_ROOT_NEEDED)


if __name__ == "__main__":
    unittest.main()
