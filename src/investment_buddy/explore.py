"""Log the JSON responses Edge receives while the user browses.

Run as a subprocess: python -m investment_buddy.explore [--url URL] [--headless]
Never stores request or response headers (cookies, tokens). Bodies of auth-looking URLs are not stored.
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from investment_buddy.captures import (
    PROFILE_DIR,
    SNAPSHOTS_DIR,
    STOP_FILE,
    capture_filename,
    is_auth_url,
    redact_url,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="page to open first (default: blank page)")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    seq = 0

    def on_response(response) -> None:
        nonlocal seq
        parts = urlsplit(response.url)
        try:
            if "json" not in response.headers.get("content-type", "").lower():
                return
            now = datetime.now().astimezone()
            redacted = is_auth_url(response.url)
            body = None if redacted else response.body()
            if body is not None:
                json.loads(body)  # not valid JSON: skipped
            seq += 1
            day_dir = SNAPSHOTS_DIR / now.strftime("%Y-%m-%d")
            day_dir.mkdir(parents=True, exist_ok=True)
            name = None if body is None else capture_filename(now, seq, parts.netloc, parts.path)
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
        except Exception as e:  # body unavailable (redirect, closed page) or invalid JSON
            print(f"skipped {parts.netloc}{parts.path}: {type(e).__name__}", file=sys.stderr, flush=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="msedge", headless=args.headless)
        closed = False

        def on_close(*_) -> None:
            nonlocal closed
            closed = True

        context.on("close", on_close)
        context.on("response", on_response)
        page = context.pages[0] if context.pages else context.new_page()
        if args.url:
            page.goto(args.url)
        print("exploration started", flush=True)
        while not closed and not STOP_FILE.exists():
            if not context.pages:
                break
            try:
                context.pages[0].wait_for_timeout(500)  # also dispatches the response events
            except Exception:  # the page was closed under us; re-read context.pages
                pass
        try:
            context.close()
        except Exception:  # already closed by the user
            pass
    print("exploration stopped", flush=True)


if __name__ == "__main__":
    main()
