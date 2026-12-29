"""The local web app of the map screen: read-only JSON answers and the compiled page."""

from __future__ import annotations

import mimetypes
import shlex
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import networkx as nx
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ddocgraph import engine
from ddocgraph.config import Config
from ddocgraph.errors import BuildError, ConfigError
from ddocgraph.pipeline import check_staleness
from ddocgraph.sanitize import clean
from ddocgraph.view.groups import TooManyFiles
from ddocgraph.view.queries import (
    NotFound,
    View,
    group_data,
    impact_data,
    link_data,
    map_data,
    search_data,
)

_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


class _SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(_HEADERS)
            await send(message)

        await self.app(scope, receive, with_headers)


def build_command(config: Config) -> str:
    """The command that rebuilds this graph, ready to paste in a terminal."""
    command = [sys.executable, "-m", "ddocgraph", "--config", str(config.config_path), "build"]
    return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)


def _need(request: Request, name: str) -> str:
    if name not in request.query_params:
        raise ValueError(f"missing parameter '{name}'")
    return request.query_params[name]


def _view(request: Request) -> View:
    params = request.query_params
    tests = params.get("tests", "0")
    if tests not in ("0", "1"):
        raise ValueError("tests must be 0 or 1")
    return View(params.get("grain"), tests == "1", params.get("within"), tuple(params.getlist("scope")))


def _offset(request: Request) -> int:
    raw = request.query_params.get("offset", "0")
    try:
        return int(raw)
    except ValueError:
        raise ValueError("offset must be a number") from None


def _link(g: nx.DiGraph, view: View, request: Request) -> dict[str, Any]:
    off = request.query_params.getlist("off")
    return link_data(g, view, _need(request, "source"), _need(request, "target"), _offset(request), off)


def _group(g: nx.DiGraph, view: View, request: Request) -> dict[str, Any]:
    return group_data(g, view, _need(request, "id"))


def _impact(g: nx.DiGraph, view: View, request: Request) -> dict[str, Any]:
    return impact_data(g, view, _need(request, "path"))


def _search(g: nx.DiGraph, view: View, request: Request) -> dict[str, Any]:
    return search_data(g, view, _need(request, "q"))


def _failure(status: int, code: str, message: str, **more: str | int) -> JSONResponse:
    return JSONResponse(clean({"error": {"code": code, "message": message, **more}}), status)


def create_app(config: Config, static_dir: Path) -> Starlette:
    if not (static_dir / "index.html").is_file():
        raise ConfigError(
            f"the screen is not compiled in {static_dir}; in a checkout, run: "
            "npm --prefix web ci, then npm --prefix web run build"
        )
    # The Windows registry can give .js another type, and a page with `nosniff` then refuses it.
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("text/css", ".css")
    command = build_command(config)

    def status(request: Request) -> JSONResponse:
        _, meta = engine.get_graph_and_meta(config)
        return JSONResponse(
            clean(
                {
                    "project": config.project.name,
                    "build_id": meta["build_id"],
                    "built_at": meta["built_at"],
                    "build_command": command,
                }
            )
        )

    def freshness(request: Request) -> JSONResponse:
        report = check_staleness(config)
        counts = {key: len(report[key]) for key in ("added", "removed", "changed")}
        return JSONResponse(
            clean({"is_stale": report["is_stale"], "config_changed": report["config_changed"], **counts})
        )

    def graph_map(request: Request) -> JSONResponse:
        g, meta = engine.get_graph_and_meta(config)
        return JSONResponse(clean({"build_id": meta["build_id"], **map_data(g, _view(request))}))

    def answer(question: Callable[[nx.DiGraph, View, Request], dict[str, Any]]):
        def endpoint(request: Request) -> JSONResponse:
            g, _ = engine.get_graph_and_meta(config)
            return JSONResponse(clean(question(g, _view(request), request)))

        return endpoint

    def unreadable(request: Request, exc: Exception) -> JSONResponse:
        if not config.storage.db_path.exists():
            message = f"No graph has been built for {config.project.name} yet."
            return _failure(503, "no_graph", message, build_command=command, project=config.project.name)
        return _failure(503, "unreadable", str(exc), build_command=command)

    def too_many_files(request: Request, exc: TooManyFiles) -> JSONResponse:
        return _failure(400, "too_many_files", str(exc), files=exc.files, limit=exc.limit)

    def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else "bad_request"
        return _failure(exc.status_code, code, exc.detail)

    app = Starlette(
        routes=[
            Route("/api/status", status, methods=["GET"]),
            Route("/api/freshness", freshness, methods=["GET"]),
            Route("/api/map", graph_map, methods=["GET"]),
            Route("/api/link", answer(_link), methods=["GET"]),
            Route("/api/group", answer(_group), methods=["GET"]),
            Route("/api/impact", answer(_impact), methods=["GET"]),
            Route("/api/search", answer(_search), methods=["GET"]),
            Mount("/", StaticFiles(directory=static_dir, html=True)),
        ],
        middleware=[
            Middleware(_SecurityHeaders),
            # A foreign site that points its own name at this machine is refused here.
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"], www_redirect=False),
        ],
        exception_handlers={
            BuildError: unreadable,
            sqlite3.Error: unreadable,
            NotFound: lambda request, exc: _failure(404, "not_found", str(exc)),
            TooManyFiles: too_many_files,
            ValueError: lambda request, exc: _failure(400, "bad_request", str(exc)),
            HTTPException: http_error,
        },
    )
    app.state.build_command = command
    return app
