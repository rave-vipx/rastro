"""N57: each failed or partial source says why (cause) and what to do next."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel

from rastro.application.run_report import report_for_run
from rastro.domain.failure_cause import CAUSE_BY_CODE, NEXT_STEPS, classify
from rastro.domain.issue_codes import ISSUE_CODES
from rastro.domain.job_results import JobRunResult
from rastro.domain.models import ExtractionResult, Issue, Metrics, Outcome
from rastro.domain.results import RepairProposal, SelfRepair
from rastro.studio.overview_say import hint
from tests.unit.test_run_report_model import report, source


class Item(BaseModel):
    name: str


def run(
    status: Outcome,
    *codes: str,
    http_status: int | None = None,
    repair: SelfRepair | None = None,
) -> Any:
    now = datetime.now(UTC)
    item = ExtractionResult[Item](
        job_id="j",
        status=status,
        source_url="https://h.example/list",
        locale="en-US",
        timezone="UTC",
        schema_fingerprint="0" * 64,
        started_at=now,
        completed_at=now,
        records=(),
        issues=tuple(Issue(code=c) for c in codes),
        metrics=Metrics(
            input_bytes=1,
            candidates=0,
            accepted=0,
            rejected=0,
            extraction_seconds=0,
            validation_seconds=0,
            total_seconds=0,
        ),
        http_status=http_status,
        repair=repair,
    )
    wrapped = JobRunResult.from_results(schema_fingerprint="0" * 64, results=[item])
    return report_for_run("job.toml", wrapped).sources[0]


def worked_before() -> SelfRepair:
    proposal = RepairProposal(
        version=2,
        decision="quarantine",
        reasons=("competing_candidates",),
        changed_fields=("name",),
    )  # type: ignore[arg-type]
    return SelfRepair(mode="auto", previous_version=1, candidates=(proposal,))


def test_network_error_is_environment() -> None:
    got = run(Outcome.TRANSIENT_FAILURE, "network_failure")
    assert got.cause == "environment"
    assert got.next_step == NEXT_STEPS["environment"]


def test_403_is_access() -> None:
    got = run(Outcome.ACCESS_RESTRICTION, http_status=403)
    assert got.cause == "access"


def test_selector_miss_after_good_run_is_page_change() -> None:
    after = run(Outcome.MISSING_DATA, "step_selector_missing", repair=worked_before())
    first = run(Outcome.MISSING_DATA, "step_selector_missing")
    assert after.cause == "page_change"
    assert first.cause == "recipe"


def test_every_issue_code_has_a_cause() -> None:
    assert CAUSE_BY_CODE.keys() >= ISSUE_CODES
    assert set(CAUSE_BY_CODE) <= ISSUE_CODES


def test_unknown_code_is_a_recipe_problem() -> None:
    assert classify("something_new")[0] == "recipe"
    assert run(Outcome.PERMANENT_FAILURE, "something_new").cause == "recipe"


def test_success_has_no_cause_and_old_fields_stay() -> None:
    ok = run(Outcome.SUCCESS)
    assert ok.cause is None
    dumped = ok.model_dump(mode="json")
    assert "cause" not in dumped
    assert {"source_index", "host", "path", "outcome", "reason", "detail", "pages"} <= dumped.keys()


@pytest.mark.parametrize(
    ("detail", "cause"),
    [("http_503", "environment"), ("http_404", "page_change"), ("timeout", "environment")],
)
def test_status_details(detail: str, cause: str) -> None:
    assert classify(detail)[0] == cause


def test_report_json_keeps_old_fields() -> None:
    plain = source().model_dump(mode="json")
    failed = source(
        outcome="transient_failure", reason="failed", cause="environment", next_step="Retry."
    ).model_dump(mode="json")
    assert set(failed) == set(plain) | {"cause", "next_step"}
    assert failed["cause"] == "environment"


def test_studio_hint_shows_the_cause() -> None:
    failing = source(outcome="transient_failure", reason="failed", cause="data", next_step="Look.")
    got = hint(report(sources=(failing,)), "https://shop.example/catalog")
    assert got == {"key": "cause", "cause": "data", "next_step": "Look."}
