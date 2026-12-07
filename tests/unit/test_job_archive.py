"""Opt-in raw page archive and offline reextract (N56, ADR 0043)."""

import os
import socket
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from rastro.adapters.dns import SystemResolver
from rastro.adapters.http import CurlTransport
from rastro.adapters.sqlite_archive import SQLitePageArchive
from rastro.adapters.sqlite_dataset import SQLiteDatasetStore
from rastro.application.job_dataset import load_job_file
from rastro.application.job_reextract import reextract_job_file
from rastro.domain.acquisition import HttpResponse
from rastro.domain.capability_grants import GRANT_ONLY, OPERATOR_DEFAULT, default_grants
from rastro.domain.dataset import DatasetStorageError
from rastro.domain.job_archive import ArchiveSpec
from rastro.domain.models import ConfigurationError

JOB = """format_version = 1
[[fields]]
name = "title"
type = "string"
[[sources]]
kind = "url"
url = "https://a.example/list"
[recipe]
strategy = "css"
record_selector = "article"
[recipe.fields]
title = "h1::text"
[acquisition]
allowed_hosts = ["a.example"]
min_interval_seconds = 0
[dataset]
name = "d"
path = "d.sqlite"
identity = ["title"]
"""
ARCHIVE = "\n[archive]\nenabled = true\n"
SECRET = "s3cr3t-token-value"


@pytest.fixture
def web(monkeypatch, offline_cli_loop):
    state = {"body": b"<article><h1>one</h1></article>", "headers": {}}

    async def resolve(self, host, port):
        return ("8.8.8.8",)

    async def get(self, target, *, headers, **kwargs):
        if target.url.endswith("robots.txt"):
            return HttpResponse(404, {}, b"", 0)
        state["headers"] = dict(headers)
        return HttpResponse(
            200,
            {"content-type": "text/html", "set-cookie": f"sid={SECRET}"},
            state["body"],
            len(state["body"]),
        )

    monkeypatch.setattr(SystemResolver, "resolve", resolve)
    monkeypatch.setattr(CurlTransport, "get", get)
    return state


def _job(tmp_path: Path, extra: str = ARCHIVE, base: str = JOB) -> Path:
    path = tmp_path / "job.toml"
    path.write_text(base + extra)
    return path


def _archive_files(tmp_path: Path) -> list[Path]:
    return [p for p in (tmp_path / "d.archive").rglob("*") if p.is_file()]


def test_archive_off_by_default(tmp_path, web):
    assert ArchiveSpec().enabled is False
    for extra in ("", "\n[archive]\nenabled = false\n"):
        path = _job(tmp_path, extra)
        loaded = load_job_file(path)
        assert loaded.exit_code == 0
        assert not (tmp_path / "d.archive").exists()
        assert loaded.report is not None and not loaded.report.notes
        with closing(sqlite3.connect(tmp_path / "d.sqlite")) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        assert "archive_pages" not in tables
    with pytest.raises(ValidationError):
        ArchiveSpec(max_mb=10_241)
    with pytest.raises(ValidationError):
        ArchiveSpec(unknown=1)  # type: ignore[call-arg]


def test_archive_keeps_bodies_without_headers(tmp_path, web):
    loaded = load_job_file(_job(tmp_path))
    assert loaded.exit_code == 0
    (page,) = SQLitePageArchive(tmp_path / "d.sqlite").pages("d")
    assert page.url == "https://a.example/list" and page.content_type == "text/html"
    assert SQLitePageArchive(tmp_path / "d.sqlite").body(page.digest).startswith("<article>")
    assert all(SECRET not in p.read_text() for p in _archive_files(tmp_path))
    with closing(sqlite3.connect(tmp_path / "d.sqlite")) as db:
        assert SECRET not in str(db.execute("SELECT * FROM archive_pages").fetchall())
    if os.name != "nt":  # Windows has no POSIX modes; the folder's access rules apply
        if (tmp_path / "d.archive").stat().st_mode & 0o077:
            pytest.fail("archive folder must be owner-only")
        assert _archive_files(tmp_path)[0].stat().st_mode & 0o077 == 0


def test_archive_evicts_by_size_and_age(tmp_path):
    archive = SQLitePageArchive(tmp_path / "d.sqlite")
    SQLiteDatasetStore(tmp_path / "d.sqlite")  # the dataset file exists before the archive
    now = datetime(2026, 12, 1, tzinfo=UTC)
    big = "x" * 600_000
    for index in range(3):  # three distinct 600 kB bodies, oldest first
        archive.put(
            "d",
            "s",
            f"https://a.example/{index}",
            big + str(index),
            fetched_at=now - timedelta(hours=3 - index),
            content_type="text/html",
            status=200,
            run_id="r",
        )
    assert archive.evict("d", ArchiveSpec(max_mb=1), now) == 2
    (kept,) = archive.pages("d")
    assert kept.url == "https://a.example/2"
    assert len(_archive_files(tmp_path)) == 1  # evicted bodies are unlinked
    archive.put(
        "d", "s", "https://a.example/old", "old", fetched_at=now - timedelta(days=40),
        content_type="text/html", status=200, run_id="r",
    )  # fmt: skip
    assert archive.evict("d", ArchiveSpec(max_days=30), now) == 1
    assert [p.url for p in archive.pages("d")] == ["https://a.example/2"]
    assert archive.evict("d", ArchiveSpec(max_pages=1, max_mb=1), now) == 0
    with pytest.raises(DatasetStorageError):
        archive.body(kept.digest.replace(kept.digest[0], "z", 1))  # not a digest


def _auth_job(tmp_path: Path) -> Path:
    auth = '[[acquisition.auth]]\nhost = "a.example"\nvalue_env = "SITE_TOKEN"\n'
    return _job(tmp_path, ARCHIVE, JOB.replace("[dataset]", auth + "[dataset]"))


def test_archive_never_stores_credentials(tmp_path, web, monkeypatch):
    monkeypatch.setenv("SITE_TOKEN", SECRET)
    loaded = load_job_file(_auth_job(tmp_path), allow_env=("SITE_TOKEN",))
    assert loaded.exit_code == 0
    assert web["headers"].get("Authorization") == SECRET  # the request did carry the secret
    assert SQLitePageArchive(tmp_path / "d.sqlite").pages("d") == ()
    assert not _archive_files(tmp_path)
    assert loaded.report is not None
    assert loaded.report.notes == ("archive skipped 1 authenticated pages",)


def test_archive_skips_auth_without_grant(tmp_path, web, monkeypatch):
    monkeypatch.setenv("SITE_TOKEN", SECRET)
    path = _auth_job(tmp_path)
    load_job_file(path, allow_env=("SITE_TOKEN",))
    assert SQLitePageArchive(tmp_path / "d.sqlite").pages("d") == ()
    monkeypatch.setenv("RASTRO_ALLOW_CAPABILITIES", "archive_sessions")
    loaded = load_job_file(path, allow_env=("SITE_TOKEN",))
    assert loaded.report is not None and not loaded.report.notes
    (page,) = SQLitePageArchive(tmp_path / "d.sqlite").pages("d")
    assert all(SECRET not in p.read_text() for p in _archive_files(tmp_path))
    assert page.url == "https://a.example/list"


def test_archive_sessions_is_grant_only():
    assert "archive_sessions" in GRANT_ONLY
    assert "archive_sessions" not in OPERATOR_DEFAULT
    grants = default_grants(operator_grants=frozenset({"archive_sessions"}))
    assert grants.allows("archive_sessions", "operator")
    assert not default_grants().allows("archive_sessions", "operator")
    for origin in ("mcp", "bundle", "registry", "model"):
        assert not default_grants().allows("archive_sessions", origin)  # type: ignore[arg-type]


def test_archive_side_tables_version_checked(tmp_path):
    SQLiteDatasetStore(tmp_path / "d.sqlite")
    archive = SQLitePageArchive(tmp_path / "d.sqlite")
    archive.put(
        "d", "s", "https://a.example/", "<p>", fetched_at=datetime.now(UTC),
        content_type="text/html", status=200, run_id="r",
    )  # fmt: skip
    with closing(sqlite3.connect(tmp_path / "d.sqlite")) as db, db:
        db.execute("UPDATE archive_schema SET version = 2")
    with pytest.raises(DatasetStorageError, match="archive"):
        archive.pages("d")
    with pytest.raises(DatasetStorageError):
        archive.evict("d", ArchiveSpec(), datetime.now(UTC))


def test_archive_failure_is_note(tmp_path, web, monkeypatch):
    def broken(self, *args, **kwargs):
        raise DatasetStorageError("disk full")

    monkeypatch.setattr(SQLitePageArchive, "put", broken)
    loaded = load_job_file(_job(tmp_path))
    assert loaded.exit_code == 0  # the archive is evidence, never output
    assert loaded.report is not None
    assert loaded.report.notes == ("archive failed: pages were not kept",)
    assert SQLiteDatasetStore(tmp_path / "d.sqlite").records("d")


def test_archive_refused_for_postgres(tmp_path):
    base = JOB.replace('path = "d.sqlite"', 'backend = "postgres"\ndsn_env = "DSN"')
    with pytest.raises(ConfigurationError, match="SQLite"):
        load_job_file(_job(tmp_path, ARCHIVE, base), allow_env=("DSN",))


def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("reextract must not touch the network")

    monkeypatch.setattr(CurlTransport, "get", refuse)
    monkeypatch.setattr(SystemResolver, "resolve", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def test_reextract_offline_no_network(tmp_path, web, monkeypatch):
    path = _job(tmp_path)
    load_job_file(path)
    _no_network(monkeypatch)
    import rastro.application.job_ladder_run as ladder

    monkeypatch.setattr(ladder, "job_web_acquirer", lambda *a, **k: pytest.fail("acquirer"))
    result = reextract_job_file(path)
    assert result.exit_code == 0
    assert result.sources[0].counts["unchanged"] == 1
    assert result.report is not None and result.report.origin == "reextract"


def test_reextract_snapshot_marked(tmp_path, web):
    path = _job(tmp_path)
    load_job_file(path)
    web["body"] = b"<article><h1>two</h1></article>"
    load_job_file(path)
    result = reextract_job_file(path)
    assert result.report is not None and result.report.origin == "reextract"
    assert '"origin": "reextract"' in result.report.model_dump_json(indent=2)
    with closing(sqlite3.connect(tmp_path / "d.sqlite")) as db:
        strategies = [r[0] for r in db.execute("SELECT strategy FROM run_metrics ORDER BY id")]
    assert strategies[-1] == "reextract" and strategies[:-1] == ["explicit", "explicit"]
    titles = {r.fields["title"] for r in SQLiteDatasetStore(tmp_path / "d.sqlite").records("d")}
    assert "two" in titles


def test_reextract_uses_current_recipe_on_old_page(tmp_path, web):
    path = _job(tmp_path)
    web["body"] = b"<article><h1>one</h1><h2>sub</h2></article>"
    load_job_file(path)
    path.write_text(path.read_text().replace('title = "h1::text"', 'title = "h2::text"'))
    result = reextract_job_file(path)
    assert result.exit_code == 0
    titles = {r.fields["title"] for r in SQLiteDatasetStore(tmp_path / "d.sqlite").records("d")}
    assert "sub" in titles


def test_reextract_missing_archive_is_issue(tmp_path, web):
    path = _job(tmp_path)
    load_job_file(path)
    second = JOB.replace("https://a.example/list", "https://a.example/other") + ARCHIVE
    both = second.replace(
        "[[sources]]", '[[sources]]\nkind = "url"\nurl = "https://a.example/list"\n[[sources]]', 1
    )
    path.write_text(both)
    result = reextract_job_file(path)
    assert [s.status.value for s in result.sources] == ["success", "missing_data"]
    assert [i.code for i in result.sources[1].issues] == ["missing_archive"]
    assert result.exit_code != 0
    assert result.sources[1].counts["created"] == 0


def test_reextract_needs_an_enabled_archive(tmp_path, web):
    path = _job(tmp_path, "")
    load_job_file(path)
    with pytest.raises(ConfigurationError, match="archive is not enabled") as info:
        reextract_job_file(path)
    assert "[archive]" in (info.value.hint or "")
    enabled = _job(tmp_path, ARCHIVE)
    with pytest.raises(ConfigurationError, match="holds no page"):
        reextract_job_file(enabled)
    load_job_file(enabled)
    with pytest.raises(ConfigurationError, match="since that time"):
        reextract_job_file(enabled, since="2999-01-01T00:00:00Z")
    with pytest.raises(ConfigurationError, match="ISO 8601"):
        reextract_job_file(enabled, since="yesterday")


def test_reextract_cli(tmp_path, web, capsys):
    from rastro.cli import main

    path = _job(tmp_path)
    load_job_file(path)
    capsys.readouterr()
    assert main(["job", "reextract", str(path), "--since", "2000-01-01T00:00:00Z"]) == 0
    assert '"origin": "reextract"' in capsys.readouterr().out
    assert main(["job", "reextract", str(_job(tmp_path, ""))]) == 2
    assert "archive is not enabled" in capsys.readouterr().err


def test_evict_never_unlinks_outside_archive(tmp_path):
    """A crafted digest in the index cannot make eviction delete a file elsewhere (review R2-E)."""
    db = tmp_path / "data.sqlite"
    archive = SQLitePageArchive(db)
    archive.put(
        "d",
        "s",
        "https://a.example/",
        "x",
        fetched_at=datetime.now(UTC),
        content_type="text/html",
        status=200,
        run_id="r",
    )
    outside = tmp_path / "outside"
    outside.write_text("keep")
    (tmp_path / "data.archive" / "aa" / "aa").mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE archive_pages SET digest = ?", ("aa/../../../outside",))
        conn.execute("UPDATE archive_pages SET fetched_at = ?", ("2000-01-01T00:00:00+00:00",))
    archive.evict("d", ArchiveSpec(), datetime.now(UTC))
    assert outside.read_text() == "keep"
