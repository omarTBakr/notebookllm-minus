"""The global guardrails switch: /chat/app-settings and what an answer reads.

One value for every notebook and every user, changed from chat settings by any
signed-in user. Unset, it is GUARDRAILS_ENABLED from .env.
"""

from types import SimpleNamespace

from application.services import AppSettingsService
from application.services.core.AppSettingsService import CACHE_S, GUARDRAILS_ENABLED
from presentation import dependencies as deps
from shared.utils import get_settings
from tests.support.db import FakeAppSettingsRepository


async def test_it_needs_a_session(anon_client):
    assert (await anon_client.get("/chat/app-settings")).status_code == 401
    assert (await anon_client.put("/chat/app-settings", json={"guardrails_enabled": False})).status_code == 401


async def test_unset_it_follows_the_env(client, seed, monkeypatch):
    monkeypatch.setattr(get_settings(), "GUARDRAILS_ENABLED", True)

    body = (await client.get("/chat/app-settings")).json()

    assert body == {"guardrails_enabled": True, "source": "env"}


async def test_switching_it_off_is_stored_and_wins_over_the_env(client, seed, fake_db, monkeypatch):
    monkeypatch.setattr(get_settings(), "GUARDRAILS_ENABLED", True)

    put = await client.put("/chat/app-settings", json={"guardrails_enabled": False})

    assert put.status_code == 200
    assert put.json() == {"guardrails_enabled": False, "source": "db"}
    assert (await client.get("/chat/app-settings")).json()["guardrails_enabled"] is False
    assert fake_db.app_settings().items[GUARDRAILS_ENABLED] is False
    assert fake_db.app_settings().changed_by[GUARDRAILS_ENABLED]


async def test_a_bad_body_is_refused(client, seed):
    assert (await client.put("/chat/app-settings", json={"guardrails_enabled": "maybe"})).status_code == 422
    assert (await client.put("/chat/app-settings", json={})).status_code == 422


async def test_the_notebook_carries_the_switch_for_the_settings_modal(client, seed):
    await client.put("/chat/app-settings", json={"guardrails_enabled": True})

    body = (await client.get(f"/chat/chats/{seed['chat']}")).json()

    assert body["guardrails_enabled"] is True


async def test_other_processes_see_a_change_once_the_cache_expires():
    repository = FakeAppSettingsRepository()
    now = [0.0]
    reader = AppSettingsService(repository, cache={}, clock=lambda: now[0])
    writer = AppSettingsService(repository, cache={})

    assert await reader.guardrails_enabled() is bool(get_settings().GUARDRAILS_ENABLED)
    await writer.set_guardrails(True, "u1")
    now[0] = CACHE_S / 2
    assert (await reader.guardrails())["source"] == "env", "still cached"
    now[0] = CACHE_S + 0.1
    assert await reader.guardrails_enabled() is True


def test_answers_get_guardrails_only_when_the_switch_is_on():
    request = SimpleNamespace(app=SimpleNamespace(guardrail_dispatcher=object()))

    assert deps.guardrails(request, None, False) == {}
    built = deps.guardrails(request, None, True)
    assert set(built) == {"input_guardrail", "output_guardrail"}
