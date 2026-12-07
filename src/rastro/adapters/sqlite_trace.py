"""Additive run-trace history in the dataset file; self-versioned, no dataset schema bump."""

import sqlite3
from pathlib import Path

from rastro.adapters.sqlite_dataset_schema import connection, safe
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.job_sources import validate_job_path_syntax
from rastro.domain.models import Limits
from rastro.domain.run_trace import RunTrace

MAX_RUNS = 20  # the same bound as Studio's run history


def _schema(db: sqlite3.Connection, *, create: bool = False) -> bool:
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'trace_*'"
        )
    }
    if tables:
        if tables != {"trace_schema", "trace_runs"} or db.execute(
            "SELECT version FROM trace_schema WHERE id = 1"
        ).fetchall() != [(1,)]:
            raise DatasetStorageError("Foreign or newer trace schema")
        return True
    if create:
        db.execute(
            "CREATE TABLE trace_schema (id INTEGER PRIMARY KEY CHECK(id = 1), "
            "version INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO trace_schema VALUES (1, 1)")
        db.execute(
            "CREATE TABLE trace_runs (dataset TEXT NOT NULL, run_at TEXT NOT NULL, "
            "trace TEXT NOT NULL, PRIMARY KEY(dataset, run_at)) WITHOUT ROWID"
        )
    return create


class SQLiteTraceStore:
    @safe
    def __init__(self, path: str | Path, *, limits: Limits | None = None) -> None:
        self._path = Path(validate_job_path_syntax(str(path))).absolute()
        self._limits = limits or Limits()

    @safe
    def save(self, dataset: str, trace: RunTrace) -> None:
        """Keep ``trace``; only the newest ``MAX_RUNS`` runs of the dataset stay."""
        with connection(self._path, self._limits, write=True) as db:
            _schema(db, create=True)
            db.execute(
                "INSERT OR REPLACE INTO trace_runs VALUES (?, ?, ?)",
                (dataset, trace.run_at.isoformat(), trace.model_dump_json()),
            )
            db.execute(
                "DELETE FROM trace_runs WHERE dataset = ? AND run_at NOT IN "
                "(SELECT run_at FROM trace_runs WHERE dataset = ? "
                "ORDER BY run_at DESC LIMIT ?)",
                (dataset, dataset, MAX_RUNS),
            )

    @safe
    def runs(self, dataset: str) -> tuple[RunTrace, ...]:
        """The kept traces, oldest first; empty when none were written."""
        if not self._path.exists():
            return ()
        with connection(self._path, self._limits) as db:
            if not _schema(db):
                return ()
            rows = db.execute(
                "SELECT trace FROM trace_runs WHERE dataset = ? ORDER BY run_at", (dataset,)
            ).fetchall()
        return tuple(RunTrace.model_validate_json(row[0]) for row in rows)
