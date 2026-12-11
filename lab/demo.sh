#!/usr/bin/env bash
# Deliberately break a probe inside a disposable kind cluster.
set -euo pipefail
cd "$(dirname "$0")/.."
for tool in docker kind kubectl python3; do
  command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 2; }
done
case "${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}')}" in
  unix://*) ;;
  *) echo "Select a local Docker socket first." >&2; exit 2 ;;
esac
export KIND_EXPERIMENTAL_PROVIDER=docker
tmp=$(mktemp -d)
export KUBECONFIG="$tmp/config"
name="rollout-lab-$$-$RANDOM"
cleanup() {
  kind delete cluster --name "$name" || echo "Cleanup failed for $name" >&2
  rm -f "$KUBECONFIG"
  rmdir "$tmp" || true
}
kind create cluster --name "$name" --kubeconfig "$KUBECONFIG" --wait 120s
trap cleanup EXIT
k() { kubectl --kubeconfig "$KUBECONFIG" --context "kind-$name" -n default "$@"; }
check_snapshot() {
  python3 rollout.py --live catalog --context "kind-$name" -n default --expect-image api=nginx:1.28-alpine
}
k apply -f lab/catalog.yaml
k rollout status deployment/catalog --timeout=180s
check_snapshot
k patch deployment catalog --type=json -p='[{"op":"replace","path":"/spec/template/spec/containers/0/readinessProbe/httpGet/path","value":"/missing-health"}]'
for attempt in {1..50}; do
  rc=0
  result=$(check_snapshot) || rc=$?
  echo "$result"
  if [[ "$rc" == 1 && "$result" == STALLED* ]]; then break; fi
  if [[ "$rc" -gt 1 ]]; then exit "$rc"; fi
  sleep 3
done
k get rs,pods -l app=catalog
k get events --field-selector reason=Unhealthy
[[ "$result" == STALLED* ]] || { echo "Expected STALLED" >&2; exit 1; }
# Restore the original probe explicitly. The checker never makes changes.
k patch deployment catalog --type=json -p='[{"op":"replace","path":"/spec/template/spec/containers/0/readinessProbe/httpGet/path","value":"/"}]'
k rollout status deployment/catalog --timeout=180s
check_snapshot
