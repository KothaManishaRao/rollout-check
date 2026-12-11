"""Exercise a real kubectl client against a loopback-only API double."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from diagnostics import findings
from test_rollout import ROOT, sample


class Evidence(unittest.TestCase):
    def setUp(self):
        self.bundle = sample("evidence")

    def test_signals_and_counts(self):
        rows = findings(sample("stalled"), self.bundle)
        self.assertEqual([r["restarts"] for r in rows], [4, 0, 1])
        self.assertEqual([r["signals"][0] for r in rows],
                         ["CrashLoopBackOff", "ImagePullBackOff", "ReadinessProbeFailedEvent"])

    def test_foreign_owner(self):
        self.bundle["replicasets"][0]["metadata"]["ownerReferences"][0]["uid"] = "another"
        self.assertEqual(findings(sample("stalled"), self.bundle), [])

    def test_recreated_pod(self):
        self.bundle["events"][0]["involvedObject"]["uid"] = "old"
        self.assertEqual(findings(sample("stalled"), self.bundle)[2]["signals"], [])

    def test_init_and_previous_termination(self):
        status = self.bundle["pods"][0]["status"]
        status["initContainerStatuses"] = [
            {"restartCount": 2, "lastState": {"terminated": {"reason": "OOMKilled"}}}]
        row = findings(sample("stalled"), self.bundle)[0]
        self.assertEqual(row["restarts"], 6)
        self.assertIn("PreviousOOMKill", row["signals"])

    def test_bad_restart_count(self):
        self.bundle["pods"][0]["status"]["containerStatuses"][0]["restartCount"] = -1
        with self.assertRaises(ValueError):
            findings(sample("stalled"), self.bundle)


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        target = self.path.split("?")[0]
        if self.server.mode == "denied":
            self.send_error(403, "sensitive-example")
            return
        if target == "/apis/apps/v1/namespaces/demo/deployments/catalog":
            payload = sample("stalled")
            if self.server.mode == "waiting":
                payload["metadata"]["generation"] += 1
        elif target in ("/apis/apps/v1/namespaces/demo/replicasets",
                         "/api/v1/namespaces/demo/pods", "/api/v1/namespaces/demo/events"):
            payload = {"items": sample("evidence")[target.split("/")[-1]]}
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


@unittest.skipUnless(shutil.which("kubectl"), "requires kubectl")
class Live(unittest.TestCase):
    def invoke(self, mode, *options):
        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), API) as api:
            api.mode = mode
            cfg = Path(tmp) / "config"
            cfg.write_text(json.dumps(dict(
                apiVersion="v1", kind="Config",
                clusters=[dict(name="local", cluster=dict(server=f"http://127.0.0.1:{api.server_port}"))],
                contexts=[dict(name="test", context=dict(cluster="local", user="local"))],
                users=[dict(name="local", user={})])))
            worker = threading.Thread(target=api.serve_forever, daemon=True)
            worker.start()
            try:
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "rollout.py"), "--live", "catalog",
                     "--context", "test", "-n", "demo", "--json", *options],
                    env=dict(os.environ, KUBECONFIG=str(cfg), HOME=tmp, NO_PROXY="127.0.0.1"),
                    capture_output=True, timeout=15, text=True)
            finally:
                api.shutdown()
                worker.join()
            self.assertNotIn("sensitive-example", proc.stdout + proc.stderr)
            return proc.returncode, json.loads(proc.stdout)

    def test_live_evidence(self):
        code, result = self.invoke("normal")
        self.assertEqual((code, result["state"], len(result["pods"])), (1, "STALLED", 3))

    def test_forbidden(self):
        code, result = self.invoke("denied")
        self.assertEqual((code, result["state"]), (2, "UNAVAILABLE"))

    def test_timeout(self):
        code, result = self.invoke("waiting", "--timeout", "1")
        self.assertEqual((code, result["state"]), (3, "TIMEOUT"))
