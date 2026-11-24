"""Log the JSON responses Edge receives while the user browses, and which elements he clicks.

Run as a subprocess: python -m investment_buddy.explore [--url URL] [--headless]

Clicks are recorded as a description of the element (tag, id, class, role, aria attributes, a label of at most
40 characters, and its 3 parents), never what is typed or any field value. They let a later increment click the
right element without guessing a selector.
"""

import argparse
import json
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright

from investment_buddy import config
from investment_buddy.captures import CLICKS_FILE, PROFILE_DIR, STOP_FILE
from investment_buddy.recorder import Recorder

_cfg = config.get()

CLICK_SCRIPT = """(() => {
  const attr = (e, n) => (e.getAttribute ? e.getAttribute(n) : null);
  const describe = (e) => ({
    tag: e.tagName.toLowerCase(), id: e.id || null, class: String(e.className || '').slice(0, 120) || null,
    role: attr(e, 'role'), aria_label: attr(e, 'aria-label'), aria_selected: attr(e, 'aria-selected'),
    aria_pressed: attr(e, 'aria-pressed'), data_testid: attr(e, 'data-testid'), type: attr(e, 'type'),
    text: (e.innerText || '').trim().slice(0, 40)});
  document.addEventListener('click', (event) => {
    const chain = [];
    for (let el = event.target, i = 0; el && i < 4; el = el.parentElement, i++) chain.push(describe(el));
    window.__recordClick(JSON.stringify({page: location.pathname, chain}));
  }, true);
})();"""


def record_click(payload: str) -> None:
    CLICKS_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {"at_utc": datetime.now(timezone.utc).isoformat(), **json.loads(payload)}
    with CLICKS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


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
        context.expose_function("__recordClick", record_click)
        context.add_init_script(CLICK_SCRIPT)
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
