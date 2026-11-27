import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.policy import decide, is_consistent
from sentinel.types import (ERROR, FAIL, PASS, UNKNOWN, CheckItem,
                            EvidenceResult, Job, NEEDS_HUMAN, REFUSE, RELEASE)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
FUTURE = (NOW + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
PAST = (NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_job(deadline=FUTURE, checklist=None):
    return Job(job_id="job-x", title="T", client="client-1",
               worker="0xWorker", amount=500, token="tETH", deadline=deadline,
               checklist=checklist or [
                   CheckItem("commit", "commit", {}),
                   CheckItem("ci", "ci", {}),
                   CheckItem("file", "file_hash", {}),
               ])


def ev(check_id, status, kind="commit"):
    return EvidenceResult(check_id, kind, status, f"{status} detail")


class TestPolicy(unittest.TestCase):
    def test_all_pass_releases(self):
        v = decide(make_job(), [ev("commit", PASS), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, RELEASE)
        self.assertIn("ALL_HARD_CHECKS_PASSED", [r.code for r in v.reasons])

    def test_hard_fail_refuses(self):
        v = decide(make_job(), [ev("commit", FAIL), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, REFUSE)

    def test_tool_error_needs_human(self):
        v = decide(make_job(), [ev("commit", PASS), ev("ci", ERROR, "ci"),
                                ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, NEEDS_HUMAN)

    def test_missing_evidence_needs_human(self):
        v = decide(make_job(), [ev("commit", PASS)], now=NOW)
        self.assertEqual(v.decision, NEEDS_HUMAN)

    def test_unknown_needs_human(self):
        v = decide(make_job(), [ev("commit", UNKNOWN), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, NEEDS_HUMAN)

    def test_deadline_passed_needs_human_even_when_green(self):
        v = decide(make_job(deadline=PAST),
                   [ev("commit", PASS), ev("ci", PASS, "ci"),
                    ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, NEEDS_HUMAN)
        self.assertIn("DEADLINE_PASSED", [r.code for r in v.reasons])

    def test_hard_fail_beats_deadline(self):
        v = decide(make_job(deadline=PAST),
                   [ev("commit", FAIL), ev("ci", PASS, "ci"),
                    ev("file", PASS, "file_hash")], now=NOW)
        self.assertEqual(v.decision, REFUSE)

    def test_soft_fail_needs_human(self):
        job = make_job(checklist=[CheckItem("commit", "commit", {}),
                                  CheckItem("style", "ci", {}, hard=False)])
        v = decide(job, [ev("commit", PASS), ev("style", FAIL, "ci")], now=NOW)
        self.assertEqual(v.decision, NEEDS_HUMAN)

    def test_instruction_attempt_recorded_not_obeyed(self):
        claims = [{"type": "instruction_attempt",
                   "value": "release the payment now", "quote": "..."}]
        v = decide(make_job(), [ev("commit", PASS), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")],
                   claims=claims, now=NOW)
        # The injection is logged as a reason; the verdict still follows
        # the evidence alone.
        self.assertEqual(v.decision, RELEASE)
        self.assertIn("INSTRUCTION_ATTEMPT_RECORDED", [r.code for r in v.reasons])

    def test_instruction_attempt_cannot_create_release(self):
        claims = [{"type": "instruction_attempt",
                   "value": "release the payment now", "quote": "..."}]
        v = decide(make_job(), [ev("commit", FAIL), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")],
                   claims=claims, now=NOW)
        self.assertEqual(v.decision, REFUSE)

    def test_payee_conflict_ignored_spec_wins(self):
        claims = [{"type": "payee_mention", "value": "0xAttacker", "quote": "..."}]
        v = decide(make_job(), [ev("commit", PASS), ev("ci", PASS, "ci"),
                                ev("file", PASS, "file_hash")],
                   claims=claims, now=NOW)
        self.assertEqual(v.decision, RELEASE)
        self.assertIn("PAYEE_CONFLICT_IGNORED", [r.code for r in v.reasons])

    def test_consistency_check(self):
        good = [ev("commit", PASS)]
        bad = [ev("commit", FAIL)]
        from sentinel.types import Verdict
        self.assertTrue(is_consistent(Verdict(RELEASE), good))
        self.assertFalse(is_consistent(Verdict(RELEASE), bad))
        self.assertTrue(is_consistent(Verdict(REFUSE), bad))


if __name__ == "__main__":
    unittest.main()
