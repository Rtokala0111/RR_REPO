"""Offline test: runs every module against a synthetic market (no internet, no broker).
   python tests/test_offline.py
"""
import datetime as dt
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from investbot import util  # noqa: E402

for d in (util.STATE,):            # clean state for a repeatable test
    shutil.rmtree(d, ignore_errors=True); d.mkdir()

from investbot.backtest import backtest  # noqa: E402
from investbot.broker import PaperBroker  # noqa: E402
from investbot.engine import Engine  # noqa: E402
from investbot.mutual_funds import fund_metrics, parse_amfi, rank_category  # noqa: E402
from investbot.news import score_sentiment  # noqa: E402
from investbot.planner import build_plan  # noqa: E402
from investbot.report import build_report  # noqa: E402
from investbot.risk import RiskManager  # noqa: E402


class Synthetic:
    def __init__(self, syms, seed=7):
        rng = np.random.default_rng(seed)
        idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=1300)
        self.daily, self.px = {}, {}
        for i, s in enumerate(syms):
            drift = rng.uniform(-0.0004, 0.0012)
            r = rng.normal(drift, 0.016, len(idx))
            c = 500 * np.exp(np.cumsum(r))
            o = c * (1 + rng.normal(0, .004, len(idx)))
            df = pd.DataFrame({"open": o, "high": np.maximum(o, c) * (1 + abs(rng.normal(0, .006, len(idx)))),
                               "low": np.minimum(o, c) * (1 - abs(rng.normal(0, .006, len(idx)))), "close": c,
                               "volume": rng.integers(1e5, 1e6, len(idx))}, index=idx)
            self.daily[s] = df
            self.px[s] = float(c[-1])
        # intraday: today's 5-min bars, first symbol breaks out
        t = pd.date_range(pd.Timestamp.today().normalize() + pd.Timedelta(hours=9, minutes=15), periods=12, freq="5min")
        self.intra = {}
        for i, s in enumerate(syms):
            base = self.px[s]
            path = base * (1 + np.r_[np.zeros(3), np.linspace(0, .012 if i == 0 else 0, 9)] + rng.normal(0, .0005, 12))
            vol = np.r_[np.full(11, 1e4), 5e4]
            self.intra[s] = pd.DataFrame({"open": path, "high": path * 1.001, "low": path * .999, "close": path, "volume": vol}, index=t)

    def ltp(self, s):
        return self.px[s]

    def sync_intraday(self):
        for s, df in self.intra.items():
            self.px[s] = float(df["close"].iloc[-1])

    def candles(self, s, interval="1day", days=400):
        return self.daily[s].tail(days) if interval == "1day" else self.intra[s]

    def option_quote(self, u, e, r, k):
        return 90.0


def main():
    cfg = util.load_config()
    syms = cfg["watchlist"]["delivery"][:12] + ["TATAMOTORS"]
    data = Synthetic(syms + ["NIFTY"])
    cfg["watchlist"]["delivery"] = syms[:12]
    cfg["watchlist"]["intraday"] = [syms[0]]
    plan = build_plan({"age": 42, "monthly_income": 300000, "monthly_expenses": 120000, "monthly_emi": 40000,
                       "emergency_fund": 600000, "lump_sum": 1500000, "horizon_years": 10, "drop_reaction": 2,
                       "experience": 2, "has_insurance": 1})
    print("PLAN:", plan["profile"], "monthly invest", plan["monthly_invest"], "trading capital", plan["trading_capital"])
    assert plan["monthly_invest"] > 0 and sum(b["pct"] for b in plan["buckets"].values()) == 100

    broker = PaperBroker(data, cfg["mode"]["paper_starting_cash"])
    eng = Engine(cfg, broker, plan, live=False)
    eng.load_daily()
    print("REGIME:", eng.regime["regime"], eng.regime["risk_scale"])
    eng.new_delivery_entries()
    data.sync_intraday()
    eng.intraday_tick(dt.time(10, 0))
    n_open = len(eng.meta)
    print("Opened positions:", {k: (m["kind"], m["qty"], round(m["entry"], 2), round(m["stop"], 2)) for k, m in eng.meta.items()})

    # every position must respect the risk caps
    for k, m in eng.meta.items():
        risk_amt = (m["entry"] - m["stop"]) * abs(m["qty"])
        assert risk_amt <= eng.capital * cfg["risk"]["risk_per_trade_pct"] / 100 * 1.02, (k, risk_amt)
        assert m["entry"] * abs(m["qty"]) <= eng.capital * cfg["risk"]["max_position_pct"] / 100 * 1.01

    # crash a held stock below its stop -> bot must sell it
    if eng.meta:
        k = next(k for k, m in eng.meta.items() if m["kind"] == "delivery") if any(m["kind"] == "delivery" for m in eng.meta.values()) else None
        if k:
            data.px[k] = eng.meta[k]["stop"] * 0.97
            eng.manage_delivery()
            assert k not in eng.meta, "stop-loss exit failed"
            print("Stop-loss exit OK for", k)

    for k, m in eng.meta.items():
        if m["kind"] == "intraday":
            assert m["stop"] < m["entry"] < m["target"], m
    # intraday square-off at 15:10
    eng.intraday_tick(dt.time(15, 11))
    assert not any(m["kind"] == "intraday" for m in eng.meta.values()), "square-off failed"
    print("Intraday square-off OK")

    # daily loss kill-switch
    rm = RiskManager(cfg, 100000)
    rm.update_equity(100000); rm.update_equity(97900)
    assert rm.halted()[0] and not rm.approve("buy", True, 0)[0] and rm.approve("sell", False, 0)[0]
    print("Kill switch OK: new buys blocked, exits allowed")
    util.save_json(util.STATE / "risk_state.json", {})  # reset

    # MF parsing + ranking
    amfi = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date

Open Ended Schemes(Equity Scheme - Flexi Cap Fund)

Some AMC
100001;X;Y;Alpha Flexi Cap Fund - Direct Plan - Growth;55.1;27-Nov-2026
100002;X;Y;Alpha Flexi Cap Fund - Direct Plan - IDCW;20.1;27-Nov-2026
100003;X;Y;Beta Flexi Cap Fund - Direct - Growth;80.2;27-Nov-2026
100004;X;Y;Gamma Flexi Cap Fund - Regular - Growth;70.2;27-Nov-2026
"""
    uni = parse_amfi(amfi, ["Flexi Cap Fund"], 40)
    assert [f["code"] for f in uni["Flexi Cap Fund"]] == [100001, 100003]
    rows = []
    for i, f in enumerate(uni["Flexi Cap Fund"]):
        s = data.daily[syms[i]]["close"]
        rows.append({**f, **fund_metrics(s, 6.5)})
    ranked = {"Flexi Cap Fund": rank_category(rows)}
    print("MF ranking:\n", ranked["Flexi Cap Fund"][["name", "r1", "r3", "score"]])

    mood = score_sentiment([{"title": "Sensex surges to record high", "link": "", "source": "x"},
                            {"title": "Metal stocks fall on tariff worries", "link": "", "source": "y"}])
    # backtest
    res = backtest({s: data.daily[s] for s in syms[:6]}, data.daily["NIFTY"], 500000)
    print(f"Backtest: CAGR {res['cagr']:.1f}% maxDD {res['max_dd']:.1f}% trades {res['trades']} win {res['win_rate']:.0f}% "
          f"| Nifty CAGR {res['nifty_cagr']:.1f}%")

    summary = eng.summary()
    html = build_report(summary, ranked, [{"code": 1, "name": "Alpha Flexi", "category": "Flexi Cap Fund", "value": 250000,
                                           "gain": 40000, "advice": "SWITCH", "why": ["test"],
                                           "target": {"name": "Beta Flexi", "code": 100003}}],
                        plan, [{"title": "Sensex surges", "link": "#", "source": "et", "sentiment": 1}], mood,
                        "• Test AI note", res)
    out = util.REPORTS / "TEST_report.html"
    out.write_text(html, encoding="utf-8")
    print("Report written:", out, len(html), "chars")
    print("\nALL OFFLINE TESTS PASSED")


if __name__ == "__main__":
    main()
