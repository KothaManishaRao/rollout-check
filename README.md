# Rollout Check

**Would you promote this release?** Kubernetes reports three available replicas for a target of three. Four replicas exist, only one matches the updated template, and the controller has reported a missed deadline.

Rollout Check reads a single Kubernetes Deployment snapshot and explains why a release can proceed or should wait. A support engineer can reproduce a customer's report offline with a reduced JSON example. A pipeline can use the same decision through an exit code.

## Try the incident in one minute

Python 3.11+ and the standard library are enough. Run from the repository root.

```sh
python3 rollout.py examples/ready.json --expect-image api=example.org/catalog:v2
python3 rollout.py examples/stalled.json
echo $?
```

```text
READY | desired=3 total=3 updated=3 ready=3 available=3
STALLED | desired=3 total=4 updated=1 ready=3 available=3. Progress deadline exceeded. Check pod events and readiness.
1
```

The second command deliberately blocks promotion. [Walk through the incident](RUNBOOK.md) to distinguish normal rollout activity from a deadline failure and verify recovery.

## Decision policy

Input is one apps/v1 Deployment JSON object, from a file or stdin. After input validation the first matching row wins.

| State | Exit | Evidence and next step |
| --- | --- | --- |
| MISMATCH | 1 | The requested container is absent or its template image differs. Check release intent. |
| PENDING | 1 | The controller has yet to observe this generation. Collect a fresh snapshot. |
| PAUSED | 1 | Confirm why the rollout is paused before intervening. |
| FAILED | 1 | ReplicaFailure is true. Inspect ReplicaSet events, including quota and admission errors. |
| STALLED | 1 | Progressing is false with ProgressDeadlineExceeded. Investigate the new pods. |
| PENDING | 1 | Counts differ. Check the hint and sample again with a bounded timeout. |
| SCALED_DOWN | 1 | Desired and reported counts are zero. This policy requires an active workload. |
| READY | 0 | Total, updated, ready and available all equal the positive target. |

Unreadable or malformed input and invalid checked fields return **2** (INVALID). Argument parsing errors also exit 2 with usage on stderr. Missing status implies a pending observation. Omitted replica counters default to zero. The checker rejects duplicate JSON keys and duplicate condition types. It validates selected fields only.

## Pipeline use

```sh
python3 rollout.py - --json < examples/recovered.json
python3 -m unittest -v
```

For a known authorized context, pass the snapshot directly in Bash. Verify the context, namespace and name before running. Keep real exports out of Git.

```bash
set -o pipefail
kubectl --context "$CONTEXT" -n demo get deployment catalog -o json |
  python3 rollout.py - --expect-image api=example.org/catalog:v2 --json
```

The [GitHub Actions workflow](.github/workflows/ci.yml) tests Python 3.11–3.13 and exercises success and rejection paths on synthetic data. It has read-only repository access and needs no cluster credentials.

## Boundaries

- A snapshot can become outdated immediately. READY describes controller state at observation time. Verify application responses and error rates separately.
- Image checking compares the named regular container's template string exactly. Mutable tags can move. Use a digest reference when available and inspect runtime image IDs separately.
- The CLI never polls, changes resources, performs rollback or prints the input payload. The **optional** [kind exercise](RUNBOOK.md#optional-local-cluster) creates and changes disposable local resources using a separate script.
- The examples are reduced synthetic snapshots. Only the lab manifest is intended for deployment. This independent project was developed with AI assistance. The offline tests exercise the decision logic and CLI. Live cluster behavior remains to be verified.

Reference: [Kubernetes Deployment status and conditions](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#deployment-status).
