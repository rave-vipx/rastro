"""Turnstile handling against fake pages and frames (no browser)."""

import pytest

from rastro.adapters.playwright_launch import load_page
from rastro.adapters.turnstile import AUTOPASS_MS, MAX_CLICKS, POLL_MS, resolve_turnstile
from rastro.domain.acquisition import AcquisitionError, AcquisitionPolicy
from rastro.domain.models import Outcome

HOSTS = ("site.example", "challenges.cloudflare.com")


def policy(**kw):
    base = {"allowed_hosts": HOSTS, "render": "stealth", "solve_challenges": True}
    return AcquisitionPolicy(**{**base, **kw})


class Frame:
    url = "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/turnstile"

    async def frame_element(self):
        return self

    async def bounding_box(self):
        return {"x": 10, "y": 20, "width": 300, "height": 65}


class Mouse:
    def __init__(self, page):
        self.page = page

    async def click(self, x, y):
        self.page.clicks.append((x, y))
        if self.page.passes_on_click == len(self.page.clicks):
            self.page.token = True


class Page:
    url = "https://site.example/"

    def __init__(self, *, widget=True, autopass_after=None, passes_on_click=None, body="<p>ok</p>"):
        self.frames = [Frame()] if widget else []
        self.clicks, self.waited, self.token = [], 0, False
        self.autopass_after, self.passes_on_click, self.body = autopass_after, passes_on_click, body
        self.mouse = Mouse(self)

    async def evaluate(self, script):
        return self.token

    async def wait_for_timeout(self, ms):
        self.waited += ms
        if self.autopass_after is not None and self.waited >= self.autopass_after:
            self.token = True

    async def goto(self, url, **kw):
        return type("R", (), {"status": 200})()

    async def content(self):
        return self.body


@pytest.mark.asyncio
async def test_turnstile_needs_grant_and_allowlist():
    page = Page()
    assert await resolve_turnstile(page, policy(solve_challenges=False)) is False
    assert await resolve_turnstile(page, policy(allowed_hosts=("site.example",))) is False
    assert page.clicks == [] and page.waited == 0
    assert await resolve_turnstile(Page(autopass_after=0), policy()) is True


@pytest.mark.asyncio
async def test_turnstile_waits_autopass_first():
    page = Page(autopass_after=POLL_MS * 2)
    assert await resolve_turnstile(page, policy()) is True
    assert page.clicks == []


@pytest.mark.asyncio
async def test_turnstile_bounded_attempts():
    page = Page()
    assert await resolve_turnstile(page, policy()) is True
    assert len(page.clicks) == MAX_CLICKS
    assert page.waited >= AUTOPASS_MS
    assert page.clicks[0] == (38, 52.5)
    clicked = Page(passes_on_click=2)
    assert await resolve_turnstile(clicked, policy()) is True
    assert len(clicked.clicks) == 2


@pytest.mark.asyncio
async def test_no_widget_is_not_a_turnstile_page():
    assert await resolve_turnstile(Page(widget=False), policy()) is False


@pytest.mark.asyncio
async def test_capped_below_challenge_never_runs():
    page = Page()
    assert (
        await resolve_turnstile(page, policy().model_copy(update={"max_level": "stealth"})) is False
    )
    assert page.clicks == [] and page.waited == 0


class Cleared(Page):
    """The widget goes away and the body is clean once the checkbox is clicked."""

    async def evaluate(self, script):
        return bool(self.clicks)

    async def wait_for_timeout(self, ms):
        await super().wait_for_timeout(ms)
        if self.clicks:
            self.frames, self.body = [], "<p>real page</p>"


async def judged(page):
    from rastro.adapters.playwright_browser import NetworkGuard

    guard = NetworkGuard(policy())
    return await load_page(page, guard, "https://site.example/", policy(), 10_000)


@pytest.mark.asyncio
async def test_unsolved_is_restriction():
    with pytest.raises(AcquisitionError) as error:
        await judged(Page(body="<div class='cf-turnstile'></div>"))
    assert error.value.code == "challenge_unsolved"
    assert error.value.outcome is Outcome.ACCESS_RESTRICTION


@pytest.mark.asyncio
async def test_forged_token_is_unsolved():
    page = Page(autopass_after=0, body="<div class='cf-turnstile'></div>")  # token set, widget kept
    with pytest.raises(AcquisitionError) as error:
        await judged(page)
    assert error.value.code == "challenge_unsolved"
    page = Page(autopass_after=0, body="<p>no marker</p>")  # iframe still there
    with pytest.raises(AcquisitionError):
        await judged(page)


@pytest.mark.asyncio
async def test_solved_only_when_markers_gone():
    result = await judged(Cleared(body="<div class='cf-turnstile'></div>"))
    assert result.challenge_solved is True
    assert "cf-turnstile" not in result.body
