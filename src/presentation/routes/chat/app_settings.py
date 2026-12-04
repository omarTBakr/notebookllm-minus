"""Settings for the whole app, changed from chat settings by any signed-in user.

    GET  /chat/app-settings   {"guardrails_enabled": bool, "source": "db" | "env"}
    PUT  /chat/app-settings   {"guardrails_enabled": bool}

Guardrails switched off answer faster (no check on the question, none on the
answer as it streams), for every notebook and every user. "source" says
whether the value was set here ("db") or still comes from GUARDRAILS_ENABLED.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from presentation import dependencies as deps
from presentation.auth import current_user

from ..schemas import AppSettingsRequest

app_settings_router = APIRouter()


def _body(guardrails: dict) -> dict:
    return {"guardrails_enabled": guardrails["enabled"], "source": guardrails["source"]}


@app_settings_router.get("/app-settings")
async def get_app_settings(http_request: Request):
    return JSONResponse(status_code=200, content=_body(await deps.app_settings(http_request).guardrails()))


@app_settings_router.put("/app-settings")
async def put_app_settings(request: AppSettingsRequest, http_request: Request):
    user = current_user(http_request)
    changed = await deps.app_settings(http_request).set_guardrails(
        request.guardrails_enabled, getattr(user, "user_id", None)
    )
    return JSONResponse(status_code=200, content=_body(changed))
