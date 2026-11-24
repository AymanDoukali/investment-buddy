"""Collector: one run opens Edge on the persistent profile, loads the IG pages, captures their JSON responses and
imports them into the database. Subprocess entry (never run inside the web server):

    python -m investment_buddy.collect [--headless]

Login stays manual: if the session has expired, the visible browser waits for you to log in.
Progress and result go to data/sync_status.json; nothing secret is written there.
"""

import argparse
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from investment_buddy import config, db
from investment_buddy.captures import DATA_DIR, PROFILE_DIR, SYNC_STATUS_FILE
from investment_buddy.recorder import Recorder


def outcome(t: dict) -> tuple[str, str]:
    """(status, message) of a run, from what was captured and imported."""
    if t["login_failed"]:
        return "login_failed", ("IG did not accept the login, or the login page changed. No retry was made (one attempt per run): "
                                "check IG_EMAIL and IG_PASSWORD in .env, then log in by hand once to make sure the account is not locked.")
    if t["login_required"]:
        return "login_required", ("The session has expired and the login was not completed. Set IG_EMAIL and IG_PASSWORD in .env "
                                  "for an automatic login, or run again and log in by hand in the Edge window.")
    if t["error"]:
        return "error", t["error"]
    if not _portfolio_complete(t):
        return "error", "The portfolio responses did not all arrive in time (see data/sync.log)."
    if t["snapshots_new"] == 0:
        return "error", "The portfolio was captured but no snapshot was stored. " + "; ".join(t["problems"][:3])
    issues = []
    if t["session_dropped"]:
        issues.append("IG ended the session during the run")
    if not t["ledger_seen"]:
        issues.append("the transactions were not captured")
    if t["instruments_failed"]:
        issues.append(f"{t['instruments_failed']} instrument page(s) gave no details")
    if t["problems"]:
        issues.append(f"{len(t['problems'])} import problem(s)")
    if issues:
        return "partial", "Snapshot stored, but " + "; ".join(issues) + "."
    return "success", "Snapshot stored."


def _portfolio_complete(t: dict) -> bool:
    return bool(t["history_seen"] and t["total_pages"] is not None and set(range(t["total_pages"])) <= t["assets_pages"])


def _clean(message: str) -> str:
    """One line, query strings removed (they can carry tokens)."""
    return re.sub(r"\?[^\s'\"]*", "?...", message.splitlines()[0])[:300]


def _write_status(status: dict) -> None:
    DATA_DIR.mkdir(exist_ok=True)
    tmp = SYNC_STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, indent=1), encoding="utf-8")
    tmp.replace(SYNC_STATUS_FILE)  # readers never see a half-written file


def _wait_until(page, condition, timeout: int, nudge=None) -> bool:
    """Poll until `condition`; `nudge` (optional) is called about once a second while waiting."""
    deadline = time.monotonic() + timeout
    last_nudge = 0.0
    while time.monotonic() < deadline:
        if condition():
            return True
        if nudge and time.monotonic() - last_nudge >= 1:
            last_nudge = time.monotonic()
            try:
                nudge()
            except PlaywrightError:  # page navigating: try again next second
                pass
        page.wait_for_timeout(250)  # also dispatches the response events
    return condition()


def _scroll_down(page) -> None:
    """The list requests its next page when it is scrolled (observed: page 1 came while the owner scrolled)."""
    width, height = page.evaluate("[innerWidth, innerHeight]")
    page.mouse.move(width / 2, height / 2)
    page.mouse.wheel(0, 2000)


def _visit(page, url: str) -> bool:
    try:
        page.goto(url, wait_until="domcontentloaded")
        return True
    except PlaywrightError:
        return False


def _at_login(page, login_url: str) -> bool:
    """On the login page: by address, or because the observed login form (form#loginForm) is on the page."""
    here, login = urlsplit(page.url), urlsplit(login_url)
    if here.netloc == login.netloc and here.path.startswith(login.path):
        return True
    try:
        return page.locator("#loginForm").count() > 0
    except PlaywrightError:  # page navigating
        return False


def _login(page, email: str, password: str, login_url: str, timeout: int) -> bool:
    """Fills the observed form once and submits it. True if the browser left the login page. Never retries."""
    page.wait_for_selector("#loginForm", state="visible", timeout=timeout * 1000)
    page.fill("#account_id", email)
    page.fill("#nonEncryptedPassword", password)  # the "remember me" box (#remember) is left alone
    page.click("#loginbutton")
    return _wait_until(page, lambda: not _at_login(page, login_url), timeout)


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


def browse(args, cfg: config.Config, t: dict, report) -> None:
    ig, col = cfg.ig, cfg.collector

    def track(entry: dict, body: bytes | None) -> None:
        if body is None or entry["status"] != 200 or entry["host"] != "api.ig.com":
            return
        path = entry["path"]
        if path.endswith("/assets"):
            data = json.loads(body)
            t["assets_pages"].add(data["meta"]["pageNumber"])
            t["total_pages"] = data["meta"]["totalPages"]
            for a in data["assets"]:
                t["instrument_ids"].setdefault(a["instrument"]["instrumentData"]["id"])
        elif path.endswith("/value/history"):
            t["history_seen"] = True
        elif path.endswith("/transactions"):
            t["ledger_seen"] = True
        elif path.endswith("/details"):
            t["details"].add(path.rstrip("/").split("/")[-2])

    with sync_playwright() as p:
        # A big window like the owner's: the default 1280x720 viewport changes what the page loads.
        window = {"viewport": {"width": 1920, "height": 1080}} if args.headless else {"no_viewport": True, "args": ["--start-maximized"]}
        context = p.chromium.launch_persistent_context(str(PROFILE_DIR), channel="msedge", headless=args.headless, **window)
        try:
            context.on("response", Recorder(track).on_response)
            page = context.pages[0] if context.pages else context.new_page()

            report("portfolio")
            _visit(page, ig.portfolio_url)
            done = lambda: _portfolio_complete(t)  # noqa: E731
            scroll = lambda: _scroll_down(page) if t["history_seen"] else None  # noqa: E731
            # Stop waiting as soon as the data is there or IG shows the login page (no need to wait a full minute).
            _wait_until(page, lambda: done() or _at_login(page, ig.login_url), col.wait_timeout_seconds, scroll)
            if not done() and _at_login(page, ig.login_url):
                secrets = config.load_env()
                email, password = secrets.get("IG_EMAIL"), secrets.get("IG_PASSWORD")
                if email and password:
                    report("logging in")
                    if not _login(page, email, password, ig.login_url, col.login_timeout_seconds):
                        t["login_failed"] = True
                        return
                elif args.headless:
                    t["login_required"] = True
                    return
                else:
                    report("waiting for you to log in")
                    if not _wait_until(page, lambda: not _at_login(page, ig.login_url), col.manual_login_timeout_seconds):
                        t["login_required"] = True
                        return
                report("portfolio")
                _visit(page, ig.portfolio_url)
                _wait_until(page, done, col.wait_timeout_seconds, scroll)
            if not done():
                t["error"] = f"No portfolio data; the browser is on {urlsplit(page.url).netloc}{urlsplit(page.url).path}"
                return

            report("transactions")
            _visit(page, ig.activity_url)
            _wait_until(page, lambda: t["ledger_seen"], col.wait_timeout_seconds)
            if not t["ledger_seen"] and _at_login(page, ig.login_url):
                t["session_dropped"] = True  # one login per run: no second attempt, the run ends with what it has
                return

            known = _instruments_with_isin()
            todo = [i for i in t["instrument_ids"] if i not in known][: col.max_new_instruments_per_run]
            for n, instrument_id in enumerate(todo, 1):
                report(f"instrument {n}/{len(todo)}")
                _visit(page, ig.instrument_url.format(instrument_id=instrument_id))
                if not _wait_until(page, lambda: instrument_id in t["details"], col.wait_timeout_seconds):
                    t["instruments_failed"] += 1
                    if _at_login(page, ig.login_url):
                        t["session_dropped"] = True
                        return
                page.wait_for_timeout(col.pause_between_instruments_seconds * 1000)  # low frequency towards IG
        finally:
            context.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    t = {"login_required": False, "login_failed": False, "session_dropped": False, "error": None, "assets_pages": set(), "total_pages": None, "history_seen": False,
         "ledger_seen": False, "instrument_ids": {}, "details": set(), "instruments_failed": 0,
         "snapshots_new": 0, "ledger_new": 0, "problems": []}
    status = {"state": "running", "step": "starting", "started_at_utc": datetime.now(timezone.utc).isoformat(),
              "finished_at_utc": None, "outcome": None, "message": "", "headless": args.headless}

    def report(step: str) -> None:
        status["step"] = step
        _write_status(status)
        print(step, flush=True)

    report("starting")
    try:
        browse(args, config.load(), t, report)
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
    except Exception as e:
        t["error"] = t["error"] or _clean(f"import failed, {type(e).__name__}: {e}")
    kind, message = outcome(t)
    status.update(state="finished", step="done", finished_at_utc=datetime.now(timezone.utc).isoformat(), outcome=kind,
                  message=message, assets_pages=len(t["assets_pages"]), history_seen=t["history_seen"],
                  ledger_seen=t["ledger_seen"], instruments_visited=len(t["details"]), snapshots_new=t["snapshots_new"],
                  ledger_new=t["ledger_new"], problems=t["problems"][:5])
    _write_status(status)
    print(f"{kind}: {message}", flush=True)


if __name__ == "__main__":
    main()
