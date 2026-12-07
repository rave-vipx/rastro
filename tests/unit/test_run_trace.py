"""N58: the per-stage run trace and its additive storage."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from rastro.adapters.sqlite_dataset import SQLiteDatasetStore
from rastro.adapters.sqlite_dataset_schema import SCHEMA_VERSION, connection
from rastro.adapters.sqlite_trace import MAX_RUNS, SQLiteTraceStore
from rastro.application.run_trace import trace_for_report
from rastro.domain.models import Limits, Outcome
from rastro.domain.run_report import RunReport, RunTotals, SourceReport, SourceTiming
from rastro.domain.run_trace import STAGES, SourceTrace
from rastro.domain.source_notes import AcquisitionUse, LadderStep

NOW = datetime(2026, 12, 6, tzinfo=UTC)


def source(**kw):
    base = dict(
        source_index=1,
        host="a.example",
        path="/x",
        outcome=Outcome.SUCCESS,
        reason="complete",
        pages=1,
        records_accepted=3,
        stored={"created": 3},
        seconds=SourceTiming(acquisition=0.5, extraction=0.2, validation=0.1, total=0.8),
    )
    return SourceReport(**{**base, **kw})


def report(*sources, at=NOW):
    return RunReport(
        kind="load",
        job="job.toml",
        started_at=at,
        completed_at=at,
        status="success",
        exit_code=0,
        sources=sources,
        totals=RunTotals(
            sources=len(sources),
            succeeded=0,
            partial=0,
            failed=0,
            blocked=0,
            pages=0,
            records_accepted=0,
            records_rejected=0,
            model_calls=0,
            repairs_without_model=0,
        ),
    )


def test_trace_has_fixed_stages():
    trace = trace_for_report(report(source())).sources[0]
    assert tuple(s.name for s in trace.stages) == STAGES
    by = {s.name: s for s in trace.stages}
    assert by["fetch"].status == "ok" and by["fetch"].seconds == 0.5 and by["fetch"].count == 1
    assert by["ladder"].status == "skipped"  # one attempt: no escalation
    assert by["store"].count == 3
    with pytest.raises(ValueError):
        SourceTrace(source_index=1, host="a.example", path="/", stages=trace.stages[:4])
    with pytest.raises(ValueError):
        SourceTrace(source_index=1, host="a.example", path="/", stages=trace.stages[::-1])


def test_trace_freezes_recipe_hash(tmp_path):
    digest = "ab" * 32
    trace = trace_for_report(report(source()), {1: (digest, 4)})
    store = SQLiteTraceStore(tmp_path / "d.sqlite")
    store.save("items", trace)
    # A later run with another recipe adds a trace; the first one keeps its hash.
    later = trace_for_report(
        report(source(), at=datetime(2026, 12, 7, tzinfo=UTC)), {1: ("cd" * 32, 5)}
    )
    store.save("items", later)
    first, second = store.runs("items")
    assert (first.sources[0].recipe_hash, first.sources[0].recipe_version) == (digest, 4)
    assert second.sources[0].recipe_hash == "cd" * 32


def test_trace_failed_stage_marks_rest_skipped():
    blocked = source(
        outcome=Outcome.ACCESS_RESTRICTION,
        reason="blocked",
        pages=0,
        records_accepted=0,
        stored=None,
        detail="ladder_exhausted",
        acquisition=AcquisitionUse(
            render="http",
            ladder=(
                LadderStep(level="http", outcome="blocked"),
                LadderStep(level="browser", outcome="failed"),
            ),
        ),
    )
    stages = {s.name: s for s in trace_for_report(report(blocked)).sources[0].stages}
    assert stages["ladder"].status == "failed" and stages["ladder"].outcome == "ladder_exhausted"
    assert all(stages[n].status == "skipped" for n in ("extract", "validate", "store"))
    invalid = source(
        outcome=Outcome.INVALID_DATA, reason="invalid_data", records_accepted=0, records_rejected=2
    )
    stages = {s.name: s for s in trace_for_report(report(invalid)).sources[0].stages}
    assert [stages[n].status for n in ("fetch", "extract", "validate", "store")] == [
        "ok",
        "ok",
        "failed",
        "skipped",
    ]


def test_trace_migration_additive(tmp_path):
    path = tmp_path / "d.sqlite"
    with connection(path, Limits(), write=True):
        pass  # creates and migrates the dataset file
    with closing(sqlite3.connect(path)) as db:
        before = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        version = db.execute("PRAGMA user_version").fetchone()[0]
    store = SQLiteTraceStore(path)
    assert store.runs("items") == ()
    store.save("items", trace_for_report(report(source())))
    with closing(sqlite3.connect(path)) as db:
        after = {r[0] for r in db.execute("SELECT name FROM sqlite_master")}
        assert db.execute("PRAGMA user_version").fetchone()[0] == version == SCHEMA_VERSION
    assert before <= after and {"trace_schema", "trace_runs"} <= after - before
    assert SQLiteDatasetStore(path).dataset_names() == ()  # the dataset still opens
    for day in range(1, MAX_RUNS + 5):  # retention keeps only the newest runs
        at = datetime(2027, 1, day, tzinfo=UTC)
        store.save("items", trace_for_report(report(source(), at=at)))
    assert len(store.runs("items")) == MAX_RUNS
