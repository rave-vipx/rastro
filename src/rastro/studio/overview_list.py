"""The Projects listing as plain data, shared by the Studio view and ``rastro studio --list``.

No web framework is imported here, so the listing works without the studio extra.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import ValidationError
from pydantic_core import SchemaError

from rastro.application.job_loader import load_job, resolve_job_path
from rastro.cli_errors import classify
from rastro.domain.models import RastroError
from rastro.studio import files
from rastro.studio.overview_data import display_name, job_state, project

HANDLED = (OSError, ValueError, ValidationError, SchemaError, RastroError)


def _unknown(rel: str, problem: str) -> dict[str, Any]:
    return {
        "file": rel,
        "name": display_name(Path(rel).stem),
        "dataset": None,
        "health": "unknown",
        "light": "grey",
        "last_run": None,
        "records": 0,
        "sources_total": 0,
        "sources_with_problems": 0,
        "problem": problem,
    }


def _referenced(path: Path, raws: list[str | None]) -> set[Path]:
    found = set()
    for raw in filter(None, raws):
        try:
            found.add(resolve_job_path(raw, base_dir=path.parent).resolve())
        except HANDLED:
            continue
    return found


def projects(root: Path) -> dict[str, Any]:
    names, truncated = files.list_job_files(root)
    rows, used = [], set()
    for rel in names:
        path = root / rel
        try:
            job = load_job(path)
            used |= _referenced(
                path, [job.dataset.path if job.dataset else None, job.recipe_memory]
            )
            rows.append(project(rel, job_state(root, path, job)))
        except HANDLED as error:
            rows.append(
                _unknown(rel, str(classify(error)["message"]))
            )  # An invalid job is listed; its errors show in Results.
    databases, more = files.list_databases(root)
    other = [rel for rel in databases if (root / rel).resolve() not in used]
    return {"projects": rows, "other_databases": other, "truncated": truncated or more}
