import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.escrow import ChainEscrow, EscrowError, EscrowPaused
from sentinel.types import Job

KEY = "0x" + "ab" * 32
CONTRACT = "0x" + "cc" * 20


def make_job(**over):
    data = {
        "job_id": "job-chain-1", "title": "chain test",
        "client": "0x" + "11" * 20, "worker": "0x" + "22" * 20,
        "amount": 10 ** 15, "token": "ETH",
        "deadline": "2999-01-01T00:00:00Z", "chain_id": 31337,
        "checklist": [{"id": "c1", "kind": "commit",
                       "params": {"repo": ".", "commit": "abc1234"}}],
    }
    data.update(over)
    return Job.from_dict(data)


class FakeCast:
    """Simulates the deployed contract's state machine for cast calls."""

    def __init__(self):
        self.state = 0  # None
        self.is_paused = False
        self.sent = []

    def __call__(self, argv):
        joined = " ".join(argv)
        if "paused()(bool)" in joined:
            return "true\n" if self.is_paused else "false\n"
        if "getJob" in joined:
            worker = "0x" + "22" * 20 if self.state else "0x" + "00" * 20
            amount = "1000000000000000 [1e15]" if self.state else "0"
            return "\n".join(["0x" + "11" * 20, worker, amount,
                              "32504524800", "0x" + "00" * 32,
                              str(self.state)]) + "\n"
        if argv[1] == "balance":
            return "1000000000000000000\n"
        if "fund(" in joined:
            self.state = 1
            self.sent.append(argv)
            return json.dumps({"transactionHash": "0xfund"})
        if "release(" in joined:
            if self.is_paused:
                raise EscrowError("execution reverted: ContractPaused")
            self.state = 2
            self.sent.append(argv)
            return json.dumps({"transactionHash": "0xrelease"})
        if "unpause()" in joined:
            self.is_paused = False
            return json.dumps({"transactionHash": "0xunpause"})
        if "pause()" in joined:
            self.is_paused = True
            return json.dumps({"transactionHash": "0xpause"})
        raise AssertionError(f"unexpected cast argv: {argv}")


class TestChainEscrow(unittest.TestCase):
    def setUp(self):
        self.fake = FakeCast()
        self.backend = ChainEscrow("http://127.0.0.1:8546", KEY, CONTRACT,
                                   cast_path="cast", runner=self.fake)
        self.job = make_job()

    def test_fund_release_cycle(self):
        self.assertFalse(self.backend.is_funded(self.job.job_id))
        self.backend.fund(self.job)
        self.assertTrue(self.backend.is_funded(self.job.job_id))
        ref = self.backend.release(self.job)
        self.assertEqual(ref, "chain:0xrelease")
        with self.assertRaises(EscrowError):
            self.backend.release(self.job)

    def test_double_fund_refused(self):
        self.backend.fund(self.job)
        with self.assertRaises(EscrowError):
            self.backend.fund(self.job)

    def test_paused_blocks_release(self):
        self.backend.fund(self.job)
        self.backend.pause()
        self.assertTrue(self.backend.paused())
        with self.assertRaises(EscrowPaused):
            self.backend.release(self.job)
        self.backend.unpause()
        self.assertEqual(self.backend.release(self.job), "chain:0xrelease")

    def test_balance_of(self):
        self.assertEqual(self.backend.balance_of("0x" + "22" * 20), 10 ** 18)

    def test_key_is_redacted_from_errors(self):
        backend = ChainEscrow("http://x", KEY, CONTRACT, cast_path="cast",
                              runner=lambda argv: (_ for _ in ()).throw(
                                  EscrowError("plain")))
        # _redact is what the subprocess runner applies to stderr:
        self.assertNotIn(KEY, backend._redact(f"failed with {KEY} oops"))
        self.assertIn("[redacted]", backend._redact(f"failed with {KEY}"))


if __name__ == "__main__":
    unittest.main()
