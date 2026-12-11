"""Check one apps/v1 Deployment snapshot from disk or via kubectl."""
import argparse
import json
import sys
import time
import subprocess
import re

from diagnostics import collect, findings
from pathlib import Path


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected a non-negative integer")
    return value


def check_image(spec, expected):
    name, separator, image = expected.partition("=")
    if not separator or not name or not image or any(c.isspace() for c in expected):
        raise ValueError("Expected CONTAINER=IMAGE")
    containers = spec["template"]["spec"]["containers"]
    if not isinstance(containers, list) or not containers:
        raise ValueError("Missing containers")
    images = {}
    for container in containers:
        key, ref = container["name"], container["image"]
        if not isinstance(key, str) or not key or key in images:
            raise ValueError("Invalid container name")
        if not isinstance(ref, str) or not ref:
            raise ValueError("Invalid image")
        images[key] = ref
    return images.get(name) == image


def assess(obj, expected=None):
    """Return (exit code, state, explanation) for one snapshot."""
    if not isinstance(obj, dict):
        raise ValueError("Expected an object")
    if obj["kind"] != "Deployment" or obj["apiVersion"] != "apps/v1":
        raise ValueError("Expected an apps/v1 Deployment")
    spec = obj["spec"]
    status = obj.get("status", {})
    if not isinstance(status, dict) or not isinstance(spec, dict):
        raise ValueError("Invalid spec or status")
    generation = count(obj["metadata"]["generation"])
    desired = count(spec.get("replicas", 1))
    paused = spec.get("paused", False)
    observed = count(status.get("observedGeneration", 0))
    if not generation or observed > generation or type(paused) is not bool:
        raise ValueError("Invalid generation or pause flag")

    fields = ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")
    total, updated, ready, available = [count(status.get(k, 0)) for k in fields]
    if updated > total or ready > total or available > ready:
        raise ValueError("Contradictory replica counts")
    detail = (f"desired={desired} total={total} updated={updated} "
              f"ready={ready} available={available}")
    conditions = status.get("conditions", [])
    if not isinstance(conditions, list):
        raise ValueError("Invalid conditions")
    failed = stalled = False
    seen = set()
    for condition in conditions:
        kind, value = condition["type"], condition["status"]
        if not isinstance(kind, str) or not kind or value not in ("True", "False", "Unknown"):
            raise ValueError("Invalid condition")
        if kind in seen:
            raise ValueError("Duplicate condition")
        seen.add(kind)
        if kind == "ReplicaFailure" and value == "True":
            failed = True
        if (kind == "Progressing" and value == "False"
                and condition.get("reason") == "ProgressDeadlineExceeded"):
            stalled = True

    # Only the spec can tell us whether the intended image has arrived.
    if expected is not None and not check_image(spec, expected):
        return 1, "MISMATCH", "Check the target container and image in the Deployment template."
    if observed < generation:
        return 1, "PENDING", f"Controller observed generation {observed} of {generation}."
    if paused:
        return 1, "PAUSED", "Confirm rollout intent with the release owner."
    if failed:
        return 1, "FAILED", f"{detail}. Inspect ReplicaSet events and resource quotas."
    if stalled:
        return 1, "STALLED", f"{detail}. Progress deadline exceeded. Check pod events and readiness."
    if not (total == updated == ready == available == desired):
        if updated < desired:
            hint = "Inspect the new ReplicaSet and its pods."
        elif total > desired:
            hint = "Check surge capacity and old ReplicaSet scale-down."
        elif ready < desired:
            hint = "Check pod readiness and events."
        else:
            hint = "Check minReadySeconds and readiness stability."
        return 1, "PENDING", f"{detail}. {hint}"
    if desired == 0:
        return 1, "SCALED_DOWN", "No active replicas. Check intended scale."
    return 0, "READY", detail


def unique_object(pairs):
    # Reject ambiguous input instead of silently taking the last value.
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--live", metavar="DEPLOYMENT")
    source.add_argument("snapshot", nargs="?", help="JSON file or - for standard input")
    parser.add_argument("--expect-image", metavar="CONTAINER=IMAGE",
                        help="Require an exact image reference in the pod template")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable output")
    parser.add_argument("--context")
    parser.add_argument("--namespace", "-n")
    parser.add_argument("--evidence", help="Offline ReplicaSet, pod and event bundle")
    parser.add_argument("--timeout", type=int, metavar="SECONDS",
                        help="Poll live pending status for up to 1–3600 seconds")
    args = parser.parse_args()
    if args.live is not None:
        if (not args.context or not args.namespace or args.evidence
                or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", args.live)
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.namespace)
                or args.context.startswith("-")
                or (args.timeout is not None and not 1 <= args.timeout <= 3600)):
            parser.error("Live mode requires --context and -n, optional --timeout 1..3600")
    elif any(v is not None for v in (args.context, args.namespace, args.timeout)):
        parser.error("Cluster options require --live")
    reports = []
    try:
        if args.live:
            deadline = time.monotonic() + (args.timeout or 60)
            while True:
                obj, reports = collect(args, deadline)
                code, state, detail = assess(obj, args.expect_image)
                if state != "PENDING" or not args.timeout:
                    break
                time.sleep(max(0, min(2, deadline - time.monotonic())))
        else:
            raw = sys.stdin.buffer.read() if args.snapshot == "-" else Path(args.snapshot).read_bytes()
            obj = json.loads(raw, object_pairs_hook=unique_object)
            code, state, detail = assess(obj, args.expect_image)
            if args.evidence:
                evidence = json.loads(Path(args.evidence).read_bytes(), object_pairs_hook=unique_object)
                reports = findings(obj, evidence)
    except subprocess.TimeoutExpired:
        code, state, detail = 3, "TIMEOUT", "Live observation exceeded its time budget."
    except (subprocess.CalledProcessError, FileNotFoundError):
        if args.live:
            code, state, detail = 2, "UNAVAILABLE", "Check kubectl, context, target and read permissions."
        else:
            code, state, detail = 2, "INVALID", "Check the snapshot and evidence paths."
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        code, state = 2, "INVALID"
        detail = "Check the file, apps/v1 Deployment fields and optional CONTAINER=IMAGE."
    if args.json:
        print(json.dumps({"state": state, "detail": detail, "pods": reports}))
    else:
        print(f"{state} | {detail}")
        for report in reports:
            print("{pod} | restarts={restarts} signals={signals}".format(**report))
    return code


if __name__ == "__main__":
    sys.exit(main())
