"""InvestBot — AI-assisted trading & mutual fund advisor for ICICI Direct (Breeze API).

Easiest: double-click START_INVESTBOT.bat  (opens the dashboard in your browser)

Commands:
  python main.py doctor      health check: what works, what to fix
  python main.py sync        read your statements from Gmail and rebuild your portfolio
  python main.py daily       sync + analyse + AI council + report (no trading)
  python main.py setup       budget + risk questionnaire (run once, re-run when income changes)
  python main.py login       daily ICICI login (SEBI requires daily 2FA) and arm the bot for today
  python main.py run         trade through the market day, then build + email the daily report
  python main.py scan        analysis only: signals, MF survey, news, report — places NO orders
  python main.py mf          mutual fund survey + review of your holdings (state/mf_holdings.csv)
  python main.py backtest    test the stock strategy on ~5 years of history
  python main.py status      show positions, P&L and risk state
  python main.py stop        emergency stop (bot exits intraday/F&O and places no new orders)
  python main.py resume      remove the emergency stop
  python main.py wealth      net worth + portfolio review + opportunities scan
  python main.py morning     full daily check + WhatsApp summary (what the scheduled task runs)
  python main.py notify      send the WhatsApp summary now
  python main.py schedule    register the Windows task: morning run at 08:45 and evening at 18:30 every day
  python main.py unschedule  remove that task
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.parse
import webbrowser

from investbot.util import KILL_FILE, STATE, inr, load_config, load_env, load_json, log, now_ist, save_json


def get_broker(cfg, need_live_ok=True):
    from investbot.broker import BreezeBroker, PaperBroker
    load_env()
    key, secret = os.environ.get("BREEZE_API_KEY"), os.environ.get("BREEZE_API_SECRET")
    sess = load_json(STATE / "session.json", {})
    have_breeze = bool(key and secret and not key.startswith("your"))
    if not have_breeze or sess.get("date") != f"{now_ist():%Y-%m-%d}":
        if cfg["mode"]["trading_mode"] == "live" and need_live_ok:
            sys.exit("Live mode needs ICICI Breeze keys in .env and today's login (python main.py login).")
        from investbot.market import YahooData
        print("No broker session: using Yahoo Finance prices + paper trading.")
        return PaperBroker(YahooData(), cfg["mode"]["paper_starting_cash"]), False
    breeze = BreezeBroker(key, secret, sess["token"])
    live = cfg["mode"]["trading_mode"] == "live"
    if live and need_live_ok and not sess.get("armed_live"):
        sys.exit("Live mode is not armed today. Run login again and type LIVE when asked.")
    if live:
        return breeze, True
    return PaperBroker(breeze, cfg["mode"]["paper_starting_cash"]), False


def cmd_login(cfg):
    load_env()
    key = os.environ.get("BREEZE_API_KEY")
    if not key:
        sys.exit("Add BREEZE_API_KEY to .env first.")
    url = "https://api.icicidirect.com/apiuser/login?api_key=" + urllib.parse.quote_plus(key)
    print("Opening ICICI Direct login. After logging in, copy the value after 'apisession=' from the browser address bar.")
    webbrowser.open(url)
    print(url)
    tok = input("Paste API session token: ").strip()
    armed = False
    if cfg["mode"]["trading_mode"] == "live":
        print("\nLIVE MODE: the bot will place REAL orders today within your risk limits:")
        r = cfg["risk"]
        print(f"  max loss/trade {r['risk_per_trade_pct']}% | max daily loss {r['max_daily_loss_pct']}% | "
              f"F&O {'ON' if cfg['mode']['enable_fno'] else 'OFF'} | intraday {'ON' if cfg['mode']['enable_intraday'] else 'OFF'}")
        armed = input("Type LIVE to arm live trading for today (anything else = analysis only): ").strip() == "LIVE"
    save_json(STATE / "session.json", {"date": f"{now_ist():%Y-%m-%d}", "token": tok, "armed_live": armed})
    print("Session saved." + (" Live trading ARMED for today." if armed else ""))


def gather_extras(cfg, symbols):
    from investbot.mutual_funds import review_holdings, survey
    from investbot.news import fetch_headlines, score_sentiment
    news = mood = ranked = review = None
    try:
        news = fetch_headlines(cfg["news"]["feeds"]); mood = score_sentiment(news, symbols)
    except Exception as e:
        log(f"news: {e}")
    try:
        ranked = survey(cfg); review = review_holdings(cfg, ranked)
    except Exception as e:
        log(f"MF survey: {e}")
    return news, mood, ranked, review


def make_report(cfg, summary, news, mood, ranked, review):
    from investbot.news import ai_commentary
    from investbot.planner import load_plan
    from investbot.report import build_report, save_and_email
    plan = load_plan()
    ctx = {"regime": summary["regime"] if summary else None, "day_pnl": summary["day_pnl"] if summary else None,
           "top_signals": [{k: s.get(k) for k in ("symbol", "action", "score", "reasons")} for s in (summary or {}).get("signals", [])[:10]],
           "events": (summary or {}).get("events", [])[-20:], "news": [n["title"] for n in (news or [])[:25]], "mood": mood,
           "mf_advice": [{k: r.get(k) for k in ("name", "advice", "why")} for r in (review or [])]}
    note = ai_commentary(cfg, ctx)
    path = save_and_email(cfg, build_report(summary, ranked, review, plan, news, mood, note))
    print(f"\nReport: {path}")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["dashboard", "doctor", "sync", "daily", "setup", "login", "run", "scan", "mf", "backtest", "status", "stop", "resume",
                                        "wealth", "morning", "notify", "schedule", "unschedule"])
    ap.add_argument("--poll", type=int, default=60, help="seconds between checks during the day")
    a = ap.parse_args()
    cfg = load_config()

    load_env()
    if a.command == "dashboard":
        import app
        app.main(); return
    if a.command == "doctor":
        from investbot.health import check
        for x in check(cfg):
            print(("  OK  " if x["ok"] else " FIX  " if x["level"] == "must" else "  --  ") + x["item"])
            if x["fix"]:
                print("        " + x["fix"])
        return
    if a.command == "sync":
        from investbot.portfolio import sync_portfolio
        pf = sync_portfolio()
        for h in pf["holdings"]:
            print(f"  {h['name'][:34]:34} {h['qty']:>10g}  {inr(h['value']):>12}")
        print(f"Total {inr(pf['total_value'])}  from " + ", ".join(x["source"] for x in pf["sources"]))
        for p in pf["problems"]:
            print("  ! " + p)
        return
    if a.command in ("wealth", "morning", "notify"):
        import app
        getattr(app, f"job_{a.command}")(lambda m: print("..", m))
        return
    if a.command in ("schedule", "unschedule"):
        import subprocess
        from pathlib import Path
        root = Path(__file__).resolve().parent
        py = root / ".venv" / "Scripts" / "pythonw.exe"
        py = py if py.exists() else Path(sys.executable)
        for name, at in (("ArthaVriddhi Morning", "08:45"), ("ArthaVriddhi Evening", "18:30")):
            if a.command == "unschedule":
                subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"]); continue
            r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", at, "/TN", name,
                                "/TR", f'"{py}" "{root / "main.py"}" morning'], capture_output=True, text=True)
            print(name, at, "OK" if r.returncode == 0 else r.stderr.strip())
        return
    if a.command == "daily":
        from investbot.advisor import daily
        r = daily(cfg, progress=lambda m: print("..", m))
        print("Report:", r.get("report"))
        return
    if a.command == "setup":
        from investbot.planner import ask_budget
        ask_budget()
    elif a.command == "login":
        cmd_login(cfg)
    elif a.command == "stop":
        KILL_FILE.write_text(f"stopped {now_ist()}"); print("EMERGENCY STOP set. Running bot will exit intraday/F&O and stop opening trades.")
    elif a.command == "resume":
        KILL_FILE.unlink(missing_ok=True); print("Emergency stop removed.")
    elif a.command in ("run", "scan"):
        from investbot.engine import Engine
        from investbot.planner import load_plan
        broker, live = get_broker(cfg, need_live_ok=(a.command == "run"))
        if a.command == "scan" or (cfg["mode"]["trading_mode"] == "live" and not live):
            from investbot.broker import PaperBroker
            broker = broker if isinstance(broker, PaperBroker) else PaperBroker(broker, cfg["mode"]["paper_starting_cash"])
        eng = Engine(cfg, broker, load_plan(), live and a.command == "run")
        if a.command == "scan":
            eng.load_daily(); summary = eng.summary()
        else:
            if now_ist().weekday() >= 5:
                print("Weekend — market closed. Running analysis only."); eng.load_daily(); summary = eng.summary()
            else:
                summary = eng.run_day(poll_sec=a.poll)
        extras = gather_extras(cfg, cfg["watchlist"]["delivery"])
        make_report(cfg, summary, *extras)
    elif a.command == "mf":
        news, mood, ranked, review = gather_extras(cfg, [])
        for r in review or []:
            print(f"{r['advice']:12} {r.get('name')}: {'; '.join(r['why'])}")
        make_report(cfg, None, news, mood, ranked, review)
    elif a.command == "backtest":
        from investbot.backtest import backtest
        broker, _ = get_broker(cfg, need_live_ok=False)
        syms = cfg["watchlist"]["delivery"]
        data = {s: broker.candles(s, "1day", 365 * 5) for s in syms}
        data = {k: v for k, v in data.items() if len(v) > 260}
        nifty = broker.candles(cfg["watchlist"]["index_code"], "1day", 365 * 5)
        r = cfg["risk"]
        res = backtest(data, nifty, cfg["mode"]["paper_starting_cash"], r["risk_per_trade_pct"], r["max_position_pct"],
                       r["atr_stop_mult"], r["trail_atr_mult"], r["max_open_positions"])
        print(f"Strategy CAGR {res['cagr']:.1f}%  max drawdown {res['max_dd']:.1f}%  trades {res['trades']}  win {res['win_rate']:.0f}%")
        print(f"Nifty    CAGR {res['nifty_cagr']:.1f}%  max drawdown {res['nifty_dd']:.1f}%")
        res["trade_list"].to_csv(STATE / "backtest_trades.csv", index=False)
    elif a.command == "status":
        meta = load_json(STATE / "positions_meta.json", {}); pnl = load_json(STATE / "pnl.json", {}); rs = load_json(STATE / "risk_state.json", {})
        print(f"Mode: {cfg['mode']['trading_mode']} | Realized P&L total: {inr(pnl.get('realized_total', 0))} | "
              f"Kill switch: {rs.get('killed')} {rs.get('kill_reason', '')} | STOP file: {KILL_FILE.exists()}")
        for k, m in meta.items():
            print(f"  {k:22} {m['kind']:9} qty {m['qty']:>6}  entry {m['entry']:.2f}  stop {m['stop']:.2f}")


if __name__ == "__main__":
    main()
