"""A spider run's content-free report: every attempted page, host and path only.

Past ``MAX_REPORTED_PAGES`` rows, an unbounded crawl's report counts the rest in
``unreported`` and summarises every page by outcome in ``outcomes``.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from rastro.domain.sources import Contract

MAX_REPORTED_PAGES = 600

SpiderOutcome = Literal[
    "fetched",  # the page was acquired and extracted
    "no_records",  # acquired, but it holds links only
    "partial",  # acquired; pagination inside it stopped early
    "failed",  # acquisition or extraction failed
    "robots_denied",  # robots.txt disallows it; the operator's grant is the only override
    "off_host",
    "https_downgrade",
    "path_denied",  # outside `allow` or inside `deny`
    "port_not_allowed",  # a port only the operator may grant
    "invalid_url",
    "depth_limit",
    "page_limit",
    "budget",
]


class SpiderPage(Contract):
    """One discovered URL and what became of it: host and path only, never a query."""

    ordinal: int = Field(ge=1)
    depth: int = Field(ge=0, le=5)  # max_depth + 1: the refusal of a link past the limit
    host: str = Field(max_length=253)
    path: str = Field(max_length=256)
    outcome: SpiderOutcome
    records: int = Field(default=0, ge=0)


class InventoryUrl(Contract):
    """A detail URL of the inventory: host and path only, never a query."""

    host: str = Field(max_length=253)
    path: str = Field(max_length=256)


class SpiderInventory(Contract):
    """The run's change in the job's URL set (``[spider] inventory = true``).

    ``new`` was absent before; ``gone`` was absent from two consecutive complete runs. Rows
    are capped; the counts are exact.
    """

    total: int = Field(ge=0)  # URLs in the set after this run
    new_count: int = Field(ge=0)
    gone_count: int = Field(ge=0)
    new: tuple[InventoryUrl, ...] = Field(max_length=MAX_REPORTED_PAGES)
    gone: tuple[InventoryUrl, ...] = Field(max_length=MAX_REPORTED_PAGES)


class SpiderReport(Contract):
    """Every attempted page in discovery order, capped; ``unreported`` counts the rest."""

    pages: tuple[SpiderPage, ...] = Field(max_length=MAX_REPORTED_PAGES)
    discovered: int = Field(ge=0)
    unreported: int = Field(default=0, ge=0)
    # Present only when rows were left out: every page, reported or not, by outcome.
    outcomes: dict[SpiderOutcome, Annotated[int, Field(ge=0)]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )
    inventory: SpiderInventory | None = Field(default=None, exclude_if=lambda value: value is None)
