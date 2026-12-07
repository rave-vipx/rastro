"""The operator's terminal and a headed Chromium for the human login checkpoint (ADR 0047).

Headed mode exists only here. The window is opened by the same ``open_context`` and guarded
by the same ``NetworkGuard`` as a headless render: every target is resolved and pinned
through ``pin_destination`` (allowlist, public addresses unless granted), the browser maps
only those addresses, and each request is checked. Only ``headless=False`` differs.
Closing the context flushes the profile to disk, which the caller then locks down.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from rastro.adapters.playwright_browser import NetworkGuard
from rastro.adapters.playwright_launch import open_context
from rastro.application.destinations import pin_destination
from rastro.domain.acquisition import AcquisitionPolicy, PinnedTarget
from rastro.domain.models import ConfigurationError
from rastro.ports.acquisition import Resolver

__all__ = ["TerminalInteraction"]

_INSTALL = "Install pip install 'rastro-engine[browser]' then playwright install chromium"
_PROMPT = "Log in in the opened browser window, then press Enter here (or close the window)."
_REQUESTS = 5_000  # a person browsing: the guard's budget is generous, never unlimited


class TerminalInteraction:
    """Interactive only on a real terminal outside CI; the browser module and DNS are injectable."""

    def __init__(self, api: Any = None, resolver: Resolver | None = None) -> None:
        self._api, self._resolver = api, resolver

    @property
    def interactive(self) -> bool:
        return sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("CI")

    async def login(self, directory: Path, url: str, policy: AcquisitionPolicy) -> None:
        api = self._api or _playwright()
        targets = await self._pinned(url, policy)  # refuses an unsafe answer before any window
        guard = NetworkGuard(policy)
        guard.begin(policy.model_copy(update={"max_requests": _REQUESTS}))
        async with AsyncExitStack() as stack:
            driver = await stack.enter_async_context(api.async_playwright())
            context = await open_context(stack, driver, targets, policy, headed=True)
            closed = asyncio.Event()
            context.on("close", lambda *_: closed.set())
            page = context.pages[0] if context.pages else await context.new_page()
            await guard.setup(page)
            await page.goto(targets[0].url)
            print(_PROMPT, file=sys.stderr, flush=True)
            await _enter_or_closed(closed)
            # the stack closes the context last: that flushes cookies and storage

    async def _pinned(self, url: str, policy: AcquisitionPolicy) -> tuple[PinnedTarget, ...]:
        resolver = self._resolver or _system_resolver()
        first = await pin_destination(url, policy, resolver)
        rest = [
            await pin_destination(f"https://{f'[{h}]' if ':' in h else h}/", policy, resolver)
            for h in policy.allowed_hosts
            if h != first.host
        ]
        return (first, *rest)


def _system_resolver() -> Resolver:
    from rastro.adapters.dns import SystemResolver

    return SystemResolver()


def _playwright() -> Any:
    try:
        return importlib.import_module("playwright.async_api")
    except ImportError:
        raise ConfigurationError(_INSTALL) from None


async def _enter_or_closed(closed: asyncio.Event) -> None:
    enter = asyncio.ensure_future(asyncio.to_thread(sys.stdin.readline))
    shut = asyncio.ensure_future(closed.wait())
    await asyncio.wait({enter, shut}, return_when=asyncio.FIRST_COMPLETED)
    shut.cancel()
