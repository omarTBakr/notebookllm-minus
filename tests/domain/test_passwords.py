"""Password hashing runs beside the event loop, a fixed number at a time."""

import asyncio
import threading
import time

from application.services.account.Passwords import Passwords


async def test_a_password_verifies_against_its_own_hash_only():
    passwords = Passwords()
    stored = await passwords.hash("correct horse battery")

    assert await passwords.verify(stored, "correct horse battery")
    assert not await passwords.verify(stored, "wrong")
    assert not await passwords.verify("not a hash", "correct horse battery")
    assert not await passwords.verify(passwords.dummy_hash, "")


async def test_other_work_goes_on_during_a_slow_check(monkeypatch):
    passwords = Passwords()
    release = threading.Event()
    monkeypatch.setattr(passwords, "_verify", lambda *_: release.wait(5))

    check = asyncio.create_task(passwords.verify("hash", "password"))
    # On the event loop the check would hold up this sleep, and then time out.
    await asyncio.sleep(0.02)
    assert not check.done()
    release.set()
    assert await check is True


async def test_never_more_at_once_than_there_are_workers(monkeypatch):
    passwords = Passwords(workers=2)
    lock, running, most = threading.Lock(), 0, 0

    def slow(*_):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(0.01)
        with lock:
            running -= 1
        return True

    monkeypatch.setattr(passwords, "_verify", slow)
    await asyncio.gather(*(passwords.verify("hash", "password") for _ in range(12)))

    assert most == 2
