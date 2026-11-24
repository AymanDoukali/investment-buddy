"""Collector: one run opens Edge on the persistent profile, loads the IG pages, captures their JSON responses and
imports them into the database. Subprocess entry (never run inside the web server):

    python -m investment_buddy.collect [--headless]

Every setting comes from config.yaml; the credentials come from .env (names set in config.yaml).
Login is automatic when the credentials are set, otherwise manual in the visible browser.
Progress and result go to the sync status file; nothing secret is written there.
"""

import argparse
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from investment_buddy import benchmark, config, db
from investment_buddy.captures import COLLECT_DEBUG_FILE, DATA_DIR, FRAMES_DIR, PROFILE_DIR, SYNC_STATUS_FILE
from investment_buddy.parsing import API_HOST, _ASSETS, _DETAILS, _HISTORY, _ORDERS, _TRANSACTIONS
from investment_buddy.recorder import Recorder

_cfg = config.get()
_SECRETS = _cfg.ig.secrets


def outcome(t: dict) -> tuple[str, str]:
    """(status, message) of a run, from what was captured and imported."""
    if t["login_failed"]:
        return "login_failed", ("IG did not accept the login, or the login page changed. No retry was made (one attempt per run): "
                                f"check {_SECRETS.email_var} and {_SECRETS.password_var} in .env, then log in by hand once "
                                "to make sure the account is not locked.")
    if t["login_required"]:
        return "login_required", (f"The session has expired and the login was not completed. Set {_SECRETS.email_var} and "
                                  f"{_SECRETS.password_var} in .env for an automatic login, or run again and log in by hand "
                                  "in the Edge window.")
    if t["error"]:
        return "error", t["error"]
    if not _portfolio_complete(t):
        return "error", "The portfolio responses did not all arrive in time (see the sync log)."
    if t["snapshots_new"] == 0:
        return "error", "The portfolio was captured but no snapshot was stored. " + "; ".join(t["problems"][:3])
    issues = []
    if t["session_dropped"]:
        issues.append("IG ended the session during the run")
    if not t["full_history_seen"]:
        why = f": {t['range_error']}" if t.get("range_error") else ""
        issues.append(f"the full value history ({_cfg.ig.value_history.full_range}) was not captured{why}")
    if not t["ledger_seen"]:
        issues.append("the transactions were not captured")
    if not _orders_complete(t):
        seen, total = len(t["orders_pages"]), t["orders_total_pages"]
        issues.append(f"the executed orders are incomplete ({seen} of {total if total is not None else '?'} pages)")
    if t["benchmark_missing"]:
        issues.append(f"no daily bars stored for {len(t['benchmark_missing'])} reference ETF(s)")
    if t["benchmark_problems"]:
        issues.append(f"{len(t['benchmark_problems'])} benchmark problem(s): {t['benchmark_problems'][0]}")
    if t["benchmark_failed"]:
        issues.append(f"{t['benchmark_failed']} benchmark chart(s) not loaded or not clicked ({t.get('range_error') or 'no detail'})")
    if t["instruments_failed"]:
        issues.append(f"{t['instruments_failed']} instrument page(s) gave no details")
    if t["problems"]:
        issues.append(f"{len(t['problems'])} import problem(s)")
    if issues:
        return "partial", "Snapshot stored, but " + "; ".join(issues) + "."
    return "success", "Snapshot stored."


def _portfolio_complete(t: dict) -> bool:
    return bool(t["history_seen"] and t["total_pages"] is not None and set(range(t["total_pages"])) <= t["assets_pages"])


def _orders_complete(t: dict) -> bool:
    return t["orders_total_pages"] is not None and set(range(t["orders_total_pages"])) <= t["orders_pages"]


def _clean(message: str, lines: int = 1) -> str:
    """The first `lines` lines on one line, query strings removed (they can carry tokens)."""
    text = " | ".join(line.strip() for line in message.splitlines()[:lines] if line.strip())
    return re.sub(r"\?[^\s'\"]*", "?...", text)[:400]


def _write_status(status: dict) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = SYNC_STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1), encoding="utf-8")
    tmp.replace(SYNC_STATUS_FILE)  # readers never see a half-written file


def _wait_until(page, condition, timeout: int, nudge=None) -> bool:
    """Poll until `condition`; `nudge` (optional) is called at most every scroll_interval_seconds while waiting."""
    deadline = time.monotonic() + timeout
    last_nudge = 0.0
    while time.monotonic() < deadline:
        if condition():
            return True
        if nudge and time.monotonic() - last_nudge >= _cfg.collector.scroll_interval_seconds:
            last_nudge = time.monotonic()
            try:
                nudge()
            except PlaywrightError:  # page navigating: try again at the next interval
                pass
        page.wait_for_timeout(_cfg.browser.poll_interval_ms)  # also dispatches the response events
    return condition()


def _scroll_down(page) -> None:
    """The list requests its next page when it is scrolled (observed: page 1 came while the owner scrolled)."""
    width, height = page.evaluate("[innerWidth, innerHeight]")
    page.mouse.move(width / 2, height / 2)
    page.mouse.wheel(0, _cfg.browser.scroll_wheel_pixels)


def _visit(page, url: str) -> bool:
    try:
        page.goto(url, wait_until="domcontentloaded")
        return True
    except PlaywrightError:
        return False


def _at_login(page) -> bool:
    """On the login page: by address, or because the observed login form is on the page."""
    here, login = urlsplit(page.url), urlsplit(_cfg.ig.pages.login)
    if here.netloc == login.netloc and here.path.startswith(login.path):
        return True
    try:
        return page.locator(_cfg.ig.login_form.form).count() > 0
    except PlaywrightError:  # page navigating
        return False


def _off_platform(page) -> bool:
    """On a real page of another host than the platform. Observed 2026-11-24: with an expired session the portfolio
    address ends on the public site (www.ig.com/fr), which has no login form, so `_at_login` stays false."""
    here = urlsplit(page.url).netloc
    return bool(here) and here != urlsplit(_cfg.ig.pages.portfolio).netloc


def _login(page, email: str, password: str) -> bool:
    """Fills the observed form once and submits it. True if the browser left the login page. Never retries."""
    form, timeout = _cfg.ig.login_form, _cfg.collector.login_timeout_seconds
    page.wait_for_selector(form.form, state="visible", timeout=timeout * 1000)
    page.fill(form.email, email)
    page.fill(form.password, password)  # the "remember me" box of the form is left alone
    page.click(form.submit)
    return _wait_until(page, lambda: not _at_login(page), timeout)


def _select_full_range(page) -> None:
    """Clicks the label of the full range in the period selector (24H / 1S / 1M / MAX), as the owner does.

    The label is found by a child holding exactly that text, not by its own text: each label stacks two spans with
    the same text (a regular one and a hidden bold copy, which keeps the button's width), so its full text is
    "MAXMAX" and an exact match on the label fails (observed on 2026-11-24)."""
    vh = _cfg.ig.value_history
    labels = page.locator(vh.range_group).locator("label")
    labels.filter(has=page.get_by_text(vh.full_range_label, exact=True)).first.click(
        timeout=_cfg.collector.click_timeout_seconds * 1000)


# What to look at when the range could not be selected: the selector, its labels, and what lies on top of them.
RANGE_DEBUG_JS = """() => {
  const visible = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const groups = [...document.querySelectorAll('[role=radiogroup]')].map((g) => ({
    aria_label: g.getAttribute('aria-label'), text: (g.innerText || '').trim().slice(0, 60), visible: visible(g)}));
  const labels = [...document.querySelectorAll('label, button, [role=tab], [role=radio]')]
    .filter((l) => /^(24H|1[SWMA]|3M|6M|MAX|YTD)$/.test((l.innerText || '').trim()))
    .map((l) => {
      const r = l.getBoundingClientRect();
      const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return {text: l.innerText.trim(), text_content: (l.textContent || '').trim().slice(0, 30), visible: visible(l), box: [r.x, r.y, r.width, r.height].map(Math.round),
              top_element: top ? top.tagName.toLowerCase() + '.' + String(top.className).slice(0, 70) : null,
              top_is_the_label_or_a_child: top ? (l === top || l.contains(top)) : null};
    });
  return {path: location.pathname, viewport: [innerWidth, innerHeight], scroll_y: Math.round(scrollY), groups, labels};
}"""


def _dump_range_debug(page) -> None:
    """Structure only (no value, no amount): written when the full range could not be captured."""
    try:
        info = page.evaluate(RANGE_DEBUG_JS)
    except PlaywrightError as e:
        info = {"error": _clean(str(e))}
    COLLECT_DEBUG_FILE.parent.mkdir(parents=True, exist_ok=True)
    COLLECT_DEBUG_FILE.write_text(json.dumps({"at_utc": datetime.now(timezone.utc).isoformat(), **info}, indent=1), encoding="utf-8")


CLICKED_JS = """(e) => {
  const d = (n) => ({tag: n.tagName.toLowerCase(), role: n.getAttribute('role'), aria_label: n.getAttribute('aria-label'),
                     id: n.id || null, class: String(n.className || '').slice(0, 80) || null, text: (n.innerText || '').trim().slice(0, 30)});
  const chain = [];
  for (let n = e, i = 0; n && i < 4; n = n.parentElement, i++) chain.push(d(n));
  return chain;
}"""


CONTROLS_JS = """() => {
  const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  return [...document.querySelectorAll('button, [role=button], [role=radio], [role=tab], [role=menuitem], label, [data-name], [data-value]')]
    .filter(vis).slice(0, 80).map((e) => ({tag: e.tagName.toLowerCase(), role: e.getAttribute('role'), aria_label: e.getAttribute('aria-label'),
      data_name: e.getAttribute('data-name'), data_value: e.getAttribute('data-value'), title: e.getAttribute('title'),
      text: (e.innerText || '').trim().slice(0, 40)}));
}"""


def _chart_controls(page) -> dict:
    """Visible controls of the page and of each of its frames (structure only), to look for a bar-size selector."""
    out = {}
    for frame in page.frames:
        try:
            out[_host_path(frame.url)] = frame.evaluate(CONTROLS_JS)
        except PlaywrightError as e:
            out[_host_path(frame.url)] = _clean(str(e))
    return out


def _pan_back(page, t: dict) -> int:
    """Zooms the chart out then drags it to the right, as the owner would to look at the past: the chart then asks for
    older bars.
    The canvas is found by its observed `data-name` (pane-top-canvas) in whichever frame holds it. Returns the number
    of drags made."""
    for frame in page.frames:
        canvas = frame.locator('[data-name="pane-top-canvas"]')
        if canvas.count():
            box = canvas.first.bounding_box()
            break
    else:
        return 0
    y = box["y"] + box["height"] / 2
    for n in range(1, _cfg.benchmark.pan_drags + 1):
        t["benchmark_range"] = f"{_cfg.benchmark.ranges[-1]} pan {n}"
        if _cfg.benchmark.zoom_out_wheel_pixels:  # zoom out first, so that the chart needs older bars to fill its width
            page.mouse.move(box["x"] + box["width"] / 2, y)
            page.mouse.wheel(0, _cfg.benchmark.zoom_out_wheel_pixels)
            page.wait_for_timeout(1000)
        page.mouse.move(box["x"] + box["width"] * 0.15, y)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.85, y, steps=15)
        page.mouse.up()
        page.wait_for_timeout(_cfg.benchmark.pan_pause_seconds * 1000)
    return _cfg.benchmark.pan_drags


def _select_benchmark_range(page, label: str) -> dict:
    """Clicks one range of the chart's selector (observed: 1J, 1M, 6M, 1A, MAX, a radiogroup of labels). The selector is
    the radiogroup that holds the `range_label` text; inside it the control is found by its exact text."""
    group = page.locator('[role="radiogroup"]').filter(has=page.get_by_text(_cfg.benchmark.range_label, exact=True))
    first = group.get_by_text(label, exact=True).locator("visible=true").first
    info = first.evaluate(CLICKED_JS)  # what is about to be clicked: tag, role and classes of it and its parents
    first.click(timeout=_cfg.collector.click_timeout_seconds * 1000)
    return {"range": label, "clicked": info}


# Page furniture, left out of the benchmark diagnostic so that the data requests are readable.
_STATIC_TYPES = {"image", "stylesheet", "font", "media", "script"}
_STATIC_CONTENT = ("text/css", "text/javascript", "application/javascript", "text/html", "image/", "font/", "application/font")


def _on_websocket(ws, t: dict) -> None:
    """Logs every websocket opened while the benchmark watch is on and keeps the frames the chart's websocket
    receives (never the frames the page sends), raw, in this run's file. benchmark.py reads them afterwards."""
    if not t["benchmark_watch"]:
        return
    t["benchmark_requests"].add(f"websocket {_host_path(ws.url)}")
    if _cfg.benchmark.frames_host not in urlsplit(ws.url).netloc:
        return
    instrument_id = t["benchmark_current"]

    def keep(payload) -> None:
        text = payload if isinstance(payload, str) else f"<binary {len(payload)} bytes>"
        if t["frames_bytes"] + len(text) > _cfg.benchmark.frames_max_bytes:
            return
        t["frames_bytes"] += len(text)
        FRAMES_DIR.mkdir(parents=True, exist_ok=True)
        with (FRAMES_DIR / t["frames_name"]).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at_utc": datetime.now(timezone.utc).isoformat(), "instrument_id": instrument_id, "range": t["benchmark_range"],
                                "url": _host_path(ws.url), "payload": text}) + "\n")

    ws.on("framereceived", keep)


def _host_path(url: str) -> str:
    parts = urlsplit(url)
    return parts.netloc + parts.path


def _dump_benchmark_debug(t: dict) -> None:
    """Adds the benchmark diagnostic to the debug file, keeping what _dump_range_debug wrote."""
    if not t["benchmark_debug"]:
        return
    try:
        old = json.loads(COLLECT_DEBUG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    COLLECT_DEBUG_FILE.parent.mkdir(parents=True, exist_ok=True)
    COLLECT_DEBUG_FILE.write_text(json.dumps({**old, "benchmark": t["benchmark_debug"]}, indent=1), encoding="utf-8")


def _benchmark_todo() -> list[str]:
    """The reference ETFs not fetched yet today (once a day). Read-only: an outdated schema means nothing is stored yet."""
    ids = list(_cfg.benchmark.instrument_ids)
    if not db.DB_PATH.exists():
        return ids
    try:
        conn = db.connect(migrate=False)
    except RuntimeError:
        return ids
    try:
        return [i for i in ids if not benchmark.fetched_today(conn, i)]
    finally:
        conn.close()


def _instruments_with_isin() -> set[str]:
    if not db.DB_PATH.exists():
        return set()
    try:
        conn = db.connect(migrate=False)
    except RuntimeError:  # outdated schema: the import at the end of the run upgrades it
        return set()
    try:
        return {r[0] for r in conn.execute("SELECT instrument_id FROM instrument WHERE isin IS NOT NULL")}
    finally:
        conn.close()


def browse(args, t: dict, report) -> None:
    pages, col = _cfg.ig.pages, _cfg.collector

    def track(entry: dict, body: bytes | None) -> None:
        if body is not None and _cfg.benchmark.instrument_ids[0] in entry["path"]:
            t["benchmark_page_ok"] = True  # the platform answered for the first reference ETF: logged in, page loaded
        if t["benchmark_watch"] and body is not None and len(t["benchmark_paths"]) < 30:
            t["benchmark_paths"].add(entry["host"] + entry["path"])
        if body is None or entry["status"] != 200 or entry["host"] != API_HOST:
            return
        path = entry["path"]
        if _ASSETS.match(path):
            data = json.loads(body)
            t["assets_pages"].add(data["meta"]["pageNumber"])
            t["total_pages"] = data["meta"]["totalPages"]
            for a in data["assets"]:
                t["instrument_ids"].setdefault(a["instrument"]["instrumentData"]["id"])
        elif _HISTORY.match(path):
            t["history_seen"] = True
            if parse_qs(urlsplit(entry["url"]).query).get("timeRange", [None])[0] == _cfg.ig.value_history.full_range:
                t["full_history_seen"] = True
        elif _TRANSACTIONS.match(path):
            t["ledger_seen"] = True
        elif _ORDERS.match(path):
            meta = json.loads(body)["meta"]
            t["orders_pages"].add(meta["pageNumber"])
            t["orders_total_pages"] = meta["totalPages"]
        elif _DETAILS.match(path):
            t["details"].add(path.rstrip("/").split("/")[-2])

    with sync_playwright() as p:
        # A big window like the owner's: the default 1280x720 viewport changes what the page loads.
        size = _cfg.browser.headless_viewport
        window = ({"viewport": {"width": size.width, "height": size.height}} if args.headless
                  else {"no_viewport": True, "args": ["--start-maximized"]})
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel=_cfg.browser.channel, headless=args.headless, **window)
        try:
            context.on("response", Recorder(track).on_response)
            context.on("response", lambda r: t["benchmark_requests"].add(  # content type: the recorder keeps JSON only
                f"response {r.status} {r.headers.get('content-type', '?').split(';')[0]} {_host_path(r.url)}")
                       if t["benchmark_watch"] and not r.headers.get("content-type", "").startswith(_STATIC_CONTENT) else None)
            # Diagnostic for the benchmark chart: host and path (no query, no header, no body) of every request and
            # websocket opened while the watch is on, since the price series may not be a JSON response.
            context.on("request", lambda r: t["benchmark_requests"].add(f"{r.resource_type} {_host_path(r.url)}")
                       if t["benchmark_watch"] and r.resource_type not in _STATIC_TYPES else None)
            page = context.pages[0] if context.pages else context.new_page()
            page.on("websocket", lambda ws: _on_websocket(ws, t))

            report("benchmark page" if args.benchmark_only else "portfolio")
            first = pages.instrument.format(instrument_id=_cfg.benchmark.instrument_ids[0]) if args.benchmark_only else pages.portfolio
            _visit(page, first)
            done = (lambda: t["benchmark_page_ok"]) if args.benchmark_only else (lambda: _portfolio_complete(t))  # noqa: E731
            scroll = lambda: _scroll_down(page) if t["history_seen"] else None  # noqa: E731
            # Stop waiting as soon as the data is there or IG sent the browser away from the platform (no need to wait
            # a full minute).
            _wait_until(page, lambda: done() or _at_login(page) or _off_platform(page), col.wait_timeout_seconds, scroll)
            if not done() and _off_platform(page):
                report("opening the login page")
                _visit(page, pages.login)  # the session has expired: go where the login form is
            if not done() and _at_login(page):
                secrets = config.load_env()
                email, password = secrets.get(_SECRETS.email_var), secrets.get(_SECRETS.password_var)
                if email and password:
                    report("logging in")
                    if not _login(page, email, password):
                        t["login_failed"] = True
                        return
                elif args.headless:
                    t["login_required"] = True
                    return
                else:
                    report("waiting for you to log in")
                    if not _wait_until(page, lambda: not _at_login(page), col.manual_login_timeout_seconds):
                        t["login_required"] = True
                        return
                report("benchmark page" if args.benchmark_only else "portfolio")
                _visit(page, first)
                _wait_until(page, done, col.wait_timeout_seconds, scroll)
            if not done():
                t["error"] = f"No portfolio data; the browser is on {urlsplit(page.url).netloc}{urlsplit(page.url).path}"
                return

            if not args.benchmark_only:  # the full tour; --benchmark-only goes straight to the reference ETFs
                report("full value history")
                try:
                    _select_full_range(page)
                    _wait_until(page, lambda: t["full_history_seen"], col.wait_timeout_seconds)
                except PlaywrightError as e:  # control not found: the run goes on, flagged partial by the outcome
                    t["range_error"] = _clean(f"{type(e).__name__}: {e}", lines=5)
                if not t["full_history_seen"]:
                    _dump_range_debug(page)

                report("transactions")
                _visit(page, pages.activity)
                _wait_until(page, lambda: t["ledger_seen"], col.wait_timeout_seconds)
                if not t["ledger_seen"] and _at_login(page):
                    t["session_dropped"] = True  # one login per run: no second attempt, the run ends with what it has
                    return

                report("executed orders")
                _visit(page, pages.orders)
                orders_scroll = lambda: _scroll_down(page) if t["orders_pages"] else None  # noqa: E731
                _wait_until(page, lambda: _orders_complete(t), col.orders_wait_timeout_seconds, orders_scroll)
                if not _orders_complete(t) and _at_login(page):
                    t["session_dropped"] = True
                    return

                known = _instruments_with_isin()
                todo = [i for i in t["instrument_ids"] if i not in known][: col.max_new_instruments_per_run]
                for n, instrument_id in enumerate(todo, 1):
                    report(f"instrument {n}/{len(todo)}")
                    _visit(page, pages.instrument.format(instrument_id=instrument_id))
                    if not _wait_until(page, lambda: instrument_id in t["details"], col.wait_timeout_seconds):
                        t["instruments_failed"] += 1
                        if _at_login(page):
                            t["session_dropped"] = True
                            return
                    page.wait_for_timeout(col.pause_between_instruments_seconds * 1000)  # low frequency towards IG

            t["benchmark_todo"] = _benchmark_todo()
            for n, instrument_id in enumerate(t["benchmark_todo"], 1):
                report(f"benchmark chart {n}/{len(t['benchmark_todo'])}")
                t["benchmark_watch"], t["benchmark_current"], t["benchmark_range"] = True, instrument_id, "page load"  # frames and requests are logged from the page load on
                if not _visit(page, pages.instrument.format(instrument_id=instrument_id)):
                    t["benchmark_failed"] += 1
                    t["benchmark_watch"] = False
                    continue
                try:
                    clicks = []
                    for label in _cfg.benchmark.ranges:
                        t["benchmark_range"] = label  # the frames that follow are tagged with this range
                        clicks.append(_select_benchmark_range(page, label))
                        page.wait_for_timeout(_cfg.benchmark.settle_seconds * 1000)
                    drags = _pan_back(page, t) if _cfg.benchmark.pan_drags else 0
                    frames = sorted({_host_path(f.url) for f in page.frames})
                    t["benchmark_debug"].append({"instrument_id": instrument_id, "clicks": clicks, "drags": drags, "frames": frames, "controls": _chart_controls(page),
                                                  "requests_since_page_load": sorted(t["benchmark_requests"])})
                except PlaywrightError as e:
                    t["benchmark_failed"] += 1
                    t["range_error"] = _clean(f"{type(e).__name__}: {e}", lines=5)
                    _dump_range_debug(page)
                t["benchmark_watch"] = False
                t["benchmark_requests"] = set()
                if _at_login(page):
                    t["session_dropped"] = True
                    return
                page.wait_for_timeout(col.pause_between_instruments_seconds * 1000)
        finally:
            _dump_benchmark_debug(t)
            context.close()


def _import_benchmark(t: dict) -> None:
    """Stores the bars of this run's frames; an ETF visited but without a fetch today is reported."""
    try:
        conn = db.connect()
        try:
            result = benchmark.import_frames(conn)
            t["benchmark_bars_new"] = result["bars_new"]
            t["benchmark_problems"] = result["problems"]
            t["benchmark_missing"] = [i for i in t["benchmark_todo"] if not benchmark.fetched_today(conn, i)]
        finally:
            conn.close()
    except Exception as e:
        t["error"] = t["error"] or _clean(f"benchmark import failed, {type(e).__name__}: {e}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--benchmark-only", action="store_true",
                        help="temporary: visit only the reference ETF pages and store their bars (no portfolio snapshot)")
    args = parser.parse_args()
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "range_error": None,
         "assets_pages": set(),
         "orders_pages": set(), "orders_total_pages": None, "orders_new": 0,
         "total_pages": None, "history_seen": False, "full_history_seen": False, "ledger_seen": False, "instrument_ids": {}, "details": set(),
         "instruments_failed": 0, "benchmark_failed": 0, "benchmark_watch": False, "benchmark_todo": [], "benchmark_bars_new": 0, "benchmark_missing": [], "benchmark_problems": [], "frames_name": None, "benchmark_page_ok": False, "benchmark_current": None, "benchmark_range": "page load", "frames_bytes": 0, "benchmark_requests": set(), "benchmark_debug": [], "benchmark_paths": set(), "snapshots_new": 0, "ledger_new": 0, "problems": []}
    status = {"state": "running", "step": "starting", "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "finished_at_utc": None, "outcome": None, "message": "", "headless": args.headless}

    def report(step: str) -> None:
        status["step"] = step
        _write_status(status)
        print(step, flush=True)

    t["frames_name"] = datetime.fromisoformat(status["started_at_utc"]).strftime("%Y%m%dT%H%M%S") + ".jsonl"
    report("starting")
    try:
        browse(args, t, report)
    except Exception as e:  # any failure ends the run with a readable status, never a hang
        t["error"] = _clean(f"{type(e).__name__}: {e}")
    if args.benchmark_only:
        _import_benchmark(t)
        kind = ("error" if t["error"] else "login_failed" if t["login_failed"] else "login_required" if t["login_required"]
                else "partial" if t["benchmark_failed"] or t["session_dropped"] or t["benchmark_missing"] or t["benchmark_problems"]
                else "success")
        message = t["error"] or ("Benchmark only: nothing to fetch, every reference ETF was fetched today." if not t["benchmark_todo"]
                                 else f"Benchmark only: {len(t['benchmark_todo'])} ETF page(s), {t['benchmark_bars_new']} new bar(s)."
                                 + "".join(f" {x}." for x in t["benchmark_problems"][:3]))
        status.update(state="finished", step="done", finished_at_utc=datetime.now(timezone.utc).isoformat(), outcome=kind,
                      message=message, benchmark_paths=sorted(t["benchmark_paths"]))
        _write_status(status)
        print(f"{kind}: {message}", flush=True)
        return
    report("importing")
    try:
        conn = db.connect()  # the one write to the real database: stores what this run (and any earlier capture) produced
        try:
            result = db.import_captures(conn, since=status["started_at_utc"])
        finally:
            conn.close()
        # only the problems of this run's captures: earlier failed runs must not make every later run "partial"
        t["snapshots_new"], t["ledger_new"], t["problems"] = result["imported"], result["ledger_new"], result["new_problems"]
        t["orders_new"] = result["orders_new"]
        _import_benchmark(t)
    except Exception as e:
        t["error"] = t["error"] or _clean(f"import failed, {type(e).__name__}: {e}")
    kind, message = outcome(t)
    status.update(state="finished", step="done", finished_at_utc=datetime.now(timezone.utc).isoformat(), outcome=kind,
                  message=message, assets_pages=len(t["assets_pages"]), history_seen=t["history_seen"],
                  full_history_seen=t["full_history_seen"],
                  ledger_seen=t["ledger_seen"], instruments_visited=len(t["details"]), snapshots_new=t["snapshots_new"],
                  ledger_new=t["ledger_new"], orders_new=t["orders_new"],
                  orders_pages=len(t["orders_pages"]), orders_total_pages=t["orders_total_pages"], problems=t["problems"][:5],
                  benchmark_paths=sorted(t["benchmark_paths"]))
    _write_status(status)
    print(f"{kind}: {message}", flush=True)


if __name__ == "__main__":
    main()
