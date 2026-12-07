"""The operator's terminal and a headed Chromium for the human login checkpoint (ADR 0047).

Headed mode exists only here. Only navigation requests are checked against the job's
allowlist; the page's own resources load normally so a login form can work. Closing the
context flushes the profile to disk, which the caller then locks down.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
from pathlib import Path
from typing import Any

from rastro.adapters.browser_controls_apply import request_allowed
from rastro.domain.acquisition import AcquisitionPolicy
from rastro.domain.models import ConfigurationError

__all__ = ["TerminalInteraction"]

_INSTALL = "Install pip install 'rastro-engine[browser]' then playwright install chromium"
_PROMPT = "Log in in the opened browser window, then press Enter here (or close the window)."


class TerminalInteraction:
    """Interactive only on a real terminal outside CI; the browser module is injectable."""

    def __init__(self, api: Any = None) -> None:
        self._api = api

    @property
    def interactive(self) -> bool:
        return sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("CI")

    async def login(self, directory: Path, url: str, policy: AcquisitionPolicy) -> None:
        api = self._api or _playwright()
        async with api.async_playwright() as driver:
            context = await driver.chromium.launch_persistent_context(
                str(directory),
                headless=False,
                accept_downloads=False,
                service_workers="block",
            )
            closed = asyncio.Event()
            context.on("close", lambda *_: closed.set())
            try:
                await context.route("**/*", _navigation_guard(policy))
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(url)
                print(_PROMPT, file=sys.stderr, flush=True)
                await _enter_or_closed(closed)
            finally:
                await context.close()  # flushes cookies and storage into the profile


def _playwright() -> Any:
    try:
        return importlib.import_module("playwright.async_api")
    except ImportError:
        raise ConfigurationError(_INSTALL) from None


def _navigation_guard(policy: AcquisitionPolicy) -> Any:
    async def route(route: Any) -> None:
        request = route.request
        if request.is_navigation_request() and not request_allowed(
            request.url, request.resource_type, policy
        ):
            await route.abort()
        else:
            await route.continue_()

    return route


async def _enter_or_closed(closed: asyncio.Event) -> None:
    enter = asyncio.ensure_future(asyncio.to_thread(sys.stdin.readline))
    shut = asyncio.ensure_future(closed.wait())
    await asyncio.wait({enter, shut}, return_when=asyncio.FIRST_COMPLETED)
    shut.cancel()
