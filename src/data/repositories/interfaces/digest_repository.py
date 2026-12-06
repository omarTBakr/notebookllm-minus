from abc import ABC, abstractmethod

from data.models.digest import DocumentDigest


class DigestRepository(ABC):
    """Each document's digest: its key points, made once, read by Studio.

    One row per document (asset). Derived data: it can always be made again
    from the chunk summaries, and it is deleted wherever the document's chunks
    are, so a re-ingested document never keeps a stale digest.
    """

    @abstractmethod
    async def get(self, asset_id: str) -> DocumentDigest | None:
        """The document's digest, whatever its status."""

    @abstractmethod
    async def claim(self, asset_id: str, project_id: str) -> bool:
        """Start the digest of a document; True for exactly one caller.

        An insert that does nothing when a row exists: the summary batches of
        one document finish together, and only one of them may build it.
        """

    @abstractmethod
    async def save(self, digest: DocumentDigest) -> None:
        """Write a digest, replacing whatever the document had."""

    @abstractmethod
    async def delete_for_asset(self, asset_id: str) -> int:
        """Forget one document's digest. Returns how many rows went."""

    @abstractmethod
    async def delete_for_project(self, project_id: str) -> int:
        """Forget every digest of a notebook. Returns how many rows went."""
