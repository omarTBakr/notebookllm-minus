"""The Kubernetes files agree with Compose, the settings, and each other.

Read as YAML, not rendered: kubectl is not needed here. CI renders them.
"""

import re
from pathlib import Path

import yaml

from shared.utils.config import Settings

ROOT = Path(__file__).resolve().parents[2]
K8S = ROOT / "k8s"
QUEUE = re.compile(r"-Q \"?\$+\{?CELERY_PROJECT_NAME\}?\.(\w+)")


def documents(path: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((K8S / path).read_text()) if d]


def compose() -> dict:
    return yaml.safe_load((ROOT / "Docker/docker-compose.yml").read_text())["services"]


def workers() -> dict[str, dict]:
    return {d["metadata"]["name"]: d for d in documents("base/workers.yaml")}


def container(deployment: dict) -> dict:
    return deployment["spec"]["template"]["spec"]["containers"][0]


def environment(path: str) -> dict[str, str]:
    lines = (K8S / path).read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def pool(spec: dict) -> int:
    values = {e["name"]: e.get("value") for e in spec["env"]}
    return int(values["POSTGRES_POOL_SIZE"]) + int(values["POSTGRES_MAX_OVERFLOW"])


def test_every_queue_compose_consumes_has_a_worker():
    """A queue without a worker accepts jobs that nothing will ever run."""
    in_compose = {m[1] for s in compose().values() if (m := QUEUE.search(str(s.get("command"))))}
    in_cluster = {QUEUE.search(container(d)["command"][-1])[1] for d in workers().values()}

    assert in_compose and in_cluster == in_compose


def test_celery_receives_the_stop_signal_itself():
    for deployment in [*workers().values(), *documents("base/beat.yaml")]:
        assert container(deployment)["command"][-1].startswith("exec celery ")


def test_only_the_guardrail_workers_reserve_jobs_ahead():
    """A worker added by autoscaling must find the waiting jobs still waiting."""
    for name, deployment in workers().items():
        if "guardrail" not in name:
            assert "--prefetch-multiplier=1" in container(deployment)["command"][-1], name


def test_there_is_exactly_one_scheduler():
    (beat,) = documents("base/beat.yaml")
    assert beat["spec"]["replicas"] == 1
    assert beat["spec"]["strategy"]["type"] == "Recreate"
    scaled = [d["spec"]["scaleTargetRef"]["name"] for d in _scalers()]
    assert "beat" not in scaled


def _scalers() -> list[dict]:
    found = documents("autoscaling/api.yaml") + documents("autoscaling/worker-process.yaml")
    return [d for d in found if "scaleTargetRef" in d["spec"]]


def test_connections_at_full_scale_fit_in_postgres():
    most = {}
    for d in _scalers():
        spec = d["spec"]
        most[spec["scaleTargetRef"]["name"]] = spec.get("maxReplicas") or spec["maxReplicaCount"]

    api = next(d for d in documents("base/api.yaml") if d["kind"] == "Deployment")
    # One more of each, for the extra copy an update starts.
    total = (most["api"] + 1) * pool(container(api))

    per_process = pool(container(documents("base/worker-common.yaml")[0]))
    for name, deployment in workers().items():
        processes = int(re.search(r"--concurrency=(\d+)", container(deployment)["command"][-1])[1])
        total += (most.get(name, 1) + 1) * processes * per_process

    postgres = next(d for d in documents("base/postgres.yaml") if d["kind"] == "StatefulSet")
    limit = int(re.search(r"max_connections=(\d+)", " ".join(container(postgres)["args"]))[1])
    assert total <= limit - 10, f"{total} connections at full scale, {limit} allowed"


def test_the_queue_that_scales_the_readers_is_the_one_they_read():
    (scaled,) = [d for d in _scalers() if d["kind"] == "ScaledObject"]
    queue = scaled["spec"]["triggers"][0]["metadata"]["queueName"]
    reads = QUEUE.search(container(workers()["worker-process"])["command"][-1])[1]
    assert queue == f"{environment('base/app.env')['CELERY_PROJECT_NAME']}.{reads}"


def test_settings_are_real_and_hold_no_secret():
    given = environment("base/app.env") | environment("overlays/laptop/laptop.env")
    assert not set(given) - set(Settings.model_fields)
    assert not [k for k in given if k.endswith(("_KEY", "_PASSWORD", "_TOKEN"))]


def test_the_same_images_as_compose():
    """An upgrade in one place is an upgrade in both."""
    services = compose()
    for path, service in [("postgres", "pgvector"), ("rabbitmq", "rabbitmq"), ("redis", "redis"), ("reranker",) * 2]:
        workload = documents(f"base/{path}.yaml")[-1]
        assert container(workload)["image"] == services[service]["image"]
