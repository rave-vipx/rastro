"""Keep each load's run trace beside its dataset, with the recipe hash frozen (N58)."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rastro.application.run_trace import Recipe, trace_for_report
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.job_results import JobRunResult
from rastro.domain.repair import recipe_digest
from rastro.domain.run_report import RunReport

__all__ = ["recipe_marks", "store_trace"]

if TYPE_CHECKING:
    from rastro.domain.jobs import Job


def recipe_marks(job: Job, run: JobRunResult[Any]) -> dict[int, Recipe]:
    """Per source index: the hash of the recipe that ran (learned, else the job file's)."""
    marks: dict[int, Recipe] = {}
    selections = {s.source_index: s for s in run.recipes}
    for index, (item, result) in enumerate(zip(job.sources, run.results, strict=False), start=1):
        recipe = result.learned_recipe or item.recipe or job.recipe
        picked = selections.get(index)
        version = result.recipe_version or (picked.recipe_version if picked else None)
        marks[index] = (recipe_digest(recipe) if recipe else None, version)
    return marks


def store_trace(
    path: Path, dataset: str, job: Job, run: JobRunResult[Any], report: RunReport | None
) -> None:
    """Keep this load's trace beside the dataset. Best effort: a trace never fails a load."""
    if report is None or (job.dataset is not None and job.dataset.backend != "sqlite"):
        return
    from rastro.adapters.sqlite_trace import SQLiteTraceStore

    with suppress(DatasetStorageError):
        SQLiteTraceStore(path, limits=job.limits).save(
            dataset, trace_for_report(report, recipe_marks(job, run))
        )
