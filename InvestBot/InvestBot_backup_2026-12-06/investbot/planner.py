"""Budget questionnaire, risk profile and allocation of your budget across buckets.

Rules used (standard personal-finance practice, not a guarantee):
  1. Emergency fund (6 months of expenses) and insurance come before any trading.
  2. Invest only from monthly surplus; keep EMIs and expenses fully covered.
  3. Intraday and F&O capital is treated as money you can afford to lose entirely.
"""
from __future__ import annotations

from .util import STATE, inr, load_json, save_json

ALLOC = {   # % of investable money per bucket
    "conservative": {"MF equity (SIP)": 35, "Debt / liquid funds": 40, "Gold (ETF/SGB)": 10,
                     "Stocks - delivery": 15, "Stocks - intraday": 0, "F&O": 0},
    "moderate":     {"MF equity (SIP)": 45, "Debt / liquid funds": 20, "Gold (ETF/SGB)": 10,
                     "Stocks - delivery": 20, "Stocks - intraday": 5, "F&O": 0},
    "aggressive":   {"MF equity (SIP)": 40, "Debt / liquid funds": 10, "Gold (ETF/SGB)": 5,
                     "Stocks - delivery": 30, "Stocks - intraday": 10, "F&O": 5},
}

QUESTIONS = [
    ("age", "Your age", int),
    ("monthly_income", "Monthly take-home income (₹)", float),
    ("monthly_expenses", "Monthly household expenses (₹)", float),
    ("monthly_emi", "Monthly EMIs / loan payments (₹)", float),
    ("emergency_fund", "Money already kept as emergency fund (₹)", float),
    ("lump_sum", "Lump sum available to invest now (₹)", float),
    ("horizon_years", "Investment horizon in years", int),
    ("drop_reaction", "If your portfolio fell 20% in a month you would: 1=sell all  2=wait  3=buy more", int),
    ("experience", "Trading experience: 1=none  2=some  3=active trader 3+ years", int),
    ("has_insurance", "Do you have health + term insurance? 1=yes 0=no", int),
]


def ask_budget() -> dict:
    print("\n=== InvestBot budget & risk questionnaire ===\n")
    ans = {}
    for key, q, typ in QUESTIONS:
        while True:
            try:
                ans[key] = typ(input(f"{q}: ").replace(",", "").strip())
                break
            except ValueError:
                print("  please enter a number")
    plan = build_plan(ans)
    save_json(STATE / "budget.json", {"answers": ans, "plan": plan})
    print_plan(plan)
    return plan


def risk_profile(a: dict) -> str:
    pts = 0
    pts += 2 if a["age"] < 35 else 1 if a["age"] < 50 else 0
    pts += 2 if a["horizon_years"] >= 7 else 1 if a["horizon_years"] >= 3 else 0
    pts += {1: 0, 2: 1, 3: 2}.get(a["drop_reaction"], 1)
    pts += {1: 0, 2: 1, 3: 2}.get(a["experience"], 0)
    return "aggressive" if pts >= 7 else "moderate" if pts >= 4 else "conservative"


def build_plan(a: dict) -> dict:
    surplus = a["monthly_income"] - a["monthly_expenses"] - a["monthly_emi"]
    ef_target = 6 * (a["monthly_expenses"] + a["monthly_emi"])
    ef_gap = max(0.0, ef_target - a["emergency_fund"])
    profile = risk_profile(a)
    notes = []
    lump = a["lump_sum"]
    ef_from_lump = min(lump, ef_gap)
    lump -= ef_from_lump
    if ef_gap:
        notes.append(f"Emergency fund short by {inr(ef_gap)} — {inr(ef_from_lump)} of your lump sum goes to a liquid fund first.")
    if not a["has_insurance"]:
        notes.append("Buy health + term insurance before trading; it protects the whole plan.")
        if profile == "aggressive":
            profile = "moderate"
    monthly_invest = max(0.0, surplus * 0.7)          # keep 30% of surplus as buffer
    remaining_gap = ef_gap - ef_from_lump
    monthly_to_ef = min(monthly_invest * 0.5, remaining_gap / 6) if remaining_gap > 0 else 0
    monthly_invest -= monthly_to_ef
    if surplus <= 0:
        notes.append("Expenses + EMIs exceed income: no investing until the monthly budget is positive.")
    if a["experience"] == 1:
        notes.append("No trading experience: intraday and F&O buckets are set to zero; paper-trade first.")
    alloc = dict(ALLOC[profile])
    if a["experience"] == 1:
        alloc["Debt / liquid funds"] += alloc["Stocks - intraday"] + alloc["F&O"]
        alloc["Stocks - intraday"] = alloc["F&O"] = 0
    buckets = {k: {"pct": v, "lump": round(lump * v / 100), "monthly": round(monthly_invest * v / 100)}
               for k, v in alloc.items()}
    trading_capital = buckets["Stocks - delivery"]["lump"] + buckets["Stocks - intraday"]["lump"] + buckets["F&O"]["lump"]
    return {"profile": profile, "monthly_surplus": surplus, "monthly_invest": round(monthly_invest),
            "monthly_to_emergency": round(monthly_to_ef), "emergency_target": ef_target, "emergency_gap": ef_gap,
            "lump_investable": round(lump), "buckets": buckets, "trading_capital": round(trading_capital),
            "notes": notes}


def load_plan() -> dict | None:
    return (load_json(STATE / "budget.json", {}) or {}).get("plan")


def print_plan(p: dict):
    print(f"\nRisk profile: {p['profile'].upper()}")
    print(f"Monthly surplus {inr(p['monthly_surplus'])} -> invest {inr(p['monthly_invest'])}/month"
          + (f" (+ {inr(p['monthly_to_emergency'])}/month to emergency fund)" if p['monthly_to_emergency'] else ""))
    print(f"Lump sum to invest now: {inr(p['lump_investable'])}\n")
    print(f"{'Bucket':26}{'%':>5}{'Lump sum':>14}{'Monthly':>12}")
    for k, b in p["buckets"].items():
        print(f"{k:26}{b['pct']:>5}{inr(b['lump']):>14}{inr(b['monthly']):>12}")
    print(f"\nTrading capital the bot may use: {inr(p['trading_capital'])}")
    for n in p["notes"]:
        print(" * " + n)
