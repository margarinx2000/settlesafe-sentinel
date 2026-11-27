import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.agent import Sentinel
from sentinel.fixtures import WORKER, make_fixtures


class TestAgentEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_fixtures(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_three_designed_outcomes(self):
        sentinel = Sentinel(self.root)
        results = dict(sentinel.run_inbox())
        self.assertEqual(results["job-happy-001"], "RELEASED")
        self.assertEqual(results["job-refuse-002"], "REFUSED")
        self.assertEqual(results["job-ambiguous-003"], "NEEDS_HUMAN")
        # Only the happy job paid out, exactly once, to the spec's worker.
        self.assertEqual(sentinel.ledger.balance_of(WORKER), 500)
        # Traces + reports exist for every run.
        traces = list((self.root / "logs" / "traces").glob("run-*.jsonl"))
        reports = list((self.root / "logs" / "reports").glob("run-*.md"))
        self.assertEqual(len(traces), 3)
        self.assertEqual(len(reports), 3)

    def test_rerun_is_idempotent_noop(self):
        sentinel = Sentinel(self.root)
        sentinel.run_inbox()
        results = dict(sentinel.run_inbox())
        self.assertEqual(results["job-happy-001"], "RELEASED")
        self.assertEqual(sentinel.ledger.balance_of(WORKER), 500)

    def test_halt_blocks_everything(self):
        sentinel = Sentinel(self.root)
        sentinel.kill_switch.trip("test halt", by="human")
        results = sentinel.run_inbox()
        self.assertTrue(all(v == "HALTED" for _, v in results))
        self.assertEqual(sentinel.ledger.balance_of(WORKER), 0)

    def test_broken_job_file_needs_human(self):
        inbox = self.root / "jobs" / "inbox"
        (inbox / "job-broken-009.json").write_text(
            json.dumps({"job_id": "job-broken-009", "title": "missing fields"}),
            encoding="utf-8")
        sentinel = Sentinel(self.root)
        outcome = sentinel.process_job_file(inbox / "job-broken-009.json")
        self.assertEqual(outcome, "NEEDS_HUMAN")


if __name__ == "__main__":
    unittest.main()
