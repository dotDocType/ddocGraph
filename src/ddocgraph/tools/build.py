"""graph_build tool."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import asdict

from ddocgraph.config import Config
from ddocgraph.pipeline import run_build
from ddocgraph.sanitize import clean


async def graph_build(config: Config, embed: bool = True, force: bool = False) -> dict:
    """Build the graph and swap it in when healthy; the live DB is untouched on failure."""
    cancelled = threading.Event()
    try:
        report = await asyncio.to_thread(run_build, config, embed, force, cancelled)
    except asyncio.CancelledError:  # Ctrl+C too; the thread cannot be interrupted, so it is told
        cancelled.set()
        raise
    return clean(asdict(report))
