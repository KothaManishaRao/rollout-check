# Validation record

On Linux, Python 3.12 and 3.13 each ran 35 tests with zero failures or skips. Three used kubectl 1.32.5 against a temporary HTTP API on loopback. This checks client behavior with simulated responses. No Kubernetes control plane was involved. Bash syntax passed for the kind exercise. Docker, kind and hosted CI remain unverified.

Observed with the bundled stalled and evidence files:

```text
STALLED | desired=3 total=4 updated=1 ready=3 available=3. Progress deadline exceeded. Check pod events and readiness.
catalog-a | restarts=4 signals=['CrashLoopBackOff']
catalog-b | restarts=0 signals=['ImagePullBackOff']
catalog-c | restarts=1 signals=['ReadinessProbeFailedEvent']
```

The independent synthetic signals demonstrate detection. They do not establish a single root cause for the deadline.
Kubernetes 1.32 strict schema validation passed for the lab Deployment. The Actions workflow passed actionlint 1.7.7.
