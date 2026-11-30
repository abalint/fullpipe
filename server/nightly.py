"""The night run's clock, inside the sync server.

`/nightly` (skills/nightly) is one headless Claude Code run started by
tools/nightly.sh. This module is what starts that script: a thread in the
server that launches it once a day at `nightly.at` (config; default 22:00,
America/Denver), so a running server is all the night needs — no separate
launchd job.

  - The script is started detached (its own session): restarting the server
    mid-run does not kill the night.
  - One run per slot (a slot = one day's `at`): a slot is done once any run
    has started at or after it — whether the clock, the phone or a
    hand-run script started it (the script's launcher.log says when). The
    script's own lock stops two at once.
  - A slot missed (Mac asleep, server down) is caught up when the clock is
    next looked at, up to `nightly.catch_up_hours` (default 8) late — past
    midnight too; after that it is skipped and the next slot does the work.

config.json:  "nightly": {"enabled": true, "at": "22:00", "catch_up_hours": 8}
"""

import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Denver")   # tools/nightly.sh names the day in this zone
REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "tools" / "nightly.sh"


def settings(cfg):
    s = cfg.get("nightly") or {}
    hh, mm = (int(x) for x in str(s.get("at", "22:00")).split(":"))
    return {"enabled": bool(s.get("enabled", True)), "hour": hh, "minute": mm,
            "catch_up_hours": float(s.get("catch_up_hours", 8))}


def out_dir(cfg):
    return Path(cfg["work_dir"]).expanduser() / "nightly"


def now():
    return datetime.now(TZ)


def last_start(cfg):
    """When the last run started: the later of the clock's own mark and the
    script's last `start` line in launcher.log (machine-local time, taken as
    TZ). None when there has never been one."""
    seen = []
    for name, pick in ((".clock", lambda t: t.strip()),
                       ("launcher.log", lambda t: next(
                           (l.split()[0] for l in reversed(t.splitlines())
                            if " start " in l), ""))):
        try:
            stamp = pick((out_dir(cfg) / name).read_text(errors="replace"))
            if stamp:
                seen.append(datetime.fromisoformat(stamp).replace(tzinfo=TZ))
        except (OSError, ValueError):
            pass
    return max(seen) if seen else None


def slot_of(at, s):
    """The latest slot at or before `at`."""
    slot = at.replace(hour=s["hour"], minute=s["minute"], second=0, microsecond=0)
    return slot if slot <= at else slot - timedelta(days=1)


def running(cfg):
    return (out_dir(cfg) / ".running").is_dir()


def due(at, s, last):
    """Should the run start at time `at`? Inside the latest slot's catch-up
    window, with no run started since that slot (`last`: last_start)."""
    slot = slot_of(at, s)
    return (at <= slot + timedelta(hours=s["catch_up_hours"])
            and (last is None or last < slot))


def next_slot(at, s):
    slot = at.replace(hour=s["hour"], minute=s["minute"], second=0, microsecond=0)
    return slot if slot > at else slot + timedelta(days=1)


def launch(cfg, popen=subprocess.Popen):
    """Start tools/nightly.sh detached. Returns False when a run is going."""
    if running(cfg):
        return False
    d = out_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    (d / ".clock").write_text(now().replace(tzinfo=None).isoformat(timespec="seconds"))
    # a server that was itself started from a Claude Code session must not
    # hand that session's identity to the night's own run
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDECODE", "CLAUDE_CODE_"))}
    with open(d / "launchd.out", "ab") as out, open(d / "launchd.err", "ab") as err:
        popen(["/bin/zsh", str(SCRIPT)], cwd=str(REPO), env=env,
              stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
    return True


def status(cfg):
    s = settings(cfg)
    at = now()
    last = None
    log = out_dir(cfg) / "launcher.log"
    if log.exists():
        lines = log.read_text(errors="replace").strip().splitlines()
        last = lines[-1] if lines else None
    return {"enabled": s["enabled"], "at": f"{s['hour']:02d}:{s['minute']:02d}",
            "running": running(cfg), "due": s["enabled"] and due(at, s, last_start(cfg)),
            "next": next_slot(at, s).isoformat(timespec="minutes") if s["enabled"] else None,
            "last": last}


def loop(cfg, stop=None, tick=60):
    """The clock: look once a minute (a sleeping Mac simply looks late)."""
    stop = stop or threading.Event()
    s = settings(cfg)
    while not stop.is_set():
        try:
            at = now()
            if due(at, s, last_start(cfg)) and launch(cfg):
                print(f"nightly: started {at.isoformat(timespec='minutes')}", file=sys.stderr)
        except Exception as e:   # never let the clock die
            print(f"nightly clock: {str(e)[:200]}", file=sys.stderr)
        stop.wait(tick)
