"""Camoufox (hardened Firefox) behind the browser port, at the stealth level.

Camoufox hands back a Playwright browser, so pages, steps and results reuse the Playwright
adapters. Firefox has no DevTools Fetch domain or host-resolver flags: every request is judged by
Playwright's route (allowlist, blocked domains, request budget) and, with no operator proxy,
connected through a loopback pin proxy that validates and pins the address. Operator
proxies come only from the job's egress profiles; GeoIP is used only through such a proxy.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TYPE_CHECKING, Any

from rastro.adapters.browser_controls_apply import context_options, request_allowed
from rastro.adapters.camoufox_pin_proxy import PinProxy, pin_proxy
from rastro.adapters.playwright_browser import NetworkGuard, proxy_option
from rastro.adapters.playwright_launch import load_page
from rastro.application.browser_proxy import BROWSER_PROXY
from rastro.domain.acquisition import (
    AcquisitionError,
    AcquisitionPolicy,
    AcquisitionResult,
    PinnedTarget,
)
from rastro.domain.models import ConfigurationError, Outcome
from rastro.ports.acquisition import Resolver

if TYPE_CHECKING:
    from rastro.adapters.playwright_session import PlaywrightSession

__all__ = ["CamoufoxEngine", "RouteGuard"]

INSTALL = "Install pip install 'rastro-engine[camoufox]' then python -m camoufox fetch"


class RouteGuard(NetworkGuard):
    """The network guard for Firefox: Playwright routes only, no DevTools session."""

    async def setup(self, page: Any) -> None:
        if page in self._guarded:
            return

        async def route(route: Any) -> None:
            request = route.request
            allowed = (
                self.active
                and request.frame.page == page
                and request_allowed(request.url, request.resource_type, self.policy)
            )
            if self.active:
                if self.requests >= self.policy.max_requests:
                    self.issue, allowed = "request_limit", False
                if allowed:
                    self.requests += 1
                elif request.resource_type == "document":
                    self.issue = self.issue or "destination_denied"
            await (route.continue_() if allowed else route.abort())

        try:
            await page.context.route("**/*", route)
            await page.context.route_web_socket("**/*", lambda ws: ws.close())
            self._guarded.add(page)
        except Exception:
            await page.close()
            raise AcquisitionError("browser_guard_failed", Outcome.PERMANENT_FAILURE) from None


_PREFS = {
    "network.proxy.no_proxies_on": "",  # loopback and local names go through the proxy too
    "network.proxy.allow_hijacking_localhost": True,
    "network.trr.mode": 5,  # no DNS-over-HTTPS: nothing resolves outside the proxy
    "network.dns.disableIPv6": True,
}


class CamoufoxEngine:
    """Without an operator egress proxy, every render goes through ``PinProxy`` (ADR 0043)."""

    def __init__(self, resolver: Resolver | None = None) -> None:
        try:
            self.api = importlib.import_module("camoufox.async_api")
        except ImportError:
            raise ConfigurationError(INSTALL) from None
        self._resolver = resolver

    def _launch(self, policy: AcquisitionPolicy, pinned: PinProxy | None) -> Any:
        virtual = policy.browser.display == "virtual"
        if virtual and not sys.platform.startswith("linux"):
            raise ConfigurationError('acquisition.browser display = "virtual" needs Linux')
        operator = proxy_option(BROWSER_PROXY.get())
        proxy = operator
        if pinned is not None:
            proxy = {"server": f"http://127.0.0.1:{pinned.port}"}
        return self.api.AsyncCamoufox(
            headless="virtual" if virtual else True,
            proxy=proxy,
            geoip=operator is not None,
            block_webrtc=True,
            firefox_user_prefs=_PREFS,
        )

    async def _context(self, stack: AsyncExitStack, policy: AcquisitionPolicy) -> Any:
        pinned: PinProxy | None = None
        if BROWSER_PROXY.get() is None:  # an operator proxy keeps the same trust as Chromium
            if self._resolver is None:
                from rastro.adapters.dns import SystemResolver

                self._resolver = SystemResolver()
            pinned = await stack.enter_async_context(pin_proxy(policy, self._resolver))
        browser = await stack.enter_async_context(self._launch(policy, pinned))
        return await browser.new_context(
            accept_downloads=False, permissions=[], service_workers="block", **context_options()
        )

    async def render(
        self,
        target: PinnedTarget,
        *,
        policy: AcquisitionPolicy,
        max_bytes: int,
        targets: tuple[PinnedTarget, ...],
    ) -> AcquisitionResult:
        guard = RouteGuard(policy)
        try:
            async with AsyncExitStack() as stack:
                context = await self._context(stack, policy)
                page = await context.new_page()
                await guard.setup(page)
                return await load_page(page, guard, target.url, policy, max_bytes)
        except (AcquisitionError, ConfigurationError):
            raise
        except Exception:
            raise AcquisitionError(
                guard.issue or "browser_navigation_failed",
                Outcome.TRANSIENT_FAILURE,
                requests=guard.requests,
            ) from None

    @asynccontextmanager
    async def session(
        self, targets: tuple[PinnedTarget, ...], *, policy: AcquisitionPolicy
    ) -> AsyncIterator[PlaywrightSession]:
        """One Camoufox context for one source: same guard, blocks and budget as ``render``."""
        from rastro.adapters.playwright_session import PlaywrightSession

        guard = RouteGuard(policy)
        async with AsyncExitStack() as stack:
            try:
                context = await self._context(stack, policy)
            except ConfigurationError:
                raise
            except Exception:
                raise AcquisitionError(
                    "browser_navigation_failed", Outcome.TRANSIENT_FAILURE
                ) from None
            yield PlaywrightSession(context, guard)
