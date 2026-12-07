"""Persistence seam for archived page bodies (ADR 0043); no acquisition or recipe operations."""

from datetime import datetime
from typing import Protocol

from rastro.domain.job_archive import ArchivedPage, ArchiveSpec


class PageArchive(Protocol):
    def put(
        self,
        dataset: str,
        source: str,
        url: str,
        body: str,
        *,
        fetched_at: datetime,
        content_type: str,
        status: int,
        run_id: str,
    ) -> None:
        """Keep one body; the same bytes are stored once however many pages share them."""
        ...

    def pages(
        self, dataset: str, source: str | None = None, since: datetime | None = None
    ) -> tuple[ArchivedPage, ...]:
        """The latest page of each (source, url) fetched at or after ``since``."""
        ...

    def body(self, digest: str) -> str:
        """The archived body; raises ``DatasetStorageError`` when it is missing or altered."""
        ...

    def evict(self, dataset: str, policy: ArchiveSpec, now: datetime) -> int:
        """Apply age, size and page limits in one transaction; return the pages dropped."""
        ...
