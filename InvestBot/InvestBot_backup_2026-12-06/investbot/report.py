"""Daily HTML report (trading + mutual funds + budget + news) and email delivery."""
from __future__ import annotations

import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from .util import REPORTS, inr, log, now_ist

CSS = """body{font-family:Segoe UI,Arial,sans-serif;max-width:1050px;margin:24px auto;color:#1d2433;padding:0 16px}
h1{font-size:22px;margin-bottom:2px}h2{font-size:17px;margin-top:28px;border-bottom:2px solid #e6e8ee;padding-bottom:6px}
.sub{color:#6b7280;font-size:13px}.kpis{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}
.kpi{border:1px solid #e6e8ee;border-radius:10px;padding:10px 14px;min-width:150px}.kpi b{display:block;font-size:19px}
.kpi span{font-size:12px;color:#6b7280}table{border-collapse:collapse;width:100%;font-size:13px;margin-top:8px}
th,td{padding:6px 8px;border-bottom:1px solid #eef0f4;text-align:left;vertical-align:top}th{background:#f7f8fa}
.pos{color:#0a7a3e}.neg{color:#b42318}.tag{padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600}
.BUY,.ADD,.INVEST{background:#dcfce7;color:#14532d}.SWITCH,.EXIT,.KILL,.SELL,.TRIM{background:#fee2e2;color:#7f1d1d}
.HOLD,.WATCH,.REVIEW{background:#eef2ff;color:#312e81}.warn{background:#fff7ed;border:1px solid #fed7aa;padding:10px 14px;border-radius:8px}
.ai{background:#f8fafc;border-left:4px solid #6366f1;padding:10px 16px;white-space:pre-wrap}
.foot{color:#6b7280;font-size:12px;margin-top:30px}"""


def _c(x):
    return "pos" if (x or 0) >= 0 else "neg"


def _e(x):
    return html.escape(str(x))


def build_report(trade: dict | None, mf_ranked: dict | None, mf_review: list | None, plan: dict | None,
                 news: list | None, mood: dict | None, ai_note: str | None, backtest: dict | None = None,
                 portfolio: dict | None = None, council: dict | None = None, mf_top: dict | None = None) -> str:
    d = now_ist()
    h = [f"<html><head><meta charset='utf-8'><title>InvestBot {d:%d %b %Y}</title><style>{CSS}</style></head><body>",
         f"<h1>InvestBot daily report — {d:%A, %d %b %Y}</h1>",
         f"<div class='sub'>Generated {d:%H:%M} IST · Mode: <b>{_e(trade['mode']) if trade else 'analysis only'}</b></div>"]

    if trade:
        rg = trade["regime"]
        h.append("<div class='kpis'>")
        for label, val, cls in [("Bot equity", inr(trade["equity"]), ""), ("Today's P&L", inr(trade["day_pnl"]), _c(trade["day_pnl"])),
                                ("Trading capital", inr(trade["capital"]), ""), ("Market regime", rg["regime"].upper(), ""),
                                ("Risk scale today", f"{rg['risk_scale']:.0%}", ""), ("Open positions", len(trade["positions"]), "")]:
            h.append(f"<div class='kpi'><span>{label}</span><b class='{cls}'>{val}</b></div>")
        h.append("</div>")
        if trade["killed"]:
            h.append(f"<div class='warn'><b>Kill switch triggered:</b> {_e(trade['kill_reason'])}. No new trades until tomorrow.</div>")
        h.append("<p class='sub'>" + " · ".join(_e(n) for n in rg.get("notes", [])) + "</p>")

    if portfolio and portfolio.get("holdings"):
        cons = (council or {}).get("consensus", {})
        sig = {s["symbol"]: s for s in (trade or {}).get("signals", [])}
        tot = portfolio.get("live_total") or portfolio.get("total_value") or 1
        h.append(f"<h2>Your portfolio — {inr(tot)}</h2><p class='sub'>From your statements: "
                 + ", ".join(f"{_e(x['source'])} (as on {_e(x.get('as_on') or x['date'])})" for x in portfolio.get("sources", []))
                 + "</p><table><tr><th>Holding</th><th>Qty</th><th>Value</th><th>Weight</th><th>Rules</th><th>AI council</th><th>Why</th></tr>")
        for x in sorted(portfolio["holdings"], key=lambda r: -(r.get("live_value") or r["value"])):
            v = x.get("live_value") or x["value"]
            key = (x.get("symbol") or x["name"]).upper()
            c = cons.get(key, {})
            rs = sig.get(x.get("symbol"), {})
            dec = c.get("decision", "-")
            h.append(f"<tr><td>{_e(x['name'])}<br><span class='sub'>{_e(x.get('symbol') or x['type'])}</span></td><td>{x['qty']:g}</td>"
                     f"<td>{inr(v)}</td><td>{v / tot * 100:.1f}%</td><td>{_e(rs.get('action', '-')).upper()}</td>"
                     f"<td><span class='tag {_e(dec)}'>{_e(dec)}</span> {_e(c.get('agree', ''))}</td>"
                     f"<td class='sub'>{_e(' | '.join(c.get('reasons', [])[:2]) or '; '.join(rs.get('reasons', [])[:2]))}</td></tr>")
        h.append("</table>")
        big = [x for x in portfolio["holdings"] if (x.get("live_value") or x["value"]) / tot > 0.25]
        for x in big:
            h.append(f"<div class='warn'>Concentration: <b>{_e(x['name'])}</b> is {(x.get('live_value') or x['value']) / tot * 100:.0f}% "
                     "of your portfolio. A single stock above 25% is a large risk if it falls.</div>")
    if council and council.get("ok"):
        h.append("<h2>AI council (" + ", ".join(_e(m) for m in council.get("members", [])) + ")</h2>")
        for n, v in (council.get("market_views") or {}).items():
            h.append(f"<p><b>{_e(n)}:</b> {_e(v)}</p>")
        if council.get("advice"):
            h.append("<ul>" + "".join(f"<li>{_e(a)}</li>" for a in council["advice"]) + "</ul>")
        if council.get("warnings"):
            h.append("<div class='warn'>" + "<br>".join(_e(w) for w in council["warnings"]) + "</div>")
    if mf_top:
        h.append("<h2>Best mutual funds by category (Direct-Growth)</h2><table><tr><th>Category</th><th>Fund</th>"
                 "<th>1y</th><th>3y</th><th>5y</th><th>Score</th></tr>")
        fmt = lambda v: "-" if v is None or v != v else f"{v:.1f}%"
        for cat, rows in mf_top.items():
            for f in rows:
                h.append(f"<tr><td>{_e(cat)}</td><td>{_e(f['name'])}</td><td>{fmt(f.get('r1'))}</td><td>{fmt(f.get('r3'))}</td>"
                         f"<td>{fmt(f.get('r5'))}</td><td>{f.get('score')}</td></tr>")
        h.append("</table>")

    if ai_note:
        h.append(f"<h2>AI market note</h2><div class='ai'>{_e(ai_note)}</div>")

    if news:
        h.append(f"<h2>News scan — mood: {_e(mood['label'])} ({mood['score']:+})</h2><table><tr><th>Headline</th><th>Source</th><th>Tone</th></tr>")
        for n in news[:15]:
            s = n.get("sentiment", 0)
            h.append(f"<tr><td><a href='{_e(n['link'])}'>{_e(n['title'])}</a></td><td>{_e(n['source'])}</td>"
                     f"<td class='{_c(s)}'>{'+' if s > 0 else '−' if s < 0 else '·'}</td></tr>")
        h.append("</table>")

    if trade:
        h.append("<h2>Open positions (managed by bot)</h2>")
        if trade["positions"]:
            h.append("<table><tr><th>Symbol</th><th>Type</th><th>Qty</th><th>Entry</th><th>LTP</th><th>Stop-loss</th><th>P&L</th></tr>")
            for p in trade["positions"]:
                h.append(f"<tr><td>{_e(p['symbol'])}</td><td>{p['kind']}</td><td>{p['qty']}</td><td>{p['entry']:.2f}</td>"
                         f"<td>{p['ltp']:.2f}</td><td>{p['stop']:.2f}</td><td class='{_c(p['pnl'])}'>{inr(p['pnl'])}</td></tr>")
            h.append("</table>")
        else:
            h.append("<p class='sub'>No open positions.</p>")
        h.append("<h2>Today's actions</h2><table><tr><th>Time</th><th>Type</th><th>Detail</th></tr>")
        for e in trade["events"] or [{"time": "", "kind": "", "text": "No actions"}]:
            h.append(f"<tr><td>{e['time']}</td><td>{_e(e['kind'])}</td><td>{_e(e['text'])}</td></tr>")
        h.append("</table>")
        h.append("<h2>Stock signals (delivery watchlist)</h2><table><tr><th>Symbol</th><th>Signal</th><th>Score</th>"
                 "<th>LTP</th><th>Suggested stop</th><th>Why</th></tr>")
        for s in trade["signals"]:
            act = s.get("action", "skip").upper()
            h.append(f"<tr><td>{_e(s['symbol'])}</td><td><span class='tag {act}'>{act}</span></td><td>{s.get('score', 0)}</td>"
                     f"<td>{s.get('ltp', 0):.2f}</td><td>{s.get('stop', 0):.2f}</td><td>{_e('; '.join(s.get('reasons', [])))}</td></tr>")
        h.append("</table>")

    if mf_review:
        h.append("<h2>Your mutual funds — hold / switch / invest more</h2><table><tr><th>Fund</th><th>Value</th><th>Gain</th>"
                 "<th>Advice</th><th>Reason</th></tr>")
        for r in mf_review:
            tag = r["advice"].split()[0]
            tgt = f"<br><b>Switch to:</b> {_e(r['target']['name'])} ({r['target']['code']})" if r.get("target") else ""
            h.append(f"<tr><td>{_e(r.get('name'))}<br><span class='sub'>{_e(r.get('category'))}</span></td>"
                     f"<td>{inr(r.get('value'))}</td><td class='{_c(r.get('gain'))}'>{inr(r.get('gain'))}</td>"
                     f"<td><span class='tag {tag}'>{_e(r['advice'])}</span></td><td>{_e('; '.join(r['why']))}{tgt}</td></tr>")
        h.append("</table>")

    if mf_ranked:
        h.append("<h2>Best mutual funds by category (Direct-Growth)</h2>"
                 "<p class='sub'>Score blends 3y/5y/1y returns, rolling-return consistency, Sharpe ratio and drawdown.</p>")
        h.append("<table><tr><th>Category</th><th>Fund</th><th>1y</th><th>3y</th><th>5y</th><th>Sharpe</th><th>Max DD 3y</th><th>Score</th></tr>")
        for cat, df in mf_ranked.items():
            for _, f in df.head(3).iterrows():
                fmt = lambda v: "-" if v is None or v != v else f"{v:.1f}%"
                h.append(f"<tr><td>{_e(cat)}</td><td>{_e(f['name'])}</td><td>{fmt(f.get('r1'))}</td><td>{fmt(f.get('r3'))}</td>"
                         f"<td>{fmt(f.get('r5'))}</td><td>{'-' if f.get('sharpe') is None or f.get('sharpe') != f.get('sharpe') else round(f['sharpe'], 2)}</td>"
                         f"<td>{fmt(f.get('mdd3'))}</td><td>{f['score']}</td></tr>")
        h.append("</table>")

    if plan:
        h.append(f"<h2>Your budget plan — profile: {plan['profile'].upper()}</h2>"
                 f"<p>Invest <b>{inr(plan['monthly_invest'])}/month</b> and <b>{inr(plan['lump_investable'])}</b> lump sum now.</p>"
                 "<table><tr><th>Bucket</th><th>%</th><th>Lump sum</th><th>Monthly</th></tr>")
        for k, b in plan["buckets"].items():
            h.append(f"<tr><td>{_e(k)}</td><td>{b['pct']}%</td><td>{inr(b['lump'])}</td><td>{inr(b['monthly'])}</td></tr>")
        h.append("</table>" + "".join(f"<p class='sub'>• {_e(n)}</p>" for n in plan["notes"]))
        h.append("<h2>Strategy</h2><ul>"
                 "<li><b>Core (most of your money):</b> monthly SIPs in top-ranked index/flexi/large-cap funds. Time in market beats timing.</li>"
                 "<li><b>Stability:</b> debt/liquid funds + 5–10% gold to cushion equity falls.</li>"
                 "<li><b>Satellite:</b> trend-following stock positions with 1% risk per trade and trailing stops.</li>"
                 "<li><b>Speculation (optional):</b> intraday / option buying only from money you can lose fully, with hard daily caps.</li>"
                 "<li>Rebalance once a year back to the target %; switch funds only when underperformance clearly exceeds tax + exit-load cost.</li></ul>")

    if backtest:
        h.append("<h2>Backtest of the stock strategy</h2><table>"
                 f"<tr><td>Strategy CAGR</td><td>{backtest['cagr']:.1f}%</td><td>Nifty CAGR</td><td>{backtest['nifty_cagr']:.1f}%</td></tr>"
                 f"<tr><td>Strategy max drawdown</td><td>{backtest['max_dd']:.1f}%</td><td>Nifty max drawdown</td><td>{backtest['nifty_dd']:.1f}%</td></tr>"
                 f"<tr><td>Trades</td><td>{backtest['trades']}</td><td>Win rate</td><td>{backtest['win_rate']:.0f}%</td></tr></table>")

    h.append("<div class='foot'>InvestBot is a rule-based tool you run on your own account. It is not a SEBI-registered adviser and its "
             "output is not investment advice. Stop-losses limit losses but cannot prevent them (prices can gap past a stop). "
             "Past performance does not guarantee future returns. Confirm tax treatment with your CA.</div></body></html>")
    return "\n".join(h)


def save_and_email(cfg: dict, html_text: str) -> str:
    path = REPORTS / f"InvestBot_{now_ist():%Y-%m-%d}.html"
    path.write_text(html_text, encoding="utf-8")
    log(f"Report saved: {path}")
    e = cfg.get("email", {})
    user, pwd = os.environ.get("EMAIL_USER"), os.environ.get("EMAIL_APP_PASSWORD")
    if e.get("enabled") and user and pwd:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = f"InvestBot daily report {now_ist():%d %b %Y}"
            msg["From"], msg["To"] = user, cfg["profile"]["email_to"]
            msg.attach(MIMEText(html_text, "html", "utf-8"))
            with smtplib.SMTP(e["smtp_host"], e["smtp_port"], timeout=30) as s:
                s.starttls(); s.login(user, pwd); s.send_message(msg)
            log("Report emailed")
        except Exception as ex:
            log(f"Email failed: {ex}")
    return str(path)
