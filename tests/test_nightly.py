"""The night run's clock (server.nightly): when a run is due, that it is
started once and detached, and the two endpoints."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import nightly
from tests.test_server import ServerTestBase

S = {"enabled": True, "hour": 22, "minute": 0, "catch_up_hours": 8.0}


def at(h, m=0):
    return datetime(2026, 11, 30, h, m, tzinfo=nightly.TZ)


class DueTest(unittest.TestCase):
    def test_window(self):
        old = at(22) - timedelta(days=2)
        self.assertFalse(nightly.due(at(21, 59), S, old))    # last night's slot long gone
        self.assertTrue(nightly.due(at(22), S, old))
        self.assertTrue(nightly.due(at(22), S, None))
        late = at(22) + timedelta(hours=7)                   # 05:00 next day: caught up
        self.assertTrue(nightly.due(late, S, old))
        self.assertFalse(nightly.due(at(22) + timedelta(hours=9), S, old))  # too late
        self.assertFalse(nightly.due(late, S, at(22, 1)))    # this slot already ran
        self.assertTrue(nightly.due(at(22), S, at(20)))      # an evening hand run: slot still runs

    def test_next_slot(self):
        self.assertEqual(nightly.next_slot(at(21), S), at(22))
        self.assertEqual(nightly.next_slot(at(23), S).day, 1)

    def test_settings(self):
        s = nightly.settings({"nightly": {"at": "03:05", "enabled": False}})
        self.assertEqual((s["enabled"], s["hour"], s["minute"]), (False, 3, 5))
        self.assertTrue(nightly.settings({})["enabled"])


class ServerNightlyTest(ServerTestBase):
    def test_launch_once_and_endpoints(self):
        calls = []
        self.assertTrue(nightly.launch(self.cfg, popen=lambda *a, **k: calls.append((a, k))))
        (args, kw), = calls
        self.assertEqual(args[0][1], str(nightly.SCRIPT))
        self.assertTrue(kw["start_new_session"])
        self.assertFalse([k for k in kw["env"] if k.startswith("CLAUDE_CODE_")])
        (nightly.out_dir(self.cfg) / ".running").mkdir()     # the script's lock
        self.assertFalse(nightly.launch(self.cfg, popen=lambda *a, **k: calls.append(1)))
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.client.get("/nightly").status_code, 401)
        st = self.client.get("/nightly", headers=self.auth).json()
        self.assertEqual((st["running"], st["at"]), (True, "22:00"))
        self.assertIsNotNone(nightly.last_start(self.cfg))   # the clock's own mark
        log = nightly.out_dir(self.cfg) / "launcher.log"
        log.write_text("2099-01-01T22:00:03 start 2099-01-01\n2099-01-02T01:00:00 end 2099-01-01 rc=0\n")
        self.assertEqual(nightly.last_start(self.cfg).year, 2099)
        self.assertEqual(self.client.post("/nightly/run", headers=self.auth).status_code, 409)


if __name__ == "__main__":
    unittest.main()
