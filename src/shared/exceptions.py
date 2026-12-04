"""Domain exceptions raised by the lower layers (models, services).

The rule: low-level code raises a *typed* error describing what went wrong and
knows nothing about HTTP. The boundary — a single handler in ``main.py`` —
reads ``status_code`` off the exception, logs it once, and turns it into a
response. Nothing in between catches broadly or re-wraps.

Always chain when translating a library error, so the original traceback
survives::

    raise DbError("...") from exc
"""

from celery.exceptions import CeleryError as CeleryLibraryError
from kombu.exceptions import OperationalError as BrokerOperationalError
from redis.exceptions import RedisError


class NotebookLLMError(Exception):
    """Base for every error this application raises deliberately."""

    status_code: int = 500


class InvalidInputError(NotebookLLMError):
    """The caller sent something we can't work with."""

    status_code = 400


class NotFoundError(NotebookLLMError):
    """The requested resource does not exist."""

    status_code = 404


class DbError(NotebookLLMError):
    """The database is unreachable or rejected the operation."""

    status_code = 503


class DbConnectionError(DbError):
    """The database connection could not be established or was lost."""

    pass


class CeleryError(NotebookLLMError):
    """The background-task broker or result backend is unavailable."""

    status_code = 503


class CeleryBrokerError(CeleryError):
    """A task could not be submitted to the Celery broker."""

    pass


class CeleryResultError(CeleryError):
    """A task state or result could not be read from Celery."""

    pass


class CeleryTaskError(CeleryError):
    """A Celery task failed before it could return its application result."""

    pass


# Celery publishes through Kombu, so broker failures can come from either
# library. Keep the boundary tuples here instead of scattering library details
# through route and task modules.
#
# RuntimeError is deliberately NOT in this tuple. It is not something kombu
# raises for an unreachable broker, and catching it turns any ordinary
# programming error inside .delay() into a 503 "broker unavailable" — the
# wrong status, pointing the reader at the wrong system.
CELERY_BROKER_EXCEPTIONS = (
    CeleryLibraryError,
    BrokerOperationalError,
    ConnectionError,
    TimeoutError,
)

# Reading a result talks to the *backend* (Redis), not the broker, and redis-py
# raises its own hierarchy: RedisError derives straight from Exception, so
# none of the tuple above catches a Redis outage. Without this the status
# endpoints answer 500 on a backend that is merely down, when the whole point
# of CeleryError is to say 503.
CELERY_RESULT_EXCEPTIONS = CELERY_BROKER_EXCEPTIONS + (RedisError,)


class ProcessingError(NotebookLLMError):
    """A document could not be turned into chunks."""

    status_code = 500


# --- specific errors ---------------------------------------------------------


class ProjectNotFoundError(NotFoundError):
    """No project matches the given project_id."""


class UploadedFileNotFoundError(NotFoundError):
    """The named file does not exist in the project's directory."""


class AssetNotFoundError(NotFoundError):
    """No asset matches the given asset_id."""


class DuplicateAssetError(NotebookLLMError):
    """This notebook already holds a document with these exact bytes.

    409 rather than 400: the request is well formed and would have been
    accepted a moment ago — it conflicts with what is already stored. The UI
    shows the message as-is, so it names the document the user already has.
    """

    status_code = 409


class UserNotFoundError(NotFoundError):
    """No user matches the given user_id, or it is not the caller's.

    Also what another user's id looks like from the outside: ownership
    failures answer 404, never 403, so a response cannot confirm that someone
    else's account, notebook or source exists.
    """


class AuthenticationError(NotebookLLMError):
    """Not signed in, or the credentials were wrong.

    401. The message never says which of email or password was wrong, so a
    failed login cannot be used to find out which emails have accounts.
    """

    status_code = 401


class LoginThrottledError(NotebookLLMError):
    """Too many failed logins for this email; try again later."""

    status_code = 429


class DuplicateEmailError(NotebookLLMError):
    """An account with this email already exists."""

    status_code = 409


class SessionNotFoundError(NotFoundError):
    """No session matches the given session_id."""


class ChatNotFoundError(NotFoundError):
    """No chat matches the given chat_id."""


class InvalidFileError(InvalidInputError):
    """An upload failed validation (wrong content type, too large)."""


class UnsupportedFileTypeError(InvalidInputError):
    """No loader is registered for this file extension."""


class LinkSourceError(InvalidInputError):
    """A link could not become a source: unreachable, refused, not a PDF or an
    article, or a video with no transcript. The message is written for the user
    who pasted the link, since it is shown to them as it stands."""


class ExtractionError(ProcessingError):
    """A loader could not read the file's text."""


class ChunkingError(ProcessingError):
    """The text splitter rejected the document or its parameters."""


# --- LLM & vector store -----------------------------------------------------


class LLMProviderError(NotebookLLMError):
    """An upstream LLM vendor failed, timed out, or returned nothing usable.

    502 rather than 500: the fault is with a service we depend on, not with
    this application, and the distinction matters when reading logs.
    """

    status_code = 502


class StructuredOutputError(LLMProviderError):
    """A model would not return output matching the schema it was given.

    A subclass of LLMProviderError, and 502 with it, for the same reason: the
    prompt carried the JSON Schema and asked for nothing else, so output that
    still does not parse after a retry is the vendor failing to follow a
    contract rather than a fault in this application.

    Carries the last raw text so a log line can show what actually came back —
    without it, "validation failed" is unactionable.
    """

    def __init__(self, message: str, raw: str = "") -> None:
        super().__init__(message)
        self.raw = raw


class SpeechUnavailableError(NotebookLLMError):
    """Voice mode is switched off (SPEECH_PROVIDER), or the speech service is unreachable."""

    status_code = 503


class UnsupportedProviderError(InvalidInputError):
    """A factory was asked for a backend it has no implementation for.

    Also raised when the named backend exists but its API key is missing —
    from the factory's point of view it cannot be built either way.
    """


class EmbeddingError(ProcessingError):
    """Turning chunks into vectors failed, or returned the wrong number."""
