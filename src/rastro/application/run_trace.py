"""Derive the per-stage trace of a run from its content-free report (N58)."""

from __future__ import annotations

from collections.abc import Mapping

from rastro.application.run_report_facts import OK
from rastro.domain.run_report import RunReport, SourceReport
from rastro.domain.run_trace import STAGES, RunTrace, SourceTrace, StageName, TraceStage

__all__ = ["trace_for_report"]

type Recipe = tuple[str | None, int | None]  # (frozen hash, version)


def _failed_stage(src: SourceReport) -> StageName | None:
    """The first stage that did not work, or None when the source did."""
    if src.outcome in OK:
        return None
    if src.pages == 0 or src.reason in {"blocked", "robots_denied"}:
        ladder = src.acquisition.ladder if src.acquisition else ()
        return "ladder" if len(ladder) > 1 else "fetch"
    if src.records_accepted == 0:
        return "validate" if src.records_rejected or src.reason == "invalid_data" else "extract"
    return None  # partial success: every stage ran


def _stages(src: SourceReport) -> tuple[TraceStage, ...]:
    failed = _failed_stage(src)
    ladder = src.acquisition.ladder if src.acquisition else ()
    seconds: dict[StageName, float] = {
        "fetch": src.seconds.acquisition,
        "extract": src.seconds.extraction,
        "validate": src.seconds.validation,
    }
    counts: dict[StageName, int] = {
        "fetch": src.pages,
        "ladder": len(ladder),
        "extract": src.records_accepted + src.records_rejected,
        "validate": src.records_accepted,
        "store": sum(src.stored.values()) if src.stored else 0,
    }
    unused: set[StageName] = set()
    if len(ladder) <= 1:
        unused.add("ladder")
    if src.reason == "not_modified":
        unused |= {"extract", "validate", "store"}
    if src.stored is None:
        unused.add("store")
    out: list[TraceStage] = []
    dead = False  # a stage failed: every later one never ran
    for name in STAGES:
        status: str
        if name == failed or (failed == "ladder" and name == "fetch"):
            status = "failed"  # the first attempt failed, then the ladder escalated and failed
        elif dead or name in unused:
            status = "skipped"
        else:
            status = "ok"
        dead = dead or name == failed
        ran = status != "skipped"
        out.append(
            TraceStage(
                name=name,
                status=status,  # type: ignore[arg-type]
                seconds=seconds.get(name, 0) if ran else 0,
                count=counts[name] if ran else 0,
                outcome=(src.detail or src.reason) if status == "failed" else None,
            )
        )
    return tuple(out)


def trace_for_report(report: RunReport, recipes: Mapping[int, Recipe] | None = None) -> RunTrace:
    """One trace per reported source; ``recipes`` maps source index to (hash, version)."""
    recipes = recipes or {}
    return RunTrace(
        run_at=report.completed_at,
        sources=tuple(
            SourceTrace(
                source_index=s.source_index,
                host=s.host,
                path=s.path,
                recipe_hash=recipes.get(s.source_index, (None, None))[0],
                recipe_version=recipes.get(s.source_index, (None, None))[1],
                stages=_stages(s),
            )
            for s in report.sources
        ),
    )
