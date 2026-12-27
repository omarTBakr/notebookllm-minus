# The app on Kubernetes

A small Kubernetes cluster inside Docker, on one machine, for learning and for load tests. Docker
Compose stays the normal way to run the app: see [`Docker/README.md`](../Docker/README.md). What was
measured here, and what it showed: [`docs/features/20_kubernetes.md`](../docs/features/20_kubernetes.md).

```bash
k8s/cluster.sh up             # create the cluster, build the image, start everything
k8s/cluster.sh autoscale on   # API copies by CPU, document readers by queue length
k8s/cluster.sh status
k8s/cluster.sh deploy         # rebuild the image and roll it out, without downtime
k8s/cluster.sh kubectl …      # the pinned kubectl, on this cluster only
k8s/cluster.sh down           # delete the cluster AND everything stored in it
```

The app is then at <http://localhost:8090>.

**Needs** Docker, 8 GB of free memory, and Ollama on the host with `gemma4:e4b` and `bge-m3`,
listening on an address containers can reach. On a 32 GB laptop, stop the Compose app first.

| Path | Holds |
| --- | --- |
| `base/` | the app, its workers, Postgres, RabbitMQ, Redis and the reranker, in plain YAML |
| `overlays/laptop/` | what only applies to one laptop: Ollama on the host, what is switched off |
| `autoscaling/` | the two scaling rules, added and removed on their own |
| `.tools/` | k3d, kubectl, KEDA and the cluster's own kubeconfig; gitignored |

- k3d, kubectl and KEDA are pinned and checked against their SHA-256. `~/.kube/config` is never touched.
- The database starts empty and passwords are generated into the cluster. No `Docker/env` file and
  no API key is read.
- `NLM_K8S_PORT` and `NLM_K8S_MEMORY` change the port and the memory limit.
