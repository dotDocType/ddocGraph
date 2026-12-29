"""Sanitize tool responses at the server boundary.

ddocgraph indexes third-party-editable content (source files, docs); raw payload
strings flow into the calling agent's context. This module is the single choke
point that strips control characters and caps runaway strings before any tool
result leaves the server.
"""

from __future__ import annotations

import re
from typing import Any

SANITIZE_MAX_CHARS = 2000

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(obj: Any) -> Any:
    if isinstance(obj, str):
        s = _CONTROL_RE.sub("", obj)
        if len(s) > SANITIZE_MAX_CHARS:
            s = s[:SANITIZE_MAX_CHARS] + "…[truncated]"
        return s
    if isinstance(obj, dict):
        return {clean(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return obj
