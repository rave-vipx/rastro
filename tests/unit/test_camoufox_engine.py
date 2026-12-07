"""N61: the Camoufox engine renders at the stealth level, behind the grant and the cap."""

from __future__ import annotations

import sys
import types
from contextlib import asynccontextmanager
from typing import Any, ClassVar

import pytest

from rastro.application.browser_proxy import BROWSER_PROXY
from rastro.application.capability_gate import CapabilityRefused, require_capabilities
from rastro.application.operator_trust import input_origin, operator_trust
from rastro.domain.acquisition import PinnedTarget, ProxyRoute
from rastro.domain.browser_controls import BrowserControls
from rastro.domain.jobs import Job
from rastro.domain.models import ConfigurationError

TARGET = PinnedTarget(
    url="https://shop.example/", host="shop.example", address="93.184.216.34", port=443
)


def job(*, engine="camoufox", max_level=None, render="browser") -> Job:
    acquisition: dict[str, Any] = {
        "allowed_hosts": ["shop.example"],
        "render": render,
        "browser": {"engine": engine},
    }
    if max_level:
        acquisition["max_level"] = max_level
    return Job.model_validate(
        {
            "format_version": 1,
            "sources": [{"url": "https://shop.example/"}],
            "fields": [{"name": "title", "type": "string"}],
            "recipe": {"strategy": "css", "record_selector": "p", "fields": {"title": "::text"}},
            "acquisition": acquisition,
        }
    )


class FakeResponse:
    status = 200


class FakePage:
    url = "https://shop.example/"

    def __init__(self, context: FakeContext) -> None:
        self.context = context

    async def goto(self, url: str, **_: Any) -> FakeResponse:
        return FakeResponse()

    async def content(self) -> str:
        return "<p>hello</p>"

    async def evaluate(self, *_: Any, **__: Any) -> Any:
        return None

    async def wait_for_load_state(self, *_: Any, **__: Any) -> None:
        return None

    async def close(self) -> None:
        return None


class FakeContext:
    def __init__(self, options: dict[str, Any]) -> None:
        self.options, self.routes = options, 0

    async def new_page(self) -> FakePage:
        return FakePage(self)

    async def route(self, *_: Any) -> None:
        self.routes += 1

    async def route_web_socket(self, *_: Any) -> None:
        return None


class FakeBrowser:
    async def new_context(self, **options: Any) -> FakeContext:
        FakeCamoufox.contexts.append(FakeContext(options))
        return FakeCamoufox.contexts[-1]


class FakeCamoufox:
    launches: ClassVar[list[dict[str, Any]]] = []
    contexts: ClassVar[list[FakeContext]] = []

    def __init__(self, **kwargs: Any) -> None:
        FakeCamoufox.launches.append(kwargs)

    async def __aenter__(self) -> FakeBrowser:
        return FakeBrowser()

    async def __aexit__(self, *_: Any) -> None:
        return None


@pytest.fixture
def fake_camoufox(monkeypatch):
    FakeCamoufox.launches, FakeCamoufox.contexts = [], []
    module = types.ModuleType("camoufox.async_api")
    module.AsyncCamoufox = FakeCamoufox  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "camoufox", types.ModuleType("camoufox"))
    monkeypatch.setitem(sys.modules, "camoufox.async_api", module)

    @asynccontextmanager
    async def pin(*_: Any):
        yield types.SimpleNamespace(port=40123)  # the real proxy is covered in its own tests

    monkeypatch.setattr("rastro.adapters.camoufox_engine.pin_proxy", pin)
    return FakeCamoufox


async def render(engine, policy):
    return await engine.render(TARGET, policy=policy, max_bytes=10_000, targets=(TARGET,))


def test_camoufox_requires_stealth_grant():
    with input_origin("mcp"), pytest.raises(CapabilityRefused) as refused:
        require_capabilities(job())
    assert "stealth" in str(refused.value)
    with input_origin("mcp"), operator_trust(untrusted={"mcp": frozenset({"stealth"})}):
        require_capabilities(job())
    require_capabilities(job())  # the operator's own job needs no flag
    assert "stealth" not in BrowserControls().requested_capabilities()


def test_camoufox_refused_above_max_level():
    with pytest.raises(ConfigurationError, match="max_level"):
        job(max_level="browser")
    job(max_level="stealth")
    assert job().acquisition.floor_level == "stealth"


def test_camoufox_missing_extra_message(monkeypatch):
    monkeypatch.setitem(sys.modules, "camoufox", None)
    monkeypatch.setitem(sys.modules, "camoufox.async_api", None)
    from rastro.browser import renderer_for

    with pytest.raises(ConfigurationError, match=r"rastro-engine\[camoufox\]"):
        renderer_for("browser", "camoufox")


@pytest.mark.asyncio
async def test_camoufox_renders_through_playwright_port(fake_camoufox):
    from rastro.adapters.camoufox_engine import CamoufoxEngine
    from rastro.browser import renderer_for

    engine = renderer_for("stealth", "camoufox")
    assert isinstance(engine, CamoufoxEngine)
    result = await render(engine, job().acquisition)
    assert "hello" in result.body
    assert fake_camoufox.launches[0]["headless"] is True
    context = fake_camoufox.contexts[0]
    assert context.options["service_workers"] == "block" and context.routes == 1


@pytest.mark.asyncio
async def test_camoufox_proxy_from_egress_only(fake_camoufox):
    from rastro.adapters.camoufox_engine import CamoufoxEngine

    engine, policy = CamoufoxEngine(), job().acquisition
    await render(engine, policy)
    first = fake_camoufox.launches[0]
    assert first["proxy"] == {"server": "http://127.0.0.1:40123"} and not first["geoip"]
    token = BROWSER_PROXY.set(ProxyRoute("edge", "http://proxy.example:8080"))
    try:
        await render(engine, policy)
    finally:
        BROWSER_PROXY.reset(token)
    launch = fake_camoufox.launches[1]
    assert launch["proxy"] == {"server": "http://proxy.example:8080"} and launch["geoip"] is True
    assert "proxy" not in type(policy.browser).model_fields


@pytest.mark.asyncio
async def test_virtual_display_needs_linux(fake_camoufox, monkeypatch):
    from rastro.adapters.camoufox_engine import CamoufoxEngine

    monkeypatch.setattr(sys, "platform", "darwin")
    browser = job().acquisition.browser.model_copy(update={"display": "virtual"})
    policy = job().acquisition.model_copy(update={"browser": browser})
    with pytest.raises(ConfigurationError, match="Linux"):
        await render(CamoufoxEngine(), policy)


@pytest.mark.asyncio
async def test_route_guard_aborts_unlisted_hosts_and_counts_budget():
    from rastro.adapters.camoufox_engine import RouteGuard

    handlers: list[Any] = []

    class Ctx:
        async def route(self, _pattern: str, handler: Any) -> None:
            handlers.append(handler)

        async def route_web_socket(self, *_: Any) -> None:
            return None

    class Page:
        context = Ctx()

    page = Page()

    class Request:
        def __init__(self, url: str) -> None:
            self.url, self.resource_type = url, "document"
            self.frame = types.SimpleNamespace(page=page)

    class Route:
        def __init__(self, url: str) -> None:
            self.request, self.verdict = Request(url), ""

        async def abort(self) -> None:
            self.verdict = "abort"

        async def continue_(self) -> None:
            self.verdict = "continue"

    guard = RouteGuard(job().acquisition)
    await guard.setup(page)
    ok, denied = Route("https://shop.example/a"), Route("https://other.example/")
    await handlers[0](ok)
    await handlers[0](denied)
    assert (ok.verdict, denied.verdict) == ("continue", "abort")
    assert guard.requests == 1 and guard.issue == "destination_denied"
