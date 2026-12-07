"""`[schedule] overlap` and `missed` policies for `rastro job watch` (N64), with a fake clock."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rastro.application.run_lock import dataset_lock
from rastro.application.scheduler import watch_job
from rastro.domain.jobs import Job
from rastro.domain.models import ConfigurationError
from rastro.domain.schedule import ScheduleSpec

START = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _job(tmp_path: Path, schedule_extra: str = "") -> Path:
    (tmp_path / "a.html").write_text('<div class="item"><h2>Alpha</h2></div>', encoding="utf-8")
    text = f"""format_version = 1

[recipe]
strategy = "css"
record_selector = ".item"
[recipe.fields]
title = "h2::text"

[[fields]]
name = "title"
type = "string"

[[sources]]
path = "a.html"
url = "https://a.example/items"

[dataset]
name = "items"
path = "items.sqlite"
identity = ["title"]

[schedule]
every = "1h"
{schedule_extra}
"""
    path = tmp_path / "job.toml"
    path.write_text(text, encoding="utf-8")
    return path


class _Fake:
    def __init__(self, jump: float | None = None) -> None:
        self.now, self.jump = START, jump
        self.slept: list[float] = []
        self.ran: list[datetime] = []
        self.before_sleep = lambda: None

    def clock(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.before_sleep()
        self.now += timedelta(seconds=self.jump if self.jump is not None else seconds)

    def runner(self, _file: Path, _job: Job) -> int:
        self.ran.append(self.now)
        return 0


def _watch(path: Path, fake: _Fake, ticks: int) -> int:
    return watch_job(
        path, clock=fake.clock, sleep=fake.sleep, load_runner=fake.runner, max_ticks=ticks
    )


def _busy_first_tick(tmp_path: Path, fake: _Fake) -> None:
    holder = ExitStack()
    holder.enter_context(
        dataset_lock(tmp_path / "items.sqlite", timeout_seconds=60.0, source_count=1)
    )
    fake.before_sleep = holder.close  # the other run finishes while the watcher waits


def test_overlap_skip_drops_run(tmp_path: Path) -> None:
    path, fake = _job(tmp_path, 'overlap = "skip"'), _Fake()
    _busy_first_tick(tmp_path, fake)
    _watch(path, fake, 2)
    assert fake.slept == [3600.0]  # waits for the next regular slot, no quick retry
    assert fake.ran == [START + timedelta(hours=1)]


def test_overlap_queue_runs_once_after(tmp_path: Path) -> None:
    path, fake = _job(tmp_path, 'overlap = "queue"'), _Fake()
    _busy_first_tick(tmp_path, fake)
    _watch(path, fake, 2)
    assert fake.slept[0] == 30.0
    assert fake.ran == [START + timedelta(seconds=30)]  # the pending run, once


def test_missed_skip(tmp_path: Path) -> None:
    path, fake = _job(tmp_path, 'missed = "skip"'), _Fake(jump=5 * 3600)
    _watch(path, fake, 3)
    assert fake.ran == [START]  # slept through four slots; the late wake runs nothing
    assert fake.slept[1] == 3600.0  # and the next slot is a regular interval away


def test_missed_catch_up_once(tmp_path: Path) -> None:
    path, fake = _job(tmp_path, 'missed = "catch_up_once"'), _Fake(jump=5 * 3600)
    _watch(path, fake, 2)
    assert fake.ran == [START, START + timedelta(hours=5)]  # one run, not five


def test_old_schedule_config_unchanged() -> None:
    spec = ScheduleSpec.model_validate({"every": "6h", "jitter": "5m"})
    assert spec.model_dump(mode="json") == {"every": "6h", "jitter": "5m"}
    assert (spec.overlap_policy, spec.missed_policy) == ("skip", "skip")
    for bad in ({"overlap": "later"}, {"missed": "always"}):
        with pytest.raises(ConfigurationError):
            ScheduleSpec.model_validate({"every": "6h", **bad})
