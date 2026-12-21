#!/usr/bin/env bash
# Disposable local stack only. Never apply the CI overlay to the active dev context.
set -euo pipefail
cd "$(dirname "$0")/.."
export KIND_CLUSTER_NAME="${KIND_CLUSTER_NAME:-fpl-local}"
export KUBECONFIG="${TMPDIR:-/tmp}/${KIND_CLUSTER_NAME}.kubeconfig"
export KEEP_CLUSTER=1 SKIP_KIND_BOOTSTRAP=0
./scripts/test-integration-kind.sh

if [[ "${WITH_ASSISTANT:-0}" == 1 ]]; then
  docker build -t fpl-llm:dev llm-service
  kind load docker-image fpl-llm:dev --name "$KIND_CLUSTER_NAME"
  kubectl -n fpl create secret generic assistant-auth \
    --from-literal=JWT_SECRET=ci-jwt-secret-not-for-production-use \
    --from-literal=INTERNAL_API_TOKEN=ci-internal-token
  kubectl apply -k infra/k8s/assistant
  kubectl -n fpl rollout status deployment/llm-service --timeout=300s
  echo "Assistant at http://localhost:5002. Load articles before asking strategy questions."
fi
echo "Frontend http://localhost:3000   Spring http://localhost:8081   Flask http://localhost:5001"
printf 'export KUBECONFIG=%q\n' "$KUBECONFIG"
printf 'To remove only this disposable cluster: kind delete cluster --name %q\n' "$KIND_CLUSTER_NAME"
