"""Home's "Clean now" works even when no check happens to be offering those fixes."""
import json
import unittest
from unittest import mock

from pulse import app


class CleanNow(unittest.TestCase):
    def test_runs_all_three_with_one_password_prompt(self):
        asked = []

        def helper(cmd, **kw):
            asked.append(cmd)
            return mock.Mock(stdout=json.dumps([{"action": a, "ok": True, "detail": "done"} for a in cmd[2:]]))

        with mock.patch.object(app.store, "kv_get", return_value={"items": []}), \
                mock.patch.object(app.store, "log_action"), \
                mock.patch.object(app, "refresh_checks"), \
                mock.patch.object(app.subprocess, "run", side_effect=helper), \
                mock.patch("shutil.rmtree") as rmtree:
            res = app.run_fixes(None, ["apt_clean", "vacuum_journal", "clear_thumbnails"])

        self.assertEqual([c[2:] for c in asked], [["apt_clean", "vacuum_journal"]])
        self.assertTrue(all(r["ok"] for r in res))
        self.assertTrue(rmtree.call_args[0][0].endswith("thumbnails"))


if __name__ == "__main__":
    unittest.main()
