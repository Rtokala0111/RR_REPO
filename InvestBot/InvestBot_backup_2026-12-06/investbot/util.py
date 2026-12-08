"""Shared helpers: paths, logging, JSON state, config, .env loading."""
from __future__ import annotations

import datetime as dt
import json
import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state"
CACHE = ROOT / "cache"
REPORTS = ROOT / "reports"
LOGS = ROOT / "logs"
for _p in (STATE, CACHE, REPORTS, LOGS):
    _p.mkdir(exist_ok=True)

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
KILL_FILE = ROOT / "STOP"   # create a file named STOP in the app folder to halt all trading instantly


def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def log(msg: str):
    line = f"{now_ist():%Y-%m-%d %H:%M:%S} {msg}"
    # A console that cannot show ≈ or ₹ (scheduled task, pipe, pythonw) must never stop trading logic.
    try:
        print(line, flush=True)
    except (UnicodeEncodeError, AttributeError, OSError, ValueError):
        try:
            print(line.encode("ascii", "replace").decode("ascii"), flush=True)
        except Exception:
            pass
    with open(LOGS / f"{now_ist():%Y-%m-%d}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_json(path: Path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def load_config(path: Path | None = None) -> dict:
    with open(path or ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def load_env():
    """Minimal .env loader (KEY=VALUE lines) so no extra package is needed."""
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def inr(x) -> str:
    try:
        x = float(x)
    except Exception:
        return "-"
    neg = x < 0
    s = f"{abs(x):,.0f}"
    # Indian grouping: 12,34,567
    whole = s.replace(",", "")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-₹" if neg else "₹") + s
