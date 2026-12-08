"""ArthaVriddhi (अर्थवृद्धि, "growth of wealth") — formerly InvestBot. Open http://127.0.0.1:8777.

By default it runs only on your own PC (bound to 127.0.0.1).
Phone / iPad access: set ACCESS_PIN (6+ digits) and REMOTE_ACCESS=1 in .env. The app then also listens on your
network/Tailscale address and every non-local request must log in with the PIN. Install Tailscale on the laptop
and phone to reach it securely from anywhere (no port opening on your router).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from investbot.util import KILL_FILE, REPORTS, STATE, load_config, load_env, load_json, log, now_ist, save_json

PORT = int(os.environ.get("INVESTBOT_PORT", "8777"))   # 8765 is used by Sytiq Accounts Desktop
UI = Path(__file__).with_name("ui.html")
JOB = {"name": None, "status": "idle", "step": "", "error": "", "finished": ""}
LOCK = threading.Lock()


def cfg():
    load_env()
    return load_config()


# ------------------------------------------------------------------ background jobs
def start_job(name, fn):
    with LOCK:
        if JOB["status"] == "running":
            return False
        JOB.update(name=name, status="running", step="starting", error="", finished="")

    def prog(m):
        JOB["step"] = m

    def run():
        try:
            fn(prog)
            JOB.update(status="done", step="finished")
        except Exception as e:
            JOB.update(status="error", error=str(e))
            log(f"job {name} failed: {traceback.format_exc()}")
        JOB["finished"] = f"{now_ist():%H:%M:%S}"

    threading.Thread(target=run, daemon=True).start()
    return True


def job_sync(p):
    from investbot.portfolio import sync_portfolio
    p("Reading your statements from Gmail")
    sync_portfolio()


def job_analyse(p):
    from investbot.advisor import analyse
    analyse(cfg(), progress=p)


def job_council(p):
    from investbot.advisor import run_council
    p("Asking Claude / ChatGPT / Gemini (1-2 minutes)")
    r = run_council(cfg())
    if not r.get("ok"):
        raise RuntimeError(r.get("error") or "No AI answered — check keys in .env")


def job_daily(p):
    from investbot.advisor import daily
    daily(cfg(), progress=p)
    job_wealth(p)


def job_wealth(p):
    """Net worth + review + opportunities (no Gmail/AI council needed)."""
    from investbot.networth import compute
    from investbot.opportunities import scan
    from investbot.review import review
    p("Updating net worth"); compute()
    p("Scanning gold, bonds, REITs, UAE, crypto"); scan(progress=p)
    p("Reviewing your portfolio"); review()


def job_morning(p):
    """What the daily scheduled task runs: full check, then a WhatsApp digest."""
    job_daily(p)
    from investbot.notify import daily_digest, send
    p("Sending WhatsApp summary"); send(daily_digest())


def job_notify(p):
    from investbot.notify import daily_digest, send
    r = send(daily_digest())
    if not r["ok"]:
        raise RuntimeError(r.get("error") or "not sent")


def job_report(p):
    from investbot.advisor import make_report
    p("Writing report"); make_report(cfg())


def job_trade(p):
    """Paper/live trading day using the same engine and hard risk limits."""
    from investbot.broker import PaperBroker
    from investbot.engine import Engine
    from investbot.market import YahooData
    from investbot.planner import load_plan
    c = cfg()
    live = c["mode"]["trading_mode"] == "live"
    sess = load_json(STATE / "session.json", {})
    if live:
        if not (sess.get("date") == f"{now_ist():%Y-%m-%d}" and sess.get("armed_live")):
            raise RuntimeError("Live mode needs today's ICICI login: run start_trading_day.bat")
        from investbot.broker import BreezeBroker
        import os
        broker = BreezeBroker(os.environ["BREEZE_API_KEY"], os.environ["BREEZE_API_SECRET"], sess["token"])
    else:
        broker = PaperBroker(YahooData(), c["mode"]["paper_starting_cash"])
        c["mode"]["enable_fno"] = False
    plan = load_plan()
    if not plan or plan.get("trading_capital", 0) <= 0:
        raise RuntimeError("Trading capital is 0 in your budget plan — set it on the Budget tab first.")
    p(f"{'LIVE' if live else 'Paper'} trading until 15:30 (checks every minute)")
    eng = Engine(c, broker, plan, live)
    summary = eng.run_day(poll_sec=60)
    save_json(STATE / "last_trade_summary.json", {k: v for k, v in summary.items() if k != "signals"})
    from investbot.advisor import make_report
    make_report(c, trade=summary)


JOBS = {"sync": job_sync, "analyse": job_analyse, "council": job_council, "daily": job_daily,
        "report": job_report, "trade": job_trade, "wealth": job_wealth, "morning": job_morning, "notify": job_notify}


# ------------------------------------------------------------------ state for the UI
def state():
    from investbot.ai_council import last_council
    from investbot.health import check
    c = cfg()
    an = load_json(STATE / "analysis.json", {})
    pf = an.get("portfolio") or load_json(STATE / "portfolio.json", {})
    pnl = load_json(STATE / "pnl.json", {"realized_total": 0, "history": []})
    return {
        "now": f"{now_ist():%a %d %b %Y, %H:%M}", "job": JOB, "health": check(c),
        "mode": c["mode"], "risk": c["risk"], "stopped": KILL_FILE.exists(),
        "portfolio": pf, "analysis": {k: an.get(k) for k in ("at", "regime", "signals", "mf_review", "mf_top", "mood", "data_source", "mf_error")},
        "news": (an.get("news") or [])[:15], "council": last_council(),
        "budget": load_json(STATE / "budget.json", {}),
        "positions": load_json(STATE / "positions_meta.json", {}), "pnl": pnl,
        "risk_state": load_json(STATE / "risk_state.json", {}),
        "trade_summary": load_json(STATE / "last_trade_summary.json", {}),
        "reports": sorted([f.name for f in REPORTS.glob("*.html")], reverse=True)[:15],
        "networth": _networth(), "review": load_json(STATE / "review.json", {}),
        "opps": load_json(STATE / "opportunities.json", {}), "chat": load_json(STATE / "chat.json", [])[-30:],
        "notify": {"channel": _channel(), "log": load_json(STATE / "notify_log.json", [])[-5:]},
        "remote": REMOTE,
    }


def _channel():
    from investbot.notify import channel
    return channel()


def _networth():
    from investbot.networth import CLASSES, load_assets
    nw = load_json(STATE / "networth.json", {})
    nw["assets"] = load_assets()
    nw["classes"] = {k: v[0] for k, v in CLASSES.items()}
    nw["history"] = load_json(STATE / "networth_history.json", [])[-365:]
    return nw


def save_budget(body):
    from investbot.planner import build_plan
    a = {k: (int if k in ("age", "horizon_years", "drop_reaction", "experience", "has_insurance") else float)(body[k])
         for k in ("age", "monthly_income", "monthly_expenses", "monthly_emi", "emergency_fund", "lump_sum",
                   "horizon_years", "drop_reaction", "experience", "has_insurance")}
    plan = build_plan(a)
    ov = float(body.get("trading_capital_override") or 0)
    if ov > 0:
        plan["trading_capital"] = round(ov)
        plan["notes"].append(f"Trading capital set manually to ₹{ov:,.0f} (your choice, overrides the plan).")
    save_json(STATE / "budget.json", {"answers": a, "plan": plan, "override": ov})
    return plan


# ------------------------------------------------------------------ remote access (PIN)
load_env()
REMOTE = os.environ.get("REMOTE_ACCESS", "0") == "1" and len(os.environ.get("ACCESS_PIN", "")) >= 6
_SECRET = secrets.token_hex(16)
_FAILS: dict[str, int] = {}


def _token():
    return hmac.new(_SECRET.encode(), os.environ.get("ACCESS_PIN", "").encode(), hashlib.sha256).hexdigest()


LOGIN = b"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1"><title>ArthaVriddhi</title>
<body style="font-family:system-ui;background:#151b2c;color:#fff;display:grid;place-items:center;height:100vh;margin:0">
<form method=post action=/login style="text-align:center"><h2>ArthaVriddhi</h2><input name=pin type=password inputmode=numeric
placeholder="PIN" style="font-size:20px;padding:10px;border-radius:8px;border:0;width:200px"><br><br>
<button style="font-size:16px;padding:10px 24px;border-radius:8px;border:0;background:#f59f00">Open</button></form>"""

MANIFEST = {"name": "ArthaVriddhi", "short_name": "ArthaVriddhi", "start_url": "/", "display": "standalone",
            "background_color": "#151b2c", "theme_color": "#151b2c",
            "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]}
ICON = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="96" fill="#151b2c"/>
<path d="M96 380 L208 268 L280 330 L416 170" stroke="#f59f00" stroke-width="44" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
<circle cx="416" cy="170" r="34" fill="#ffd43b"/></svg>"""
SW = b"""self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('fetch',e=>{});"""


# ------------------------------------------------------------------ HTTP
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _authed(self):
        if self._local():
            return True
        if not REMOTE:
            return False
        ck = self.headers.get("Cookie") or ""
        return f"av={_token()}" in ck

    def _public(self):
        return self.path in ("/manifest.webmanifest", "/icon.svg", "/sw.js", "/login")

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (json.dumps(body, default=str) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/manifest.webmanifest":
            return self._send(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
        if self.path == "/icon.svg":
            return self._send(200, ICON, "image/svg+xml")
        if self.path == "/sw.js":
            return self._send(200, SW, "text/javascript")
        if not self._authed():
            return self._send(200, LOGIN, "text/html")
        if self.path in ("/", "/index.html"):
            return self._send(200, UI.read_bytes(), "text/html")
        if self.path == "/api/state":
            try:
                return self._send(200, state())
            except Exception as e:
                return self._send(500, {"error": str(e)})
        if self.path.startswith("/reports/"):
            f = REPORTS / Path(self.path[9:]).name
            return self._send(200, f.read_bytes(), "text/html") if f.exists() else self._send(404, {"error": "no report"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) or b"{}"
        if self.path == "/login":
            ip = self.client_address[0]
            from urllib.parse import parse_qs
            pin = (parse_qs(raw.decode(errors="ignore")).get("pin") or [""])[0]
            if REMOTE and _FAILS.get(ip, 0) < 5 and hmac.compare_digest(pin, os.environ.get("ACCESS_PIN", "")):
                _FAILS.pop(ip, None)
                self.send_response(303)
                self.send_header("Set-Cookie", f"av={_token()}; HttpOnly; SameSite=Strict; Max-Age=2592000; Path=/")
                self.send_header("Location", "/"); self.end_headers(); return
            _FAILS[ip] = _FAILS.get(ip, 0) + 1
            log(f"remote login failed from {ip} ({_FAILS[ip]})")
            return self._send(403, b"Wrong PIN (5 tries max until restart).", "text/plain")
        if not self._authed():
            return self._send(403, {"error": "login required"})
        body = json.loads(raw)
        if self.headers.get("X-InvestBot") != "1":          # blocks other websites from posting to the local app
            return self._send(403, {"error": "forbidden"})
        p = self.path
        try:
            if p.startswith("/api/job/"):
                name = p.rsplit("/", 1)[1]
                if name not in JOBS:
                    return self._send(404, {"error": "unknown job"})
                return self._send(200, {"started": start_job(name, JOBS[name])})
            if p == "/api/budget":
                return self._send(200, {"plan": save_budget(body)})
            if p == "/api/stop":
                KILL_FILE.write_text(f"stopped from dashboard {now_ist()}"); return self._send(200, {"stopped": True})
            if p == "/api/resume":
                KILL_FILE.unlink(missing_ok=True); return self._send(200, {"stopped": False})
            if p == "/api/ask":
                from investbot.advisor import council_context
                from investbot.ai_council import ask_all
                q = (body.get("q") or "").strip()[:1500]
                ctx = council_context(load_json(STATE / "analysis.json", {}))
                ctx.pop("rule_signals", None)
                return self._send(200, {"answers": ask_all(cfg(), q, ctx)})
            if p == "/api/chat":
                from investbot.assistant import ask
                q = (body.get("q") or "").strip()[:3000]
                return self._send(200, ask(q, doctor=bool(body.get("doctor"))))
            if p == "/api/chat/clear":
                save_json(STATE / "chat.json", []); return self._send(200, {"ok": True})
            if p == "/api/diagnose":
                from investbot.assistant import diagnose
                return self._send(200, diagnose())
            if p == "/api/repair":
                from investbot.assistant import repair
                r = repair(body.get("id", ""))
                if r.get("job"):
                    start_job(r["job"], JOBS[r["job"]])
                return self._send(200, r)
            if p == "/api/asset":
                from investbot.networth import compute, save_asset
                save_asset(body); compute(reprice=False); return self._send(200, {"ok": True})
            if p == "/api/asset/delete":
                from investbot.networth import compute, delete_asset
                delete_asset(body["id"]); compute(reprice=False); return self._send(200, {"ok": True})
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


def main():
    srv = ThreadingHTTPServer(("0.0.0.0" if REMOTE else "127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}"
    print(f"ArthaVriddhi running at {url}  (close this window to stop)")
    if REMOTE:
        print("Remote access ON: open http://<this PC's Tailscale or Wi-Fi IP>:%d on your phone and enter your PIN." % PORT)
    if "--no-browser" not in __import__("sys").argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
