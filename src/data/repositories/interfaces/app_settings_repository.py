from abc import ABC, abstractmethod
from typing import Any


class AppSettingsRepository(ABC):
    """Settings that hold for the whole app, every user and notebook: key -> JSON value."""

    @abstractmethod
    async def get(self, key: str) -> Any | None:
        """The stored value, or None when the key was never set."""
        pass

    @abstractmethod
    async def set(self, key: str, value: Any, user_id: str | None = None) -> None:
        """Store *value* under *key*, noting who changed it."""
        pass
