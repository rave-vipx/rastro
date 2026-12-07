"""Read-only endpoints for the Projects, Sources and Alerts views.

``GET /api/projects`` summarises every job under the root; ``POST /api/sources`` and
``POST /api/alerts`` take a root-relative ``file``. Responses carry statuses, counts, dates
and Rastro codes; the page writes every sentence.
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from rastro.studio.overview_alerts import alerts
from rastro.studio.overview_data import job_state, sources
from rastro.studio.overview_list import projects
from rastro.studio.trace_view import latest_trace
from rastro.studio.web import Studio, body, reply, text


def routes(studio: Studio) -> list[Route]:
    async def listing(_: Request) -> Response:
        return reply(await run_in_threadpool(projects, studio.root))

    async def source_list(request: Request) -> Response:
        data = await body(request)
        path, _, job = studio.load(text(data, "file"))
        state = await run_in_threadpool(job_state, studio.root, path, job)
        return reply({"sources": sources(state)})

    async def alert_list(request: Request) -> Response:
        data = await body(request)
        path, _, job = studio.load(text(data, "file"))
        state = await run_in_threadpool(job_state, studio.root, path, job)
        return reply({"alerts": alerts(state, state.report)})

    async def trace(request: Request) -> Response:
        data = await body(request)
        path, _, job = studio.load(text(data, "file"))
        return reply({"trace": await run_in_threadpool(latest_trace, studio.root, path, job)})

    return [
        studio.route("/api/trace", trace, post=True),
        studio.route("/api/projects", listing),
        studio.route("/api/sources", source_list, post=True),
        studio.route("/api/alerts", alert_list, post=True),
    ]
