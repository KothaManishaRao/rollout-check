# Incident exercise • Catalog upgrade

A customer sees three available replicas after upgrading catalog. Can the next environment receive the release? Predict each result before running it.

## 1. Reproduce the report

```sh
python3 rollout.py examples/updating.json
python3 rollout.py examples/stalled.json
```

Both snapshots report the same counts. Compare their Progressing conditions. The first is PENDING because replacement is incomplete. In the second the controller has reported a deadline breach. At most one available replica could be updated. The counts cannot establish which pods receive traffic.

**Customer update**

> We’ve paused promotion. Three replicas are available, but only one of four matches the new template and Kubernetes reports a missed progress deadline. We’re checking events for that revision and will confirm service impact separately. We’ll send another update after the next health check.

## 2. Separate evidence from possible causes

For an authorized operator, identify the Deployment's new ReplicaSet, then follow its owner references to the pods. In the local lab the label is app=catalog.

| Observation | Next check |
| --- | --- |
| No new pod | Describe the ReplicaSet. Look for FailedCreate, admission or quota messages. |
| Pending pod | Describe the pod. Check scheduling constraints and image pull events. |
| Repeated restarts | Check termination reason and previous container logs. Review startup configuration. |
| Running but unready | Compare probe path, port and timing with the application. Check dependencies. |

Use the minimum necessary sanitized evidence. Avoid sharing raw manifests, credentials, environment variables or unreviewed logs. If the release cannot safely continue, escalate to the release owner for an approved fix or rollback.

## 3. Challenge a stale diagnosis

```sh
mkdir -p snapshots
cp examples/stalled.json snapshots/retry.json
python3 rollout.py snapshots/retry.json
```

In VS Code change only metadata.generation to 9, save and rerun the last command. Expect PENDING. The controller has observed generation 8, so its old deadline cannot decide generation 9. Next set observedGeneration to 9 and conditions to an empty list. It remains PENDING because the counts differ.

## 4. Verify the next attempt

```sh
python3 rollout.py examples/stabilizing.json
python3 rollout.py examples/recovered.json --expect-image api=example.org/catalog:v2
python3 rollout.py examples/recovered.json --expect-image api=example.org/catalog:v3
```

Generation 9 specifies a 15-second minimum ready time. Three ready pods and only two available are consistent with that delay. Recheck before concluding why. The recovered sample meets the v2 policy. The same snapshot fails a v3 release. Before promotion, independently check the customer-facing route, expected version and error rate.

## Optional local cluster

Requires Python, a running local Docker engine, [kind](https://kind.sigs.k8s.io/docs/user/quick-start/) and kubectl. Confirm the Docker context is local. Image pulls need internet and local disk space. No cloud subscription is needed. Review the script first. This exercise has not been run against a cluster here.

```sh
bash lab/demo.sh
```

The script creates a uniquely named kind cluster with an isolated kubeconfig. It waits for nginx, changes the HTTP probe to a missing path, and watches for STALLED. With one surge pod and zero allowed unavailable replicas, the old three should remain available. Look for HTTP 404 probe events. The script restores the path, checks READY and deletes the lab on exit after successful cluster creation. It does not expose a public endpoint.

If initial creation fails or the process is forcibly killed, run `kind get clusters`. Remove only the exact new lab name printed by kind with `kind delete cluster --name NAME`. An initial image pull failure is a separate prerequisite issue. A timeout without STALLED fails the exercise.
