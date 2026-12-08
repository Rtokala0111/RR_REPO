"""Beyond Indian stocks & MFs: gold, bonds, REITs/InvITs, UAE market, global, crypto, AIF/PMS.

For each class we fetch a live trend where a public ticker exists (Yahoo Finance), score it with the same
simple trend rules, and attach plain facts: how to buy it, minimum ticket, tax, and the main risk.
Facts change with budgets and RBI/SEBI circulars: confirm before acting.
"""
from __future__ import annotations

from .util import STATE, log, now_ist, save_json

UNIVERSE = [
    # class, name, ticker, how to buy, min, tax, risk
    ("Gold", "Gold ETF (Nippon GOLDBEES)", "GOLDBEES.NS", "Any demat (HDFC). Or gold FoF via SIP.", "1 unit (~₹100)",
     "Held >12 months: 12.5% LTCG; else slab.", "No income; can lag for years."),
    ("Gold", "Sovereign Gold Bonds (secondary market)", "GC=F", "Buy listed SGB series on NSE from your demat (no new issues since 2024).",
     "1 gram", "2.5% interest taxed at slab; capital gain tax-free if held to maturity.", "Thin trading; buy only below gold price."),
    ("Silver", "Silver ETF (SILVERBEES)", "SILVERBEES.NS", "Any demat.", "1 unit", "As gold ETF.", "Very volatile."),
    ("Bonds", "Government bonds / T-bills (RBI Retail Direct)", "^IRX", "rbiretaildirect.org.in — free gilt account, linked to your bank.",
     "₹10,000", "Interest at slab.", "Price falls if rates rise (hold to maturity to avoid)."),
    ("Bonds", "Floating Rate Savings Bonds (RBI)", None, "Through SBI/HDFC/ICICI net banking.", "₹1,000",
     "Interest at slab.", "7-year lock-in."),
    ("Bonds", "Corporate bonds AAA/AA (via SEBI OBPPs: GoldenPi, Wint Wealth, Jiraaf)", None, "Online bond platform + your demat.",
     "₹10,000", "Interest at slab; LTCG on listed bonds 12.5% after 12 months.", "Credit risk: stick to AAA/AA, max 5% per issuer."),
    ("Bonds", "Tax-free PSU bonds (secondary market)", None, "NSE/BSE from demat (NHAI, PFC, REC old issues).", "1 bond",
     "Interest tax-free.", "Low liquidity."),
    ("Real estate", "Embassy Office Parks REIT", "EMBASSY.NS", "Any demat.", "1 unit", "Dividend portion tax-free, interest at slab.", "Office demand cycles."),
    ("Real estate", "Mindspace Business Parks REIT", "MINDSPACE.NS", "Any demat.", "1 unit", "As above.", "As above."),
    ("Real estate", "Nexus Select Trust (retail REIT)", "NXST.NS", "Any demat.", "1 unit", "As above.", "Consumer slowdown."),
    ("Infrastructure", "PowerGrid InvIT", "PGINVIT.NS", "Any demat.", "1 unit", "Interest at slab.", "Rate sensitivity."),
    ("UAE", "Emaar Properties (DFM)", "EMAAR.AE", "Indian residents: LRS up to USD 250k/yr via a global broker "
     "(e.g. Interactive Brokers, Sarwa) or ENBD Securities if you hold a UAE account through your FZ-LLC.", "1 share",
     "Taxed in India: LTCG 12.5% after 24 months; foreign assets must be shown in ITR Schedule FA. 20% TCS on LRS above ₹10L (claimable).",
     "Dubai property cycle; AED is pegged to USD."),
    ("UAE", "Emirates NBD (DFM)", "EMIRATESNBD.AE", "As above.", "1 share", "As above.", "Bank credit cycle."),
    ("UAE", "First Abu Dhabi Bank (ADX; no free price feed)", None, "As above.", "1 share", "As above.", "Rates/oil."),
    ("UAE", "Dubai Financial Market General Index", "DFMGI.AE", "Index view only (no Indian-accessible ETF).", "-", "-", "-"),
    ("Global", "Nasdaq-100 (via Indian FoF/ETF e.g. MON100)", "MON100.NS", "Indian demat; FoF subject to RBI overseas limits.",
     "1 unit", "Debt-like taxation for FoFs bought after Apr-2023.", "USD/INR and tech concentration."),
    ("Crypto", "Bitcoin", "BTC-INR", "FIU-registered Indian exchange (CoinDCX, CoinSwitch, Mudrex).", "₹100",
     "30% flat tax + 4% cess, 1% TDS on sells, losses cannot be set off.", "Can fall 70%+; keep under 3–5% of net worth."),
    ("Crypto", "Ethereum", "ETH-INR", "As above.", "₹100", "As above.", "As above."),
    ("Alternatives", "AIF Cat II/III (private credit, long-short)", None, "Through a SEBI-registered AIF manager.",
     "₹1 crore", "Cat II pass-through; Cat III taxed at fund level.", "Illiquid, 3–7 year lock-in, high fees."),
    ("Alternatives", "PMS (portfolio management services)", None, "SEBI-registered PMS.", "₹50 lakh",
     "Taxed as your own stock trades.", "High fees; check 5-year net returns vs index fund."),
    ("Alternatives", "Fractional real estate / SM-REITs (SEBI regulated)", None, "SEBI SM-REIT platforms (e.g. Strata, hBits).",
     "₹10 lakh", "Rent at slab.", "New category, low liquidity."),
]


def _trend(ticker: str) -> dict:
    try:
        import yfinance as yf
        c = yf.Ticker(ticker).history(period="1y")["Close"].dropna()
        if len(c) < 60:
            return {}
        last, r3m, r1y = float(c.iloc[-1]), float(c.iloc[-1] / c.iloc[-63] - 1) * 100, float(c.iloc[-1] / c.iloc[0] - 1) * 100
        ma50, ma200 = float(c.tail(50).mean()), float(c.tail(min(200, len(c))).mean())
        dd = float(c.iloc[-1] / c.max() - 1) * 100
        score = 50 + (15 if last > ma50 else -15) + (15 if ma50 > ma200 else -15) + max(-20, min(20, r3m))
        view = "ACCUMULATE" if score >= 70 else "WATCH" if score >= 45 else "AVOID"
        return {"price": round(last, 2), "r3m": round(r3m, 1), "r1y": round(r1y, 1), "from_high": round(dd, 1),
                "score": round(score), "view": view}
    except Exception as e:
        return {"error": str(e)[:80]}


def scan(progress=lambda m: None) -> dict:
    rows = []
    for i, (cls, name, tk, how, mn, tax, risk) in enumerate(UNIVERSE):
        progress(f"Scanning {name} ({i + 1}/{len(UNIVERSE)})")
        t = _trend(tk) if tk else {}
        rows.append({"class": cls, "name": name, "ticker": tk, "how": how, "min": mn, "tax": tax, "risk": risk, **t})
    out = {"at": f"{now_ist():%Y-%m-%d %H:%M}", "items": rows}
    save_json(STATE / "opportunities.json", out)
    log(f"Opportunities scanned: {sum(1 for r in rows if r.get('view') == 'ACCUMULATE')} in uptrend")
    return out
