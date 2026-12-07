"""A loopback forward proxy that pins every Camoufox destination (ADR 0043).

Firefox has no host-resolver rules, so without an operator proxy it would resolve names
itself and could be rebound to a private address after Rastro's own check. This proxy owns
the lookup: it validates the host and port against the job's policy and network grants with
``pin_destination`` (the path Chromium uses), then connects only to the address it just
validated. It listens on loopback, on a random port, for the lifetime of one browser session.
Request budgets stay with ``RouteGuard``; the proxy only bounds tunnels and idle time.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from rastro.application.destinations import pin_destination
from rastro.domain.acquisition import AcquisitionError, AcquisitionPolicy
from rastro.ports.acquisition import Resolver

__all__ = ["PinProxy", "pin_proxy"]

_MAX_HEAD = 16 * 1024
_CHUNK = 64 * 1024


class PinProxy:
    def __init__(
        self,
        policy: AcquisitionPolicy,
        resolver: Resolver,
        *,
        max_tunnels: int = 32,
        idle_seconds: float = 30.0,
    ) -> None:
        self._policy, self._resolver = policy, resolver
        self._idle, self._slots = idle_seconds, asyncio.Semaphore(max_tunnels)
        self._server: asyncio.Server | None = None
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        try:
            if self._slots.locked():
                return await _reply(writer, 429)
            async with self._slots:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=self._idle)
                upstream, first = await self._open(head, writer)
                await self._pipe(reader, writer, upstream, first)
        except AcquisitionError:
            await _reply(writer, 403)
        except (TimeoutError, OSError, asyncio.LimitOverrunError, ValueError):
            await _reply(writer, 502)
        except asyncio.IncompleteReadError:
            pass
        finally:
            for stream in (upstream[1] if upstream else None, writer):
                if stream is not None:
                    stream.close()

    async def _open(
        self, head: bytes, writer: asyncio.StreamWriter
    ) -> tuple[tuple[asyncio.StreamReader, asyncio.StreamWriter], bytes]:
        """Validate the target, connect to the validated address, answer a CONNECT."""
        lines = head.decode("latin-1").split("\r\n")
        method, target, _version = lines[0].split(" ", 2)
        if method.upper() == "CONNECT":
            host, _, port = target.rpartition(":")
            url = f"https://{host}:{int(port)}/"
        else:
            url = target
        pinned = await pin_destination(url, self._policy, self._resolver)
        upstream = await asyncio.wait_for(
            asyncio.open_connection(pinned.address, pinned.port), timeout=self._idle
        )
        if method.upper() == "CONNECT":
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            return upstream, b""
        parts = urlsplit(url)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        kept = [x for x in lines[1:-2] if x.split(":", 1)[0].lower() not in _HOP]
        request = [f"{method} {path} HTTP/1.1", *kept, "Connection: close", "", ""]
        return upstream, "\r\n".join(request).encode("latin-1")

    async def _pipe(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        upstream: tuple[asyncio.StreamReader, asyncio.StreamWriter],
        first: bytes,
    ) -> None:
        up_reader, up_writer = upstream
        if first:
            up_writer.write(first)
            await up_writer.drain()

        async def copy(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
            with contextlib.suppress(OSError, asyncio.TimeoutError):
                while chunk := await asyncio.wait_for(source.read(_CHUNK), timeout=self._idle):
                    sink.write(chunk)
                    await sink.drain()

        tasks = [
            asyncio.ensure_future(copy(reader, up_writer)),
            asyncio.ensure_future(copy(up_reader, writer)),
        ]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()


_HOP = {"proxy-connection", "proxy-authorization", "connection", "keep-alive"}


async def _reply(writer: asyncio.StreamWriter, status: int) -> None:
    with contextlib.suppress(OSError):
        writer.write(f"HTTP/1.1 {status} Refused\r\nContent-Length: 0\r\n\r\n".encode())
        await writer.drain()


@asynccontextmanager
async def pin_proxy(policy: AcquisitionPolicy, resolver: Resolver) -> AsyncIterator[PinProxy]:
    proxy = PinProxy(policy, resolver)
    await proxy.start()
    try:
        yield proxy
    finally:
        await proxy.close()
