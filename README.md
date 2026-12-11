# Rollout Check

**Would you promote this release?** Kubernetes reports three available replicas for a target of three. Four replicas exist, only one matches the updated template, and the controller has reported a missed deadline.

Rollout Check reads a single Kubernetes Deployment snapshot and explains why a release can proceed or should wait. A support engineer can reproduce a customer's report offline with a reduced JSON example. A pipeline can use the same decision through an exit code.

```mermaid
flowchart TD
  A[Snapshot and optional evidence] --> C[Deployment checks]
  B[kubectl read requests] --> C
  B --> D[Match owner and event UIDs]
  A --> D
  C --> E[Release decision]
  D --> F[Pod findings]
  E --> G[CLI or JSON]
  F --> G
```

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

Each sample contains one apps/v1 Deployment JSON object, from a file or stdin. After input validation the first matching row wins.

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
- The CLI only reads resources. JSON includes affected pod names. Treat reports as operational data. The **optional** [kind exercise](RUNBOOK.md#optional-local-cluster) creates and changes disposable local resources using a separate script.
- The examples are reduced synthetic snapshots. Only the lab manifest is intended for deployment. This independent project was developed with AI assistance. The offline tests exercise the decision logic and CLI. In a local kind cluster, the tool reported PENDING and identified ImagePullBackOff on the replacement pod while both old replicas remained available. After I rolled back the Deployment, the tool reported READY. See [validation](PROGRESS.md).

Reference: [Kubernetes Deployment status and conditions](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/#deployment-status).


## Investigate pod failures

```sh
python3 rollout.py examples/stalled.json --evidence examples/evidence.json --json
python3 rollout.py --live catalog -n demo --context kind-demo --timeout 90
```

Only use trusted kubeconfigs. Live mode uses kubectl with an explicit context. It needs get on the named Deployment and list on ReplicaSets, pods and events in that namespace. It reads whole lists in memory, so prefer snapshots for large namespaces. An omitted timeout requests one sample with a 60-second budget. A supplied timeout retries PENDING every two seconds. Each API request has a separate ten-second client timeout. Exit 3 indicates TIMEOUT. An API access failure or missing executable returns 2. Investigate connectivity or RBAC first.

**Why separate findings from the release decision?** Pod history can include an older revision or a transient failure. The API reads are sequential. Restart totals are cumulative per pod across regular and init containers. The tool never infers a restart rate. Probe events can expire. A READY report with historical warnings warrants inspection.

| Signal | Investigation |
| --- | --- |
| CrashLoopBackOff | Inspect previous container logs, exit reason and startup configuration. |
| PreviousOOMKill | Compare memory use with limits before changing them. |
| ImagePullBackOff or ErrImagePull | Compare image reference, registry reachability and pull authorization. |
| ReadinessProbeFailedEvent | Match the probe path and port to the listening endpoint. Recheck after recovery. |

## Package and test

```sh
docker build -t rollout-check:local .
docker run --rm -i rollout-check:local < examples/ready.json
docker image rm rollout-check:local
```

The non-root image supports offline input. Run live mode on a host with kubectl. No Python packages are required. Run unittest with kubectl installed for the loopback API suite. The three client tests skip when it is absent.

| Files | Responsibility |
| --- | --- |
| rollout.py | CLI and deterministic policy |
| diagnostics.py | Bounded collection and owner correlation |
| examples/ and test_*.py | Synthetic evidence and regression tests |
| lab/ and RUNBOOK.md | Local failure exercise and cleanup |

Future improvement: filter large list responses and track per-revision restart deltas.
