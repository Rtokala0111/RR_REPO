"""WhatsApp (and email fallback) notifications.

Pick ONE WhatsApp route in .env:
  A) CallMeBot (free, 2 minutes):  save +34 644 51 95 23 in your phone, send it
     "I allow callmebot to send me messages" on WhatsApp, it replies with an API key.
       WHATSAPP_PHONE=+9198xxxxxxxx   CALLMEBOT_APIKEY=123456
  B) Twilio WhatsApp:  TWILIO_SID, TWILIO_TOKEN, TWILIO_WHATSAPP_FROM (e.g. whatsapp:+14155238886), WHATSAPP_PHONE
  C) Meta WhatsApp Cloud API:  WA_CLOUD_TOKEN, WA_PHONE_NUMBER_ID, WHATSAPP_PHONE
If none is set, the message is emailed instead (needs EMAIL_APP_PASSWORD).
"""
from __future__ import annotations

import os
import smtplib
import urllib.parse
from email.mime.text import MIMEText

from .util import STATE, load_env, load_json, log, now_ist, save_json


def _ok(k):
    v = os.environ.get(k, "")
    return bool(v) and "xxxx" not in v


def channel() -> str:
    load_env()
    if _ok("WHATSAPP_PHONE") and _ok("CALLMEBOT_APIKEY"):
        return "whatsapp-callmebot"
    if _ok("WHATSAPP_PHONE") and _ok("TWILIO_SID") and _ok("TWILIO_TOKEN"):
        return "whatsapp-twilio"
    if _ok("WHATSAPP_PHONE") and _ok("WA_CLOUD_TOKEN") and _ok("WA_PHONE_NUMBER_ID"):
        return "whatsapp-cloud"
    if _ok("EMAIL_USER") and _ok("EMAIL_APP_PASSWORD"):
        return "email"
    return "none"


def send(text: str, subject: str = "ArthaVriddhi update") -> dict:
    import requests
    ch = channel()
    phone = os.environ.get("WHATSAPP_PHONE", "").replace(" ", "")
    text = text[:3500]
    try:
        if ch == "whatsapp-callmebot":
            r = requests.get("https://api.callmebot.com/whatsapp.php", timeout=30, params={
                "phone": phone, "text": text, "apikey": os.environ["CALLMEBOT_APIKEY"]})
            ok = r.status_code == 200 and "error" not in r.text.lower()[:200]
        elif ch == "whatsapp-twilio":
            sid = os.environ["TWILIO_SID"]
            r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", timeout=30,
                              auth=(sid, os.environ["TWILIO_TOKEN"]),
                              data={"From": os.environ.get("TWILIO_WHATSAPP_FROM", "whatsapp:+14155238886"),
                                    "To": f"whatsapp:{phone}", "Body": text})
            ok = r.status_code < 300
        elif ch == "whatsapp-cloud":
            r = requests.post(f"https://graph.facebook.com/v21.0/{os.environ['WA_PHONE_NUMBER_ID']}/messages", timeout=30,
                              headers={"Authorization": f"Bearer {os.environ['WA_CLOUD_TOKEN']}"},
                              json={"messaging_product": "whatsapp", "to": phone.lstrip("+"), "type": "text", "text": {"body": text}})
            ok = r.status_code < 300
        elif ch == "email":
            user = os.environ["EMAIL_USER"]
            m = MIMEText(text, "plain", "utf-8")
            m["Subject"], m["From"], m["To"] = subject, user, user
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
                s.starttls(); s.login(user, os.environ["EMAIL_APP_PASSWORD"].replace(" ", "")); s.send_message(m)
            ok = True
        else:
            ok = False
        res = {"ok": ok, "channel": ch, "at": f"{now_ist():%Y-%m-%d %H:%M}"}
        if not ok and ch != "none":
            res["error"] = getattr(locals().get("r"), "text", "")[:200]
    except Exception as e:
        res = {"ok": False, "channel": ch, "error": str(e)[:200], "at": f"{now_ist():%Y-%m-%d %H:%M}"}
    if ch == "none":
        res["error"] = "No WhatsApp or email set up in .env (see Settings)."
    log(f"notify via {ch}: {'sent' if res['ok'] else res.get('error')}")
    hist = load_json(STATE / "notify_log.json", [])
    save_json(STATE / "notify_log.json", (hist + [{**res, "text": text[:300]}])[-100:])
    return res


def daily_digest() -> str:
    """Short WhatsApp-sized summary built from the latest state files."""
    nw = load_json(STATE / "networth.json", {})
    rv = load_json(STATE / "review.json", {})
    an = load_json(STATE / "analysis.json", {})
    op = load_json(STATE / "opportunities.json", {})
    inr = lambda x: f"₹{x:,.0f}"
    lines = [f"*ArthaVriddhi* · {now_ist():%a %d %b}"]
    if nw:
        lines.append(f"Net worth {inr(nw.get('net', 0))} (assets {inr(nw.get('gross', 0))}, loans {inr(nw.get('liabilities', 0))})")
        hist = load_json(STATE / "networth_history.json", [])
        if len(hist) >= 2:
            d = hist[-1]["net"] - hist[-2]["net"]
            lines.append(f"Change since {hist[-2]['date']}: {'+' if d >= 0 else ''}{inr(d)}")
    rg = (an.get("regime") or {}).get("regime")
    if rg:
        lines.append(f"Market trend: {rg.upper()}")
    hi = [f for f in rv.get("findings", []) if f["severity"] == "high"][:4]
    if hi:
        lines.append("\n*Action needed*")
        lines += [f"• {f['title']} → {f['action'][:140]}" for f in hi]
    sw = [r for r in (an.get("mf_review") or []) if r.get("advice") != "HOLD"][:3]
    if sw:
        lines.append("\n*Mutual funds*")
        lines += [f"• {r['advice']}: {r['name'][:60]}" for r in sw]
    acc = [o for o in op.get("items", []) if o.get("view") == "ACCUMULATE"][:4]
    if acc:
        lines.append("\n*Opportunities in uptrend*")
        lines += [f"• {o['name'][:50]} (3m {o.get('r3m')}%)" for o in acc]
    due = ((nw.get("insurance") or {}).get("due") or [])[:3]
    if due:
        lines.append("\n*Premiums due*")
        lines += [f"• {d['date']} {d['insurer']} {inr(float(d['amount']))}" for d in due]
    lines.append("\nOpen the app for details. Suggestions only, not SEBI-registered advice.")
    return "\n".join(lines)
