"""Conversations: users, sessions, chats, documents, and the answer stream.

Every route here needs a signed-in user (session cookie) and only reaches
that user's own data: see presentation/auth.py, applied to the whole router.

Sub-modules
-----------
users    — the signed-in user's profile (self only)
sessions — session CRUD
chats    — notebook CRUD
assets   — document upload, source selection, asset preview
models   — model catalogue + per-chat model / settings tuning
messages — message listing + streaming answer endpoint
memory   — `/memory` command handling, and the memory-search endpoint
studio   — generated study material: flashcard decks and quizzes
visualization — which operations tools the Visualization view shows
voice    — voice mode: the voice picker, and the WebSocket for a spoken conversation
"""

from fastapi import APIRouter, Depends

from presentation.auth import enforce_ownership, require_user

from .app_settings import app_settings_router
from .assets import assets_router
from .chats import chats_router
from .memory import memory_router
from .messages import messages_router
from .models import models_router
from .sessions import sessions_router
from .studio import studio_router
from .users import users_router
from .visualization import visualization_router
from .voice import voice_router

# Order matters: require_user sets request.state.user, which
# enforce_ownership reads.
chat_router = APIRouter(
    prefix="/chat",
    tags=["chat"],
    dependencies=[Depends(require_user), Depends(enforce_ownership)],
)

chat_router.include_router(users_router)
chat_router.include_router(sessions_router)
chat_router.include_router(chats_router)
chat_router.include_router(assets_router)
chat_router.include_router(models_router)
chat_router.include_router(messages_router)
chat_router.include_router(memory_router)
chat_router.include_router(studio_router)
chat_router.include_router(visualization_router)
chat_router.include_router(voice_router)
chat_router.include_router(app_settings_router)

__all__ = ["chat_router"]
