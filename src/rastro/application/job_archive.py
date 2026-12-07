"""Keep the fetched bodies of a job load, within the job's `[archive]` limits (ADR 0043).

The archive is evidence, not output: a failure to archive never fails the run. It becomes a
note on the run report. Pages fetched with credentials are not kept unless the operator
granted ``archive_sessions``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from rastro.application.archive_capture import CapturedPage
from rastro.application.operator_trust import current_grants, current_origin
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.job_archive import ArchiveSpec
from rastro.domain.jobs import FileJobSource, Job, UrlJobSource
from rastro.domain.models import ConfigurationError, RastroError
from rastro.ports.archive import PageArchive

_TYPES = {"html": "text/html", "json": "application/json"}


def check_archive(job: Job) -> ArchiveSpec | None:
    """The enabled archive spec, or None; Postgres datasets cannot archive in 1.2."""
    spec = job.archive
    if spec is None or not spec.enabled:
        return None
    if job.dataset is None:
        raise ConfigurationError("[archive] needs a [dataset] block", location="archive")
    if job.dataset.backend != "sqlite":
        raise ConfigurationError(
            "archive needs a SQLite dataset", location="archive", hint="Use backend = sqlite."
        )
    return spec


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _authenticated(job: Job) -> tuple[bool, frozenset[str]]:
    """Whether every page used a credential session, and the hosts that sent an auth header."""
    policy = job.acquisition
    if policy is None:
        return False, frozenset()
    session = policy.session or policy.browser.session_profile is not None
    return session, frozenset(entry.host for entry in policy.auth)


def archive_pages(
    job: Job,
    archive: PageArchive,
    pages: Sequence[CapturedPage],
    spec: ArchiveSpec,
    *,
    now: datetime | None = None,
) -> tuple[str, ...]:
    """Archive ``pages`` of URL sources, evict, and return report notes (never raises)."""
    assert job.dataset is not None
    now = now or datetime.now(UTC)
    local = {s.resolved_source_url() for s in job.sources if isinstance(s, FileJobSource)}
    fetched = {p.url: p for p in pages if p.url not in local}.values()
    session, hosts = _authenticated(job)
    granted = current_grants().allows("archive_sessions", current_origin())
    run_id, skipped = uuid4().hex[:16], 0
    try:
        for page in fetched:
            if not granted and (session or _host(page.url) in hosts):
                skipped += 1
                continue
            archive.put(
                job.dataset.name,
                page.url,
                page.url,
                page.body,
                fetched_at=now,
                content_type=_TYPES[page.representation],
                status=200,
                run_id=run_id,
            )
        archive.evict(job.dataset.name, spec, now)
    except (DatasetStorageError, RastroError, OSError):
        return ("archive failed: pages were not kept",)
    return (f"archive skipped {skipped} authenticated pages",) if skipped else ()


def url_sources(job: Job) -> list[UrlJobSource]:
    return [s for s in job.sources if isinstance(s, UrlJobSource)]


def archive_for(raw_path: Path, job: Job) -> PageArchive:
    from rastro.adapters.sqlite_archive import SQLitePageArchive

    return SQLitePageArchive(raw_path, limits=job.limits)
