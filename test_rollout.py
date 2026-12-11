import json
from pathlib import Path
import subprocess
import sys
import unittest

from rollout import assess

ROOT = Path(__file__).parent


def sample(name):
    return json.loads((ROOT / "examples" / f"{name}.json").read_text())


class TestRollout(unittest.TestCase):
    def setUp(self):
        self.obj = sample("ready")

    def test_ready(self):
        self.assertEqual(assess(self.obj)[:2], (0, "READY"))

    def test_stalled(self):
        self.assertEqual(assess(sample("stalled"))[:2], (1, "STALLED"))

    def test_stale_failure(self):
        obj = sample("stalled")
        obj["metadata"]["generation"] += 1
        self.assertEqual(assess(obj)[1], "PENDING")

    def test_old_pods_still_available(self):
        self.obj["status"].update(replicas=4, updatedReplicas=1)
        self.assertEqual(assess(self.obj)[1], "PENDING")

    def test_wait_for_availability(self):
        self.obj["status"]["availableReplicas"] = 2
        self.assertEqual(assess(self.obj)[1], "PENDING")

    def test_paused(self):
        self.obj["spec"]["paused"] = True
        self.assertEqual(assess(self.obj)[1], "PAUSED")

    def test_zero(self):
        self.obj["spec"]["replicas"] = 0
        self.obj["status"] = {"observedGeneration": 7}
        self.assertEqual(assess(self.obj)[1], "SCALED_DOWN")

    def test_failure(self):
        self.obj["status"]["conditions"] = [{"type": "ReplicaFailure", "status": "True"}]
        self.assertEqual(assess(self.obj)[1], "FAILED")

    def test_cli(self):
        for data, code in [(sample("ready"), 0), (sample("stalled"), 1),
                           ({"kind": "Pod"}, 2), (None, 2)]:
            with self.subTest(data=data):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "rollout.py"), "-", "--json"],
                    input=json.dumps(data), capture_output=True, text=True)
                self.assertEqual(result.returncode, code)
                self.assertIn("state", json.loads(result.stdout))

    def test_expected_image(self):
        self.assertEqual(assess(self.obj, "api=example.org/catalog:v2")[0], 0)

    def test_wrong_version_or_container(self):
        for ref in ("api=example.org/catalog:v3", "worker=example.org/catalog:v2"):
            with self.subTest(ref=ref):
                self.assertEqual(assess(self.obj, ref)[:2], (1, "MISMATCH"))

    def test_sidecar_cannot_satisfy_image_check(self):
        containers = self.obj["spec"]["template"]["spec"]["containers"]
        containers.append({"name": "proxy", "image": "example.org/catalog:v3"})
        self.assertEqual(assess(self.obj, "api=example.org/catalog:v3")[1], "MISMATCH")

    def test_missing_status(self):
        del self.obj["status"]
        self.assertEqual(assess(self.obj)[1], "PENDING")

    def test_scale_down_still_draining(self):
        self.obj["spec"]["replicas"] = 0
        self.assertEqual(assess(self.obj)[1], "PENDING")

    def test_condition_order(self):
        obj = sample("stalled")
        conditions = obj["status"]["conditions"]
        conditions.append({"type": "ReplicaFailure", "status": "True"})
        for _ in range(2):
            self.assertEqual(assess(obj)[1], "FAILED")
            conditions.reverse()

    def test_invalid_values(self):
        for field, value in [("replicas", True), ("availableReplicas", -1),
                             ("conditions", {}), ("observedGeneration", 99),
                             ("conditions", [{"type": "ReplicaFailure", "status": True}])]:
            with self.subTest(field=field, value=value):
                obj = sample("ready")
                obj["status"][field] = value
                with self.assertRaises(ValueError):
                    assess(obj)

    def test_file_cli(self):
        path = str(ROOT / "examples" / "ready.json")
        for ref, code, state in [("api=example.org/catalog:v2", 0, "READY"),
                                 ("api=example.org/catalog:v1", 1, "MISMATCH"),
                                 ("api", 2, "INVALID")]:
            with self.subTest(ref=ref):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "rollout.py"), path, "--expect-image", ref],
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, code)
                self.assertTrue(result.stdout.startswith(state + " | "))

    def test_bad_input_does_not_echo_payload(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "rollout.py"), "-", "--json"],
            input="private-example", capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["state"], "INVALID")
        self.assertNotIn("private-example", result.stdout + result.stderr)

    def test_incident_sequence(self):
        for name, state in [('updating', 'PENDING'), ('stalled', 'STALLED'),
                            ('stabilizing', 'PENDING'), ('recovered', 'READY')]:
            with self.subTest(name=name):
                self.assertEqual(assess(sample(name))[1], state)

    def test_availability_hint(self):
        self.assertIn("minReadySeconds", assess(sample("stabilizing"))[2])

    def test_ambiguous_conditions(self):
        obj = sample("stalled")
        obj["status"]["conditions"] *= 2
        with self.assertRaises(ValueError):
            assess(obj)

    def test_duplicate_json_keys(self):
        payload = json.dumps(self.obj).replace('"replicas": 3', '"replicas": 0, "replicas": 3')
        result = subprocess.run([sys.executable, str(ROOT / "rollout.py"), "-"],
                                input=payload, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_paused_overrides_deadline(self):
        obj = sample("stalled")
        obj["spec"]["paused"] = True
        self.assertEqual(assess(obj)[1], "PAUSED")

    def test_duplicate_container_names(self):
        self.obj["spec"]["template"]["spec"]["containers"] *= 2
        with self.assertRaises(ValueError):
            assess(self.obj, "api=example.org/catalog:v2")

    def test_file_missing(self):
        result = subprocess.run([sys.executable, str(ROOT / "rollout.py"),
                                 str(ROOT / "missing.json")], capture_output=True)
        self.assertEqual(result.returncode, 2)

    def test_default_scale(self):
        del self.obj["spec"]["replicas"]
        self.obj["status"].update(replicas=1, updatedReplicas=1,
                                  readyReplicas=1, availableReplicas=1)
        self.assertEqual(assess(self.obj)[1], "READY")

    def test_contradictory_counters(self):
        for change in (dict(updatedReplicas=4), dict(readyReplicas=4), dict(availableReplicas=4)):
            obj = sample("ready")
            obj["status"].update(change)
            with self.assertRaises(ValueError):
                assess(obj)
