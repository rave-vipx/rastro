"""Execution-scoped fetched pages for the archive; nothing is kept outside the scope."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from rastro.domain.models import Representation


@dataclass(frozen=True)
class CapturedPage:
    url: str
    body: str
    representation: Representation


_PAGES: ContextVar[list[CapturedPage] | None] = ContextVar("archive_pages", default=None)


@contextmanager
def collect_pages() -> Iterator[list[CapturedPage]]:
    pages: list[CapturedPage] = []
    token = _PAGES.set(pages)
    try:
        yield pages
    finally:
        _PAGES.reset(token)


def capture_page(url: str, body: str, representation: Representation) -> None:
    pages = _PAGES.get()
    if pages is not None:
        pages.append(CapturedPage(url, body, representation))
