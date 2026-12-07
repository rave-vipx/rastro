"""The latest per-stage run trace of a job's dataset, for Studio's stage list (N58)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rastro.adapters.sqlite_trace import SQLiteTraceStore
from rastro.application.job_loader import resolve_job_path
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.jobs import Job
from rastro.domain.models import ConfigurationError


def latest_trace(root: Path, path: Path, job: Job) -> dict[str, Any] | None:
    """The newest kept trace as JSON, or None when the job has none (or no SQLite dataset)."""
    spec = job.dataset
    if spec is None or spec.backend != "sqlite":
        return None
    try:
        file = resolve_job_path(spec.path, base_dir=path.parent)
        if not file.is_relative_to(root) or not file.is_file():
            return None
        runs = SQLiteTraceStore(file, limits=job.limits).runs(spec.name)
    except (ConfigurationError, DatasetStorageError):
        return None
    return runs[-1].model_dump(mode="json") if runs else None
