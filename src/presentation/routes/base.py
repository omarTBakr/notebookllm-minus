import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from presentation.dependencies import ping_database
from shared.exceptions import DbConnectionError
from shared.utils import Settings, get_settings

base_router = APIRouter(prefix="/base", tags=["base"])

# Under the probe's own timeout, so a hung database is reported and not just silent.
_READY_TIMEOUT_S = 3.0


@base_router.get("/health")
async def health_check(app_settings: Settings = Depends(get_settings)):

    application_name = app_settings.APPLICATION_NAME
    app_version = app_settings.APP_VERSION

    return {"application_name": application_name, "app_version": app_version}


@base_router.get("/ready")
async def readiness_check(request: Request):
    """Whether this copy can serve a request now: its database answers.

    Apart from /health on purpose. A copy that fails this one is taken out of
    traffic; a copy that fails /health is restarted, which would not bring a
    database back.
    """
    try:
        await asyncio.wait_for(ping_database(request), _READY_TIMEOUT_S)
    except (DbConnectionError, TimeoutError):
        return JSONResponse({"ready": False}, status_code=503)
    return {"ready": True}
