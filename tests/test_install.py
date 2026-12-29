"""The watchdog changes network settings by itself, so the installer must only keep it on, never turn it on."""
import os
import re
import subprocess
import tempfile
import unittest

INSTALL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.sh")
TIMER = "/etc/systemd/system/pulse-watchdog.timer"


class WatchdogOnInstall(unittest.TestCase):
    def run_block(self, timer_exists):
        with open(INSTALL) as f:
            block = re.search(r"^if \[ -f " + re.escape(TIMER) + r" \]; then\n.*?^fi$", f.read(), re.S | re.M).group(0)
        with tempfile.TemporaryDirectory() as d:
            timer, log = os.path.join(d, "timer"), os.path.join(d, "log")
            if timer_exists:
                open(timer, "w").close()
            script = f'say() {{ :; }}\nsudo() {{ echo "$*" >> "{log}"; }}\n' + block.replace(TIMER, timer)
            subprocess.run(["bash", "-euo", "pipefail", "-c", script], check=True)
            return open(log).read() if os.path.exists(log) else ""

    def test_new_install_leaves_it_off(self):
        self.assertEqual(self.run_block(False), "")

    def test_update_keeps_it_on(self):
        self.assertIn("watchdog_set:on", self.run_block(True))

    def test_nothing_else_turns_it_on(self):
        with open(INSTALL) as f:
            self.assertEqual(f.read().count("watchdog_set:on"), 1)


if __name__ == "__main__":
    unittest.main()
