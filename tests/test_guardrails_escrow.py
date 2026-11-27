import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.escrow import EscrowError, EscrowPaused, LocalLedger
from sentinel.guardrails import (GuardrailConfig, JobStateStore, authorise)
from sentinel.types import (FUNDED, CheckItem, Job, Verdict, REFUSE, RELEASE)


def make_job(amount=500, chain_id=31337, worker="0xWorker"):
    return Job(job_id="job-g", title="T", client="client-1", worker=worker,
               amount=amount, token="tETH", deadline="2999-01-01T00:00:00Z",
               checklist=[CheckItem("commit", "commit", {})], chain_id=chain_id)


class TestGuardrails(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = JobStateStore(self.root / "state")
        self.config = GuardrailConfig(max_release=1000, max_daily=2500)

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_authorises(self):
        self.store.ensure_funded("job-g")
        res = authorise(make_job(), Verdict(RELEASE), self.config,
                        self.store, self.root)
        self.assertTrue(res.ok)
        self.assertEqual(res.token.worker, "0xWorker")
        self.assertEqual(res.token.amount, 500)

    def test_non_release_verdict_denied(self):
        self.store.ensure_funded("job-g")
        res = authorise(make_job(), Verdict(REFUSE), self.config,
                        self.store, self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "NOT_RELEASE_VERDICT")

    def test_per_release_cap_breach(self):
        self.store.ensure_funded("job-g")
        res = authorise(make_job(amount=1001), Verdict(RELEASE), self.config,
                        self.store, self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "CAP_PER_RELEASE")
        self.assertTrue(res.cap_breach)

    def test_mainnet_refused_even_if_configured(self):
        config = GuardrailConfig(allowed_chains=(1, 31337))
        res = authorise(make_job(chain_id=1), Verdict(RELEASE), config,
                        self.store, self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "MAINNET_REFUSED")

    def test_chain_not_in_allowlist(self):
        res = authorise(make_job(chain_id=999), Verdict(RELEASE), self.config,
                        self.store, self.root)
        self.assertEqual(res.code, "CHAIN_NOT_ALLOWED")

    def test_terminal_job_is_noop(self):
        self.store.set("job-g", "RELEASED")
        res = authorise(make_job(), Verdict(RELEASE), self.config,
                        self.store, self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "ALREADY_FINAL")

    def test_daily_cap_counts_prior_releases(self):
        from sentinel.audit import AuditLog
        log = AuditLog(self.root, "job-old")
        log.log("release_executed", amount=2100)
        self.store.ensure_funded("job-g")
        res = authorise(make_job(amount=500), Verdict(RELEASE), self.config,
                        self.store, self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.code, "CAP_DAILY")
        self.assertTrue(res.cap_breach)


class TestLocalLedger(unittest.TestCase):
    def test_fund_release_once_pause_refund(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = LocalLedger(tmp)
            job = make_job()
            ledger.fund(job)
            self.assertTrue(ledger.is_funded("job-g"))
            ref = ledger.release(job)
            self.assertTrue(ref.startswith("local-ledger:"))
            self.assertEqual(ledger.balance_of("0xWorker"), 500)
            with self.assertRaises(EscrowError):
                ledger.release(job)  # one release per job

            job2 = make_job()
            job2.job_id = "job-h"
            ledger.fund(job2)
            ledger.pause()
            with self.assertRaises(EscrowPaused):
                ledger.release(job2)
            ledger.unpause()
            ledger.refund(job2)
            self.assertEqual(ledger.balance_of("client-1"), 500)


if __name__ == "__main__":
    unittest.main()
