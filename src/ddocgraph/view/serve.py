"""`ddocgraph view`: the socket, the browser and the server loop."""

from __future__ import annotations

import socket
import webbrowser
from pathlib import Path

import uvicorn

from ddocgraph.config import Config
from ddocgraph.errors import ConfigError
from ddocgraph.view.app import create_app

STATIC = Path(__file__).with_name("static")


def run_view(config: Config, open_browser: bool) -> int:
    """Serve the screen until Ctrl+C."""
    view = config.view
    if view is None:
        raise ConfigError(
            'The screen needs a [view] section with host (such as "127.0.0.1") and port '
            f"(0 picks a free one) (config file: {config.config_path})"
        )
    try:
        listener = socket.create_server((view.host, view.port))
    except OSError as exc:
        raise ConfigError(
            f"cannot listen on {view.host}:{view.port}: {exc.strerror}. Change view.port; "
            f"0 picks a free port (config file: {config.config_path})"
        ) from exc
    with listener:
        server = uvicorn.Server(uvicorn.Config(create_app(config, STATIC), log_level="warning"))
        url = f"http://{view.host}:{listener.getsockname()[1]}/"
        print(f"ddocGraph view: {url} (Ctrl+C stops it)", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.run(sockets=[listener])
        except KeyboardInterrupt:
            pass
    return 0
