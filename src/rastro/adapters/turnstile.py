"""Cloudflare Turnstile at the challenge level: wait for auto-pass, then click a few times.

Runs only when the job asked for ``solve_challenges`` (the capability gate has already
checked the grant), the Turnstile host is on the job's allowlist and ``max_level`` allows
the challenge level. No third-party solver: the checkbox is clicked in the page itself.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from rastro.domain.acquisition import LADDER_LEVELS, AcquisitionPolicy

__all__ = [
    "CHALLENGE_MARKERS",
    "TURNSTILE_HOST",
    "judge_turnstile",
    "resolve_turnstile",
    "turnstile_enabled",
    "widget_present",
]

TURNSTILE_HOST = "challenges.cloudflare.com"
CHALLENGE_MARKERS = ("cf-chl-", "cf-turnstile", "g-recaptcha", "hcaptcha")
CLEARANCE = "cf_clearance"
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


async def _clearances(page: Any) -> set[tuple[str, str]]:
    """HttpOnly clearance cookies for the page host: only the server can set those."""
    host = urlsplit(page.url).hostname or ""
    found = set()
    for cookie in await page.context.cookies():
        domain = str(cookie.get("domain", "")).lstrip(".")
        server_set = cookie.get("name") == CLEARANCE and cookie.get("httpOnly") is True
        if server_set and (host == domain or host.endswith("." + domain)):
            found.add((domain, str(cookie.get("value"))))  # the value is never logged
    return found


class _Documents:
    """Main-frame document responses seen from the browser's own network events."""

    def __init__(self, page: Any) -> None:
        self.page = page
        self.seen: list[Any] = []
        page.on("response", self._on)

    def _on(self, response: Any) -> None:
        if response.request.is_navigation_request() and response.frame == self.page.main_frame:
            self.seen.append(response)

    async def clean_new_document(self) -> bool:
        self.page.remove_listener("response", self._on)
        if not self.seen:
            return False
        try:
            body = (await self.seen[-1].text()).lower()
        except Exception:
            return False
        return not any(marker in body for marker in CHALLENGE_MARKERS)


async def judge_turnstile(page: Any, policy: AcquisitionPolicy) -> bool | None:
    """None: no Turnstile handled. True: the widget is gone and the server confirmed it
    (an HttpOnly clearance cookie or a new clean document). False: unsolved.

    The page's DOM and its token are page-controlled, so they never prove a solve.
    """
    if not turnstile_enabled(policy) or _widget(page) is None:
        return None
    before = await _clearances(page)
    documents = _Documents(page)
    await resolve_turnstile(page, policy)
    clean_document = await documents.clean_new_document()
    if widget_present(page):
        return False
    return bool(await _clearances(page) - before) or clean_document
