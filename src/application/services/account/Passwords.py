"""Password hashing that does not hold up the rest of the API.

argon2 is slow and uses 64 MB a time on purpose. On the event loop it stops
every other request, so it runs on threads of its own, as many as WORKERS and
no more: the default pool has enough threads for a burst of sign-ins to use up
a container's memory.
"""

import asyncio
import secrets
from concurrent.futures import ThreadPoolExecutor

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

WORKERS = 2


class Passwords:
    def __init__(self, workers: int = WORKERS) -> None:
        self._hasher = PasswordHasher()
        self._threads = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="password")
        # Taken by whoever wants to do something at the moment a thread is free,
        # which waiting in the executor's own queue does not allow.
        self.turn = asyncio.Semaphore(workers)
        # Verified against when the email is unknown, so that path costs the same.
        self.dummy_hash = self._hasher.hash("not-a-real-password-" + secrets.token_hex(8))

    async def hash(self, password: str) -> str:
        async with self.turn:
            return await self._run(self._hasher.hash, password)

    async def verify(self, password_hash: str, password: str) -> bool:
        async with self.turn:
            return await self.verify_in_turn(password_hash, password)

    async def verify_in_turn(self, password_hash: str, password: str) -> bool:
        """verify() for a caller that already holds `turn`."""
        return await self._run(self._verify, password_hash, password)

    def needs_rehash(self, password_hash: str) -> bool:
        return self._hasher.check_needs_rehash(password_hash)

    def _verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password or "")
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    async def _run(self, work, *args):
        return await asyncio.get_running_loop().run_in_executor(self._threads, work, *args)


PASSWORDS = Passwords()
