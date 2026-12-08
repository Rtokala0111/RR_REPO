"""InvestBot dashboard — open http://127.0.0.1:8777 (START_INVESTBOT.bat opens it for you).

Runs only on your own PC (bound to 127.0.0.1, not reachable from the internet or your network).
"""
from __future__ import annotations

import json
import os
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
        "report": job_report, "trade": job_trade}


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
    }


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


# ------------------------------------------------------------------ HTTP
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (json.dumps(body, default=str) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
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
        body = json.loads(self.rfile.read(n) or b"{}")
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
        except Exception as e:
            return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}"
    print(f"InvestBot dashboard running at {url}  (close this window to stop)")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
