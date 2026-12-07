"""N61: the loopback pin proxy owns Camoufox's DNS and connects only to validated addresses."""

from __future__ import annotations

import asyncio
import sys
import types
from typing import Any, ClassVar

import pytest

from rastro.adapters import camoufox_pin_proxy as module
from rastro.adapters.camoufox_pin_proxy import PinProxy
from rastro.application.browser_proxy import BROWSER_PROXY
from rastro.domain.acquisition import PinnedTarget, ProxyRoute
from rastro.domain.jobs import Job

TARGET = PinnedTarget("https://shop.example/", "shop.example", 443, "93.184.216.34")


def policy(**extra: Any):
    acquisition = {
        "allowed_hosts": ["shop.example"],
        "render": "browser",
        "browser": {"engine": "camoufox"},
        **extra,
    }
    return Job.model_validate(
        {
            "format_version": 1,
            "sources": [{"url": "https://shop.example/"}],
            "fields": [{"name": "title", "type": "string"}],
            "recipe": {"strategy": "css", "record_selector": "p", "fields": {"title": "::text"}},
            "acquisition": acquisition,
        }
    ).acquisition


class Resolver:
    def __init__(self, *addresses: str) -> None:
        self.addresses, self.calls = addresses, 0

    async def resolve(self, host: str, port: int) -> tuple[str, ...]:
        self.calls += 1
        return self.addresses


class Writer:
    def __init__(self) -> None:
        self.data, self.closed = b"", False

    def write(self, data: bytes) -> None:
        self.data += data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


def stream(data: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    reader.feed_data(data)
    reader.feed_eof()
    return reader


@pytest.fixture
def connects(monkeypatch):
    log: list[tuple[str, int]] = []
    upstream = Writer()

    async def open_connection(host: str, port: int):
        log.append((host, port))
        return stream(b"HELLO"), upstream

    monkeypatch.setattr(module.asyncio, "open_connection", open_connection)
    return log, upstream


async def handle(resolver: Resolver, head: bytes, **extra: Any) -> Writer:
    proxy, client = PinProxy(policy(**extra), resolver, idle_seconds=1), Writer()
    await proxy._handle(stream(head), client)  # type: ignore[arg-type]
    return client


CONNECT = b"CONNECT shop.example:443 HTTP/1.1\r\nHost: shop.example:443\r\n\r\n"


@pytest.mark.asyncio
async def test_pin_proxy_connects_to_validated_address_only(connects):
    log, upstream = connects
    resolver = Resolver("93.184.216.34")
    client = await handle(resolver, CONNECT)
    assert log == [("93.184.216.34", 443)] and resolver.calls == 1  # one lookup, then pinned
    assert client.data.startswith(b"HTTP/1.1 200") and client.data.endswith(b"HELLO")
    plain = await handle(
        Resolver("93.184.216.34"),
        b"GET http://shop.example/a?q=1 HTTP/1.1\r\nHost: shop.example\r\n"
        b"Proxy-Connection: keep-alive\r\n\r\n",
        allow_http=True,
    )
    assert upstream.data.startswith(b"GET /a?q=1 HTTP/1.1\r\nHost: shop.example\r\n")
    assert b"Proxy-Connection" not in upstream.data and plain.data == b"HELLO"


@pytest.mark.asyncio
async def test_pin_proxy_refuses_rebound_private_address(connects):
    log, _ = connects
    for address in ("10.0.0.5", "127.0.0.1", "169.254.169.254"):
        client = await handle(Resolver(address), CONNECT)
        assert client.data.startswith(b"HTTP/1.1 403")
    assert log == []  # no connection was ever opened
    mixed = await handle(Resolver("93.184.216.34", "10.0.0.5"), CONNECT)
    assert mixed.data.startswith(b"HTTP/1.1 403") and log == []


@pytest.mark.asyncio
async def test_pin_proxy_refuses_disallowed_host_and_port(connects):
    log, _ = connects
    resolver = Resolver("93.184.216.34")
    other = await handle(resolver, b"CONNECT other.example:443 HTTP/1.1\r\n\r\n")
    port = await handle(resolver, b"CONNECT shop.example:8443 HTTP/1.1\r\n\r\n")
    assert other.data.startswith(b"HTTP/1.1 403") and port.data.startswith(b"HTTP/1.1 403")
    assert log == [] and resolver.calls == 0


@pytest.mark.asyncio
async def test_pin_proxy_bounds_tunnels(connects):
    proxy = PinProxy(policy(), Resolver("93.184.216.34"), max_tunnels=1)
    await proxy._slots.acquire()
    client = Writer()
    await proxy._handle(stream(CONNECT), client)  # type: ignore[arg-type]
    assert client.data.startswith(b"HTTP/1.1 429")


class FakeCamoufox:
    launches: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, **kwargs: Any) -> None:
        FakeCamoufox.launches.append(kwargs)

    async def __aenter__(self) -> Any:
        async def new_context(**_: Any) -> Any:
            return types.SimpleNamespace()

        return types.SimpleNamespace(new_context=new_context)

    async def __aexit__(self, *_: Any) -> None:
        return None


@pytest.fixture
def fake_camoufox(monkeypatch):
    FakeCamoufox.launches = []
    module_ = types.ModuleType("camoufox.async_api")
    module_.AsyncCamoufox = FakeCamoufox  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "camoufox", types.ModuleType("camoufox"))
    monkeypatch.setitem(sys.modules, "camoufox.async_api", module_)

    started: list[PinProxy] = []

    class Fake(PinProxy):
        async def start(self) -> None:
            self.port = 40123
            started.append(self)

        async def close(self) -> None:
            return None

    monkeypatch.setattr("rastro.adapters.camoufox_engine.pin_proxy", _fake_pin(Fake))
    return started


def _fake_pin(cls):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def pin(policy_, resolver):
        proxy = cls(policy_, resolver)
        await proxy.start()
        yield proxy

    return pin


async def open_context(engine: Any) -> None:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack:
        await engine._context(stack, policy())


@pytest.mark.asyncio
async def test_camoufox_uses_local_pin_proxy_by_default(fake_camoufox):
    from rastro.adapters.camoufox_engine import CamoufoxEngine

    await open_context(CamoufoxEngine(Resolver("93.184.216.34")))
    launch = FakeCamoufox.launches[0]
    assert launch["proxy"] == {"server": "http://127.0.0.1:40123"} and launch["geoip"] is False
    prefs = launch["firefox_user_prefs"]
    assert prefs["network.proxy.no_proxies_on"] == "" and prefs["network.trr.mode"] == 5
    assert launch["block_webrtc"] is True and len(fake_camoufox) == 1


@pytest.mark.asyncio
async def test_operator_proxy_bypasses_pin_proxy(fake_camoufox):
    from rastro.adapters.camoufox_engine import CamoufoxEngine

    token = BROWSER_PROXY.set(ProxyRoute("edge", "http://proxy.example:8080"))
    try:
        await open_context(CamoufoxEngine(Resolver("93.184.216.34")))
    finally:
        BROWSER_PROXY.reset(token)
    launch = FakeCamoufox.launches[0]
    assert launch["proxy"] == {"server": "http://proxy.example:8080"} and launch["geoip"] is True
    assert fake_camoufox == []  # no local proxy was started
