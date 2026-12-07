"""The job's `[archive]` table: an opt-in, bounded keep of fetched page bodies (ADR 0043)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pydantic import Field, StrictBool, StrictInt

from rastro.domain.job_contract import RedactedContract

__all__ = ["ArchiveSpec", "ArchivedPage"]


class ArchiveSpec(RedactedContract):
    """Keep each fetched body of a job's URL sources so `rastro job reextract` can replay them.

    Off unless ``enabled = true``. The archive never holds headers or cookies, and pages of
    authenticated sessions are skipped unless the operator grants ``archive_sessions``.
    Eviction runs after every run: by age, then oldest first until size and page count fit.
    """

    enabled: StrictBool = False
    max_mb: StrictInt = Field(default=200, ge=1, le=10_240)
    max_days: StrictInt = Field(default=30, ge=1, le=3_650)
    max_pages: StrictInt = Field(default=5_000, ge=1, le=1_000_000)


@dataclass(frozen=True)
class ArchivedPage:
    """One archived body: where it came from, when, and the digest that names its file."""

    source: str
    url: str
    fetched_at: datetime
    digest: str
    content_type: str
    status: int
    size: int
    run_id: str
