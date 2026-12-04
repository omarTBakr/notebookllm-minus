"""Settings for the whole app, changed from chat settings by any signed-in user.

    GET  /chat/app-settings
         {"guardrails_enabled": bool, "source": "db" | "env",
          "web_search_provider": "searxng" | "tavily" | "", "web_search_providers": [...]}
    PUT  /chat/app-settings   any of {"guardrails_enabled": bool, "web_search_provider": str}

Guardrails switched off answer faster (no check on the question, none on the
answer as it streams), for every notebook and every user. "source" says
whether the guardrails value was set here ("db") or still comes from
GUARDRAILS_ENABLED.

The search engine is one of "web_search_providers": the engines this server
has set up (SearXNG at SEARXNG_URL, Tavily once TAVILY_API_KEY is set). Empty
while web search is off (WEB_SEARCH_PROVIDER="").
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from presentation import dependencies as deps
from presentation.auth import current_user

from ..schemas import AppSettingsRequest

app_settings_router = APIRouter()


async def _body(http_request: Request) -> dict:
    guardrails = await deps.app_settings(http_request).guardrails()
    engine = await deps.web_search_choice(http_request)
    return {
        "guardrails_enabled": guardrails["enabled"],
        "source": guardrails["source"],
        "web_search_provider": engine["provider"],
        "web_search_providers": engine["providers"],
    }


@app_settings_router.get("/app-settings")
async def get_app_settings(http_request: Request):
    return JSONResponse(status_code=200, content=await _body(http_request))


@app_settings_router.put("/app-settings")
async def put_app_settings(request: AppSettingsRequest, http_request: Request):
    user_id = getattr(current_user(http_request), "user_id", None)
    service = deps.app_settings(http_request)
    if request.web_search_provider is not None:
        available = deps.web_search_providers(http_request)
        try:
            await service.set_web_search(request.web_search_provider, available, user_id)
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"detail": str(exc)})
    if request.guardrails_enabled is not None:
        await service.set_guardrails(request.guardrails_enabled, user_id)
    return JSONResponse(status_code=200, content=await _body(http_request))
