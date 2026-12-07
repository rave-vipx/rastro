"""The per-stage run trace: how each source moved through fetch, ladder, extract, validate, store.

Content-free and bounded: five fixed stages per source, each with a status, seconds, a count
and a Rastro code. It holds no page bodies, queries or values. The recipe hash is frozen when
the trace is written, so a later recipe edit never rewrites what ran.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from rastro.domain.source_notes import CODE_PATTERN
from rastro.domain.sources import Contract

__all__ = ["STAGES", "RunTrace", "SourceTrace", "StageName", "StageStatus", "TraceStage"]

type StageName = Literal["fetch", "ladder", "extract", "validate", "store"]
type StageStatus = Literal["ok", "failed", "skipped"]
STAGES: tuple[StageName, ...] = ("fetch", "ladder", "extract", "validate", "store")
Code = Annotated[str, Field(min_length=1, max_length=64, pattern=CODE_PATTERN)]
_HOST = r"^[a-z0-9](?:[a-z0-9.:\[\]-]{0,252}[a-z0-9\]])?$"
_PATH = r"^/[^?#\s]{0,2047}$"
_REF = r"^[^/\\\x00-\x1f]{1,200}$"


class TraceStage(Contract):
    """One stage of one source."""

    name: StageName
    status: StageStatus
    seconds: float = Field(default=0, ge=0)
    count: int = Field(default=0, ge=0)
    outcome: Code | None = None


class SourceTrace(Contract):
    """The five stages of one source plus the recipe that ran."""

    source_index: int = Field(ge=1)
    host: str = Field(max_length=255, pattern=_HOST)
    path: str = Field(pattern=_PATH)
    recipe_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    recipe_version: int | None = Field(default=None, ge=1)
    screenshot_ref: str | None = Field(default=None, pattern=_REF)
    stages: tuple[TraceStage, ...] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def _fixed_stages(self) -> Self:
        if tuple(s.name for s in self.stages) != STAGES:
            raise ValueError("a trace holds the stages fetch, ladder, extract, validate, store")
        return self


class RunTrace(Contract):
    """The traces of one run or load, one per source."""

    schema_version: Literal[1] = 1
    run_at: AwareDatetime
    sources: tuple[SourceTrace, ...] = Field(max_length=10_000)
