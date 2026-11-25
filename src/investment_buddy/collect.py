"""Collector: one run opens Edge on the persistent profile, loads the IG pages, captures their JSON responses and
imports them into the database. Subprocess entry (never run inside the web server):

    python -m investment_buddy.collect [--visible]
    python -m investment_buddy.collect --instrument <IG id> --isin <ISIN> [--ticker T --name N]   (the short run of one instrument)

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

from investment_buddy import benchmark, config, db, watchlist
from investment_buddy.captures import COLLECT_DEBUG_FILE, DATA_DIR, FRAMES_DIR, INSTRUMENT_STATUS_FILE, PROFILE_DIR, SYNC_STATUS_FILE
from investment_buddy.parsing import API_HOST, _ASSETS, _DETAILS, _HISTORY, _ORDERS, _TRANSACTIONS
from investment_buddy.recorder import Recorder

_cfg = config.get()
_SECRETS = _cfg.ig.secrets
_SEARCH = re.compile(_cfg.ig.endpoints.search)
_WATCH = _cfg.watchlist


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
        issues.append(f"no daily bars stored for {len(t['benchmark_missing'])} instrument(s) (reference ETFs or watchlist)")
    if t["benchmark_problems"]:
        issues.append(f"{len(t['benchmark_problems'])} benchmark problem(s): {t['benchmark_problems'][0]}")
    if t["benchmark_failed"]:
        issues.append(f"{t['benchmark_failed']} benchmark chart(s) not loaded or not clicked ({t.get('range_error') or 'no detail'})")
    if t["watch_failed"]:
        issues.append(f"{t['watch_failed']} watchlist search(es) did not finish ({t['watch_error'] or 'no detail'}), tried again next run")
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
    """All pages seen, or every order IG lists is either already stored or seen in this run: the scroll can stop.
    shortcut: an order stored but no longer listed by IG would hide a missing one, not observed (insert-only, IG keeps them all)."""
    if t["orders_total_pages"] is not None and set(range(t["orders_total_pages"])) <= t["orders_pages"]:
        return True
    return t["orders_total"] is not None and len(t["orders_known"] | t["orders_seen"]) >= t["orders_total"]


def _clean(message: str, lines: int = 1) -> str:
    """The first `lines` lines on one line, query strings removed (they can carry tokens)."""
    text = " | ".join(line.strip() for line in message.splitlines()[:lines] if line.strip())
    return re.sub(r"\?[^\s'\"]*", "?...", text)[:400]


def _write_status(status: dict, path=SYNC_STATUS_FILE) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1), encoding="utf-8")
    tmp.replace(path)  # readers never see a half-written file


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


def _select_benchmark_range(page, label: str) -> None:
    """Clicks one range of the chart's selector (observed: 1J, 1M, 6M, 1A, MAX, a radiogroup of labels). The selector is
    the radiogroup that holds the `range_label` text; inside it the control is found by its exact text."""
    group = page.locator('[role="radiogroup"]').filter(has=page.get_by_text(_cfg.benchmark.range_label, exact=True))
    first = group.get_by_text(label, exact=True).locator("visible=true").first
    first.click(timeout=_cfg.collector.click_timeout_seconds * 1000)


def _on_websocket(ws, t: dict) -> None:
    """Logs every websocket opened while the benchmark watch is on and keeps the frames the chart's websocket
    receives (never the frames the page sends), raw, in this run's file. benchmark.py reads them afterwards."""
    if not t["benchmark_watch"]:
        return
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


def _search_isin(page, t: dict, isin: str) -> list[dict] | None:
    """Types the ISIN in IG's search box, as the owner does, and returns the instruments the drop-down answered
    (observed: the box asks `instruments/search` while one types). None: no answer in time."""
    t["search_for"], t["search_result"] = isin, None
    if not _visit(page, _cfg.ig.pages.discover):
        return None
    page.locator(_cfg.ig.search_input).first.fill(isin, timeout=_cfg.collector.click_timeout_seconds * 1000)
    _wait_until(page, lambda: t["search_result"] is not None, _cfg.collector.wait_timeout_seconds)
    return t["search_result"]


def _resolve(page, t: dict, isin: str) -> tuple[str, dict | None]:
    """(status, found) for one ISIN: `found` only when the details of a result carry exactly this ISIN (the search answer has
    none), `not_found` when the search returned nothing, `ambiguous` when it returned results and none matched,
    `to_find` when no answer came (nothing is concluded)."""
    results = _search_isin(page, t, isin)
    if results is None:
        return "to_find", None
    for candidate in results[: _WATCH.max_candidates_per_search]:
        instrument_id = candidate["id"]
        _visit(page, _cfg.ig.pages.instrument.format(instrument_id=instrument_id))
        _wait_until(page, lambda: instrument_id in t["detail_info"], _cfg.collector.wait_timeout_seconds)
        info = t["detail_info"].get(instrument_id)
        if info and info["isin"] == isin:
            return "found", {"id": instrument_id, "name": info["name"], "type": info["instrumentType"], "chart_symbol": info["tradingViewSymbol"]}
        page.wait_for_timeout(_cfg.collector.pause_between_instruments_seconds * 1000)
    return ("ambiguous" if results else "not_found"), None


def _read_db(read, default):
    """A read of the database for the run's plan. An absent or outdated one means nothing to do yet (the import at the end upgrades it)."""
    if not db.DB_PATH.exists():
        return default
    try:
        conn = db.connect(migrate=False)
    except RuntimeError:
        return default
    try:
        return read(conn)
    finally:
        conn.close()


def _fetch_plan(t: dict) -> tuple[list[str], set[str]]:
    """(instruments whose daily bars are fetched today, those among them that need the deep history): the reference ETFs, then
    the watchlist instruments found on IG (including those found earlier in this run), once a day each."""
    found_now = [f["id"] for status, f in t["watch_results"].values() if status == "found"]

    def plan(conn):
        ids = list(_cfg.benchmark.instrument_ids)
        ids += [i for i in dict.fromkeys(watchlist.found_ids(conn) + found_now) if i not in ids][: _WATCH.max_fetches_per_run]
        todo = [i for i in ids if not benchmark.fetched_today(conn, i)]
        return todo, {i for i in todo if watchlist.needs_deep_history(conn, i)}
    return _read_db(plan, (list(_cfg.benchmark.instrument_ids) + found_now, set(found_now)))


def browse(args, t: dict, report) -> None:
    pages, col = _cfg.ig.pages, _cfg.collector

    def track(entry: dict, body: bytes | None) -> None:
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
            data = json.loads(body)
            meta = data["meta"]
            t["orders_pages"].add(meta["pageNumber"])
            t["orders_total_pages"] = meta["totalPages"]
            t["orders_total"] = meta["totalResults"]
            t["orders_seen"].update(o["orderId"] for o in data["orders"])
        elif _SEARCH.match(path) and entry["method"] == "POST":
            asked = (json.loads(entry["request_body"] or "{}").get("query") or "").upper()
            if asked == (t["search_for"] or "").upper():  # the answer to the ISIN typed, not to a shorter text typed on the way
                t["search_result"] = json.loads(body).get("instruments", [])
        elif _DETAILS.match(path):
            instrument_id = path.rstrip("/").split("/")[-2]
            t["details"].add(instrument_id)
            data = json.loads(body)
            t["detail_info"][instrument_id] = {k: data.get(k) for k in ("isin", "name", "tickerCode", "instrumentType", "tradingViewSymbol")}

    with sync_playwright() as p:
        # A big window like the owner's: the default 1280x720 viewport changes what the page loads.
        size = _cfg.browser.headless_viewport
        window = ({"viewport": {"width": size.width, "height": size.height}} if args.headless
                  else {"no_viewport": True, "args": ["--start-maximized"]})
        context = p.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel=_cfg.browser.channel, headless=args.headless, **window)
        try:
            context.on("response", Recorder(track).on_response)
            page = context.pages[0] if context.pages else context.new_page()
            page.on("websocket", lambda ws: _on_websocket(ws, t))

            report("portfolio")
            _visit(page, pages.portfolio)
            done = lambda: _portfolio_complete(t)  # noqa: E731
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
                report("portfolio")
                _visit(page, pages.portfolio)
                _wait_until(page, done, col.wait_timeout_seconds, scroll)
            if not done():
                t["error"] = f"No portfolio data; the browser is on {urlsplit(page.url).netloc}{urlsplit(page.url).path}"
                return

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
            t["orders_known"] = _read_db(lambda c: {r[0] for r in c.execute("SELECT order_id FROM executed_order")}, set())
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

            for n, isin in enumerate(_read_db(watchlist.to_find, []), 1):
                report(f"IG search {n}")
                try:
                    status, found = _resolve(page, t, isin)
                except PlaywrightError as e:  # search box not found, page closed: this instrument is tried again next run
                    status, found = "to_find", None
                    t["watch_error"] = _clean(f"{type(e).__name__}: {e}", lines=3)
                if status == "to_find":
                    t["watch_failed"] += 1
                else:
                    t["watch_results"][isin] = (status, found)
                if _at_login(page):
                    t["session_dropped"] = True
                    return
                page.wait_for_timeout(col.pause_between_instruments_seconds * 1000)

            t["benchmark_todo"], t["deep"] = _fetch_plan(t)
            for n, instrument_id in enumerate(t["benchmark_todo"], 1):
                report(f"benchmark chart {n}/{len(t['benchmark_todo'])}")
                t["benchmark_watch"], t["benchmark_current"], t["benchmark_range"] = True, instrument_id, "page load"  # frames are kept from the page load on
                if not _visit(page, pages.instrument.format(instrument_id=instrument_id)):
                    t["benchmark_failed"] += 1
                    t["benchmark_watch"] = False
                    continue
                try:
                    for label in _cfg.benchmark.ranges:
                        t["benchmark_range"] = label  # the frames that follow are tagged with this range
                        _select_benchmark_range(page, label)
                        page.wait_for_timeout(_cfg.benchmark.settle_seconds * 1000)
                    if _cfg.benchmark.pan_drags and instrument_id in t["deep"] and not _pan_back(page, t):
                        t["benchmark_failed"] += 1  # without the drags the chart only reaches back about 6 months
                        t["range_error"] = "the chart canvas was not found, the older bars were not requested"
                except PlaywrightError as e:
                    t["benchmark_failed"] += 1
                    t["range_error"] = _clean(f"{type(e).__name__}: {e}", lines=5)
                    _dump_range_debug(page)
                t["benchmark_watch"] = False
                if _at_login(page):
                    t["session_dropped"] = True
                    return
                page.wait_for_timeout(col.pause_between_instruments_seconds * 1000)
        finally:
            context.close()


# --- the short run of one instrument (the Prepare button of the LLM analysis page) ----------------------------------------------

def instrument_outcome(t: dict, fetched: bool, isin: str) -> tuple[str, str]:
    """(status, message) of the short run, from what happened."""
    if t["login_failed"]:
        return "login_failed", f"IG did not accept the login. No retry was made (one attempt per run): check {_SECRETS.email_var} and {_SECRETS.password_var} in .env."
    if t["login_required"]:
        return "login_required", "The session has expired and the login was not completed. Run a Sync once, or set the login in .env."
    if t["error"]:
        return "error", t["error"]
    if t["isin_mismatch"] is not None:
        return "isin_mismatch", (f"IG's page of this instrument carries the ISIN {t['isin_mismatch']}, not {isin}: the catalogue match was wrong, "
                                 "nothing was recorded for the watchlist.")
    if t["session_dropped"] and not fetched:
        return "error", "IG ended the session during the run."
    if not fetched:
        return "no_bars", "The chart did not deliver daily bars" + (f": {t['range_error']}" if t["range_error"] else " (see the instrument log).")
    return "ok", f"{t['benchmark_bars_new']} new daily bar(s) stored."


def _ensure_login(args, page, t: dict, report) -> bool:
    """After a visit that did not reach the platform: log in (automatic from .env, or by hand in a visible window). One attempt, never a
    retry. False: the run must stop, `t` says why."""
    if _off_platform(page):
        report("opening the login page")
        _visit(page, _cfg.ig.pages.login)
    if not _at_login(page):
        t["error"] = f"The browser is on {urlsplit(page.url).netloc}{urlsplit(page.url).path}, not on the platform."
        return False
    secrets = config.load_env()
    email, password = secrets.get(_SECRETS.email_var), secrets.get(_SECRETS.password_var)
    if email and password:
        report("logging in")
        if not _login(page, email, password):
            t["login_failed"] = True
            return False
    elif args.headless:
        t["login_required"] = True
        return False
    else:
        report("waiting for you to log in")
        if not _wait_until(page, lambda: not _at_login(page), _cfg.collector.manual_login_timeout_seconds):
            t["login_required"] = True
            return False
    return True


def browse_instrument(args, t: dict, report) -> None:
    """One instrument: its page by IG id, the ISIN of its details checked, then its daily bars (same chart technique as the sync)."""
    col, instrument_id = _cfg.collector, args.instrument

    def track(entry: dict, body: bytes | None) -> None:
        if body is not None and entry["status"] == 200 and entry["host"] == API_HOST and _DETAILS.match(entry["path"]):
            key = entry["path"].rstrip("/").split("/")[-2]
            t["details"].add(key)
            data = json.loads(body)
            t["detail_info"][key] = {k: data.get(k) for k in ("isin", "name", "tickerCode", "instrumentType", "tradingViewSymbol")}

    with sync_playwright() as p:
        size = _cfg.browser.headless_viewport
        window = ({"viewport": {"width": size.width, "height": size.height}} if args.headless
                  else {"no_viewport": True, "args": ["--start-maximized"]})
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel=_cfg.browser.channel, headless=args.headless, **window)
        try:
            context.on("response", Recorder(track).on_response)
            page = context.pages[0] if context.pages else context.new_page()
            page.on("websocket", lambda ws: _on_websocket(ws, t))
            url = _cfg.ig.pages.instrument.format(instrument_id=instrument_id)

            def open_instrument() -> bool:
                t["benchmark_watch"], t["benchmark_current"], t["benchmark_range"] = True, instrument_id, "page load"  # frames kept from the load on
                if _visit(page, url):
                    _wait_until(page, lambda: instrument_id in t["details"] or _at_login(page) or _off_platform(page), col.wait_timeout_seconds)
                return instrument_id in t["details"]

            report("instrument page")
            if not open_instrument():
                t["benchmark_watch"] = False
                if not _ensure_login(args, page, t, report):
                    return
                report("instrument page")
                if not open_instrument():
                    t["benchmark_watch"] = False
                    t["error"] = "IG did not send the details of the instrument."
                    return
            if t["detail_info"][instrument_id]["isin"] != args.isin:
                t["isin_mismatch"] = t["detail_info"][instrument_id]["isin"]
                t["benchmark_watch"] = False
                return
            report("daily bars")
            try:
                for label in _cfg.benchmark.ranges:
                    t["benchmark_range"] = label
                    _select_benchmark_range(page, label)
                    page.wait_for_timeout(_cfg.benchmark.settle_seconds * 1000)
                if _cfg.benchmark.pan_drags and _read_db(lambda c: watchlist.needs_deep_history(c, instrument_id), True) and not _pan_back(page, t):
                    t["range_error"] = "the chart canvas was not found, the older bars were not requested"
            except PlaywrightError as e:
                t["range_error"] = _clean(f"{type(e).__name__}: {e}", lines=5)
                _dump_range_debug(page)
            t["benchmark_watch"] = False
            if _at_login(page):
                t["session_dropped"] = True
        finally:
            context.close()


def run_instrument(args) -> None:
    """Subprocess entry of the short run. Writes its own status file (the Sync page's is not touched) and, only when the ISIN of IG's page
    is the expected one and daily bars arrived, the bars and the watchlist line (found, with IG's id and chart symbol)."""
    args.headless = _cfg.browser.headless and not args.visible
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "range_error": None, "isin_mismatch": None,
         "details": set(), "detail_info": {}, "benchmark_watch": False, "benchmark_current": None, "benchmark_range": "page load", "frames_bytes": 0,
         "benchmark_todo": [args.instrument], "benchmark_bars_new": 0, "benchmark_missing": [], "benchmark_problems": []}
    status = {"state": "running", "step": "starting", "started_at_utc": datetime.now(timezone.utc).isoformat(), "finished_at_utc": None,
              "outcome": None, "message": "", "instrument_id": args.instrument, "isin": args.isin}
    t["frames_name"] = datetime.fromisoformat(status["started_at_utc"]).strftime("%Y%m%dT%H%M%S") + ".jsonl"

    def report(step: str) -> None:
        status["step"] = step
        _write_status(status, INSTRUMENT_STATUS_FILE)
        print(step, flush=True)

    report("starting")
    try:
        browse_instrument(args, t, report)
    except Exception as e:  # any failure ends the run with a readable status, never a hang
        t["error"] = _clean(f"{type(e).__name__}: {e}")
    fetched = False
    if t["isin_mismatch"] is None and not t["login_failed"] and not t["login_required"]:
        report("importing")
        _import_benchmark(t)
        try:
            conn = db.connect()  # the one write of this run besides the bars: the watchlist line, only for a verified instrument
            try:
                fetched = benchmark.fetched_today(conn, args.instrument)
                if fetched:
                    info = t["detail_info"][args.instrument]
                    watchlist.add(conn, args.isin, args.ticker, args.name, "research")
                    watchlist.record_search(conn, args.isin, "found", {"id": args.instrument, "name": info["name"], "type": info["instrumentType"],
                                                                      "chart_symbol": info["tradingViewSymbol"]})
            finally:
                conn.close()
        except Exception as e:
            t["error"] = t["error"] or _clean(f"watchlist import failed, {type(e).__name__}: {e}")
    kind, message = instrument_outcome(t, fetched, args.isin)
    status.update(state="finished", step="done", finished_at_utc=datetime.now(timezone.utc).isoformat(), outcome=kind, message=message)
    _write_status(status, INSTRUMENT_STATUS_FILE)
    print(f"{kind}: {message}", flush=True)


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


def _import_watchlist(t: dict) -> None:
    """Keeps what the searches concluded; an instrument without an answer stays `to_find`."""
    try:
        conn = db.connect()
        try:
            for isin, (status, found) in t["watch_results"].items():
                watchlist.record_search(conn, isin, status, found)
        finally:
            conn.close()
    except Exception as e:
        t["error"] = t["error"] or _clean(f"watchlist import failed, {type(e).__name__}: {e}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--visible", action="store_true", help="show the Edge window for this run (config: browser.headless)")
    parser.add_argument("--instrument", help="short run: the IG id of one instrument (with --isin)")
    parser.add_argument("--isin")
    parser.add_argument("--ticker", default=None)
    parser.add_argument("--name", default=None)
    args = parser.parse_args()
    if args.instrument:
        if not args.isin:
            parser.error("--instrument needs --isin")
        return run_instrument(args)
    args.headless = _cfg.browser.headless and not args.visible
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "range_error": None,
         "assets_pages": set(),
         "orders_pages": set(), "orders_total_pages": None, "orders_new": 0, "orders_total": None, "orders_known": set(), "orders_seen": set(),
         "total_pages": None, "history_seen": False, "full_history_seen": False, "ledger_seen": False, "instrument_ids": {}, "details": set(),
         "instruments_failed": 0, "benchmark_failed": 0, "benchmark_watch": False, "benchmark_todo": [], "benchmark_bars_new": 0, "benchmark_missing": [], "benchmark_problems": [], "frames_name": None, "benchmark_current": None, "benchmark_range": "page load", "frames_bytes": 0, "snapshots_new": 0, "ledger_new": 0, "problems": [],
         "search_for": None, "search_result": None, "detail_info": {}, "watch_results": {}, "watch_failed": 0, "watch_error": None, "deep": set()}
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
        _import_watchlist(t)
    except Exception as e:
        t["error"] = t["error"] or _clean(f"import failed, {type(e).__name__}: {e}")
    kind, message = outcome(t)
    status.update(state="finished", step="done", finished_at_utc=datetime.now(timezone.utc).isoformat(), outcome=kind,
                  message=message, assets_pages=len(t["assets_pages"]), history_seen=t["history_seen"],
                  full_history_seen=t["full_history_seen"],
                  ledger_seen=t["ledger_seen"], instruments_visited=len(t["details"]), snapshots_new=t["snapshots_new"],
                  ledger_new=t["ledger_new"], orders_new=t["orders_new"],
                  orders_pages=len(t["orders_pages"]), orders_total_pages=t["orders_total_pages"], problems=t["problems"][:5],
                  benchmark_bars_new=t["benchmark_bars_new"],
                  watchlist_searched={k: v[0] for k, v in t["watch_results"].items()})
    _write_status(status)
    print(f"{kind}: {message}", flush=True)


if __name__ == "__main__":
    main()
