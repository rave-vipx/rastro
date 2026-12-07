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


class Context:
    def __init__(self):
        self.jar = []

    async def cookies(self):
        return list(self.jar)


class Document:
    """A main-frame navigation response."""

    def __init__(self, page, body):
        self.frame, self._body = page.main_frame, body
        self.request = type("Req", (), {"is_navigation_request": lambda self: True})()

    async def text(self):
        return self._body


class Page:
    url = "https://site.example/"
    main_frame = object()
    context = None

    def __init__(self, *, widget=True, autopass_after=None, passes_on_click=None, body="<p>ok</p>"):
        self.frames = [Frame()] if widget else []
        self.clicks, self.waited, self.token = [], 0, False
        self.autopass_after, self.passes_on_click, self.body = autopass_after, passes_on_click, body
        self.mouse = Mouse(self)
        self.context, self.listeners = Context(), []

    def on(self, event, callback):
        self.listeners.append(callback)

    def remove_listener(self, event, callback):
        self.listeners.remove(callback)

    def navigate(self, body):
        for callback in list(self.listeners):
            callback(Document(self, body))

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


CLEARANCE = {"name": "cf_clearance", "domain": ".site.example", "value": "x", "httpOnly": True}


class Cleared(Page):
    """After the click the page script drops the widget; ``signal`` is what the server did."""

    def __init__(self, signal=None, **kw):
        super().__init__(body="<div class='cf-turnstile'></div>", **kw)
        self.signal = signal

    async def evaluate(self, script):
        return bool(self.clicks)

    async def wait_for_timeout(self, ms):
        await super().wait_for_timeout(ms)
        if self.clicks and self.frames:
            self.frames, self.body = [], "<p>real page</p>"
            if self.signal == "cookie":
                self.context.jar.append(CLEARANCE)
            elif self.signal == "js_cookie":
                self.context.jar.append({**CLEARANCE, "httpOnly": False})
            elif self.signal == "document":
                self.navigate("<p>real page</p>")
            elif self.signal == "challenge_document":
                self.navigate("<div class='cf-turnstile'></div>")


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
async def test_dom_removal_without_server_signal_is_unsolved():
    with pytest.raises(AcquisitionError) as error:
        await judged(Cleared())
    assert error.value.code == "challenge_unsolved"
    assert error.value.outcome is Outcome.ACCESS_RESTRICTION


@pytest.mark.asyncio
async def test_solved_with_httponly_clearance():
    result = await judged(Cleared("cookie"))
    assert result.challenge_solved is True
    assert "cf-turnstile" not in result.body


@pytest.mark.asyncio
async def test_solved_with_new_clean_document():
    assert (await judged(Cleared("document"))).challenge_solved is True
    with pytest.raises(AcquisitionError):  # a new document that is still a challenge
        await judged(Cleared("challenge_document"))


@pytest.mark.asyncio
async def test_js_set_clearance_cookie_not_httponly_is_unsolved():
    with pytest.raises(AcquisitionError) as error:
        await judged(Cleared("js_cookie"))
    assert error.value.code == "challenge_unsolved"
