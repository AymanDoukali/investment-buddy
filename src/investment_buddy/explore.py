"""Log the JSON responses Edge receives while the user browses.

Run as a subprocess: python -m investment_buddy.explore [--url URL] [--headless]
"""

import argparse

from playwright.sync_api import sync_playwright

from investment_buddy import config
from investment_buddy.captures import PROFILE_DIR, STOP_FILE
from investment_buddy.recorder import Recorder

_cfg = config.get()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="page to open first (default: blank page)")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel=_cfg.browser.channel, headless=args.headless)
        closed = False

        def on_close(*_) -> None:
            nonlocal closed
            closed = True

        context.on("close", on_close)
        context.on("response", Recorder().on_response)
        page = context.pages[0] if context.pages else context.new_page()
        if args.url:
            page.goto(args.url)
        print("exploration started", flush=True)
        while not closed and not STOP_FILE.exists():
            if not context.pages:
                break
            try:
                context.pages[0].wait_for_timeout(_cfg.browser.poll_interval_ms)  # also dispatches the response events
            except Exception:  # the page was closed under us; re-read context.pages
                pass
        try:
            context.close()
        except Exception:  # already closed by the user
            pass
    print("exploration stopped", flush=True)


if __name__ == "__main__":
    main()
