"""Failed sign-ins per email inside a sliding window, shared by every API copy.

The count lives in the Redis the task results already use. Counted per process,
N copies of the API would allow N times the guesses. When Redis cannot be
reached the process falls back to its own count: a weaker limit, never none,
and never a sign-in refused because Redis is down.
"""

import hashlib
import threading
import uuid
from collections import defaultdict, deque
from time import monotonic, time

from redis.asyncio import Redis
from redis.exceptions import RedisError

from shared.utils import get_logger, get_settings

# A sign-in waits at most about this long on a Redis that does not answer, and
# after that one wait the process leaves Redis alone for a while.
_TIMEOUT_S = 0.5
_RETRY_AFTER_S = 30.0


class FailedLogins:
    """Every failure is counted in Redis and in this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._redis_down_until = 0.0
        self.logger = get_logger(type(self).__module__)

    async def locked(self, email: str, limit: int, window_s: float) -> bool:
        async def count(redis: Redis) -> int:
            key = self._key(email)
            await redis.zremrangebyscore(key, "-inf", time() - window_s)
            return await redis.zcard(key)

        shared = await self._shared(count)
        if shared is None:
            with self._lock:
                shared = len(self._trim(email, window_s))
        return shared >= limit

    async def record(self, email: str, window_s: float) -> None:
        with self._lock:
            self._trim(email, window_s).append(monotonic())

        async def add(redis: Redis) -> None:
            key = self._key(email)
            async with redis.pipeline(transaction=True) as pipe:
                # A unique member, so two failures in one instant count twice.
                pipe.zadd(key, {uuid.uuid4().hex: time()})
                pipe.expire(key, int(window_s) + 1)
                await pipe.execute()

        await self._shared(add)

    async def clear(self, email: str) -> None:
        with self._lock:
            self._failures.pop(email, None)
        await self._shared(lambda redis: redis.delete(self._key(email)))

    def reset(self) -> None:
        """Forget this process's own state. For tests."""
        with self._lock:
            self._failures.clear()
        self._redis_down_until = 0.0

    # --- internals ---------------------------------------------------------------

    @staticmethod
    def _key(email: str) -> str:
        # Hashed, so the addresses people try are not readable in Redis.
        return "auth:failed_logins:" + hashlib.sha256(email.encode()).hexdigest()

    def _client(self) -> Redis:
        return Redis.from_url(
            get_settings().celery_result_backend_url,
            socket_connect_timeout=_TIMEOUT_S,
            socket_timeout=_TIMEOUT_S,
        )

    async def _shared(self, call):
        """What `call` returns, or None when Redis is unreachable.

        One connection per call: sign-ins are rare, and a kept client would be
        tied to the event loop that opened it.
        """
        if monotonic() < self._redis_down_until:
            return None
        try:
            async with self._client() as redis:
                return await call(redis)
        except (RedisError, OSError) as exc:
            self._redis_down_until = monotonic() + _RETRY_AFTER_S
            self.logger.warning("Counting failed sign-ins in this process only: %s", exc)
            return None

    def _trim(self, email: str, window_s: float) -> deque[float]:
        attempts = self._failures[email]
        cutoff = monotonic() - window_s
        while attempts and attempts[0] < cutoff:
            attempts.popleft()
        return attempts


FAILED_LOGINS = FailedLogins()
