"""The health report shouldn't claim more than Pulse knows."""
import json
import sqlite3
import unittest
from unittest import mock

from pulse import checks

SS = '''tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*
tcp LISTEN 0 128 [::ffff:127.0.0.1]:40001 *:*
tcp LISTEN 0 128 127.0.0.1:40002 0.0.0.0:*
tcp LISTEN 0 128 [::1]:40003 [::]:*
udp UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:*
tcp LISTEN 0 128 *:40004 *:* users:(("Example App",pid=10,fd=5))
udp UNCONN 0 0 0.0.0.0:6771 0.0.0.0:* users:(("Example App",pid=10,fd=6),("helper",pid=11,fd=6))
tcp LISTEN 0 128 [::ffff:192.168.1.5]:40005 *:*
'''


class Ports(unittest.TestCase):
    def test_only_reachable_ports_with_program_names(self):
        self.assertEqual(checks.listening_ports(SS), {
            "tcp 22": set(), "tcp 40004": {"Example App"}, "udp 6771": {"Example App", "helper"}, "tcp 40005": set()})

    def test_finding_names_programs(self):
        with mock.patch.object(checks, "sh", lambda cmd, **k: (0, SS if cmd[0] == "ss" else "", "")):
            f = next(i for i in checks.check_security(None, {}) if i["id"] == "ports")
        self.assertTrue(f["title"].startswith("4 unknown"))
        self.assertIn("Example App (tcp 40004)", f["detail"])
        self.assertIn("can't see the name: tcp 22, tcp 40005", f["detail"])


class Firmware(unittest.TestCase):
    def finding(self, flags):
        def sh(cmd, **k):
            if "get-devices" in cmd:
                return 0, json.dumps({"Devices": [{"Name": "System Firmware", "Flags": flags},
                                                  {"Name": "Example SSD", "Flags": ["supported"]}]}), ""
            return 0, '{"Devices": []}' if "get-updates" in cmd else "", ""
        with mock.patch.object(checks, "sh", sh), \
             mock.patch.object(checks, "have", lambda c: c == "fwupdmgr"), \
             mock.patch.object(checks.sensors, "dmi", lambda f: "01/02/2023"):
            return next(i for i in checks.check_updates(None, {}) if i["id"] == "firmware")

    def test_bios_in_the_firmware_service(self):
        self.assertEqual(self.finding(["updatable", "supported"])["title"], "Firmware is up to date")

    def test_bios_not_in_the_firmware_service(self):
        f = self.finding(["updatable"])
        self.assertIn("can't be checked", f["title"])
        self.assertIn("01/02/2023", f["detail"])


class Speed(unittest.TestCase):
    def finding(self, newest_first):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.execute("CREATE TABLE speedtests (ts, down_mbps, up_mbps, ping_ms, error)")
        for i, v in enumerate(newest_first):
            con.execute("INSERT INTO speedtests VALUES (?,?,40,10,NULL)", (1000 - i, v))
        return checks.check_speed(con, {})[0]

    def test_one_slow_test_is_mentioned(self):
        f = self.finding([84, 160, 160, 160, 160, 160])
        self.assertEqual((f["level"], f["title"]), ("info", "The last speed test was slow (84 vs normally 160 Mbps)"))

    def test_steady_and_steadily_slow(self):
        self.assertEqual(self.finding([150] + [160] * 5)["level"], "ok")
        self.assertEqual(self.finding([84, 84, 84, 160, 160, 160])["level"], "warn")


if __name__ == "__main__":
    unittest.main()
