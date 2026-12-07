"""Inventory mode: the job's URL set and its change between runs (N59).

The set holds the detail links a bounded crawl admits (the start URL excluded). Each run
reports the URLs that are ``new`` and those that are ``gone``: absent from two consecutive
complete runs, so one flaky listing does not flap. A crawl that hit a page cap, the request
budget or a failed page is incomplete: it adds URLs but never ages the set toward ``gone``.

The state is versioned JSON in the job's crawl folder (same rules as the crawl checkpoint:
validated on load, atomic 0600 writes, symbolic links never followed). It keeps host and
path only, never a query; without a state folder nothing is kept and every URL is new.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

import structlog
from pydantic import Field, ValidationError

from rastro.application.atomic_files import write_atomic
from rastro.application.crawl_checkpoint import seen_key, state_location
from rastro.application.spider_links import Link, report_path
from rastro.domain.models import ConfigurationError
from rastro.domain.sources import Contract
from rastro.domain.spider_report import MAX_REPORTED_PAGES, InventoryUrl, SpiderInventory

__all__ = ["settle_inventory"]

_LOG = structlog.wrap_logger(
    logging.getLogger("rastro"), processors=[structlog.processors.JSONRenderer()]
)
_MAX_ENTRIES = 100_000
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
INCOMPLETE = frozenset({"page_failed", "budget", "page_limit"})


class _Entry(Contract):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    host: str = Field(max_length=253)
    path: str = Field(max_length=256)
    missing: int = Field(default=0, ge=0, le=1)  # complete runs this URL was absent from


class _File(Contract):
    version: Literal[1]
    key: str = Field(pattern=r"^[0-9a-f]{64}$")
    entries: tuple[_Entry, ...] = Field(max_length=_MAX_ENTRIES)


def settle_inventory(start_url: str, admitted: Iterable[Link], hit: set[str]) -> SpiderInventory:
    """Compare this run's admitted links with the saved set, save the new set, report it."""
    location = state_location(start_url)
    path = location[0] / f"inventory-{location[1][:32]}.json" if location else None
    previous = {item.id: item for item in _load(path, location[1])} if path and location else {}
    current = {seen_key(link.url): link for link in admitted if not link.refusal}
    complete = not (hit & INCOMPLETE)
    kept: dict[str, _Entry] = {}
    new: list[InventoryUrl] = []
    gone: list[InventoryUrl] = []
    for key, link in current.items():
        if key not in previous:
            new.append(InventoryUrl(host=link.host, path=report_path(link)))
        kept[key] = _Entry(id=key, host=link.host, path=report_path(link))
    for key, old in previous.items():
        if key in current:
            continue
        if not complete:
            kept[key] = old
        elif old.missing:
            gone.append(InventoryUrl(host=old.host, path=old.path))
        else:
            kept[key] = old.model_copy(update={"missing": 1})
    if path and location:
        _save(path, location[1], tuple(kept.values())[:_MAX_ENTRIES])
    return SpiderInventory(
        total=len(kept),
        new_count=len(new),
        gone_count=len(gone),
        new=tuple(new[:MAX_REPORTED_PAGES]),
        gone=tuple(gone[:MAX_REPORTED_PAGES]),
    )


def _load(path: Path, key: str) -> tuple[_Entry, ...]:
    try:
        if not path.exists() and not path.is_symlink():
            return ()
        for part in (path.parent, path.parent.parent):
            if part.is_symlink():
                raise ConfigurationError("Symbolic links are not followed")
        with os.fdopen(os.open(path, os.O_RDONLY | _NOFOLLOW), "rb") as handle:
            data = _File.model_validate_json(handle.read(64 * 1024 * 1024))
        if data.key != key:
            raise ValueError("inventory belongs to another crawl")
        return data.entries
    except (OSError, ValueError, ConfigurationError) as error:
        reason = "invalid" if isinstance(error, ValidationError) else type(error).__name__
        _LOG.warning("spider_inventory_discarded", reason=reason)
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
        return ()


def _save(path: Path, key: str, entries: tuple[_Entry, ...]) -> None:
    try:
        for part in (path.parent, path.parent.parent):
            if part.is_symlink():
                raise ConfigurationError("Symbolic links are not followed")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink():
            raise ConfigurationError("Symbolic links are not followed")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | _NOFOLLOW, 0o600)
        os.close(fd)
        write_atomic(path, _File(version=1, key=key, entries=entries).model_dump_json().encode())
    except (OSError, ValueError, ConfigurationError) as error:
        _LOG.warning("spider_inventory_not_saved", reason=type(error).__name__)
