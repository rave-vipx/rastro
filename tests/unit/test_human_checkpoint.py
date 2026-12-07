"""Human login checkpoint (N63, ADR 0047): a fake terminal and a fake browser."""

import os
import stat
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from rastro.adapters.headed_login import TerminalInteraction
from rastro.application.browser_acquisition import BrowserAcquirer
from rastro.application.human_checkpoint import (
    MARKER,
    CheckpointRefused,
    _fresh,
    ensure_checkpoint,
    interactive_session,
    run_login,
)
from rastro.application.operator_trust import input_origin, operator_trust
from rastro.domain.acquisition import AcquisitionError, AcquisitionPolicy, AcquisitionResult
from rastro.domain.browser_controls import BrowserControls
from rastro.domain.failure_cause import classify
from rastro.domain.models import ConfigurationError, Outcome, Source

SECRET = "sessionid=TOPSECRETCOOKIE"
URL = "https://shop.example/"


@pytest.fixture(autouse=True)
def profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("RASTRO_PROFILE_DIR", str(tmp_path))
    monkeypatch.setenv("RASTRO_ALLOW_CAPABILITIES", "persistent_session")
    monkeypatch.delenv("CI", raising=False)
    return tmp_path


class FakeInteraction:
    """Records the headed login; writes a world-readable cookie file like a browser might."""

    def __init__(self, interactive=True):
        self.interactive = interactive
        self.calls = []

    async def login(self, directory, url, policy):
        self.calls.append({"headed": True, "user_data_dir": directory, "url": url})
        (directory / "Default").mkdir(parents=True, exist_ok=True)
        cookies = directory / "Default" / "Cookies"
        cookies.write_text(SECRET)
        cookies.chmod(0o644)


def policy(**browser):
    controls = {"checkpoint": "login", "session_profile": "shop", **browser}
    return AcquisitionPolicy(
        allowed_hosts=("shop.example",),
        render="browser",
        min_interval_seconds=0,
        browser=BrowserControls(**controls),
    )


def acquirer(pol):
    renderer = AsyncMock()
    renderer.render.return_value = AcquisitionResult(
        URL, "<p>Account</p>", Outcome.SUCCESS, None, http_status=200
    )
    transport, resolver = AsyncMock(), AsyncMock()
    resolver.resolve.return_value = ("93.184.216.34",)
    transport.get.return_value = MagicMock(status=404, headers={}, body=b"")
    return BrowserAcquirer(pol, renderer=renderer, transport=transport, resolver=resolver), renderer


@pytest.mark.asyncio
async def test_checkpoint_refused_non_interactive():
    client, renderer = acquirer(policy())
    result = await client.acquire(Source(url=URL), max_bytes=1000)
    assert result.issue_code == "needs_human"
    assert result.status == Outcome.ACCESS_RESTRICTION
    assert result.body is None
    renderer.render.assert_not_awaited()
    cause, step = classify("needs_human")
    assert cause == "access"
    assert "rastro job login" in step


@pytest.mark.asyncio
async def test_checkpoint_watch_fails_needs_human():
    fake = FakeInteraction(interactive=False)  # a terminal-less scheduler tick
    with interactive_session(fake), pytest.raises(AcquisitionError) as error:
        await ensure_checkpoint(policy(), URL)
    assert error.value.code == "needs_human"
    assert fake.calls == []


@pytest.mark.asyncio
async def test_checkpoint_saves_session_0600(profiles):
    fake = FakeInteraction()
    name = await run_login(fake, policy(), URL, now=datetime.now(UTC))
    assert name == "shop"
    assert fake.calls[0]["headed"] is True
    assert fake.calls[0]["user_data_dir"] == (profiles / "shop").resolve()
    directory = profiles / "shop"
    if os.name != "nt":  # Windows has no POSIX modes; the folder's access rules apply
        assert stat.S_IMODE((directory / "Default" / "Cookies").stat().st_mode) == 0o600
        assert stat.S_IMODE((directory / MARKER).stat().st_mode) == 0o600
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE((directory / "Default").stat().st_mode) == 0o700
    datetime.fromisoformat((directory / MARKER).read_text())  # only a timestamp
    assert SECRET not in (directory / MARKER).read_text()


@pytest.mark.asyncio
async def test_checkpoint_resume_uses_session():
    fake = FakeInteraction()
    client, renderer = acquirer(policy())
    with interactive_session(fake):
        first = await client.acquire(Source(url=URL), max_bytes=1000)
        second = await client.acquire(Source(url=URL), max_bytes=1000)
    assert first.body and second.body
    assert len(fake.calls) == 1  # the second run reuses the fresh profile
    assert renderer.render.await_count == 2


@pytest.mark.asyncio
async def test_checkpoint_expired_profile_needs_login(profiles):
    pol = policy(checkpoint_max_age_days=1)
    old = datetime.now(UTC) - timedelta(days=2)
    await run_login(FakeInteraction(), pol, URL, now=old)
    with pytest.raises(AcquisitionError) as error:
        await ensure_checkpoint(pol, URL)  # no terminal: expired means needs_human
    assert error.value.code == "needs_human"
    fake = FakeInteraction()
    with interactive_session(fake):
        await ensure_checkpoint(pol, URL)  # at a terminal it logs in again
    assert len(fake.calls) == 1


def test_checkpoint_requires_session_profile():
    pol = AcquisitionPolicy(
        allowed_hosts=("shop.example",),
        render="browser",
        browser=BrowserControls(checkpoint="login"),
    )
    with pytest.raises(ConfigurationError, match="persistent browser profile") as error:
        acquirer(pol)
    assert "session_profile" in (error.value.hint or "")


def test_checkpoint_refused_for_untrusted_origin():
    grants = {"mcp": frozenset({"persistent_session"})}
    with (
        operator_trust(untrusted=grants),
        input_origin("mcp"),
        pytest.raises(CheckpointRefused) as error,
    ):
        acquirer(policy())
    assert error.value.error_code == "capability_refused"


@pytest.mark.asyncio
async def test_checkpoint_never_logs_cookies(capsys, caplog, profiles):
    old = datetime.now(UTC) - timedelta(days=5)
    await run_login(FakeInteraction(), policy(), URL, now=old)
    with pytest.raises(AcquisitionError) as error:
        await ensure_checkpoint(policy(checkpoint_max_age_days=1), URL)
    assert error.value.code == "needs_human"
    seen = capsys.readouterr()
    assert SECRET not in seen.out + seen.err + caplog.text + str(error.value)
    assert str(profiles) not in seen.out + seen.err + caplog.text


@pytest.mark.asyncio
async def test_checkpoint_url_must_be_allowed():
    pol = policy(checkpoint_url="https://other.example/login")
    with pytest.raises(AcquisitionError) as error:
        await run_login(FakeInteraction(), pol, URL, now=datetime.now(UTC))
    assert error.value.code == "host_not_allowed"


def test_terminal_interaction_needs_a_tty_outside_ci(monkeypatch):
    # pytest captures stdin/stdout, so there is no terminal here.
    assert TerminalInteraction().interactive is False
    monkeypatch.setenv("CI", "1")
    assert TerminalInteraction().interactive is False


class FakeResolver:
    def __init__(self, *addresses):
        self.addresses = addresses

    async def resolve(self, host, port):
        return self.addresses


def fake_playwright():
    context = MagicMock()
    context.pages = []
    page = AsyncMock()
    page.context = MagicMock(route=AsyncMock(), route_web_socket=AsyncMock())
    page.context.new_cdp_session = AsyncMock(return_value=MagicMock(send=AsyncMock()))
    context.new_page = AsyncMock(return_value=page)
    context.close = AsyncMock()
    driver = MagicMock()
    driver.chromium.launch_persistent_context = AsyncMock(return_value=context)
    api = MagicMock()
    api.async_playwright.return_value.__aenter__ = AsyncMock(return_value=driver)
    api.async_playwright.return_value.__aexit__ = AsyncMock(return_value=None)
    return api, driver, context, page


@pytest.mark.asyncio
async def test_headed_login_uses_pinned_destinations(profiles, monkeypatch):
    api, driver, context, page = fake_playwright()
    monkeypatch.setattr("rastro.adapters.headed_login._enter_or_closed", AsyncMock())
    directory = profiles / "shop"
    interaction = TerminalInteraction(api, FakeResolver("93.184.216.34"))
    await interaction.login(directory, URL, policy())
    args, options = driver.chromium.launch_persistent_context.call_args
    assert args == (str(directory),)
    assert options["headless"] is False
    flags = " ".join(options["args"])  # the headless path's pinning and proxy flags
    assert "MAP shop.example 93.184.216.34" in flags
    assert "MAP * ~NOTFOUND" in flags
    assert "--no-proxy-server" in flags
    assert options["service_workers"] == "block"
    page.context.new_cdp_session.assert_awaited_once()  # the same DevTools Fetch guard
    page.goto.assert_awaited_once_with(URL)
    context.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [("127.0.0.1",), ("93.184.216.34", "10.0.0.5")])
async def test_headed_login_refuses_rebinding(profiles, answer):
    api, driver, _, _ = fake_playwright()
    interaction = TerminalInteraction(api, FakeResolver(*answer))
    with pytest.raises(AcquisitionError) as error:
        await interaction.login(profiles / "shop", URL, policy())
    assert error.value.code == "destination_denied"
    driver.chromium.launch_persistent_context.assert_not_awaited()


def test_checkpoint_future_stamp_is_expired(profiles):
    directory = profiles / "shop"
    directory.mkdir()
    marker = directory / MARKER
    now = datetime.now(UTC)
    stamps = [
        (now + timedelta(days=400)).isoformat(),  # future
        datetime.now().replace(tzinfo=None).isoformat(),  # naive
        "yesterday",
        f" {now.isoformat()}\n",
    ]
    for stamp in stamps:
        marker.write_text(stamp)
        assert not _fresh(directory, 30, now)
    marker.write_text((now + timedelta(minutes=2)).isoformat())  # small clock skew is fine
    assert _fresh(directory, 30, now)


@pytest.mark.asyncio
async def test_checkpoint_refuses_cdp_and_real_chrome(profiles):
    for extra in ({"cdp_url_env": "REMOTE_BROWSER"}, {"real_chrome": True}):
        with pytest.raises(ValueError, match="cannot be combined"):
            BrowserControls(checkpoint="login", session_profile="shop", **extra)
    pol = AcquisitionPolicy(
        allowed_hosts=("shop.example",),
        browser=BrowserControls(session_profile="shop", real_chrome=True),
    )
    api, driver, _, _ = fake_playwright()
    with pytest.raises(ConfigurationError, match="headed login"):
        await TerminalInteraction(api, FakeResolver("93.184.216.34")).login(
            profiles / "shop", URL, pol
        )
    driver.chromium.launch_persistent_context.assert_not_awaited()
