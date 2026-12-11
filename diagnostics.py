"""Read-only Kubernetes sampling and UID-scoped evidence."""
import json
import re
import subprocess
import time


def owned_by(item, kind, uids):
    return any(ref.get("controller") is True and ref.get("kind") == kind
               and ref.get("uid") in uids
               for ref in item["metadata"].get("ownerReferences", []))


def findings(deployment, evidence):
    uid = deployment["metadata"]["uid"]
    if not isinstance(uid, str) or not uid:
        raise ValueError("Missing UID")
    sets = {rs["metadata"]["uid"] for rs in evidence["replicasets"]
            if owned_by(rs, "Deployment", {uid})}
    probes = {event["involvedObject"]["uid"] for event in evidence["events"]
              if event.get("reason") == "Unhealthy"
              and "readiness probe failed" in event.get("message", "").lower()
              and event.get("involvedObject", {}).get("kind") == "Pod"}
    reports = []
    for pod in evidence["pods"]:
        if not owned_by(pod, "ReplicaSet", sets):
            continue
        meta = pod["metadata"]
        status = pod.get("status", {})
        signals = set()
        restarts = 0
        for key in ("containerStatuses", "initContainerStatuses"):
            for container in status.get(key, []):
                count = container.get("restartCount", 0)
                if type(count) is not int or count < 0:
                    raise ValueError("Invalid restart count")
                restarts += count
                reason = container.get("state", {}).get("waiting", {}).get("reason")
                if reason in ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull"):
                    signals.add(reason)
                if container.get("lastState", {}).get("terminated", {}).get("reason") == "OOMKilled":
                    signals.add("PreviousOOMKill")
        if meta["uid"] in probes:
            signals.add("ReadinessProbeFailedEvent")
        if restarts or signals:
            name = meta["name"]
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", name):
                raise ValueError("Invalid pod name")
            reports.append(dict(pod=name, restarts=restarts, signals=sorted(signals)))
    return reports


def collect(args, deadline):
    def read(resource):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired("kubectl", 0)
        base = "/apis/apps/v1" if resource.startswith(("deployments/", "replicasets")) else "/api/v1"
        path = f"{base}/namespaces/{args.namespace}/{resource}"
        cmd = ["kubectl", "--context", args.context, "get", "--raw", path,
               "--request-timeout=10s"]
        proc = subprocess.run(cmd, capture_output=True, timeout=min(15, remaining),
                              check=True, stdin=subprocess.DEVNULL)
        return json.loads(proc.stdout)

    obj = read("deployments/" + args.live)
    if obj["metadata"]["name"] != args.live or obj["metadata"]["namespace"] != args.namespace:
        raise ValueError("Unexpected target")
    data = {"replicasets": read("replicasets")["items"], "pods": read("pods")["items"],
            "events": read("events?fieldSelector=reason%3DUnhealthy")["items"]}
    return obj, findings(obj, data)
