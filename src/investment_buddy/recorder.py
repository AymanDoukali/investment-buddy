"""Writes the JSON responses a browser receives as raw captures (data/snapshots). Shared by explore and collect.

Never stores request or response headers (cookies, tokens). Bodies of auth-looking URLs are not stored.
"""

import hashlib
import json
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

from investment_buddy.captures import SNAPSHOTS_DIR, capture_filename, is_auth_url, redact_url


class Recorder:
    def __init__(self, on_capture=None):
        """on_capture(entry, body) is called after each capture is written (body is None for redacted ones)."""
        self.seq = 0
        self.on_capture = on_capture

    def on_response(self, response) -> None:
        parts = urlsplit(response.url)
        try:
            if "json" not in response.headers.get("content-type", "").lower():
                return
            now = datetime.now().astimezone()
            redacted = is_auth_url(response.url)
            body = None if redacted else response.body()
            if body is not None:
                json.loads(body)  # not valid JSON: skipped
            self.seq += 1
            day_dir = SNAPSHOTS_DIR / now.strftime("%Y-%m-%d")
            day_dir.mkdir(parents=True, exist_ok=True)
            name = None if body is None else capture_filename(now, self.seq, parts.netloc, parts.path)
            if name:
                (day_dir / name).write_bytes(body)
            entry = {
                "file": name,
                "captured_at_local": now.isoformat(),
                "captured_at_utc": now.astimezone(timezone.utc).isoformat(),
                "method": response.request.method,
                "url": redact_url(response.url),
                "host": parts.netloc,
                "path": parts.path,
                "status": response.status,
                "size": None if body is None else len(body),
                "sha256": None if body is None else hashlib.sha256(body).hexdigest(),
                "redacted": redacted,
                "request_body": None if redacted else response.request.post_data,
            }
            with (day_dir / "index.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
            if self.on_capture:
                self.on_capture(entry, body)
        except Exception as e:  # body unavailable (redirect, closed page), invalid JSON, or a failing callback
            print(f"skipped {parts.netloc}{parts.path}: {type(e).__name__}", file=sys.stderr, flush=True)
