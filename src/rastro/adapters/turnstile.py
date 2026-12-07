"""Cloudflare Turnstile at the challenge level: wait for auto-pass, then click a few times.

Runs only when the job asked for ``solve_challenges`` (the capability gate has already
checked the grant), the Turnstile host is on the job's allowlist and ``max_level`` allows
the challenge level. No third-party solver: the checkbox is clicked in the page itself.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from rastro.domain.acquisition import LADDER_LEVELS, AcquisitionPolicy

__all__ = ["TURNSTILE_HOST", "resolve_turnstile", "turnstile_enabled", "widget_present"]

TURNSTILE_HOST = "challenges.cloudflare.com"
MAX_CLICKS = 3
AUTOPASS_MS = 5000
POLL_MS = 500
AFTER_CLICK_MS = 2000
SETTLE_MS = 1500
_CHECKBOX_OFFSET = 28  # the checkbox sits near the widget's left edge
_TOKEN = (
    "() => Array.from(document.querySelectorAll('[name=\"cf-turnstile-response\"]'))"
    ".some(input => input.value)"
)


def turnstile_enabled(policy: AcquisitionPolicy) -> bool:
    if not policy.solve_challenges or TURNSTILE_HOST not in policy.allowed_hosts:
        return False
    if policy.max_level is None:
        return True
    return LADDER_LEVELS.index(policy.max_level) >= LADDER_LEVELS.index("challenge")


def _widget(page: Any) -> Any | None:
    """The Turnstile iframe; ``page.frames`` includes iframes inside shadow roots."""
    for frame in page.frames:
        if urlsplit(frame.url).hostname == TURNSTILE_HOST:
            return frame
    return None


def widget_present(page: Any) -> bool:
    return _widget(page) is not None


async def _hint(page: Any) -> bool:
    """The token is only a hint to stop early: the page controls it, so it is never proof."""
    return bool(await page.evaluate(_TOKEN))


async def _click(frame: Any, page: Any) -> None:
    box = await (await frame.frame_element()).bounding_box()
    if box:
        await page.mouse.click(box["x"] + _CHECKBOX_OFFSET, box["y"] + box["height"] / 2)


async def resolve_turnstile(page: Any, policy: AcquisitionPolicy) -> bool:
    """True when a widget was handled; the caller judges the re-read page, never this."""
    if not turnstile_enabled(policy):
        return False
    frame = _widget(page)
    if frame is None:
        return False
    for _ in range(AUTOPASS_MS // POLL_MS):  # most widgets pass by themselves
        if await _hint(page) or _widget(page) is None:
            break
        await page.wait_for_timeout(POLL_MS)
    else:
        for _ in range(MAX_CLICKS):
            current = _widget(page)
            if current is None:
                break
            await _click(current, page)
            await page.wait_for_timeout(AFTER_CLICK_MS)
            if await _hint(page):
                break
    await page.wait_for_timeout(SETTLE_MS)  # let the page navigate or drop the widget
    return True
