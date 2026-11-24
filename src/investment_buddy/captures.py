"""Paths, naming, redaction and reading of the raw captures written by explore.py."""

import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
PROFILE_DIR = DATA_DIR / "browser_profile"
STOP_FILE = DATA_DIR / "explore.stop"
LOG_FILE = DATA_DIR / "explore.log"
SYNC_STATUS_FILE = DATA_DIR / "sync_status.json"
SYNC_LOG_FILE = DATA_DIR / "sync.log"

# shortcut: name-based heuristics, they can miss a secret with an unusual name; review captures before sharing.
_AUTH_URL = re.compile(r"login|auth|token|session", re.I)
_SENSITIVE_PARAM = re.compile(r"token|key|auth|session|sig|secret|password|jwt", re.I)


def is_auth_url(url: str) -> bool:
    return bool(_AUTH_URL.search(url))


def redact_url(url: str) -> str:
    """Mask sensitive query values and drop the fragment."""
    parts = urlsplit(url)
    pairs = [
        (k, "[REDACTED]" if _SENSITIVE_PARAM.search(k) else v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit(parts._replace(query=urlencode(pairs, safe="[]"), fragment=""))


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9.]+", "-", text).strip("-")


def capture_filename(local_dt: datetime, seq: int, host: str, path: str) -> str:
    """Local time first, so an alphabetical sort is chronological."""
    ts = local_dt.strftime("%Y%m%dT%H%M%S") + f"{local_dt.microsecond // 1000:03d}"
    return f"{ts}_{seq:04d}_{_slug(host)}_{_slug(path)[:60] or 'root'}.json"


def list_days() -> list[str]:
    return sorted((d.name for d in SNAPSHOTS_DIR.glob("????-??-??") if d.is_dir()), reverse=True)


def read_index(day: str) -> list[dict]:
    path = SNAPSHOTS_DIR / day / "index.jsonl"
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:  # shortcut: a line still being written is skipped until the next read
            continue
    return entries


def _merge(items: list):
    if all(isinstance(i, dict) for i in items):
        keys: dict[str, list] = {}
        for item in items:
            for k, v in item.items():
                keys.setdefault(k, []).append(v)
        return {k: _merge(v) for k, v in keys.items()}
    if all(i == items[0] for i in items):
        return items[0]
    return " | ".join(sorted({json.dumps(i) for i in items}))


def structure(value):
    """Keys and types only, never values."""
    if isinstance(value, dict):
        return {k: structure(v) for k, v in value.items()}
    if isinstance(value, list):
        return [f"list[{len(value)}]"] + ([_merge([structure(v) for v in value])] if value else [])
    return type(value).__name__
