"""Tests for the update check: nothing real is downloaded; GitHub and Downloads are faked."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ.setdefault("PULSE_DATA", os.path.join(TMP, "data"))
os.environ.setdefault("PULSE_CONFIG", os.path.join(TMP, "config"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pulse import VERSION, updater  # noqa: E402

BODY = b"#!/usr/bin/env bash\n# Pulse 99.0.0 installer. Run it with:  bash pulse-99.0.0.run\nexit 0\n"
URL = f"https://github.com/{updater.REPO}/releases/download/v99.0.0/pulse-99.0.0.run"


def release(version="99.0.0", digest=None):
    return {"tag_name": "v" + version, "draft": False, "prerelease": False, "body": "New things", "html_url": "x",
            "assets": [{"name": "notes.txt"}, {"name": f"pulse-{version}.run", "size": len(BODY),
                        "browser_download_url": URL.replace("99.0.0", version), "digest": digest}]}


class Stream(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Updater(unittest.TestCase):
    def setUp(self):
        updater.DL_DIR = tempfile.mkdtemp()
        updater.STATE.update(checked=0, latest=None, error=None)

    def fake(self, rel):
        updater.check(force=True, fetch=lambda url: json.dumps(rel).encode())

    def test_versions(self):
        self.assertTrue(updater.newer("1.10.0", "1.9.9"))
        self.assertFalse(updater.newer("1.9.0", "1.10.0"))
        self.assertFalse(updater.newer(VERSION))

    def test_new_release_shows_update(self):
        self.fake(release())
        s = updater.status({"update_check": True})
        self.assertEqual(s["update"]["version"], "99.0.0")
        self.assertEqual(s["update"]["source"], "github")

    def test_same_version_no_update(self):
        self.fake(release(VERSION))
        self.assertIsNone(updater.status({"update_check": True})["update"])

    def test_switched_off(self):
        self.fake(release())
        self.assertIsNone(updater.status({"update_check": False})["update"])

    def test_offline(self):
        def boom(url):
            raise OSError("no internet")
        updater.check(force=True, fetch=boom)
        s = updater.status({"update_check": True})
        self.assertIsNone(s["update"])
        self.assertIn("no internet", s["error"])

    def test_file_in_downloads_still_works(self):
        open(os.path.join(updater.DL_DIR, "pulse-98.0.run"), "w").close()
        s = updater.status({"update_check": False})
        self.assertEqual((s["update"]["version"], s["update"]["source"]), ("98.0", "downloads"))

    def test_download_checks_fingerprint(self):
        good = "sha256:" + hashlib.sha256(BODY).hexdigest()
        info = updater.parse_release(release(digest=good))
        path = updater.download(info, fetch_stream=lambda req, timeout: Stream(BODY))
        self.assertEqual(open(path, "rb").read(), BODY)

        info = updater.parse_release(release(digest="sha256:" + "0" * 64))
        os.remove(path)
        with self.assertRaises(ValueError):
            updater.download(info, fetch_stream=lambda req, timeout: Stream(BODY))
        self.assertEqual(os.listdir(updater.DL_DIR), [])

    def test_refuses_other_sites(self):
        info = updater.parse_release(release())
        info["url"] = "https://example.com/pulse-99.0.0.run"
        with self.assertRaises(ValueError):
            updater.download(info)


if __name__ == "__main__":
    unittest.main()
