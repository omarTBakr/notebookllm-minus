"""The failed sign-in count: shared through Redis, and still there without it."""

from redis.exceptions import ConnectionError as RedisConnectionError

from application.services.account import LoginLimiter
from application.services.account.LoginLimiter import FailedLogins

EMAIL = "ada@example.com"


class FakeRedis:
    """The few sorted-set commands the limiter uses, over a dict tests share."""

    def __init__(self, store, down=False):
        self.store, self.down = store, down

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    def _check(self):
        if self.down:
            raise RedisConnectionError("refused")

    async def zremrangebyscore(self, key, low, high):
        self._check()
        self.store[key] = {m: s for m, s in self.store.get(key, {}).items() if s > high}

    async def zcard(self, key):
        self._check()
        return len(self.store.get(key, {}))

    async def delete(self, key):
        self._check()
        self.store.pop(key, None)

    def pipeline(self, transaction=True):
        return self

    def zadd(self, key, members):
        self._check()
        self.store.setdefault(key, {}).update(members)

    def expire(self, key, seconds):
        assert seconds > 0

    async def execute(self):
        self._check()


def copies(monkeypatch, store, count=2):
    """`count` API copies talking to one Redis."""
    made = [FailedLogins() for _ in range(count)]
    for limiter in made:
        monkeypatch.setattr(limiter, "_client", lambda: FakeRedis(store))
    return made


async def test_two_copies_share_one_count(monkeypatch):
    one, two = copies(monkeypatch, {})

    await one.record(EMAIL, 60)
    await one.record(EMAIL, 60)
    assert not await two.locked(EMAIL, 3, 60)
    await two.record(EMAIL, 60)

    assert await one.locked(EMAIL, 3, 60)
    assert await two.locked(EMAIL, 3, 60)
    assert not await one.locked("other@example.com", 3, 60)


async def test_signing_in_clears_the_count_everywhere(monkeypatch):
    one, two = copies(monkeypatch, {})
    await one.record(EMAIL, 60)

    await two.clear(EMAIL)

    assert not await one.locked(EMAIL, 1, 60)


async def test_failures_outside_the_window_do_not_count(monkeypatch):
    (one,) = copies(monkeypatch, {}, count=1)
    now = LoginLimiter.time()
    await one.record(EMAIL, 60)

    monkeypatch.setattr(LoginLimiter, "time", lambda: now + 61)

    assert not await one.locked(EMAIL, 1, 60)


async def test_the_address_is_not_readable_in_redis(monkeypatch):
    store = {}
    (one,) = copies(monkeypatch, store, count=1)

    await one.record(EMAIL, 60)

    assert store and not any("ada" in key for key in store)


async def test_without_redis_the_process_still_locks(monkeypatch):
    limiter, dials = FailedLogins(), []

    def client():
        dials.append(1)
        return FakeRedis({}, down=True)

    monkeypatch.setattr(limiter, "_client", client)
    for _ in range(3):
        await limiter.record(EMAIL, 60)

    assert await limiter.locked(EMAIL, 3, 60)
    assert len(dials) == 1  # not dialled again on every attempt


async def test_failures_from_before_redis_went_down_still_count(monkeypatch):
    (limiter,) = copies(monkeypatch, {}, count=1)
    for _ in range(3):
        await limiter.record(EMAIL, 60)

    monkeypatch.setattr(limiter, "_client", lambda: FakeRedis({}, down=True))

    assert await limiter.locked(EMAIL, 3, 60)
