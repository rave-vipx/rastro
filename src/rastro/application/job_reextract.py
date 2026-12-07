"""Re-run a job's current recipe offline over archived page bodies (ADR 0043).

No acquisition port is built and nothing is fetched. Each URL source reads its latest archived
page; the results go through the normal dataset load and are recorded with the ``reextract``
strategy. A source with no archived page is reported as ``missing_archive``, never as an empty
success, and leaves the dataset untouched.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import rastro
from rastro.application.active_recipes import active_job
from rastro.application.dataset_load import load_stream
from rastro.application.dataset_open import dataset_location, open_dataset
from rastro.application.job_archive import archive_for, check_archive, url_sources
from rastro.application.job_loader import load_job, recipe_memory_path
from rastro.application.pagination_records import deduplicate_pages
from rastro.application.run_lock import dataset_lock
from rastro.application.run_report import report_for_load
from rastro.domain.dataset import ChangeKind
from rastro.domain.job_archive import ArchivedPage
from rastro.domain.job_load import JobLoadResult, LoadedSource
from rastro.domain.job_results import JobRunResult
from rastro.domain.jobs import Job, UrlJobSource
from rastro.domain.models import (
    ConfigurationError,
    ExtractionResult,
    Issue,
    Limits,
    Metrics,
    Outcome,
    schema_fingerprint,
)
from rastro.ports.archive import PageArchive

STRATEGY = "reextract"


def _since(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ConfigurationError(
            "--since must be an ISO 8601 time", hint="For example 2026-12-01T00:00:00Z."
        ) from None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _missing(job: Job, item: UrlJobSource, fingerprint: str) -> ExtractionResult[Any]:
    source = (item.region or job.region).to_source(item.url)
    now = datetime.now(UTC)
    return ExtractionResult(
        job_id=str(uuid4()),
        status=Outcome.MISSING_DATA,
        source_url=source.evidence_url,
        locale=source.locale,
        timezone=source.timezone,
        schema_fingerprint=fingerprint,
        started_at=now,
        completed_at=now,
        records=(),
        issues=(Issue(code="missing_archive"),),
        metrics=Metrics(
            input_bytes=0,
            candidates=0,
            accepted=0,
            rejected=0,
            extraction_seconds=0,
            validation_seconds=0,
            total_seconds=0,
        ),
    )


def _extract(
    client: rastro.Rastro,
    job: Job,
    item: UrlJobSource,
    page: ArchivedPage,
    archive: PageArchive,
) -> ExtractionResult[Any]:
    extractor = client.extract_json if item.representation == "json" else client.extract_html
    result = extractor(
        archive.body(page.digest),
        source=(item.region or job.region).to_source(item.url),
        schema=job.build_schema(),
        recipe=item.recipe or job.recipe,
        context=job.context,
        recipe_version=job.recipe_version,
    )
    return deduplicate_pages(result, job.dataset)


def reextract_job_file(
    path: str | Path, *, since: str | None = None, allow_absolute_paths: bool = False
) -> JobLoadResult:
    """Load the dataset from archived pages with the job's current recipes; offline.

    Raises ``ConfigurationError`` when the archive is off or holds no page.
    """
    file = Path(path)
    job = load_job(file, allow_absolute_paths=allow_absolute_paths)
    if check_archive(job) is None:
        raise ConfigurationError(
            "The job's archive is not enabled",
            location="archive",
            hint="Set [archive] enabled = true and run `rastro job load` first.",
        )
    assert job.dataset is not None
    spec = job.dataset
    floor = _since(since)
    raw_path = dataset_location(file, job, allow_absolute_paths=allow_absolute_paths)
    archive = archive_for(raw_path, job)
    latest = {p.url: p for p in archive.pages(spec.name, since=floor)}
    if not latest:
        raise ConfigurationError(
            "The archive holds no page" + (" since that time" if floor else ""),
            location="archive",
            hint="Run `rastro job load` with [archive] enabled to keep pages.",
        )
    active, _ = active_job(job, base_dir=file.parent, allow_absolute_paths=allow_absolute_paths)
    memory = recipe_memory_path(
        job, base_dir=file.parent, allow_absolute_paths=allow_absolute_paths
    )
    client = rastro.Rastro(
        limits=job.limits or Limits(),
        repository=rastro.SQLiteRecipeRepository(memory) if memory is not None else None,
    )
    fingerprint = schema_fingerprint(job.build_schema())
    results: list[ExtractionResult[Any]] = []
    found: list[ExtractionResult[Any]] = []
    for item in url_sources(active):
        page = latest.get((item.region or job.region).to_source(item.url).evidence_url)
        if page is None:
            results.append(_missing(job, item, fingerprint))
            continue
        found.append(_extract(client, active, item, page, archive))
        results.append(found[-1])
    summary = JobRunResult.from_results(schema_fingerprint=fingerprint, results=results)
    with (
        dataset_lock(raw_path, timeout_seconds=60.0, source_count=len(results)),
        open_dataset(job, raw_path) as store,
    ):
        loaded = (
            load_stream(
                spec,
                [f.name for f in job.fields],
                found,
                store,
                summary=lambda: summary.job,
                current={r.source_url for r in results},
                rules=job.consistency,
                required=[f.name for f in job.fields if f.required],
                job=job,
                strategy=STRATEGY,
            )
            if found
            else JobLoadResult.model_construct(
                dataset=spec.name,
                job=summary.job,
                sources=(),
                stale_sources=(),
                status="failed",
            )
        )
    return _with_missing(loaded, summary, file.name, skipped=len(job.sources) - len(results))


def _with_missing(
    loaded: JobLoadResult,
    run: JobRunResult[Any],
    name: str,
    *,
    skipped: int,
) -> JobLoadResult:
    """Interleave the sources that had no page, untouched in the dataset, in job order."""
    stored = iter(loaded.sources)
    sources = tuple(
        next(stored)
        if not any(i.code == "missing_archive" for i in result.issues)
        else LoadedSource(
            source_url=result.source_url,
            status=result.status,
            counts=dict.fromkeys(ChangeKind, 0),
            issues=result.issues,
        )
        for result in run.results
    )
    loaded = loaded.model_copy(update={"sources": sources})
    notes = (f"reextract skipped {skipped} file sources",) if skipped else ()
    report = report_for_load(name, run, loaded).model_copy(
        update={"origin": "reextract", "notes": notes}
    )
    return loaded.model_copy(update={"report": report})
