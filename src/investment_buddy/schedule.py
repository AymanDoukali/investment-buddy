"""Scheduled run: the Windows task starts it at each logon; it runs the collector, with a few retries on failure.

    python -m investment_buddy.schedule run       what the task does (also fine to run by hand)
    python -m investment_buddy.schedule install   create the Windows task (a real change: only when the owner asks)
    python -m investment_buddy.schedule status    show the task
    python -m investment_buddy.schedule remove    delete the task

The result goes to the sync status file, like a run started from the Sync page; the UI shows an alert when the final
outcome is not a success.
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from investment_buddy import config
from investment_buddy.captures import DATA_DIR, ROOT, SYNC_LOG_FILE, SYNC_STATUS_FILE

_cfg = config.get()
_S = _cfg.schedule
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _read_status() -> dict | None:
    try:
        return json.loads(SYNC_STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _attempt(log) -> str:
    """One run of the collector in a subprocess; returns its outcome (`error` if it died without writing one)."""
    started = datetime.now(timezone.utc).isoformat()
    cmd = [sys.executable, "-m", "investment_buddy.collect"]
    subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=_NO_WINDOW)
    status = _read_status()
    # a status older than this attempt, or still "running", means the collector died before it could report
    if status and status.get("state") == "finished" and status.get("started_at_utc", "") >= started:
        return status["outcome"]
    return "error"


def _stamp(outcome: str, attempts: int) -> None:
    """Adds the attempt count to the final status; also repairs a status left "running" by a dead collector."""
    status = _read_status() or {}
    now = datetime.now(timezone.utc).isoformat()
    if status.get("state") != "finished":
        status.update(state="finished", step="done", outcome=outcome, finished_at_utc=now,
                      message="The collector stopped before reporting a result (see data/sync.log).")
        status.setdefault("started_at_utc", now)
    status.update(attempts=attempts, scheduled=True)
    DATA_DIR.mkdir(exist_ok=True)
    SYNC_STATUS_FILE.write_text(json.dumps(status, indent=1), encoding="utf-8")


def _screener_step() -> None:
    """The daily TradingView capture and the evaluation of the followed screens: independent of the IG sync (a failed
    sync does not stop it, nor the other way round). Once per local day; the heavy imports stay out of the other commands."""
    from investment_buddy import db, screener

    with SYNC_LOG_FILE.open("a", encoding="utf-8") as log:
        try:
            conn = db.connect()
            try:
                log.write(f"screener: {screener.daily(conn)}\n")
            finally:
                conn.close()
        except Exception as e:  # shortcut: any failure is logged and shown as an age alert by the UI; narrow it if one needs a retry
            log.write(f"screener failed: {type(e).__name__}: {e}\n")


def run() -> str:
    DATA_DIR.mkdir(exist_ok=True)
    attempts = 0
    with SYNC_LOG_FILE.open("w", encoding="utf-8") as log:
        while True:
            attempts += 1
            outcome = _attempt(log)
            if outcome not in _S.retry_outcomes or attempts > _S.retries:
                break
            time.sleep(_S.retry_pause_seconds)
    _screener_step()
    _stamp(outcome, attempts)
    return outcome


def _quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"  # PowerShell single-quoted string


def _powershell(script: str) -> int:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script]).returncode


def install() -> int:
    exe = Path(sys.executable).with_name("pythonw.exe")  # no console window
    exe = exe if exe.exists() else Path(sys.executable)
    # Current user, interactive session only (no Windows password stored); runs on battery; one hour at most.
    return _powershell(f"""
$action = New-ScheduledTaskAction -Execute {_quote(exe)} -Argument '-m investment_buddy.schedule run' -WorkingDirectory {_quote(ROOT)}
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\\$env:USERNAME"
$trigger.Delay = 'PT{_S.startup_delay_minutes}M'
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName {_quote(_S.task_name)} -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Output 'Task created.'""")


def status() -> int:
    return _powershell(f"Get-ScheduledTask -TaskName {_quote(_S.task_name)} | Get-ScheduledTaskInfo | "
                       "Format-List LastRunTime, LastTaskResult, NextRunTime")


def remove() -> int:
    return _powershell(f"Unregister-ScheduledTask -TaskName {_quote(_S.task_name)} -Confirm:$false; Write-Output 'Task removed.'")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["run", "install", "status", "remove"])
    command = parser.parse_args().command
    if command == "run":
        run()  # nothing printed: under pythonw there is no console
    else:
        sys.exit({"install": install, "status": status, "remove": remove}[command]())


if __name__ == "__main__":
    main()
