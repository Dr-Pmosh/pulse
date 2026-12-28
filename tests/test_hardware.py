"""Pulse names the computer it's on and adapts to it."""
import os
import shutil
import tempfile
import unittest

from pulse import sensors


class Hardware(unittest.TestCase):
    def setUp(self):
        self.root, self.old = tempfile.mkdtemp(), sensors.ROOT
        sensors.ROOT = self.root

    def tearDown(self):
        sensors.ROOT = self.old
        shutil.rmtree(self.root, ignore_errors=True)

    def put(self, path, value):
        full = self.root + path
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(value + "\n")

    def dmi(self, vendor, name, version="1.0", chassis="10"):
        for k, v in (("sys_vendor", vendor), ("product_name", name), ("product_version", version), ("chassis_type", chassis)):
            self.put("/sys/class/dmi/id/" + k, v)

    def battery(self, name):
        for k, v in (("type", "Battery"), ("capacity", "60"), ("energy_full", "50000000"), ("energy_full_design", "60000000")):
            self.put(f"/sys/class/power_supply/{name}/{k}", v)

    def test_asus_with_one_battery_called_bat1(self):
        self.dmi("ASUSTeK COMPUTER INC.", "Example_ASUSLaptop X1234AB_X1234AB")  # made-up model
        self.battery("BAT1")
        self.assertEqual(sensors.model_name(), "ASUS Example X1234AB")
        self.assertEqual([b["label"] for b in sensors.batteries()], ["Battery"])
        self.assertEqual(sensors.machine()["kind"], "laptop")
        self.assertFalse(sensors.machine()["charge_limit"])

    def test_thinkpad_with_two_batteries(self):
        self.dmi("LENOVO", "00XX0000XX", "ThinkPad A000")  # made-up model
        self.battery("BAT0")
        self.battery("BAT1")
        self.assertEqual(sensors.model_name(), "Lenovo ThinkPad A000")
        self.assertEqual([b["label"] for b in sensors.batteries()], ["Internal battery", "Rear battery"])

    def test_desktop_built_at_home(self):
        self.dmi("To Be Filled By O.E.M.", "System Product Name", "System Version", "3")
        self.assertEqual(sensors.model_name(), "Unknown computer")
        self.assertEqual(sensors.machine(), {"name": "Unknown computer", "kind": "desktop", "battery": False,
                                             "charge_limit": False, "fan": False})


if __name__ == "__main__":
    unittest.main()
