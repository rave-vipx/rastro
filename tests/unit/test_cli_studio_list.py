"""``rastro studio --list`` prints the Projects listing without serving (N55)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rastro.cli import main

JOB = """format_version = 1
[dataset]
path = "data.sqlite"
"""


def test_studio_list_prints_projects(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agenda.toml").write_text(JOB, encoding="utf-8")
    assert main(["studio", "--list", "--root", str(tmp_path)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert data["root"] == str(tmp_path.resolve())
    assert [p["file"] for p in data["projects"]] == ["agenda.toml"]


def test_studio_list_reports_broken_job(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "agenda.toml").write_text(JOB, encoding="utf-8")
    (tmp_path / "broken.toml").write_text("format_version = 1\n[recipe]\n", encoding="utf-8")
    assert main(["studio", "--list", "--root", str(tmp_path)]) == 0
    shown = {p["file"]: p for p in json.loads(capsys.readouterr().out)["projects"]}
    assert shown["broken.toml"]["health"] == "unknown"
    assert shown["broken.toml"]["problem"]


def test_studio_list_missing_root(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["studio", "--list", "--root", str(tmp_path / "nope")]) == 2
    assert capsys.readouterr().err.strip()
