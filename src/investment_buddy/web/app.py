import json
import re
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from investment_buddy import captures

HERE = Path(__file__).parent
app = FastAPI()
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")

# shortcut: the handle lives in server memory, a server restart forgets a running exploration; upgrade with a pid file if needed.
proc: subprocess.Popen | None = None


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
    return {"state": "stopped" if code == 0 else "error", "count": count, "log": "\n".join(log.splitlines()[-15:])}


def _panel(request: Request):
    return templates.TemplateResponse(request, "_explore_panel.html", {"s": explore_state()})


@app.get("/")
def index():
    return RedirectResponse("/portfolio")


@app.get("/portfolio")
def portfolio(request: Request):
    return templates.TemplateResponse(request, "portfolio.html", {"page": "portfolio"})


@app.get("/sync")
def sync(request: Request):
    return templates.TemplateResponse(request, "sync.html", {"page": "sync"})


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
def raw_list(request: Request, day: str = "", host: str = "", status: str = ""):
    rows = []
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        rows = [
            e
            for e in reversed(captures.read_index(day))
            if host.lower() in e["host"].lower() and (not status or str(e["status"]) == status.strip())
        ]
    return templates.TemplateResponse(request, "_capture_list.html", {"rows": rows, "day": day})


@app.get("/raw-data/item")
def raw_item(request: Request, day: str, file: str):
    ok = re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and re.fullmatch(r"[A-Za-z0-9._+-]+\.json", file)
    path = captures.SNAPSHOTS_DIR / day / file
    if not ok or not path.is_file():
        return templates.TemplateResponse(request, "_capture_detail.html", {"error": "Capture not found."})
    text = path.read_text(encoding="utf-8")
    # Decimal keeps the full precision of numbers (exact quantities); shown as strings.
    pretty = json.dumps(json.loads(text, parse_float=Decimal), indent=2, default=str)
    shape = json.dumps(captures.structure(json.loads(text)), indent=2)
    entry = next((e for e in captures.read_index(day) if e["file"] == file), {})
    return templates.TemplateResponse(
        request, "_capture_detail.html", {"entry": entry, "pretty": pretty, "shape": shape, "file": file}
    )
