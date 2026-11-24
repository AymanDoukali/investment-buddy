"""Observation tool: dumps the STRUCTURE of a page (inputs, buttons, forms, iframes, scrollable areas) so that
selectors come from what exists, never from a guess. Values typed or stored in fields are never read.

    python -m investment_buddy.probe --url URL --out NAME [--temp] [--screenshot]

--temp uses a fresh throw-away browser profile: not logged in, and your real IG session is untouched.
--screenshot is meant for pages without personal data (the login page); a portfolio screenshot would show your holdings.
Writes data/probes/NAME.json (and NAME.png).
"""

import argparse
import json
import shutil
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from investment_buddy import config
from investment_buddy.captures import PROFILE_DIR

_cfg = config.get()
PROBE_PROFILE = _cfg.path("probe_profile")
PROBE_DIR = _cfg.path("probes")

STRUCTURE_JS = """() => {
  const visible = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const attrs = (e, names) => Object.fromEntries(names.map(n => [n, e.getAttribute(n)]).filter(([, v]) => v !== null));
  const pick = (sel, names, text) => [...document.querySelectorAll(sel)].map(e => ({
    tag: e.tagName.toLowerCase(), visible: visible(e), ...attrs(e, names),
    ...(text ? {text: (e.innerText || '').trim().slice(0, 60)} : {})}));
  return {
    path: location.pathname,
    inputs: pick('input, select, textarea', ['id', 'name', 'type', 'autocomplete', 'placeholder', 'aria-label', 'data-testid', 'role']),
    buttons: pick('button, [role=button], input[type=submit]', ['id', 'name', 'type', 'aria-label', 'data-testid', 'role'], true),
    forms: pick('form', ['id', 'name', 'data-testid']),
    iframes: [...document.querySelectorAll('iframe')].map(e => ({id: e.id, name: e.name, src: (e.getAttribute('src') || '').split('?')[0]})),
    scrollable: [...document.querySelectorAll('*')].filter(e => /(auto|scroll)/.test(getComputedStyle(e).overflowY)
      && e.scrollHeight > e.clientHeight + 20).map(e => ({tag: e.tagName.toLowerCase(), id: e.id,
        class: String(e.className).slice(0, 80), scrollHeight: e.scrollHeight, clientHeight: e.clientHeight})),
  };
}"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True, help="name of the output file, without extension")
    parser.add_argument("--temp", action="store_true", help="use a fresh throw-away profile instead of the persistent one")
    parser.add_argument("--screenshot", action="store_true")
    parser.add_argument("--wait", type=int, default=_cfg.probe.settle_seconds, help="seconds to let the page settle after loading")
    args = parser.parse_args()
    profile = PROBE_PROFILE if args.temp else PROFILE_DIR
    if args.temp:
        shutil.rmtree(PROBE_PROFILE, ignore_errors=True)  # only the folder this tool creates
    PROBE_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(profile), channel=_cfg.browser.channel, headless=False, no_viewport=True, args=["--start-maximized"])
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded")
            page.wait_for_timeout(args.wait * 1000)
            frames = [{"url": urlsplit(f.url).netloc + urlsplit(f.url).path, "structure": f.evaluate(STRUCTURE_JS)}
                      for f in page.frames if f.url.startswith("http")]
            (PROBE_DIR / f"{args.out}.json").write_text(json.dumps(frames, indent=1), encoding="utf-8")
            if args.screenshot:
                page.screenshot(path=str(PROBE_DIR / f"{args.out}.png"))
        finally:
            context.close()
            if args.temp:
                shutil.rmtree(PROBE_PROFILE, ignore_errors=True)
    print(f"written to {PROBE_DIR / (args.out + '.json')}")


if __name__ == "__main__":
    main()
