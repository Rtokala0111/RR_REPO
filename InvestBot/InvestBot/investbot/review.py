"""Portfolio review in the style of Policy Tracker: a list of findings, each with severity, why it matters
and the one action to take. Rules are transparent; the AI adviser can explain any finding in chat.
"""
from __future__ import annotations

import re

from .util import STATE, load_json, now_ist, save_json

# Facts read from your Gmail on 2026-12-06 (sender + subject only). The daily sync refreshes holdings;
# these cover things statements don't show (plan type, inactive accounts, dues).
GMAIL_FACTS = {
    "amcs": ["Quant MF (folio ..0861)", "ICICI Prudential MF (folio 45942075, Large & Mid Cap)",
             "Nippon India MF (folios ..9792, ..9803)", "Invesco India MF (folio ..0255: Flexi Cap + Small Cap)",
             "SBI MF (2 folios)", "HDFC MF", "Aditya Birla Sun Life MF", "Edelweiss MF (redeemed)"],
    "regular_plans": ["Invesco India Flexi Cap Fund - Regular Plan - Growth",
                      "Invesco India Small Cap Fund - Regular Plan - Growth"],
    "demat": ["HDFC Bank demat", "Aditya Birla Money (CDSL 1203760002696519, flagged INACTIVE)",
              "Geojit (outstanding DP AMC dues notice)"],
    "banks": ["HDFC", "ICICI", "SBI", "Kotak x2", "IDFC First", "IndusInd", "RBL", "PNB"],
    "other": ["NPS (Protean monthly statements)", "HDFC Bank FDs (renewal advices)"],
}

TARGET_BY_AGE = [  # (max_age, equity%, debt%, gold%, alternatives%)
    (35, 70, 15, 10, 5), (45, 60, 25, 10, 5), (55, 50, 35, 10, 5), (200, 35, 50, 10, 5)]


def _f(sev, area, title, why, action):
    return {"severity": sev, "area": area, "title": title, "why": why, "action": action}


def _score(F) -> int:
    """100 minus penalties; each area is capped at 20 so one topic (e.g. three allocation gaps) can't zero the score."""
    per_area: dict[str, int] = {}
    for f in F:
        per_area[f["area"]] = per_area.get(f["area"], 0) + {"high": 12, "medium": 6, "low": 2}[f["severity"]]
    return max(0, 100 - sum(min(20, v) for v in per_area.values()))


def review() -> dict:
    pf = load_json(STATE / "portfolio.json", {})
    an = load_json(STATE / "analysis.json", {})
    nw = load_json(STATE / "networth.json", {})
    plan = (load_json(STATE / "budget.json", {}) or {})
    answers, plan = plan.get("answers", {}), plan.get("plan", {})
    H = pf.get("holdings", [])
    F = []

    # ---- data completeness
    if not H:
        F.append(_f("high", "Data", "Holdings not synced yet",
                    "Without your CAS and demat statements every other check works on partial data.",
                    "Add EMAIL_APP_PASSWORD and STATEMENT_PAN in .env, request a CAMS 'All schemes – Detailed' CAS, then Sync."))
    if nw.get("missing"):
        F.append(_f("medium", "Net worth", f"{len(nw['missing'])} accounts have no balance yet",
                    "Net worth is understated until every bank, FD, NPS and property value is entered.",
                    "Open the Net Worth tab and type today's balance for: " + ", ".join(nw["missing"][:6]) + ("…" if len(nw["missing"]) > 6 else "")))

    # ---- mutual funds
    names = [h.get("name") or "" for h in H if h.get("type") == "mf"] or GMAIL_FACTS["regular_plans"]
    regular = [n for n in names if re.search(r"regular", n, re.I)]
    if regular:
        F.append(_f("high", "Mutual funds", f"{len(regular)} fund(s) in REGULAR plans",
                    "Regular plans pay a distributor commission of roughly 0.6–1.2% a year. Over 15 years that can cost 12–18% of the final corpus.",
                    "Stop SIPs in: " + "; ".join(regular) + ". Start the same SIP in the Direct plan. Move old units only after 1 year (LTCG ₹1.25 lakh/yr is tax-free, exit load ends)."))
    smalls = [n for n in names if re.search(r"small\s*cap", n, re.I)]
    if len(smalls) >= 2:
        F.append(_f("medium", "Mutual funds", f"{len(smalls)} small-cap funds",
                    "Small-cap funds overlap heavily and fall 40–55% in bad years. Two of them add risk, not diversification.",
                    "Keep the better-ranked one (see Mutual Funds tab), stop SIP in the other."))
    amc_count = len(GMAIL_FACTS["amcs"]) - 1
    if amc_count >= 6:
        F.append(_f("low", "Mutual funds", f"Funds spread across {amc_count} fund houses",
                    "6–8 schemes across 7 AMCs usually means overlapping holdings and harder tracking.",
                    "Target 4–5 funds: 1 index/large-cap, 1 flexi-cap, 1 mid-cap, 1 small-cap, 1 debt/hybrid."))
    for r in an.get("mf_review") or []:
        if r.get("advice") in ("SWITCH", "INVEST MORE"):
            F.append(_f("medium" if r["advice"] == "SWITCH" else "low", "Mutual funds", f"{r['advice']}: {r['name']}",
                        "; ".join(r.get("why") or [])[:300],
                        f"Switch to {r['target']['name']}" if r.get("target") else "Consider a top-up while it is below its 52-week high."))

    # ---- demat / accounts
    F.append(_f("medium", "Accounts", "Aditya Birla Money demat is INACTIVE; Geojit shows DP AMC dues",
                "Unused demat accounts still charge annual maintenance and dues can be sent to collection.",
                "Move any shares to your HDFC demat (free transfer request / CDSL Easiest), pay Geojit dues, then close both."))
    F.append(_f("low", "Accounts", f"{len(GMAIL_FACTS['banks'])} bank relationships",
                "Idle balances in many savings accounts earn ~2.5–3%. Liquid funds or sweep FDs earn 6.5–7%.",
                "Keep 2–3 active banks; sweep surplus above 2 months' expenses into a liquid fund."))

    # ---- concentration
    tot = sum((h.get("live_value") or h.get("value") or 0) for h in H) or 0
    for h in H:
        v = h.get("live_value") or h.get("value") or 0
        if tot and v / tot > 0.2 and h.get("type") == "equity":
            F.append(_f("high", "Stocks", f"{h.get('name')} is {v / tot:.0%} of your market portfolio",
                        "A single stock above 20% can wipe out years of gains if it crashes.", "Trim to under 10–15% over the next few months."))
        elif tot and v / tot > 0.25 and h.get("type") == "bond":
            F.append(_f("medium", "Bonds", f"{h.get('name')} (bond/NCD) is {v / tot:.0%} of your market portfolio",
                        "A single corporate issuer this large is a credit risk if its rating falls.",
                        "Hold to maturity is fine; spread new debt money across AAA issuers, gilt or liquid funds (max 5–10% per issuer)."))
    for s, sig in (an.get("signals") or {}).items():
        if sig.get("held") and sig.get("action") in ("sell", "exit"):
            F.append(_f("medium", "Stocks", f"{s}: rules say EXIT", "; ".join(sig.get("reasons") or [])[:250], "Review on the Portfolio tab before acting."))

    # ---- insurance (from Policy Tracker)
    ins = nw.get("insurance") or {}
    big = [d for d in ins.get("due", []) if float(d.get("amount") or 0) >= 100000]
    for d in big:
        F.append(_f("high", "Insurance", f"Large premium due {d['date']}: {d['insurer']} {d['policy']} ₹{float(d['amount']):,.0f}",
                    "Large premiums need cash ready; a missed one can lapse the policy.",
                    "Keep the money in a liquid fund or sweep FD until the due date."))
    gross = nw.get("gross") or 0
    if gross and H and not nw.get("missing") and ins.get("value", 0) / gross > 0.4:
        F.append(_f("medium", "Insurance", f"Insurance policies are {ins['value'] / gross:.0%} of your assets",
                    "Endowment/ULIP policies typically return 4–6%. Pure term cover + mutual funds usually grows faster.",
                    "Use the Policy Tracker review for paid-up / surrender decisions; redirect freed premiums to Direct MFs."))

    # ---- allocation vs target
    age = int(answers.get("age") or 40)
    tgt = next(t for t in TARGET_BY_AGE if age <= t[0])
    b = nw.get("by_bucket") or {}
    investable = sum(v for k, v in b.items() if k in ("equity", "debt", "gold", "alternatives", "cash"))
    alloc = {}
    if investable:
        for k, t in zip(("equity", "debt", "gold", "alternatives"), tgt[1:]):
            have = b.get(k, 0) + (b.get("cash", 0) if k == "debt" else 0)
            alloc[k] = {"have_pct": round(have / investable * 100, 1), "target_pct": t}
            gap = t - have / investable * 100
            if abs(gap) >= 10:
                F.append(_f("medium", "Allocation", f"{k.title()} is {have / investable:.0%} vs target {t}%",
                            f"Target for age {age}: equity {tgt[1]}%, debt {tgt[2]}%, gold {tgt[3]}%, alternatives {tgt[4]}%.",
                            ("Add" if gap > 0 else "Reduce") + f" about ₹{abs(gap) / 100 * investable:,.0f} via new SIPs/lump sums rather than selling (tax)."))
    if (b.get("cash", 0) or 0) > 0 and plan and answers.get("monthly_expenses"):
        months = b["cash"] / max(1, float(answers["monthly_expenses"]))
        if months < 6:
            F.append(_f("high", "Safety", f"Emergency fund covers {months:.1f} months", "Aim for 6 months of expenses in bank + liquid fund.",
                        "Top up before adding to equity."))

    order = {"high": 0, "medium": 1, "low": 2}
    F.sort(key=lambda x: order[x["severity"]])
    out = {"at": f"{now_ist():%Y-%m-%d %H:%M}", "findings": F, "allocation": alloc, "facts": GMAIL_FACTS,
           "score": _score(F)}
    save_json(STATE / "review.json", out)
    return out
