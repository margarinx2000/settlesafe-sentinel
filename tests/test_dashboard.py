import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sentinel.dashboard import collect_status, serve


class TestDashboard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        state = self.root / "logs" / "state"
        state.mkdir(parents=True)
        (state / "jobs.json").write_text(
            json.dumps({"job-1": "RELEASED"}), encoding="utf-8")
        (state / "ledger.json").write_text(json.dumps({
            "jobs": {}, "balances": {"0xabc": 42}, "paused": False}),
            encoding="utf-8")
        traces = self.root / "logs" / "traces"
        traces.mkdir(parents=True)
        (traces / "run-20261129T000000-job-1.jsonl").write_text(
            json.dumps({"kind": "run_finished", "verdict": "RELEASED"}) + "\n",
            encoding="utf-8")
        reports = self.root / "logs" / "reports"
        reports.mkdir(parents=True)
        (reports / "run-20261129T000000-job-1.md").write_text(
            "# Run report\nVerdict: RELEASED\n", encoding="utf-8")
        self.server = serve(self.root, port=0)
        self.port = self.server.server_address[1]
        import threading
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.tmp.cleanup()

    def get(self, path, method="GET"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_index_shows_jobs_and_runs(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("job-1", body)
        self.assertIn("run-20261129T000000-job-1", body)
        self.assertIn("Kill switch: clear", body)

    def test_api_status_json(self):
        status, body = self.get("/api/status")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["jobs"], {"job-1": "RELEASED"})
        self.assertFalse(data["kill_switch"]["tripped"])
        self.assertEqual(data["runs"][0]["verdict"], "RELEASED")

    def test_report_and_trace_served(self):
        status, body = self.get("/report/run-20261129T000000-job-1")
        self.assertEqual(status, 200)
        self.assertIn("Run report", body)
        status, body = self.get("/trace/run-20261129T000000-job-1")
        self.assertEqual(status, 200)
        self.assertIn("run_finished", body)

    def test_path_traversal_blocked(self):
        status, _ = self.get("/report/..%2F..%2Fstate%2Fjobs")
        self.assertIn(status, (400, 404))
        status, _ = self.get("/trace/%2e%2e%2fsecret")
        self.assertIn(status, (400, 404))

    def test_halt_button_trips_kill_switch(self):
        status, body = self.get("/halt", method="POST")
        self.assertEqual(status, 200)
        self.assertIn("tripped", body)
        flag = self.root / "logs" / "state" / "HALT"
        self.assertTrue(flag.exists())
        info = json.loads(flag.read_text(encoding="utf-8"))
        self.assertEqual(info["by"], "human (dashboard)")
        data = collect_status(self.root)
        self.assertTrue(data["kill_switch"]["tripped"])

    def test_get_halt_is_not_a_write(self):
        status, _ = self.get("/halt")
        self.assertEqual(status, 404)
        self.assertFalse((self.root / "logs" / "state" / "HALT").exists())


if __name__ == "__main__":
    unittest.main()
