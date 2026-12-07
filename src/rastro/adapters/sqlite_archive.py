"""Raw page archive: content-addressed files beside the dataset plus an index in its file.

The index tables are self-versioned side tables like the relocation samples (ADR 0019); the
dataset ``SCHEMA_VERSION`` does not change. Files live in ``<stem>.archive/<aa>/<sha256>``,
owner-only, written atomically. Only URL, status, content type and body are kept, never
headers (ADR 0043).
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path

from rastro.adapters.sqlite_dataset_schema import connection, safe
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.job_archive import ArchivedPage, ArchiveSpec
from rastro.domain.job_sources import validate_job_path_syntax
from rastro.domain.memory import utc_timestamp
from rastro.domain.models import Limits

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TABLES = {"archive_schema", "archive_pages"}
_COLUMNS = "source, url, fetched_at, digest, content_type, status, bytes, run_id"


def _schema(db: sqlite3.Connection, *, create: bool = False) -> bool:
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name GLOB 'archive_*'"
        )
    }
    if tables:
        if tables != _TABLES or db.execute(
            "SELECT version FROM archive_schema WHERE id = 1"
        ).fetchall() != [(1,)]:
            raise DatasetStorageError("Foreign or newer archive schema")
        return True
    if create:
        db.execute(
            "CREATE TABLE archive_schema (id INTEGER PRIMARY KEY CHECK(id = 1), "
            "version INTEGER NOT NULL)"
        )
        db.execute("INSERT INTO archive_schema VALUES (1, 1)")
        db.execute(
            "CREATE TABLE archive_pages (dataset TEXT, source TEXT, url TEXT, fetched_at TEXT, "
            "digest TEXT NOT NULL, content_type TEXT NOT NULL, status INTEGER NOT NULL, "
            "bytes INTEGER NOT NULL, run_id TEXT NOT NULL, "
            "PRIMARY KEY(dataset, source, url, fetched_at)) WITHOUT ROWID"
        )
    return create


class SQLitePageArchive:
    @safe
    def __init__(self, path: str | Path, *, limits: Limits | None = None) -> None:
        self._path = Path(validate_job_path_syntax(str(path))).absolute()
        self._limits = limits or Limits()
        self._root = self._path.with_name(self._path.stem + ".archive")

    @safe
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
        data = body.encode("utf-8")
        digest = hashlib.sha256(data).hexdigest()
        self._write_file(digest, data)
        row = (dataset, source, url, utc_timestamp(fetched_at), digest)
        with connection(self._path, self._limits, write=True) as db:
            _schema(db, create=True)
            db.execute(
                "INSERT OR REPLACE INTO archive_pages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*row, content_type, status, len(data), run_id),
            )

    @safe
    def pages(
        self, dataset: str, source: str | None = None, since: datetime | None = None
    ) -> tuple[ArchivedPage, ...]:
        if not self._path.exists():
            return ()
        floor = None if since is None else utc_timestamp(since)
        with connection(self._path, self._limits) as db:
            if not _schema(db):
                return ()
            rows = db.execute(
                f"SELECT {_COLUMNS} FROM archive_pages p WHERE dataset = ? "
                "AND (? IS NULL OR source = ?) AND (? IS NULL OR fetched_at >= ?) "
                "AND fetched_at = (SELECT MAX(fetched_at) FROM archive_pages q WHERE "
                "q.dataset = p.dataset AND q.source = p.source AND q.url = p.url) "
                "ORDER BY source, url",
                (dataset, source, source, floor, floor),
            ).fetchall()
        return tuple(
            ArchivedPage(r[0], r[1], datetime.fromisoformat(r[2]), r[3], r[4], r[5], r[6], r[7])
            for r in rows
        )

    @safe
    def body(self, digest: str) -> str:
        if not _DIGEST.fullmatch(digest):
            raise DatasetStorageError("Invalid archive digest")
        path = self._file(digest)
        if path.is_symlink() or not path.is_file():
            raise DatasetStorageError("Archived page is missing")
        with path.open("rb") as handle:
            data = handle.read(max(self._limits.max_html_bytes, self._limits.max_json_bytes) + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise DatasetStorageError("Archived page was altered")
        return data.decode("utf-8")

    @safe
    def evict(self, dataset: str, policy: ArchiveSpec, now: datetime) -> int:
        if not self._path.exists():
            return 0
        with connection(self._path, self._limits, write=True) as db:
            if not _schema(db):
                return 0
            rows = db.execute(
                "SELECT source, url, fetched_at, digest, bytes FROM archive_pages "
                "WHERE dataset = ? ORDER BY fetched_at, source, url",
                (dataset,),
            ).fetchall()
            doomed = _doomed(rows, policy, utc_timestamp(now - timedelta(days=policy.max_days)))
            db.executemany(
                "DELETE FROM archive_pages WHERE dataset = ? AND source = ? AND url = ? "
                "AND fetched_at = ?",
                [(dataset, *key) for key in doomed],
            )
            live = {r[0] for r in db.execute("SELECT DISTINCT digest FROM archive_pages")}
        for digest in {row[3] for row in rows if (row[0], row[1], row[2]) in doomed} - live:
            if not _DIGEST.fullmatch(digest):  # a tampered index never names a path
                continue
            with suppress(OSError):
                self._file(digest).unlink()
        return len(doomed)

    def _file(self, digest: str) -> Path:
        if not _DIGEST.fullmatch(digest):
            raise DatasetStorageError("Invalid archive digest")
        return self._root / digest[:2] / digest

    def _write_file(self, digest: str, data: bytes) -> None:
        target = self._file(digest)
        if target.exists():
            return
        if any(p.is_symlink() for p in (self._root, target.parent)):
            raise DatasetStorageError("Archive paths must not contain symlinks")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        for folder in (self._root, target.parent):
            with suppress(OSError):
                folder.chmod(0o700)
        temp = target.with_name(f".{digest}.{os.getpid()}.tmp")
        # Windows has no O_NOFOLLOW (the symlink check above covers it) and needs O_BINARY.
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        descriptor = os.open(temp, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
            os.replace(temp, target)
        finally:
            with suppress(OSError):
                temp.unlink()


def _doomed(
    rows: list[tuple[str, str, str, str, int]], policy: ArchiveSpec, oldest: str
) -> set[tuple[str, str, str]]:
    """Rows to drop: older than the age limit, then oldest first until size and count fit."""
    doomed = {(r[0], r[1], r[2]) for r in rows if r[2] < oldest}
    kept = [r for r in rows if (r[0], r[1], r[2]) not in doomed]
    sizes: dict[str, int] = {}
    counts: dict[str, int] = {}
    for r in kept:
        sizes[r[3]] = r[4]
        counts[r[3]] = counts.get(r[3], 0) + 1
    limit = policy.max_mb * 1024 * 1024
    total, pages = sum(sizes.values()), len(kept)
    for r in kept:
        if total <= limit and pages <= policy.max_pages:
            break
        doomed.add((r[0], r[1], r[2]))
        pages -= 1
        counts[r[3]] -= 1
        if counts[r[3]] == 0:
            total -= sizes[r[3]]
    return doomed
