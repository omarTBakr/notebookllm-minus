#!/usr/bin/env bash
# The app on a small Kubernetes cluster inside Docker, on this machine.
#
#   k8s/cluster.sh up         create the cluster, build the image, start everything
#   k8s/cluster.sh deploy     rebuild the image and roll it out, without downtime
#   k8s/cluster.sh autoscale on|off
#   k8s/cluster.sh status
#   k8s/cluster.sh kubectl …  the pinned kubectl, on this cluster
#   k8s/cluster.sh down       delete the cluster AND everything stored in it
#
# It has its own empty database and generated passwords. It reads no Docker/env
# file and no API key. k3d and kubectl are pinned and kept in k8s/.tools/
# (gitignored). Needs Docker, and Ollama on the host with gemma4:e4b and bge-m3.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
TOOLS="$HERE/.tools"
CLUSTER=notebookllm
NAMESPACE=notebookllm
PORT="${NLM_K8S_PORT:-8090}"
MEMORY="${NLM_K8S_MEMORY:-8g}"

K3D_VERSION=v5.9.0
K3D_SHA256=06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0
KUBECTL_VERSION=v1.36.8
KUBECTL_SHA256=ce77dd448bc306a1dee7b5913fa805b2dd1d6039340b8032b17be1b1c0c79f4d
K3S_IMAGE=rancher/k3s:v1.36.8-k3s1
KEDA_VERSION=2.21.2
KEDA_SHA256=92f869dfbc7f028cdde5f976dc6d3851d746783c47c2f8f68d8ff689f97c89e0

# Never touch ~/.kube/config, where another cluster may be the current one.
export KUBECONFIG="$TOOLS/kubeconfig"

fetch() { # url sha256 file
    [[ -f "$3" ]] && return
    mkdir -p "$TOOLS"
    echo "Downloading $(basename "$3") ..." >&2
    curl -fsSL -o "$3.part" "$1"
    echo "$2  $3.part" | sha256sum -c --quiet - || { echo "checksum mismatch: $1" >&2; exit 1; }
    chmod +x "$3.part" && mv "$3.part" "$3"
}

tools() {
    K3D="$TOOLS/k3d-$K3D_VERSION"
    KUBECTL="$TOOLS/kubectl-$KUBECTL_VERSION"
    fetch "https://github.com/k3d-io/k3d/releases/download/$K3D_VERSION/k3d-linux-amd64" "$K3D_SHA256" "$K3D"
    fetch "https://dl.k8s.io/release/$KUBECTL_VERSION/bin/linux/amd64/kubectl" "$KUBECTL_SHA256" "$KUBECTL"
}

exists() { "$K3D" cluster get "$CLUSTER" >/dev/null 2>&1; }

build() {
    docker build -f "$ROOT/Docker/services/notebookllm-minus/Dockerfile" -t notebookllm-minus:k8s "$ROOT"
    "$K3D" image import -c "$CLUSTER" notebookllm-minus:k8s
}

secrets() {
    "$KUBECTL" -n "$NAMESPACE" get secret app-secrets >/dev/null 2>&1 && return
    # Hex, so a password needs no escaping in a URL. Kept only in the cluster.
    local db broker cache
    db=$(openssl rand -hex 24) broker=$(openssl rand -hex 24) cache=$(openssl rand -hex 24)
    "$KUBECTL" -n "$NAMESPACE" create -f - <<YAML
apiVersion: v1
kind: Secret
metadata: {name: app-secrets}
stringData:
  POSTGRES_PASSWORD: "$db"
  CELERY_PASSWORD: "$broker"
  CELERY_BACKEND_PASSWORD: "$cache"
  RABBITMQ_MANAGEMENT_URL: "http://appuser:$broker@rabbitmq.$NAMESPACE.svc:15672/%2F"
YAML
}

wait_ready() {
    "$KUBECTL" -n "$NAMESPACE" rollout status statefulset --timeout=300s
    "$KUBECTL" -n "$NAMESPACE" rollout status deployment --timeout=900s
}

up() {
    if ! exists; then
        # 1 GB is kept back for Kubernetes itself. Without it the app's pods can
        # take the last of the memory, and then kubectl gets no answer either.
        "$K3D" cluster create "$CLUSTER" --image "$K3S_IMAGE" --servers 1 --servers-memory "$MEMORY" \
            --port "$PORT:80@loadbalancer" --volume notebookllm-k8s-models:/models \
            --k3s-arg "--kubelet-arg=kube-reserved=memory=1Gi@server:0" \
            --k3s-arg "--kubelet-arg=eviction-hard=memory.available<200Mi@server:0" \
            --kubeconfig-update-default=false --wait
    fi
    "$K3D" kubeconfig get "$CLUSTER" > "$KUBECONFIG" && chmod 600 "$KUBECONFIG"

    # Images already on this machine are copied in, not downloaded again.
    local images=(pgvector/pgvector:0.8.6-pg18-trixie rabbitmq:4.1-management-alpine redis:7.4-alpine
        ghcr.io/ggml-org/llama.cpp:server-b11749) local_images=()
    for image in "${images[@]}"; do
        docker image inspect "$image" >/dev/null 2>&1 && local_images+=("$image")
    done
    [[ ${#local_images[@]} -gt 0 ]] && "$K3D" image import -c "$CLUSTER" "${local_images[@]}"
    build

    fetch "https://github.com/kedacore/keda/releases/download/v$KEDA_VERSION/keda-$KEDA_VERSION.yaml" \
        "$KEDA_SHA256" "$TOOLS/keda-$KEDA_VERSION.yaml"
    # --server-side: KEDA's definitions are too long for the usual apply.
    "$KUBECTL" apply --server-side -f "$TOOLS/keda-$KEDA_VERSION.yaml" >/dev/null

    "$KUBECTL" apply -f "$HERE/base/namespace.yaml"
    secrets
    "$KUBECTL" apply -k "$HERE/overlays/laptop"
    wait_ready
    echo "Ready: http://localhost:$PORT"
}

autoscale() {
    case "${1:-}" in
        on)
            "$KUBECTL" -n keda rollout status deployment --timeout=180s >/dev/null
            "$KUBECTL" apply -k "$HERE/autoscaling" ;;
        off) "$KUBECTL" delete -k "$HERE/autoscaling" --ignore-not-found ;;
        *) echo "usage: cluster.sh autoscale on|off" >&2; exit 1 ;;
    esac
}

tools
case "${1:-}" in
    up) up ;;
    deploy) build; "$KUBECTL" -n "$NAMESPACE" rollout restart deployment; wait_ready ;;
    autoscale) autoscale "${2:-}" ;;
    status) "$KUBECTL" -n "$NAMESPACE" get pods,hpa,scaledobject; "$KUBECTL" top pods -n "$NAMESPACE" ;;
    kubectl) shift; exec "$KUBECTL" "$@" ;;
    down) "$K3D" cluster delete "$CLUSTER"; rm -f "$KUBECONFIG" ;;
    *) sed -n '2,15p' "${BASH_SOURCE[0]}"; exit 1 ;;
esac
