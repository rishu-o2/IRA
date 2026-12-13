"""Shared secret between the desktop UI and this laptop's local HTTP server.

Web pages in a browser can send requests to 127.0.0.1, but they cannot read
files on disk. Requiring a random key that only the Electron app reads from
the owner's profile therefore stops websites from driving the assistant.
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path

HEADER = "X-IRA-Agent-Key"


def key_path() -> Path:
    override = os.getenv("IRA_AGENT_KEY_FILE")
    if override:
        return Path(override)
    base = os.getenv("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "IRA" / "agent.key"


def load_or_create_key(path: Path | None = None) -> str:
    """Return the key, creating it on first run. The Electron preload reads the same file."""
    path = path or key_path()
    try:
        key = path.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(32)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(key, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return key


def key_matches(expected: str, supplied: str | None) -> bool:
    return bool(supplied) and hmac.compare_digest(expected.encode(), supplied.encode())
