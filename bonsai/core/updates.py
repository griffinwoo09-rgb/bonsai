"""Is there a newer release?  One anonymous request to GitHub; nothing is downloaded."""
from __future__ import annotations

import json
import re
import urllib.request

REPO_URL = "https://github.com/griffinwoo09-rgb/bonsai"
RELEASES_URL = REPO_URL + "/releases/latest"
API_URL = "https://api.github.com/repos/griffinwoo09-rgb/bonsai/releases/latest"


def _parts(version: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", version.strip())
    return tuple(int(x or 0) for x in m.groups()) if m else None


def is_newer(tag: str, current: str) -> bool:
    a, b = _parts(tag), _parts(current)
    return a is not None and b is not None and a > b


def newer_release(current: str) -> str | None:
    """Version of the latest release if it is newer than ``current``.  Raises OSError when offline."""
    req = urllib.request.Request(API_URL, headers={"User-Agent": "desktop-app", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        tag = str(json.loads(r.read(1_000_000)).get("tag_name", ""))
    return tag.lstrip("v") if is_newer(tag, current) else None
