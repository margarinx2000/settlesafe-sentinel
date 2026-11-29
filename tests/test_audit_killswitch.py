import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.audit import AuditLog, released_amount_last_24h, system_event
from sentinel.killswitch import ConsecutiveErrorTracker, KillSwitch
from sentinel.types import EvidenceResult, PASS


class TestAuditLog(unittest.TestCase):
    def test_trace_and_report_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = AuditLog(tmp, "job-1")
            log.log("run_started")
            ev = EvidenceResult("c1", "commit", PASS, "found")
            path = log.finish("RELEASE", [], [ev], job_title="T", amount=5,
                              token="tETH", worker="0xabc", tx_ref="0xref")
            trace = Path(log.trace_path).read_text()
            events = [json.loads(l) for l in trace.splitlines()]
            self.assertEqual(events[0]["kind"], "run_started")
            self.assertEqual(events[-1]["kind"], "run_finished")
            self.assertTrue(path.exists())
            self.assertIn("RELEASE", path.read_text())

    def test_released_amount_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = AuditLog(tmp, "job-1")
            log.log("release_executed", amount=700)
            self.assertEqual(released_amount_last_24h(tmp), 700)
            self.assertEqual(released_amount_last_24h(tmp, now=10**12), 0)

    def test_released_amount_is_per_token(self):
        # A wei-denominated chain release (token ETH, amount 10**15) must
        # not count toward a unit-denominated token's daily cap, and an
        # unattributed release counts toward every token (fail-safe).
        with tempfile.TemporaryDirectory() as tmp:
            chain = AuditLog(tmp, "job-chain")
            chain.log("run_started", token="ETH")
            chain.log("release_executed", amount=10**15, token="ETH")
            bare = AuditLog(tmp, "job-bare")
            bare.log("release_executed", amount=300)
            self.assertEqual(released_amount_last_24h(tmp, token="tETH"), 300)
            self.assertEqual(released_amount_last_24h(tmp, token="ETH"),
                             10**15 + 300)
            self.assertEqual(released_amount_last_24h(tmp), 10**15 + 300)

    def test_system_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            system_event(tmp, "kill_switch_tripped", cause="test")
            content = (Path(tmp) / "traces" / "system.jsonl").read_text()
            self.assertIn("kill_switch_tripped", content)


class TestKillSwitch(unittest.TestCase):
    def test_trip_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            ks = KillSwitch(tmp)
            self.assertFalse(ks.tripped())
            ks.trip("manual test", by="human")
            self.assertTrue(ks.tripped())
            # A fresh instance sees the same flag: a CLI trip stops a
            # running agent that holds a different KillSwitch object.
            self.assertTrue(KillSwitch(tmp).tripped())
            self.assertEqual(ks.trip_info()["cause"], "manual test")
            self.assertTrue(ks.clear())
            self.assertFalse(ks.tripped())
            self.assertFalse(ks.clear())

    def test_error_tracker(self):
        tracker = ConsecutiveErrorTracker(threshold=3)
        self.assertFalse(tracker.record_error())
        self.assertFalse(tracker.record_error())
        tracker.record_success()
        self.assertFalse(tracker.record_error())
        self.assertFalse(tracker.record_error())
        self.assertTrue(tracker.record_error())


if __name__ == "__main__":
    unittest.main()
