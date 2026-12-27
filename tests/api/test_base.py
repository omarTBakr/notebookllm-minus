"""The smallest possible routes: the app serves without a lifespan, and says when it is ready."""

import asyncio

from presentation.routes import base
from shared.exceptions import DbConnectionError


async def test_health_reports_the_application(client):
    response = await client.get("/base/health")

    assert response.status_code == 200
    assert response.json() == {
        "application_name": "notebookllm-minus-test",
        "app_version": "0.0.0-test",
    }


async def test_ready_when_the_database_answers(client):
    response = await client.get("/base/ready")

    assert response.status_code == 200
    assert response.json() == {"ready": True}


async def test_not_ready_when_the_database_is_down_but_still_healthy(client, fake_db, monkeypatch):
    async def down():
        raise DbConnectionError("no database")

    monkeypatch.setattr(fake_db, "ping", down)

    assert (await client.get("/base/ready")).status_code == 503
    assert (await client.get("/base/health")).status_code == 200


async def test_not_ready_when_the_database_hangs(client, fake_db, monkeypatch):
    async def hangs():
        await asyncio.sleep(30)

    monkeypatch.setattr(fake_db, "ping", hangs)
    monkeypatch.setattr(base, "_READY_TIMEOUT_S", 0.05)

    assert (await client.get("/base/ready")).status_code == 503
