"""N58: a real offline load keeps its stage trace and the frozen recipe hash."""

from pathlib import Path

import pytest

from rastro.adapters.sqlite_trace import SQLiteTraceStore
from rastro.application.job_dataset import load_job_file

pytestmark = pytest.mark.usefixtures("offline_cli_loop")
JOB = """format_version = 1
[dataset]
name = "items"
path = "items.sqlite"
identity = ["title"]

[[sources]]
kind = "file"
path = "page.html"
url = "https://shop.example/items"

[sources.recipe]
version = 3
strategy = "css"
record_selector = "li"
[sources.recipe.fields]
title = "h3::text"

[[fields]]
name = "title"
type = "string"
"""


def test_load_writes_a_trace_with_the_recipe_hash(tmp_path: Path) -> None:
    (tmp_path / "page.html").write_text("<ul><li><h3>One</h3></li></ul>", encoding="utf-8")
    job = tmp_path / "job.toml"
    job.write_text(JOB, encoding="utf-8")
    load_job_file(job)
    (trace,) = SQLiteTraceStore(tmp_path / "items.sqlite").runs("items")
    source = trace.sources[0]
    assert source.recipe_version == 3 and source.recipe_hash
    stages = {s.name: s for s in source.stages}
    assert stages["extract"].status == "ok" and stages["store"].count == 1
