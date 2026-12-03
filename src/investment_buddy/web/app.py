import itertools
import json
import re
import sqlite3
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape as html_escape
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode

import pandas as pd
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from investment_buddy.web import explain, i18n, table_columns
from investment_buddy.web.i18n import tr
from investment_buddy import after_earnings, briefing, captures, config, costs, db, etf, follow, history, ig_catalog, llm_gateway, market_brief, order_links, paging, performance, positions_pnl, progress, research, research_answer, results, screener, screening, stock, todo, track_record, triage, watchlist, weekly
from investment_buddy import portfolio as review  # the Portfolio page below is a function named portfolio

HERE = Path(__file__).parent


def _warm_screening() -> None:
    """Read and evaluate the latest capture with the default profile, so that the first opening of the Screening page is not the slow one."""
    try:
        if not db.DB_PATH.exists():
            return
        conn = db.connect(migrate=False)
        try:
            latest = screener.latest_run(conn)
            if latest:
                screener.evaluated(conn, latest[0]["run_id"], screening.load_profile(conn, screening.DEFAULT))
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 (a warm-up that fails changes nothing: the page reports the real problem when it is opened)
        pass


@asynccontextmanager
async def _lifespan(_app):
    threading.Thread(target=_warm_screening, daemon=True).start()  # in the background: the server answers at once
    yield


app = FastAPI(lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = i18n.Templates(HERE / "templates")
_cfg = config.get()
templates.set_global("poll_seconds", _cfg.web.poll_seconds)  # refresh rate of the live panels
templates.set_global("currency", _cfg.general.currency)
templates.set_global("language_cookie", _cfg.web.language_cookie)
templates.set_global("language_cookie_days", _cfg.web.language_cookie_days)
# a changed static file gets a new address, so that the browser never keeps an old script or stylesheet
templates.set_global("etf_columns", table_columns.etf_columns())  # the columns of the ETF table
templates.set_global("explain", explain.explain)  # plain-language texts of the filters (docs/filters.md, filters.fr.md)
templates.set_global("explain_reason", explain.reason)
templates.set_global("reason_label", explain.reason_label)  # the labels of the rejections and the warnings, in the language of the page
templates.set_global("sync_text", lambda m: _sync_text(m))
templates.set_global("condition_label", explain.condition_label)  # "operating_margin_ttm >= 14" as "Operating margin >= 14"
templates.set_global("field_title", explain.field_title)  # a capture field (gross_margin_ttm) by its plain title
templates.set_global("term_id", itertools.count().__next__)  # a unique id for each popover of a page
templates.set_global("static_v", lambda name: int((HERE / "static" / name).stat().st_mtime))

@app.middleware("http")
async def set_language(request: Request, call_next):
    i18n.lang.set(i18n.pick(request))  # read by tr() and by the template environment of the language
    return await call_next(request)


# shortcut: the handle lives in server memory, a server restart forgets a running exploration; upgrade with a pid file if needed.
proc: subprocess.Popen | None = None
sync_proc: subprocess.Popen | None = None  # same shortcut as above
catalog_proc: subprocess.Popen | None = None  # the IG catalogue capture: same browser profile, so never together with the two above
catalog_started: str | None = None  # when it started, for the clock of its card (the capture writes no status file)


def _tail(text: str) -> str:
    return "\n".join(text.splitlines()[-_cfg.web.log_tail_lines:])


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def explore_state() -> dict:
    if proc is None:
        return {"state": "idle"}
    code = proc.poll()
    count = len(captures.read_index(_today()))
    if code is None:
        return {"state": "running", "count": count}
    log = captures.LOG_FILE.read_text(encoding="utf-8", errors="replace") if captures.LOG_FILE.exists() else ""
    return {"state": "stopped" if code == 0 else "error", "count": count, "log": _tail(log)}


def _panel(request: Request, note: str | None = None):
    return templates.TemplateResponse(request, "_explore_panel.html", {"s": explore_state(), "note": note})



# shortcut: the briefing takes about a third of a second and the menu badge needs it on every page, so it is kept until the database
# changes or the day ends; something that moves without a write (a config edit) shows at the next change. Upgrade with a TTL if that bites.
_todo_cache: tuple | None = None


def _unclassified(conn: sqlite3.Connection) -> dict | None:
    ledger = db.ledger_summary(conn)
    return ledger["credits"]["by_role"]["unclassified"] if ledger else None


def _todo_key() -> tuple:
    return db.DB_PATH.stat().st_mtime_ns, date.today()


def _todo(conn: sqlite3.Connection, fresh: bool = False) -> tuple[dict | None, list[dict]]:
    """(the briefing of the day, the to-do list built from it and the ledger); `fresh` skips the cache and renews it."""
    global _todo_cache
    key = _todo_key()
    if not fresh and _todo_cache and _todo_cache[0] == key:
        return _todo_cache[1], _todo_cache[2]
    brief = briefing.today(conn)
    items = todo.items(brief, _unclassified(conn))
    _todo_cache = (key, brief, items)
    return brief, items


def todo_count() -> int:
    """The number on the "Today" entry of the menu: what the Today page lists. 0 when nothing can be read."""
    if not db.DB_PATH.exists():
        return 0
    if _todo_cache and _todo_cache[0] == _todo_key():
        return len(_todo_cache[2])
    try:
        conn = db.connect(migrate=False)
        try:
            return len(_todo(conn)[1])
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 (a badge is a help: whatever breaks under it must not take a page down; the Today page reports the problem)
        return 0


templates.set_global("todo_count", todo_count)
templates.set_global("model_links", _cfg.research.model_links)  # the buttons that open ChatGPT and Claude
templates.set_global("toast_seconds", _cfg.web.toast_seconds)  # how long a confirmation message stays on screen


@app.get("/")
def home(request: Request):
    data = error = perf = brief = brief_error = None
    items: list[dict] = []
    steps = _onboarding(None, False)
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = db.latest_snapshot(conn)
                steps = _onboarding(conn, data is not None)
                try:
                    brief, items = _todo(conn, fresh=True)
                except Exception as e:  # noqa: BLE001 (the briefing is a help: whatever breaks in it must not take the page down)
                    brief_error = str(e)
                try:
                    perf = performance.performance_data(conn)
                except Exception:  # noqa: BLE001 (same: the figures of the account are still shown from the snapshot)
                    perf = None
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    age = None
    if data:
        snap = data["snapshot"]
        snap["pnl_pct"] = _pct(snap["total_pnl_ratio"])
        hours = (datetime.now(timezone.utc) - datetime.fromisoformat(snap["captured_at_utc"])).total_seconds() / 3600
        age = tr("{n} h ago", n=round(hours)) if hours < 48 else tr("{n} days ago", n=round(hours / 24))
    return templates.TemplateResponse(request, "home.html", {"page": "home", "data": data, "error": error, "perf": perf, "age": age,
                                                              "brief": brief, "brief_error": brief_error, "items": items, "steps": steps})


def _onboarding(conn: sqlite3.Connection | None, synced: bool) -> list[dict]:
    """The first-use checklist (see todo.onboarding) from cheap reads: what exists in the database, nothing computed."""
    if conn is None:
        return todo.onboarding(False, False, None, False, False)
    ledger = db.ledger_summary(conn)
    return todo.onboarding(
        synced, all(c["at"] for c in ig_catalog.view(conn)), ledger["credits"]["by_role"]["unclassified"]["count"] if ledger else None,
        conn.execute("SELECT 1 FROM screener_run LIMIT 1").fetchone() is not None,
        conn.execute("SELECT 1 FROM research_response WHERE valid = 1 LIMIT 1").fetchone() is not None)


def _sync_text(message: str) -> str:
    """The message of a run as it was stored. A partial one is "Snapshot stored, but <what went wrong>": its beginning is translated, its details come from the collector and stay as they are."""
    head = "Snapshot stored, but "
    return tr(head + "{issues}", issues=message[len(head):]) if message.startswith(head) else tr(message)


def _pct(ratio: str) -> str:
    return f"{Decimal(ratio) * 100:.2f}"  # IG sends a fraction (pnl / book cost)


@app.get("/portfolio")
def portfolio(request: Request):
    data = error = ledger = chart = shares = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = db.latest_snapshot(conn)
                ledger = db.ledger_summary(conn)
                if data and (h := review.holdings(conn)):
                    shares = review.breakdown(h)
                if data:
                    cfg = config.get().history
                    chart = {"total": history.total_value_series(conn), "currency": config.get().general.currency,
                             "height": cfg.chart_height_px, "colors": cfg.palette(), "cap": cfg.heatmap_cap_pct, "heat": []}
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    if data:
        snap = data["snapshot"]
        for p in data["positions"]:
            p["pnl_pct"] = _pct(p["pnl_ratio"])
            # `updatedAt` never moves with the price (checked on 6 snapshots): it is shown as a date of the position
            p["position_updated"] = p["position_updated_at_utc"][:10]
        snap["pnl_pct"] = _pct(snap["total_pnl_ratio"])
        snap["cash"] = db.cash(snap)
        if chart:  # one tile per position: size = value, colour = P&L %. Amounts stay IG's text, floats only size and colour the tiles.
            chart["heat"] = [{"ticker": p["ticker_code"], "name": p["name"], "isin": p["isin"], "quantity": str(p["quantity"]),
                              "average_price": str(p["average_price"]), "last_price": str(p["last_price"]), "value": float(p["current_value"]),
                              "value_text": str(p["current_value"]), "pnl": str(p["pnl_amount"]), "pct": float(p["pnl_pct"])} for p in data["positions"]]
    return templates.TemplateResponse(request, "portfolio.html", {"page": "portfolio", "data": data, "error": error, "ledger": ledger, "chart": chart, "shares": shares})


@app.get("/orders")
def orders_page(request: Request, q: str = "", sort: str = "", sorts: str = "", extend: str = "", filters: str = "", page: int = 0):
    data = error = t = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = db.orders_view(conn, q)
                data["costs"] = costs.cost_view(conn)
                data["to_link"] = len(order_links.proposals(conn)["rows"])
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    for r in (data or {"rows": []})["rows"]:
        r["when"] = r["created_at_utc"][:16].replace("T", " ")
        f = data["costs"]["fees"][r["order_id"]]
        r["fee"] = f["fee"]
        r["fee_rate"] = f["fee"] / Decimal(r["cash_amount"]) if f["fee"] and Decimal(r["cash_amount"]) else None
        r["size_n"], r["amount_n"] = float(r["size"]), float(r["cash_amount"])  # the exact texts stay shown; these sort as numbers
    if data:
        t = paging.page_of(pd.DataFrame(data["rows"]), _cfg.web.page_size, sorts=paging.sort_choice(sort, sorts, extend == "1"),
                           filters=paging.parse_filters(filters), page=page)
        t["total"] = data["check"]["stored"]  # the filter by name is the server's (orders_view): the total is every stored order
    return templates.TemplateResponse(request, "orders.html", {"page": "orders", "data": data, "error": error, "q": q, "t": t})


@app.get("/orders/link")
def order_links_page(request: Request, error: str = ""):
    """The orders not yet linked to a decision, each with the decision Python proposes. Nothing is linked before the owner confirms."""
    data = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = order_links.proposals(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = error or str(e)
    return templates.TemplateResponse(request, "order_links.html", {"page": "orders", "data": data, "error": error or None,
                                                                    "cutoff": _cfg.order_links.legacy_before.isoformat()})


def _back(form: dict, default: str, error: str = "") -> RedirectResponse:
    """Back to the page of the click (`back`, a path of this site), with the error if any."""
    back = form.get("back", "")
    path = back if back.startswith("/") and not back.startswith("//") else default
    return RedirectResponse(path + (("&" if "?" in path else "?") + urlencode({"error": error}) if error else ""), status_code=303)


@app.post("/orders/link")
async def order_links_confirm(request: Request):
    form = parse_qs((await request.body()).decode(), keep_blank_values=True)
    error = ""
    try:
        conn = db.connect(migrate=False)
        try:
            order_links.confirm_form(conn, form)
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    return _back({"back": "/orders/link"}, "/orders/link", error)


@app.post("/orders/link/action")
async def order_links_action(request: Request):
    """Unlink an order from a decision, or close a decision (the owner's clicks on the card of the decision)."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    error = ""
    try:
        conn = db.connect(migrate=False)
        try:
            if form.get("do") == "unlink":
                order_links.unlink(conn, int(form.get("link_id", "0") or 0))
            else:
                order_links.close(conn, int(form.get("execution_id", "0") or 0), form.get("reason", ""), form.get("note", ""))
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    done = tr("Order unlinked") if form.get("do") == "unlink" else tr("Decision closed")
    return _back(form, "/research", error) if error else _flash(_back(form, "/research", error), done)


# The evaluation of the ticked packs: the short IG run of each stock whose prices are not fresh, one after the other (they share the browser profile),
# then the evaluation. Driven by the polling of its own panel, like the other runs. shortcut: the batch lives in server memory, a restart forgets it.
eval_batch: dict | None = None  # {ids, queue, total, current, failed, done}


def _advance_eval() -> None:
    """Move the batch on: note how the run that just ended went, start the next one, or finish."""
    b = eval_batch
    if b is None or b["done"] or _running(instrument_proc):
        return
    if datetime.now(timezone.utc) - b["started"] > timedelta(minutes=_cfg.track_record.batch_minutes):  # an old click does not start runs now
        b["failed"] += [(q["row"]["ticker"], tr("dropped: the evaluation took too long")) for q in b["queue"]]
        b["queue"].clear()
    if b["current"]:
        s = instrument_state()
        if not (s and s["ok"]):
            b["failed"].append((b["current"]["row"]["ticker"], s["message"] if s else ""))
        b["current"] = None
    while b["queue"] and not b["current"]:
        plan_ = b["queue"].pop(0)
        if _running(proc) or _running(sync_proc) or _running(catalog_proc):
            b["failed"].append((plan_["row"]["ticker"], tr("A sync or the exploration is running and uses the same browser profile: wait for it to finish.")))
            continue
        try:
            _start_instrument(plan_)
        except (ValueError, OSError) as e:  # an unusable id, or the process could not start: the others go on
            b["failed"].append((plan_["row"]["ticker"], str(e)))
            continue
        b["current"] = plan_
    b["done"] = not b["current"]


def _eval_panel(request: Request):
    _advance_eval()
    b, rows = eval_batch, None
    if b is not None and b["done"]:
        conn = db.connect(migrate=False)
        try:
            rows = [r for r in (track_record.evaluate(conn, i) for i in b["ids"]) if r]
        finally:
            conn.close()
    return templates.TemplateResponse(request, "_track_eval.html", {"b": b, "rows": rows, "summary": track_record.summary(rows) if rows else None,
                                                                    "min_judged": _cfg.track_record.min_judged, "min_days": _cfg.track_record.min_days})


@app.get("/track-record")
def track_record_page(request: Request, error: str = ""):
    data = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = track_record.packs(conn)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            error = error or str(e)
    return templates.TemplateResponse(request, "track_record.html", {"page": "track_record", "data": data, "error": error or None})


@app.get("/track-record/status")
def track_record_status(request: Request):
    return _eval_panel(request)


@app.post("/track-record/evaluate")
async def track_record_evaluate(request: Request):
    """The button: refreshes IG's prices of the ticked stocks (the owner's click is the order for these runs), then evaluates them."""
    global eval_batch
    form = parse_qs((await request.body()).decode(), keep_blank_values=True)
    ids = [i for i in dict.fromkeys(form.get("pack", [])) if re.fullmatch(r"[0-9a-f]{16}", i)]
    error = ""
    try:
        if not ids:
            raise ValueError(tr("Tick at least one pack."))
        if eval_batch and not eval_batch["done"]:
            raise ValueError(tr("An evaluation is already running: wait for it to finish."))
        if _running(instrument_proc) or _running(proc) or _running(sync_proc) or _running(catalog_proc):
            raise ValueError(tr("A sync, a capture or the exploration is running and uses the same browser profile: wait for it to finish."))
        conn = db.connect(migrate=False)
        try:
            queue, failed, seen = [], [], set()
            for i in ids:
                try:
                    plan_ = track_record.refresh_plan(conn, i)
                except ValueError as e:
                    failed.append((str(e), ""))
                    continue
                if plan_ and plan_["instrument_id"] not in seen:
                    seen.add(plan_["instrument_id"])
                    queue.append(plan_)
        finally:
            conn.close()
        eval_batch = {"ids": ids, "queue": queue, "total": len(queue), "current": None, "failed": failed, "done": False,
                      "started": datetime.now(timezone.utc)}
        _advance_eval()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    return RedirectResponse("/track-record" + (f"?{urlencode({'error': error})}" if error else ""), status_code=303)


@app.get("/history")
def history_page(request: Request):
    data = error = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = history.history_data(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    return templates.TemplateResponse(request, "history.html", {"page": "history", "data": data, "error": error})


@app.get("/performance")
def performance_page(request: Request):
    data = error = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = performance.performance_data(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    return templates.TemplateResponse(request, "performance.html", {"page": "performance", "data": data, "error": error})


@app.get("/positions")
def positions_page(request: Request):
    data = error = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = positions_pnl.positions_view(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    return templates.TemplateResponse(request, "positions.html", {"page": "positions", "data": data, "error": error})


_SEARCH = {"ranked": ("ticker", "company", "sector"), "rejected": ("ticker", "company", "sector", "reasons")}  # where the text of the filter box looks


def _table(res: pd.DataFrame, which: str, q: str = "", sorts: list | None = None, filters: list | None = None, page: int = 0) -> dict:
    return paging.page_of(res[res["status"] == which], _cfg.web.page_size, q=q, search=_SEARCH[which], sorts=sorts or [], filters=filters or [], page=page)


def _screening_view(name: str = screening.DEFAULT, p: config.Profile | None = None, edited: bool = False,
                    notice: str | None = None, error: str | None = None) -> dict:
    """Everything the Screening page shows: the profile (default, saved, or edited and not saved) applied to the latest capture."""
    ctx = {"page": "screening", "name": name, "edited": edited, "notice": notice, "error": error, "run": None,
           "profiles": [screening.DEFAULT], "p": p or screening.default_profile(), "capture": _cfg.screening.capture,
           "tracked": [], "changes": None, "top_n": follow.top_n(), "triage_n": _cfg.research.triage.top_n, "watched": set(), "regions": list(_cfg.screening.regions),
           "capture_countries": [], "unknown_countries": [], "n_ranked": 0, "n_rejected": 0}
    if not db.DB_PATH.exists():  # a page load never creates nor migrates the database
        return ctx
    try:
        conn = db.connect(migrate=False)
        try:
            ctx["profiles"] = screening.list_profiles(conn)
            ctx["tracked"] = screening.tracked(conn)
            ctx["watched"] = watchlist.isins(conn)
            if name in ctx["tracked"]:
                ctx["changes"] = follow.changes(conn, name)
            if p is None:
                ctx["p"] = screening.load_profile(conn, name)
            latest = screener.latest_run(conn)
            if latest:
                run, df = latest
                res = screener.evaluated(conn, run["run_id"], ctx["p"])
                seen = df["country"].value_counts() if "country" in df else pd.Series(dtype=int)
                ctx.update(run=run, tables={w: _table(res, w) for w in _SEARCH}, n_ranked=int((res["status"] == "ranked").sum()),
                           n_rejected=int((res["status"] == "rejected").sum()), reasons=screening.reason_counts(res),
                           components=[n for n in ctx["p"].components if f"score_{n}" in res],
                           columns=table_columns.stock_columns(ctx["p"].valuation.field, [n for n in ctx["p"].components if f"score_{n}" in res]),
                           capture_countries=list(seen.items()), unknown_countries=[c for c in ctx["p"].countries if c not in seen.index])
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        ctx["error"] = ctx["error"] or str(e)
    return ctx


@app.get("/screening")
def screening_page(request: Request, profile: str = screening.DEFAULT):
    return templates.TemplateResponse(request, "screening.html", _screening_view(profile))


@app.post("/screening")
async def screening_apply(request: Request):
    """Evaluate the edited settings, or save them under a name; the form carries the profile it started from."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    base = p = notice = error = None
    name = form.get("profile_name", screening.DEFAULT)
    try:
        base = config.Profile.model_validate_json(form["base_json"])
        p = screening.profile_from_form(base, form)
        edited = True
        if form.get("action") == "save":
            conn = db.connect(migrate=False)
            try:
                screening.save_profile(conn, form.get("save_as", ""), p)
            finally:
                conn.close()
            name, edited, notice = form["save_as"].strip(), False, tr("Saved as '{name}'.", name=form["save_as"].strip())
    except (ValueError, KeyError, RuntimeError, sqlite3.Error) as e:  # ValidationError is a ValueError
        p, edited, error = p or base, True, tr("Not applied: {why}", why=str(e).splitlines()[0] if str(e) else tr("invalid form"))
    return templates.TemplateResponse(request, "screening.html", _screening_view(name, p, edited, notice, error))


@app.post("/screening/table")
async def screening_table(request: Request):
    """One page of the Ranking or of the rejected stocks: the form of the table carries the profile and the run it shows."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    which, ctx = form.get("which", ""), {"error": None}
    try:
        if which not in _SEARCH:
            raise ValueError(tr("invalid form"))
        p = config.Profile.model_validate_json(form["profile_json"])
        sorts = paging.sort_choice(form.get("sort", ""), form.get("sorts", ""), form.get("extend") == "1")
        conn = db.connect(migrate=False)
        try:
            res = screener.evaluated(conn, int(form["run_id"]), p)
            themes = [n for n in p.components if f"score_{n}" in res]
            ctx.update(watched=watchlist.isins(conn), components=themes, columns=table_columns.stock_columns(p.valuation.field, themes))
        finally:
            conn.close()
        page = int(form["page"]) if form.get("page", "").isdigit() else 0
        ctx.update(which=which, p=p, name=form.get("profile_name", screening.DEFAULT), run_id=form["run_id"],
                   t=_table(res, which, form.get("q", ""), sorts, paging.parse_filters(form.get("filters", "")), page))
    except (ValueError, KeyError, RuntimeError, sqlite3.Error) as e:
        ctx.update(which=which, error=tr("Not applied: {why}", why=str(e).splitlines()[0] if str(e) else tr("invalid form")))
    return templates.TemplateResponse(request, "_screening_table.html", ctx)


_ETF_SEARCH = {"kept": ("code", "name", "isin", "first_country"), "rejected": ("code", "name", "isin", "reasons")}


def _etf_table(res: pd.DataFrame, which: str, q: str = "", sorts: list | None = None, filters: list | None = None, page: int = 0) -> dict:
    kept = which == "kept"  # the kept ETFs are scored among the rows the search and the filters leave, and start in the order of that score
    return paging.page_of(res[res["status"] == which], _cfg.web.page_size, q=q, search=_ETF_SEARCH[which], sorts=sorts or ([("rank", True)] if kept else []),
                          filters=filters or [], page=page, prepare=etf.add_score if kept else None)


def _etf_view(error: str | None = None) -> dict:
    ctx = {"page": "etfs", "error": error, "run": None, "catalogue": False, "tables": None, "filters": _cfg.screening.etf.filters, "watched": set()}
    if not db.DB_PATH.exists():  # a page load never creates nor migrates the database
        return ctx
    try:
        conn = db.connect(migrate=False)
        try:
            data = etf.latest(conn)
            ctx["watched"] = watchlist.isins(conn)
        finally:
            conn.close()
        res = data["res"]
        ctx.update(run=data["run"], catalogue=data["catalogue"])
        if res is not None:
            ctx.update(tables={w: _etf_table(res, w) for w in _ETF_SEARCH}, n_ig=len(res), n_matched=int(res["matched"].sum()),
                       n_kept=int((res["status"] == "kept").sum()), n_rejected=int((res["status"] == "rejected").sum()),
                       reasons=screening.reason_counts(res))
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        ctx["error"] = ctx["error"] or str(e)
    return ctx


@app.get("/etfs")
def etfs_page(request: Request):
    return templates.TemplateResponse(request, "etfs.html", _etf_view())


@app.post("/etfs/capture")
def etfs_capture(request: Request):
    """The real run: one request to TradingView, stored as a new ETF capture. Only a click starts it."""
    try:
        conn = db.connect(migrate=False)
        try:
            screener.capture_etf(conn)
        finally:
            conn.close()
    except (ValueError, OSError, RuntimeError, KeyError, sqlite3.Error) as e:
        return templates.TemplateResponse(request, "etfs.html", _etf_view(tr("Capture failed: {e}", e=e)))
    return RedirectResponse("/etfs", status_code=303)


@app.post("/etfs/table")
async def etfs_table(request: Request):
    """One page of the kept or rejected ETFs (search and sort apply to the whole table)."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    which, ctx = form.get("which", ""), {"error": None}
    try:
        if which not in _ETF_SEARCH:
            raise ValueError(tr("invalid form"))
        sorts = paging.sort_choice(form.get("sort", ""), form.get("sorts", ""), form.get("extend") == "1")
        conn = db.connect(migrate=False)
        try:
            data = etf.latest(conn)
            ctx["watched"] = watchlist.isins(conn)
        finally:
            conn.close()
        if data["res"] is None or str(data["run"]["run_id"]) != form.get("run_id"):
            raise ValueError(tr("The ETF capture changed: reload the page."))
        page = int(form["page"]) if form.get("page", "").isdigit() else 0
        ctx.update(which=which, run=data["run"], t=_etf_table(data["res"], which, form.get("q", ""), sorts, paging.parse_filters(form.get("filters", "")), page))
    except (ValueError, KeyError, RuntimeError, sqlite3.Error) as e:
        ctx.update(which=which, error=tr("Not applied: {why}", why=str(e).splitlines()[0] if str(e) else tr("invalid form")))
    return templates.TemplateResponse(request, "_etf_table.html", ctx)


@app.post("/screening/track")
async def screening_track(request: Request):
    """Follow a screen every day, or stop: the choice of which screens the daily capture evaluates."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    name, error = form.get("name", ""), None
    try:
        conn = db.connect(migrate=False)
        try:
            screening.set_tracking(conn, name, form.get("on") == "1")
        finally:
            conn.close()
    except (ValueError, RuntimeError, sqlite3.Error) as e:
        error = str(e)
    page = templates.TemplateResponse(request, "screening.html", _screening_view(name if not error else screening.DEFAULT, error=error))
    if error:
        return page
    return _flash(page, tr("This screen is now followed every day") if form.get("on") == "1" else tr("This screen is no longer followed"))


def _watchlist_page(request: Request, error: str | None = None):
    data = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = watchlist.view(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = error or str(e)
    return templates.TemplateResponse(request, "watchlist.html", {"page": "watchlist", "data": data, "error": error})


def _watchlist_change(request: Request, form: dict, action) -> str | None:
    """Run one change of the watchlist; returns an error text, or None."""
    try:
        conn = db.connect(migrate=False)
        try:
            action(conn, form)
        finally:
            conn.close()
    except (ValueError, KeyError, RuntimeError, sqlite3.Error) as e:
        return str(e)
    return None


@app.get("/watchlist")
def watchlist_page(request: Request):
    return _watchlist_page(request)


@app.post("/watchlist/add")
async def watchlist_add(request: Request):
    """The Watch button of the ranking (htmx): answers with the small tag that replaces the button."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    error = _watchlist_change(request, form, lambda c, f: watchlist.add_checked(c, f["isin"], f.get("ticker"), f.get("name"), f.get("source", "manual")))
    if error:
        return _toast(HTMLResponse(f'<span class="tag bad" title="{html_escape(error)}">{tr("not added")}</span>'), error, "bad")
    return _toast(HTMLResponse(f'<span class="tag ok">{tr("watching")}</span>'), tr("Added to your watchlist"))


@app.post("/watchlist/manual")
async def watchlist_manual(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    error = _watchlist_change(request, form, lambda c, f: watchlist.add_checked(c, f["isin"], f.get("ticker"), f.get("name"), "manual"))
    return _watchlist_page(request, error) if error else RedirectResponse("/watchlist", status_code=303)


@app.post("/watchlist/remove")
async def watchlist_remove(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    error = _watchlist_change(request, form, lambda c, f: watchlist.remove(c, f["isin"]))
    back = form.get("next", "")
    return _watchlist_page(request, error) if error else RedirectResponse(back if back.startswith("/stock/") else "/watchlist", status_code=303)


@app.get("/watchlist/{isin}")
def watchlist_item_redirect(isin: str):
    return RedirectResponse(f"/stock/{isin}", status_code=301)


@app.get("/stock/{isin}")
def stock_page(request: Request, isin: str):
    isin = isin.upper()
    data = error = charts = None
    if db.DB_PATH.exists() and watchlist.ISIN.fullmatch(isin):  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = stock.view(conn, isin)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    if data:
        if data["held"]:
            data["held"]["pnl_pct"] = _pct(data["held"]["pnl_ratio"])
        cfg = config.get().history
        charts = {"history": {"positions": {"instruments": [data["series"]], "default": data["series"]["id"]}, "currency": config.get().general.currency,
                              "height": cfg.chart_height_px, "colors": cfg.palette()} if data["series"] and (data["series"]["steps"] or data["series"]["points"]) else None,
                  "closes": {"chart": data["followed"]["chart"], "name": data["name"], "currency": config.get().general.currency,
                            "height": cfg.chart_height_px, "colors": cfg.palette()} if data["followed"] and len(data["followed"]["chart"]) > 1 else None}
    # the menu shows where the stock is looked at from: the account when it is held, the ideas otherwise
    return templates.TemplateResponse(request, "stock.html", {"page": "portfolio" if data and data["held"] else "watchlist", "detail": True, "data": data, "error": error, "charts": charts})


def _normalize(ticker: str, isin: str) -> tuple[str | None, str | None]:
    ticker, isin = ticker.strip(), isin.strip().upper()
    if not isin and watchlist.ISIN.fullmatch(ticker.upper()):  # the box of the page takes a ticker or an ISIN
        ticker, isin = "", ticker.upper()
    return ticker or None, isin or None


def _pack(conn: sqlite3.Connection, ticker: str, isin: str, profile: str) -> dict:
    return research.build_pack(conn, *_normalize(ticker, isin), profile or None)  # no profile: the stock was chosen without a screen


# The short run of one instrument (the Prepare button): a subprocess on the same browser profile as the sync, so never together with it.
instrument_proc: subprocess.Popen | None = None
instrument_job: dict | None = None  # {"id", "ticker", "profile", "started"}: what the status file must be about to be this run's (same shortcut as above)


def instrument_state() -> dict | None:
    """The short run in progress or just finished, from its own status file: {state: running | done, step, ok, message}; None if none was started."""
    if instrument_job is None:
        return None
    try:
        status = json.loads(captures.INSTRUMENT_STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = {}
    mine = (status.get("instrument_id") == instrument_job["id"]
            and datetime.fromisoformat(status.get("started_at_utc", "1970-01-01T00:00:00+00:00")) >= datetime.fromisoformat(instrument_job["started"]))
    if _running(instrument_proc):
        step = status["step"] if mine else "starting"
        return {"state": "running", "step": step, "ok": False, "message": "", "op": _op(step, INSTRUMENT_STEPS, instrument_job["started"])}
    if mine and status.get("state") == "finished":
        return {"state": "done", "step": "done", "ok": status["outcome"] == "ok", "message": status["message"]}
    log = captures.INSTRUMENT_LOG_FILE.read_text(encoding="utf-8", errors="replace") if captures.INSTRUMENT_LOG_FILE.exists() else ""
    return {"state": "done", "step": "done", "ok": False, "message": _tail(log) or tr("The run ended without a result.")}


def _start_instrument(plan_: dict, profile: str = "") -> None:
    """Start the short IG run of one stock (a subprocess: Playwright never runs inside the web server). Only after a click of the owner."""
    global instrument_proc, instrument_job
    captures.DATA_DIR.mkdir(exist_ok=True)
    log = captures.INSTRUMENT_LOG_FILE.open("w", encoding="utf-8")
    instrument_job = {"id": plan_["instrument_id"], "ticker": plan_["row"]["ticker"], "profile": profile, "started": datetime.now(timezone.utc).isoformat()}
    instrument_proc = subprocess.Popen([sys.executable, *research.capture_argv(plan_)], cwd=captures.ROOT, stdout=log, stderr=subprocess.STDOUT,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _research_ctx(ticker: str = "", isin: str = "", profile: str = "") -> dict:
    return {"page": "research", "pack": None, "error": None, "ticker": ticker or isin, "profile": profile, "profiles": [screening.DEFAULT],
            "stored": [], "no_ig": None, "prepare": None, "capture": None, "to_link": 0}


def _stored_packs(conn: sqlite3.Connection) -> list[dict]:
    """The packs of the "My analyses" table: the ones that wait for the owner first (an answer to paste, then a decision), the newest first in each group."""
    return sorted(research_answer.packs(conn), key=lambda p: research_answer.STATUS_ORDER.index(p["status"]))


def _stored(pack_id: str, page: str = "/research/pack") -> HTMLResponse:
    """What a Copy button answers once its pack is stored: the browser goes on to the next step, pasting the answer."""
    return HTMLResponse("", headers={"HX-Redirect": f"{page}/{pack_id}?copied=1"})


# The "Generate" buttons (docs/decisions.md, 2026-12-01): on a click, the prompt of a stored pack goes to the local web-labs gateway (llm_gateway.py). A web chat
# takes from 20 s to minutes, so the call runs in a thread and the pages poll it. One at a time, in memory only: a restart of the server forgets it (an answer
# already stored stays).
llm_job: dict | None = None  # {pack_id, repair (answer id or None), page, started, runs: [{label, model, step, state: running | done, ok, message, answer_id, accepted}]}; one run per model, all at once
LLM_STEPS = [("prompt", "Prompt ready"), ("waiting", "Waiting for the reply"), ("checking", "Checking the answer")]
GATEWAY = {label.casefold(): (label, model) for model, label in _cfg.research.gateway.models.items()}  # shown name (without case) -> (shown name, model of the gateway)
templates.set_global("gateway_models", [label for label, _model in GATEWAY.values()])  # the names offered in the list of the Generate button; none: no button


def _llm_run(run: dict, pack_id: str, messages: list[dict]) -> None:
    """The thread of one model: ask, store the reply as a pasted one, say how it went. Whatever happens, the run ends (a page polls it)."""
    try:
        text = llm_gateway.ask(messages, run["model"])
        run["step"] = "checking"
        conn = db.connect(migrate=False)
        try:
            run["answer_id"] = research_answer.store_answer(conn, pack_id, text, run["label"])
            run["accepted"] = bool(conn.execute("SELECT valid FROM research_response WHERE answer_id = ?", (run["answer_id"],)).fetchone()[0])
        finally:
            conn.close()
        run["ok"] = True
    except Exception as e:  # not only the expected errors: a thread that dies silently would leave the page waiting for ever
        run["message"] = str(e) if isinstance(e, (ValueError, RuntimeError, sqlite3.Error)) else tr("Unexpected error: {error}", error=type(e).__name__)
    run["state"] = "done"


def _llm_running() -> bool:
    return bool(llm_job) and any(r["state"] == "running" for r in llm_job["runs"])


def _llm_start(conn: sqlite3.Connection, pack_id: str, labels: list[str], page: str, repair: int | None = None) -> None:
    """Start a job on a stored pack, one run per model (the gateway queues the ones that share a service); with `repair` (the id of a refused answer) the model is asked,
    in the same conversation, to correct that answer."""
    global llm_job
    models = [GATEWAY.get(label.strip().casefold(), (label, None)) for label in dict.fromkeys(labels)]
    pack = research_answer.pack_row(conn, pack_id)
    if not models or any(model is None for _label, model in models) or pack is None:
        raise ValueError(tr("Tick a model, then press Generate.") if not any(l.strip() for l in labels) else tr("This pack or this model is unknown: reload the page."))
    if _llm_running():
        raise ValueError(tr("Another answer is being generated: wait for it to finish."))
    messages = [{"role": "user", "content": pack["prompt_text"]}]
    if repair is not None:
        if len(models) != 1:
            raise ValueError(tr("Only a refused answer can be corrected."))
        bad = conn.execute("SELECT raw_text, errors_json FROM research_response WHERE answer_id = ? AND pack_id = ? AND valid = 0", (repair, pack_id)).fetchone()
        if bad is None:
            raise ValueError(tr("Only a refused answer can be corrected."))
        messages += [{"role": "assistant", "content": bad["raw_text"]}, {"role": "user", "content": research_answer.repair_prompt(json.loads(bad["errors_json"]))}]
    runs = [{"label": label, "model": model, "step": "waiting", "state": "running", "ok": False, "message": "", "answer_id": None, "accepted": False} for label, model in models]
    llm_job = {"pack_id": pack_id, "repair": repair, "page": page, "started": datetime.now(timezone.utc).isoformat(), "runs": runs}
    for run in runs:
        threading.Thread(target=_llm_run, args=(run, pack_id, messages), daemon=True).start()


def _llm_labels(value: str) -> list[str]:
    """The models of a Generate form: the field holds a JSON list (the boxes ticked, ui.js), or one plain name (the button of a refused answer)."""
    try:
        names = json.loads(value)
    except ValueError:
        return [value]
    return [str(n) for n in names] if isinstance(names, list) else [value]


def _llm_view(pack_id: str | None = None, error: str | None = None) -> dict | None:
    """What the card `_llm_job.html` shows: the job running, or failed (a job that worked has sent the browser to its answer). `error` is a refusal to start one."""
    j = llm_job
    if error:
        return {"state": "failed", "runs": [], "message": error, "retry": False, "href": None}
    if j is None or (pack_id and j["pack_id"] != pack_id) or (not _llm_running() and any(r["ok"] for r in j["runs"])):
        return None
    failed = [r for r in j["runs"] if r["state"] == "done"]
    view = {"state": "running" if _llm_running() else "failed", "labels": [r["label"] for r in j["runs"]], "repair": j["repair"] is not None, "retry": True, "href": f"{j['page']}/{j['pack_id']}#paste",
            "failures": [{"label": r["label"], "message": tr(r["message"])[:1].upper() + tr(r["message"])[1:]} for r in failed]}
    if view["state"] == "running":
        if len(j["runs"]) == 1:
            view["op"] = _op(j["runs"][0]["step"], LLM_STEPS, j["started"])
        else:  # one line per model: done once its run is over (a failure says so), on while it waits
            rows = [{"label": r["label"], "state": "done" if r["state"] == "done" else "current", "detail": tr("did not answer") if r["state"] == "done" and not r["ok"] else None} for r in j["runs"]]
            view["op"] = {"steps": rows, "headline": tr("{n} of {total} answers are in", n=sum(r["state"] == "done" for r in j["runs"]), total=len(j["runs"])), "started": j["started"], "waiting_for_you": False}
    return view


def _llm_panel(request: Request, error: str | None = None):
    return templates.TemplateResponse(request, "_llm_job.html", {"j": _llm_view(error=error)})


def _after_store(request: Request, form: dict, pack_id: str, page: str = "/research/pack"):
    """What a Copy or a Generate button (htmx) answers once its pack is stored: the Copy button goes on to the page where the answer is pasted, the Generate
    button starts the job and shows its card."""
    if not form.get("generate"):
        return _stored(pack_id, page)
    try:
        conn = db.connect(migrate=False)
        try:
            _llm_start(conn, pack_id, _llm_labels(form["generate"]), page)
        finally:
            conn.close()
    except (ValueError, sqlite3.Error) as e:
        return _llm_panel(request, str(e))
    return _llm_panel(request)


@app.get("/llm/job")
def llm_job_panel(request: Request):
    """The card of the job (polled while it runs); the browser is sent to the answers when at least one came."""
    j = llm_job
    if j and not _llm_running() and any(r["ok"] for r in j["runs"]):
        got = [r for r in j["runs"] if r["ok"]]
        lost = [r["label"] for r in j["runs"] if not r["ok"]]
        first = got[0]["answer_id"]
        if lost:
            said = (tr("{n} of {total} answers received; {models} did not answer: generate again with it, or paste its reply", n=len(got), total=len(j["runs"]), models=", ".join(lost)), "bad")
        elif len(got) == 1:
            said = (tr("Answer accepted"), "ok") if got[0]["accepted"] else (tr("Answer not accepted: the problems found are listed below it"), "bad")
        elif all(r["accepted"] for r in got):
            said = (tr("{n} answers accepted", n=len(got)), "ok")
        else:
            said = (tr("{n} answers received, {bad} not accepted: the problems found are listed below them", n=len(got), bad=sum(not r["accepted"] for r in got)), "bad")
        # the query string makes it a real navigation when the owner is already on that page (a new #fragment alone would not reload it)
        return _flash(HTMLResponse("", headers={"HX-Redirect": f"{j['page']}/{j['pack_id']}?answer={first}#answer-{first}"}), *said)
    return templates.TemplateResponse(request, "_llm_job.html", {"j": _llm_view()})


@app.post("/llm/retry")
def llm_retry(request: Request):
    """The Try again button of a job that failed: the same call again."""
    j = llm_job
    if j is None or _llm_running() or any(r["ok"] for r in j["runs"]):
        return _llm_panel(request)
    try:
        conn = db.connect(migrate=False)
        try:
            _llm_start(conn, j["pack_id"], [r["label"] for r in j["runs"]], j["page"], j["repair"])
        finally:
            conn.close()
    except (ValueError, sqlite3.Error) as e:
        return _llm_panel(request, str(e))
    return _llm_panel(request)


@app.get("/llm/status")
def llm_status(request: Request):
    """The mark "gateway online / offline", answer of the Check the gateway button (never asked on a page load): it only lists the models, no model is called."""
    online = llm_gateway.status()
    response = templates.TemplateResponse(request, "_llm_status.html", {"online": online})
    response.headers["HX-Trigger"] = json.dumps({"llm-status": {"online": online}})
    return response


@app.post("/llm/generate")
async def llm_generate(request: Request):
    """The Generate button of a stored pack; with an `answer_id` (a refused answer) the model is asked to correct that answer, in the same conversation."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            row = research_answer.pack_row(conn, form.get("pack_id", ""))
            page = "/briefings" if row and row["contract"].startswith("market_brief/") else "/research/pack"
            _llm_start(conn, form.get("pack_id", ""), _llm_labels(form.get("generate", "")), page, int(form["answer_id"]) if form.get("answer_id", "").isdigit() else None)
        finally:
            conn.close()
    except (ValueError, sqlite3.Error) as e:
        return _llm_panel(request, str(e))
    return _llm_panel(request)


def _model_names(data: dict | None) -> list[str]:
    """The names offered for the model of a reply: the configured ones first (so one model is always spelt the same), then the ones already used."""
    named = list(_cfg.research.models) + [label for label, _model in GATEWAY.values() if label.casefold() not in {m.casefold() for m in _cfg.research.models}]
    return named + [m for m in (data or {}).get("models", []) if m.casefold() not in {n.casefold() for n in named}]


@app.get("/research")
def research_page(request: Request, ticker: str = "", isin: str = "", profile: str = ""):
    """The pack of one stock, built on read when IG's prices of today are stored; otherwise the Prepare button, which fetches them."""
    ctx = _research_ctx(ticker, isin, profile)
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["profiles"] = screening.list_profiles(conn)
                ctx["stored"] = _stored_packs(conn)
                ctx["to_link"] = len(order_links.proposals(conn)["rows"])
                if ticker.strip() or isin.strip():
                    plan = research.plan(conn, *_normalize(ticker, isin))
                    if plan["fresh"]:
                        ctx["pack"] = _pack(conn, ticker, isin, profile)
                    else:
                        ctx["prepare"] = plan
                        ctx["capture"] = instrument_state() if _running(instrument_proc) and instrument_job["id"] == plan["instrument_id"] else None
            finally:
                conn.close()
        except research.NoIgPrices as e:  # the prices are not usable although a run was made: say why
            ctx["no_ig"] = {"why": tr(e.args[0]), "isin": e.isin, "ticker": e.ticker, "name": e.name}
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    return templates.TemplateResponse(request, "research.html", ctx)


@app.post("/research/prepare")
async def research_prepare(request: Request):
    """The Prepare button: checks the stock against the latest captures (no contact), then builds the pack at once if IG's prices of
    today are stored, else starts the short IG run (a click of the owner, never a page load) and shows its progress."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    ticker, isin, profile = form.get("ticker", ""), form.get("isin", ""), form.get("profile", "")
    ctx = _research_ctx(ticker, isin, profile)
    try:
        conn = db.connect(migrate=False)
        try:
            ctx["profiles"] = screening.list_profiles(conn)
            ctx["stored"] = _stored_packs(conn)
            plan = research.plan(conn, *_normalize(ticker, isin))
        finally:
            conn.close()
        if plan["fresh"]:
            return RedirectResponse("/research?" + urlencode({"ticker": plan["row"]["ticker"], "profile": profile}), status_code=303)
        ctx["prepare"] = plan
        if _running(instrument_proc):
            if instrument_job["id"] != plan["instrument_id"]:
                raise ValueError(tr("Another capture of IG's prices is running: wait for it to finish."))
        elif _running(proc) or _running(sync_proc) or _running(catalog_proc):
            raise ValueError(tr("A sync or the exploration is running and uses the same browser profile: wait for it to finish."))
        else:
            _start_instrument(plan, profile)
        ctx["capture"] = instrument_state()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        ctx["error"] = str(e)
    return templates.TemplateResponse(request, "research.html", ctx)


@app.get("/research/capture/status")
def research_capture_status(request: Request):
    """The progress panel of the short IG run; when it succeeded the browser is sent to the page of the stock, which builds the pack."""
    c = instrument_state()
    if c and c["state"] == "done" and c["ok"]:
        return HTMLResponse("", headers={"HX-Redirect": "/research?" + urlencode({"ticker": instrument_job["ticker"], "profile": instrument_job["profile"]})})
    return templates.TemplateResponse(request, "_research_capture.html", {"c": c})


@app.post("/research/pack")
async def research_store(request: Request):
    """The Copy button (htmx): stores the pack it copied, if the data did not change since the page was built."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            pack = _pack(conn, form.get("ticker", ""), form.get("isin", ""), form.get("profile", ""))
            if pack["pack_id"] != form.get("pack_id"):
                raise ValueError(tr("The data changed since the page was opened: reload it and copy again."))
            research.store(conn, pack)
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        return HTMLResponse(f'<span class="tag bad" title="{html_escape(str(e))}">{tr("not stored")}</span> {html_escape(str(e))}')
    return _after_store(request, form, pack["pack_id"])


@app.get("/research/pack/{pack_id}")
def research_pack_page(request: Request, pack_id: str, error: str = "", copied: str = ""):
    """A stored pack with the box to paste the model's reply, and every reply received for it. `copied` is set by the Copy buttons."""
    data = None
    if db.DB_PATH.exists() and re.fullmatch(r"[0-9a-f]{16}", pack_id):  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = research_answer.view(conn, pack_id)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            error = error or str(e)
    if data and data["kind"] == "market_brief":  # a briefing has its own page, with the answers one at a time
        return RedirectResponse(f"/briefings/{pack_id}" + (f"?{urlencode({'error': error})}" if error else ""), status_code=303)
    return templates.TemplateResponse(request, "research_pack.html", {"page": "research", "data": data, "error": error or None, "copied": bool(copied),
                                                                       "model_names": _model_names(data), "llm": _llm_view(pack_id)})


@app.post("/research/answer")
async def research_answer_post(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    pack_id, error, answer_id, brief, accepted = form.get("pack_id", ""), "", None, False, False
    try:
        conn = db.connect(migrate=False)
        try:
            answer_id = research_answer.store_answer(conn, pack_id, form.get("text", ""), form.get("model_label", ""))
            row = research_answer.pack_row(conn, pack_id)
            brief = bool(row and row["contract"].startswith("market_brief/"))
            accepted = bool(conn.execute("SELECT valid FROM research_response WHERE answer_id = ?", (answer_id,)).fetchone()[0])
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    said = (tr("Answer accepted"), "ok") if accepted else (tr("Answer not accepted: the problems found are listed below it"), "bad")
    if brief and answer_id:  # a briefing shows one answer at a time: go to the one just pasted, not to the first
        return _flash(RedirectResponse(f"/briefings/{pack_id}?answer={answer_id}#answer-{answer_id}", status_code=303), *said)
    query = f"?{urlencode({'error': error})}" if error else ""
    done = RedirectResponse(f"/research/pack/{pack_id}{query}" + (f"#answer-{answer_id}" if answer_id else ""), status_code=303)
    return _flash(done, *said) if answer_id else done


@app.post("/research/answer/delete")
async def research_answer_delete(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    pack_id, error = form.get("pack_id", ""), ""
    try:
        conn = db.connect(migrate=False)
        try:
            research_answer.delete_answer(conn, int(form.get("answer_id", "0") or 0))
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    done = RedirectResponse(f"/research/pack/{pack_id}" + (f"?{urlencode({'error': error})}" if error else ""), status_code=303)
    return done if error else _flash(done, tr("Answer deleted"))


@app.post("/research/pack/delete")
async def research_pack_delete(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    back = "/research"
    try:
        conn = db.connect(migrate=False)
        try:
            row = research_answer.pack_row(conn, form.get("pack_id", ""))
            back = "/briefings" if row and row["contract"].startswith("market_brief/") else back
            research_answer.delete_pack(conn, form.get("pack_id", ""))
        finally:
            conn.close()
    except (RuntimeError, sqlite3.Error) as e:
        return RedirectResponse(f"/research/pack/{form.get('pack_id', '')}?{urlencode({'error': str(e)})}", status_code=303)
    return _flash(RedirectResponse(back, status_code=303), tr("Pack deleted"))


@app.post("/research/decision")
async def research_decision(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    pack_id, error = form.get("pack_id", ""), ""
    try:
        conn = db.connect(migrate=False)
        try:
            research_answer.record_decision(conn, int(form.get("answer_id", "0") or 0), form.get("choice", ""), form.get("note", ""), form.get("subject") or None)
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    query = f"?{urlencode({'error': error})}" if error else ""
    done = RedirectResponse(f"/research/pack/{pack_id}{query}#answer-{form.get('answer_id', '')}", status_code=303)
    return done if error else _flash(done, tr("Your decision is recorded"))


@app.get("/research/review")
def research_review_page(request: Request):
    """The pack of the portfolio review, built on read from the captures already stored (it contacts no one, so a page load may build it)."""
    ctx = {"page": "research", "pack": None, "error": None, "flags": review.FLAGS}
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["pack"] = review.build_review_pack(conn)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    else:
        ctx["error"] = tr("no snapshot of the account yet: run a Sync")
    return templates.TemplateResponse(request, "research_review.html", ctx)


@app.post("/research/review/pack")
async def research_review_store(request: Request):
    """The Copy button of the review (htmx): stores the pack it copied, if the data did not change since the page was built."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            pack = review.build_review_pack(conn)
            if pack["pack_id"] != form.get("pack_id"):
                raise ValueError(tr("The data changed since the page was opened: reload it and copy again."))
            research.store(conn, pack)
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        return HTMLResponse(f'<span class="tag bad" title="{html_escape(str(e))}">{tr("not stored")}</span> {html_escape(str(e))}')
    return _after_store(request, form, pack["pack_id"])


@app.get("/research/earnings")
def research_earnings_page(request: Request, isin: str = ""):
    """The pack that updates the latest advice on a stock after its results, built on read from what is already stored (it contacts no one)."""
    ctx = {"page": "research", "pack": None, "error": None, "isin": isin}
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["pack"] = after_earnings.build_pack(conn, isin)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    else:
        ctx["error"] = tr("no analysis of this stock yet: run a deep dive first")
    return templates.TemplateResponse(request, "research_earnings.html", ctx)


@app.post("/research/earnings/pack")
async def research_earnings_store(request: Request):
    """The Copy button of the update (htmx): stores the pack it copied, if the data did not change since the page was built."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            pack = after_earnings.build_pack(conn, form.get("isin", ""))
            if pack["pack_id"] != form.get("pack_id"):
                raise ValueError(tr("The data changed since the page was opened: reload it and copy again."))
            research.store(conn, pack)
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        return HTMLResponse(f'<span class="tag bad" title="{html_escape(str(e))}">{tr("not stored")}</span> {html_escape(str(e))}')
    return _after_store(request, form, pack["pack_id"])


@app.get("/research/triage")
def research_triage_page(request: Request, profile: str = screening.DEFAULT):
    """The pack of the triage of a screen, built on read from the captures already stored (it contacts no one)."""
    ctx = {"page": "research", "pack": None, "error": None, "profile": profile}
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["pack"] = triage.build_triage_pack(conn, profile)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    else:
        ctx["error"] = tr("no stock capture yet: capture one on the Screening page")
    return templates.TemplateResponse(request, "research_triage.html", ctx)


@app.post("/research/triage/pack")
async def research_triage_store(request: Request):
    """The Copy button of the triage (htmx): stores the pack it copied, if the data did not change since the page was built."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            pack = triage.build_triage_pack(conn, form.get("profile", screening.DEFAULT))
            if pack["pack_id"] != form.get("pack_id"):
                raise ValueError(tr("The data changed since the page was opened: reload it and copy again."))
            research.store(conn, pack)
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        return HTMLResponse(f'<span class="tag bad" title="{html_escape(str(e))}">{tr("not stored")}</span> {html_escape(str(e))}')
    return _after_store(request, form, pack["pack_id"])


@app.get("/results")
def results_page(request: Request):
    """The updates of the advice after the results, one line per stock, and the stocks that wait for one (derived on read, nothing is contacted)."""
    ctx = {"page": "results", "data": None, "error": None}
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["data"] = results.listing(conn)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    return templates.TemplateResponse(request, "results.html", ctx)


@app.get("/briefings")
def briefings_page(request: Request):
    """Every world briefing stored, the weekly ones marked, and the two buttons that prepare a new one (built on read, nothing is contacted)."""
    ctx = {"page": "briefings", "rows": [], "error": None, "week": None, "week_error": None}
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["rows"] = market_brief.listing(conn)
                try:
                    ctx["week"] = weekly.review(conn)
                except Exception as e:  # the figures of the week are a help: whatever breaks in them must not take the page down
                    ctx["week_error"] = str(e)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    return templates.TemplateResponse(request, "briefings.html", ctx)


@app.get("/briefings/new")
def briefing_new_page(request: Request, window: str = "daily"):
    """The pack of a new briefing, built on read from the data already stored (it contacts no one)."""
    ctx = {"page": "briefings", "pack": None, "error": None, "window": window}
    if db.DB_PATH.exists():
        try:
            conn = db.connect(migrate=False)
            try:
                ctx["pack"] = market_brief.build_brief_pack(conn, window)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            ctx["error"] = str(e)
    else:
        ctx["error"] = tr("no snapshot of the account yet: run a Sync")
    return templates.TemplateResponse(request, "briefing_new.html", ctx)


@app.post("/briefings/pack")
async def briefing_store(request: Request):
    """The Copy button of a briefing (htmx): stores the pack it copied, if the data did not change since the page was built."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    try:
        conn = db.connect(migrate=False)
        try:
            pack = market_brief.build_brief_pack(conn, form.get("window", ""))
            if pack["pack_id"] != form.get("pack_id"):
                raise ValueError(tr("The data changed since the page was opened: reload it and copy again."))
            research.store(conn, pack)
        finally:
            conn.close()
    except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
        return HTMLResponse(f'<span class="tag bad" title="{html_escape(str(e))}">{tr("not stored")}</span> {html_escape(str(e))}')
    return _after_store(request, form, pack["pack_id"], "/briefings")


@app.get("/briefings/{pack_id}")
def briefing_page(request: Request, pack_id: str, answer: int = 0, error: str = "", copied: str = ""):
    """One briefing: the box to paste a reply, and its valid answers one at a time (the first by default, arrows to the others)."""
    data = shown = None
    valid, invalid = [], []
    if db.DB_PATH.exists() and re.fullmatch(r"[0-9a-f]{16}", pack_id):
        try:
            conn = db.connect(migrate=False)
            try:
                data = research_answer.view(conn, pack_id)
            finally:
                conn.close()
        except (RuntimeError, ValueError, KeyError, sqlite3.Error) as e:
            error = error or str(e)
    if data and data["kind"] != "market_brief":
        return RedirectResponse(f"/research/pack/{pack_id}", status_code=303)
    if data:
        valid = [a for a in reversed(data["answers"]) if a["valid"]]  # the first received first
        invalid = [a for a in data["answers"] if not a["valid"]]
        shown = next((i for i, a in enumerate(valid) if a["answer_id"] == answer), 0) if valid else None
    return templates.TemplateResponse(request, "briefing_pack.html", {"page": "briefings", "data": data, "error": error or None, "valid": valid,
                                                                       "invalid": invalid, "shown": shown, "copied": bool(copied), "model_names": _model_names(data), "llm": _llm_view(pack_id)})


@app.post("/research/consensus/decision")
async def research_consensus_decision(request: Request):
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    pack_id, error = form.get("pack_id", ""), ""
    try:
        conn = db.connect(migrate=False)
        try:
            research_answer.record_consensus_decision(conn, pack_id, form.get("choice", ""), form.get("note", ""), form.get("subject") or None)
        finally:
            conn.close()
    except (RuntimeError, ValueError, sqlite3.Error) as e:
        error = str(e)
    query = f"?{urlencode({'error': error})}" if error else ""
    done = RedirectResponse(f"/research/pack/{pack_id}{query}#consensus", status_code=303)
    return done if error else _flash(done, tr("Your decision is recorded"))


@app.get("/follow")
def follow_page(request: Request):
    data = error = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                data = follow.follow_view(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error) as e:
            error = str(e)
    return templates.TemplateResponse(request, "follow.html", {"page": "follow", "data": data, "error": error})


@app.post("/screening/capture")
def screening_capture(request: Request):
    """The real run: one request to TradingView, stored as a new capture. Only a click starts it."""
    try:
        conn = db.connect(migrate=False)
        try:
            screener.capture(conn)
        finally:
            conn.close()
    except (ValueError, OSError, RuntimeError, KeyError, sqlite3.Error) as e:
        return templates.TemplateResponse(request, "screening.html", _screening_view(error=tr("Capture failed: {e}", e=e)))
    return RedirectResponse("/screening", status_code=303)


def _credits_context() -> dict:
    if not db.DB_PATH.exists():
        return {"rows": [], "totals": None, "error": None}
    try:
        conn = db.connect(migrate=False)
        try:
            rows = db.credits(conn)
        finally:
            conn.close()
    except (RuntimeError, sqlite3.Error) as e:
        return {"rows": [], "totals": None, "error": str(e)}
    for r in rows:
        r["date"] = r["booking_at_utc"][:10]
    return {"rows": rows, "totals": db.credit_totals(rows), "error": None}


@app.get("/cash-flows")
def cash_flows(request: Request):
    ctx = {"page": "cash_flows", "credit_type": _cfg.ledger.credit_type, **_credits_context()}
    return templates.TemplateResponse(request, "cash_flows.html", ctx)


@app.post("/cash-flows/role")
def cash_flow_role(request: Request, reference_id: str, role: str):
    action_error = None
    try:
        conn = db.connect(migrate=False)
        try:
            db.set_role(conn, reference_id, role)
        finally:
            conn.close()
    except (ValueError, RuntimeError, sqlite3.Error) as e:
        action_error = str(e)
    page = templates.TemplateResponse(request, "_credits.html", {**_credits_context(), "action_error": action_error})
    return _toast(page, action_error, "bad") if action_error else _toast(page, tr("Classified as {role}", role=tr(role.capitalize())))


@app.post("/cash-flows/role-all")
async def cash_flow_role_all(request: Request):
    """Every credit that has no role yet becomes a deposit (the button asks for confirmation first); a role already chosen stays."""
    form = {k: v[-1] for k, v in parse_qs((await request.body()).decode(), keep_blank_values=True).items()}
    back = form.get("next") if form.get("next") in ("/", "/cash-flows") else "/cash-flows"
    try:
        conn = db.connect(migrate=False)
        try:
            n = db.set_roles_unclassified(conn, "deposit")
        finally:
            conn.close()
    except (ValueError, RuntimeError, sqlite3.Error) as e:
        return _flash(RedirectResponse(back, status_code=303), str(e), "bad")
    return _flash(RedirectResponse(back, status_code=303), tr("{n} credit(s) classified as deposits", n=n))


@app.post("/raw-data/import")
def import_captures(request: Request):
    try:
        conn = db.connect()
        try:
            result = db.import_captures(conn)
        finally:
            conn.close()
    except (RuntimeError, sqlite3.Error, OSError) as e:
        result = {"error": str(e)}
    return templates.TemplateResponse(request, "_import_result.html", {"r": result})


def _running(p: subprocess.Popen | None) -> bool:
    return p is not None and p.poll() is None


# The steps a run reports (collect.py, `report(...)`), in the order it goes through them, with what the owner reads. A run skips what it already has,
# so a step passed is "done or not needed". Login steps are not in the lists: they are sentences of their own.
SYNC_STEPS = [("portfolio", "Reading your portfolio"), ("full value history", "Reading the value history"), ("transactions", "Reading your transactions"),
              ("executed orders", "Reading your executed orders"), ("instrument", "Reading the pages of new instruments"),
              ("IG search", "Looking up the watchlist on IG"), ("benchmark chart", "Fetching the reference prices"), ("importing", "Saving what was read")]
INSTRUMENT_STEPS = [("instrument page", "Opening the page of the stock on IG"), ("daily bars", "Reading its daily prices"), ("importing", "Saving the prices")]
LOGIN_STEPS = {"starting": "Starting the browser", "opening the login page": "Opening IG's login page", "logging in": "Logging in to IG",
               "waiting for you to log in": "Waiting for you to log in, in the Edge window"}


def _op(step: str, order: list[tuple[str, str]], started: str | None) -> dict:
    """What the card of a run in progress shows: the steps, the sentence about the one that is on, when the run started (the page counts the time)
    and whether it waits for the owner (to log in to IG in the Edge window)."""
    rows = progress.steps([(name, tr(label)) for name, label in order], step)
    now = next((r for r in rows if r["state"] == "current"), None)
    if step in LOGIN_STEPS:
        headline = tr(LOGIN_STEPS[step])
    elif now:
        headline = now["label"] + (f" ({now['detail']})" if now["detail"] else "")
    else:
        headline = tr("Working…")
    return {"steps": rows, "headline": headline, "started": started, "waiting_for_you": step == "waiting for you to log in"}


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # missing, or caught while being replaced: the next poll reads it
        return None


def _sync_now() -> tuple[str, str | None]:
    """(the step, the start time) of the sync that is running; ("starting", None) until it has written its status."""
    s = _read_json(captures.SYNC_STATUS_FILE)
    return (s["step"], s["started_at_utc"]) if s and s.get("state") == "running" else ("starting", None)


def sync_view() -> dict:
    status = None
    if captures.SYNC_STATUS_FILE.exists():
        try:
            status = json.loads(captures.SYNC_STATUS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:  # caught while being replaced: the next poll reads it
            pass
    running = _running(sync_proc)
    died = sync_proc is not None and not running and sync_proc.returncode != 0 and (status is None or status["state"] == "running")
    log = ""
    if died and captures.SYNC_LOG_FILE.exists():
        log = _tail(captures.SYNC_LOG_FILE.read_text(encoding="utf-8", errors="replace"))
    last = age = None
    catalog = []
    if db.DB_PATH.exists():
        try:
            conn = db.connect(migrate=False)
            try:
                last = db.latest_snapshot_time(conn)
                catalog = ig_catalog.view(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error):
            pass
    if last:
        age = round((datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 3600, 1)
    # a stale "running" status without a live process (server restarted) is shown as unknown, not as running
    cat_running = _running(catalog_proc)
    cat_died = catalog_proc is not None and not cat_running and catalog_proc.returncode != 0
    cat_log = _tail(captures.CATALOG_LOG_FILE.read_text(encoding="utf-8", errors="replace")) if cat_died and captures.CATALOG_LOG_FILE.exists() else ""
    cat_done = catalog_proc is not None and not cat_running and not cat_died
    cat_flags = "\n".join(l for l in captures.CATALOG_LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if " ignored," in l) \
        if cat_done and captures.CATALOG_LOG_FILE.exists() else ""
    step, started = _sync_now()
    return {"running": running, "status": status, "died": died, "log": log, "last_snapshot_at": last, "age_hours": age, "op": _op(step, SYNC_STEPS, started) if running else None,
            "catalog_started": catalog_started,
            "stale": bool(status and status["state"] == "running" and sync_proc is None),
            "catalog": catalog, "catalog_running": cat_running, "catalog_died": cat_died, "catalog_log": cat_log,
            "catalog_done": cat_done, "catalog_flags": cat_flags}


def _screener_alert() -> str | None:
    """A followed screen needs a daily capture: say so when the last one is too old."""
    if not db.DB_PATH.exists():
        return None
    try:
        conn = db.connect(migrate=False)
        try:
            last = conn.execute("SELECT MAX(captured_at_utc) FROM screener_run WHERE universe = 'stock'").fetchone()[0] if screening.tracked(conn) else None
        finally:
            conn.close()
    except (RuntimeError, sqlite3.Error):
        return None
    hours = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 3600 if last else None
    return tr("No screener capture for {h} h.", h=round(hours)) if hours and hours > _cfg.schedule.alert_after_hours else None


def alert() -> str | None:
    """Banner text on every page: the last run did not succeed, or the last snapshot is too old. Nothing while a run is on."""
    v = sync_view()
    if v["running"]:
        return None
    s = v["status"]
    if s and s["state"] == "finished" and s["outcome"] != "success":
        tries = tr(" after {n} attempts", n=s["attempts"]) if s.get("attempts", 1) > 1 else ""
        return tr("Last sync: {outcome}{tries}. {message}", outcome=tr(s["outcome"]), tries=tries, message=_sync_text(s["message"]))
    if v["age_hours"] is not None and v["age_hours"] > _cfg.schedule.alert_after_hours:
        return tr("No snapshot for {h} h.", h=round(v["age_hours"]))
    return _screener_alert()


templates.set_global("alert", alert)


def activity() -> list[dict]:
    """The runs going on, for the menu: {key, label, headline, href, started}. Cheap on purpose (it is asked every few seconds from every page):
    it reads the process handles and the status files, never the database."""
    jobs = []
    if _running(sync_proc):
        step, started = _sync_now()
        jobs.append({"key": "sync", "label": tr("Sync"), "headline": _op(step, SYNC_STEPS, started)["headline"], "href": "/sync", "started": started})
    if _running(catalog_proc):
        jobs.append({"key": "catalog", "label": tr("IG catalogue"), "headline": tr("Reading IG's list of instruments"), "href": "/sync", "started": catalog_started})
    if _running(instrument_proc) and instrument_job:
        c = instrument_state() or {}
        op = c.get("op") or {}
        jobs.append({"key": "instrument", "label": tr("IG prices of {ticker}", ticker=instrument_job["ticker"]), "headline": op.get("headline", tr("Working…")),
                     "href": "/research?" + urlencode({"ticker": instrument_job["ticker"], "profile": instrument_job["profile"]}), "started": instrument_job["started"]})
    if _llm_running():
        runs = [r for r in llm_job["runs"] if r["state"] == "running"]
        jobs.append({"key": "llm", "label": tr("Answer from {model}", model=", ".join(r["label"] for r in llm_job["runs"])), "headline": _op(runs[0]["step"], LLM_STEPS, None)["headline"],
                     "href": f"{llm_job['page']}/{llm_job['pack_id']}", "started": llm_job["started"]})
    if eval_batch and not eval_batch["done"]:
        jobs.append({"key": "evaluation", "label": tr("Track record"), "headline": tr("Stock {n} of {total}", n=eval_batch["total"] - len(eval_batch["queue"]), total=eval_batch["total"]),
                     "href": "/track-record", "started": eval_batch["started"].isoformat()})
    if _running(proc):
        jobs.append({"key": "exploration", "label": tr("Exploration"), "headline": tr("Recording the pages you visit"), "href": "/raw-data", "started": None})
    return jobs


templates.set_global("activity_jobs", activity)


@app.get("/activity")
def activity_pill(request: Request):
    """The menu's list of runs in progress (htmx polls it from every page); the page compares two answers to say that a run has finished."""
    return templates.TemplateResponse(request, "_activity.html", {"jobs": activity()})


def _flash(response, message: str, kind: str = "ok"):
    """A message to show once on the next page (a form that redirects has no other way to say that it worked): a short-lived cookie that the page
    reads, shows as a toast and deletes. It holds the text only, nothing about the account."""
    response.set_cookie("flash", quote(json.dumps({"m": message, "k": kind})), max_age=60, path="/", samesite="lax")
    return response


def _toast(response, message: str, kind: str = "ok"):
    """The same for an htmx answer: the browser fires a `toast` event with this text."""
    response.headers["HX-Trigger"] = json.dumps({"toast": {"m": message, "k": kind}})
    return response


def _sync_panel(request: Request, note: str | None = None):
    return templates.TemplateResponse(request, "_sync_panel.html", {"v": sync_view(), "note": note})


@app.get("/sync")
def sync(request: Request):
    gaps = None
    if db.DB_PATH.exists():  # a page load never creates nor migrates the database
        try:
            conn = db.connect(migrate=False)
            try:
                gaps = history.snapshot_gaps(conn)
            finally:
                conn.close()
        except (RuntimeError, sqlite3.Error):
            gaps = None  # the gaps are a bonus of the page: without them it stays as it was
    return templates.TemplateResponse(request, "sync.html", {"page": "sync", "v": sync_view(), "note": None, "gaps": gaps})


@app.get("/sync/status")
def sync_status(request: Request):
    return _sync_panel(request)


@app.post("/sync/start")
def sync_start(request: Request):
    global sync_proc
    if _running(proc):  # same browser profile: two Edge instances cannot share it
        return _sync_panel(request, tr("The exploration is running and uses the same browser profile: stop it first."))
    if _running(instrument_proc):
        return _sync_panel(request, tr("A capture of IG's prices is running and uses the same browser profile: wait for it to finish."))
    if _running(catalog_proc):
        return _sync_panel(request, tr("The IG catalogue capture is running and uses the same browser profile: wait for it to finish."))
    if not _running(sync_proc):
        try:
            config.load()
        except (OSError, yaml.YAMLError, ValidationError) as e:
            return _sync_panel(request, tr("config.yaml is not usable: {why}", why=str(e).splitlines()[0]))
        captures.DATA_DIR.mkdir(exist_ok=True)
        log = captures.SYNC_LOG_FILE.open("w", encoding="utf-8")
        sync_proc = subprocess.Popen(
            [sys.executable, "-m", "investment_buddy.collect"],
            cwd=captures.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return _sync_panel(request)


@app.post("/sync/catalog")
def catalog_start(request: Request):
    """The IG catalogue capture (a few dozen requests, by hand only): a subprocess like the sync, on the same browser profile."""
    global catalog_proc, catalog_started
    if _running(proc) or _running(sync_proc) or _running(instrument_proc):
        return _sync_panel(request, tr("A sync or the exploration is running and uses the same browser profile: wait for it to finish."))
    if not _running(catalog_proc):
        catalog_started = datetime.now(timezone.utc).isoformat()
        captures.DATA_DIR.mkdir(exist_ok=True)
        log = captures.CATALOG_LOG_FILE.open("w", encoding="utf-8")
        catalog_proc = subprocess.Popen(
            [sys.executable, "-m", "investment_buddy.ig_catalog"],
            cwd=captures.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return _sync_panel(request)


@app.get("/glossary")
def glossary(request: Request):
    terms = {k: v for k, v in explain.entries(i18n.lang.get()).items() if k.startswith("term_")}
    return templates.TemplateResponse(request, "glossary.html", {"page": "glossary", "terms": terms})


@app.get("/raw-data")
def raw_data(request: Request):
    ctx = {"page": "raw_data", "days": captures.list_days(), "s": explore_state()}
    return templates.TemplateResponse(request, "raw_data.html", ctx)


@app.get("/explore/status")
def status(request: Request):
    return _panel(request)


@app.post("/explore/start")
def start(request: Request):
    global proc
    if _running(sync_proc) or _running(catalog_proc) or _running(instrument_proc):
        return _panel(request, tr("A sync is running and uses the same browser profile: wait for it to finish."))
    if proc is None or proc.poll() is not None:
        captures.DATA_DIR.mkdir(exist_ok=True)
        captures.STOP_FILE.unlink(missing_ok=True)
        log = captures.LOG_FILE.open("w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-m", "investment_buddy.explore"],
            cwd=captures.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return _panel(request)


@app.post("/explore/stop")
def stop(request: Request):
    if proc is not None and proc.poll() is None:
        captures.DATA_DIR.mkdir(exist_ok=True)
        captures.STOP_FILE.touch()
    return _panel(request)


@app.get("/raw-data/list")
def raw_list(request: Request, day: str = "", host: str = "", status: str = "", page: int = 0):
    rows = []
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        rows = [
            e
            for e in reversed(captures.read_index(day))
            if host.lower() in e["host"].lower() and (not status or str(e["status"]) == status.strip())
        ]
    size = _cfg.web.page_size
    pages = max(1, -(-len(rows) // size))
    page = min(max(page, 0), pages - 1)
    return templates.TemplateResponse(request, "_capture_list.html", {"rows": rows[page * size:(page + 1) * size], "day": day, "page": page,
                                                                       "pages": pages, "total": len(rows), "first": page * size + 1, "last": min((page + 1) * size, len(rows))})


@app.get("/raw-data/item")
def raw_item(request: Request, day: str, file: str):
    ok = re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and re.fullmatch(r"[A-Za-z0-9._+-]+\.json", file)
    path = captures.SNAPSHOTS_DIR / day / file
    if not ok or not path.is_file():
        return templates.TemplateResponse(request, "_capture_detail.html", {"error": tr("Capture not found.")})
    text = path.read_text(encoding="utf-8")
    # Decimal keeps the full precision of numbers (exact quantities); shown as strings.
    pretty = json.dumps(json.loads(text, parse_float=Decimal), indent=2, default=str)
    shape = json.dumps(captures.structure(json.loads(text)), indent=2)
    entry = next((e for e in captures.read_index(day) if e["file"] == file), {})
    return templates.TemplateResponse(
        request, "_capture_detail.html", {"entry": entry, "pretty": pretty, "shape": shape, "file": file}
    )
