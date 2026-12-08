"""Portfolio sync: reads YOUR statements from Gmail and builds one combined view of what you own.

Sources (all arrive in Gmail automatically):
  * HDFC Bank demat (CDSL) holding statements           -> shares, SGBs, MFs held in demat
  * Aditya Birla Money CDSL holding statement / ledger   -> shares + trading-account funds
  * CDSL / NSDL Consolidated Account Statement (CAS)     -> all demat + all mutual funds
  * CAMS / KFintech CAS mailback                          -> all mutual fund folios (needs `casparser`)

How it works: Gmail is read over IMAP with a Gmail App Password (read-only use). Statement PDFs are
password-protected with your PAN; the PAN is read from your local .env file (STATEMENT_PAN) and is used
only on your PC to open the PDFs. It is never written to reports, logs or sent to any AI.
"""
from __future__ import annotations

import datetime as dt
import email
import imaplib
import io
import os
import re
from email.header import decode_header
from pathlib import Path

from .util import CACHE, STATE, log, load_json, now_ist, save_json

STMT_DIR = CACHE / "statements"
STMT_DIR.mkdir(parents=True, exist_ok=True)

# (label, IMAP search, kind)
SOURCES = [
    ("CDSL CAS", '(FROM "cdslstatement.com")', "cas"),
    ("NSDL CAS", '(FROM "nsdl.co.in" SUBJECT "CAS")', "cas"),
    ("CAMS CAS", '(FROM "camsonline.com" SUBJECT "Consolidated Account Statement")', "cas"),
    ("KFintech CAS", '(FROM "kfintech.com" SUBJECT "Consolidated Account Statement")', "cas"),
    ("HDFC Bank demat", '(FROM "hdfcbank.net" SUBJECT "Demat")', "holding"),
    ("Aditya Birla Money demat", '(FROM "adityabirlacapital.org" SUBJECT "Holding Statement")', "holding"),
    ("Aditya Birla Money funds", '(FROM "adityabirlacapital.org" SUBJECT "funds and securities")', "ledger"),
]

ISIN_RE = re.compile(r"\b(IN[EF0][A-Z0-9]{9})\b")
NUM_RE = re.compile(r"^-?[\d,]+\.\d+$|^-?[\d,]+$")


def _sec_type(isin: str) -> str:
    """ISIN chars 8-9 give the security type: 01 = equity share, 07/08 = debenture/bond (NCD)."""
    if isin.startswith("INF"):
        return "mf"
    if isin.startswith("IN00"):
        return "sgb"
    return "bond" if isin[7:9] in ("07", "08") else "equity"


def _num(s: str) -> float:
    return float(s.replace(",", ""))


# ------------------------------------------------------------------ PDF helpers
def open_pdf_text(data: bytes, passwords: list[str]) -> str | None:
    import pypdf
    r = pypdf.PdfReader(io.BytesIO(data))
    if r.is_encrypted:
        for p in passwords:
            try:
                if p and r.decrypt(p):
                    break
            except Exception:
                continue
        else:
            return None
    try:
        return "\n".join((pg.extract_text() or "") for pg in r.pages)
    except Exception:
        return None


def parse_holding_statement(text: str) -> list[dict]:
    """Parses CDSL-style holding statements (HDFC Bank DP, Aditya Birla Money DP).
    Each holding = ISIN + name lines, then numbers: current bal, free/lent, ..., face value, market rate, value."""
    if "STATEMENT OF HOLDINGS" in text.upper():
        text = text[text.upper().find("STATEMENT OF HOLDINGS"):]
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out, i = [], 0
    while i < len(lines):
        m = ISIN_RE.match(lines[i])
        if not m:
            i += 1; continue
        isin = m.group(1)
        name = lines[i][len(isin):].strip()
        j, nums = i + 1, []
        # Some statements print the numbers on the same line as the name: "SBI - EQ 6.000 0.000 0.000 1.00 979.55 5,877.30"
        tok = name.split()
        if len(tok) >= 7 and all(NUM_RE.match(t) for t in tok[-6:]):
            name, nums = " ".join(tok[:-6]), [_num(t) for t in tok[-6:]]   # loop below then reads nothing more
        while j < len(lines) and len(nums) < 6:
            tok = lines[j].split()
            if all(NUM_RE.match(t) for t in tok):
                nums += [_num(t) for t in tok]
            elif not nums and not ISIN_RE.match(lines[j]):
                name += " " + lines[j]
            else:
                break
            j += 1
        if len(nums) >= 6:
            qty, fv, rate, value = nums[0], nums[3], nums[4], nums[5]
            if qty > 0:
                out.append({"isin": isin, "name": re.sub(r"\s+", " ", name).strip(), "qty": qty,
                            "rate": rate, "value": value, "face_value": fv,
                            "type": _sec_type(isin)})
        i = j
    return out


def parse_statement_date(text: str) -> str | None:
    m = re.search(r"(?:AS ON|Holding As On)\s*:?\s*(\d{2}/\d{2}/\d{4})", text, re.I)
    return dt.datetime.strptime(m.group(1), "%d/%m/%Y").date().isoformat() if m else None


def parse_cas(path: Path, password: str) -> list[dict]:
    """CAMS/KFintech/CDSL/NSDL CAS via the open-source `casparser` package (pip install casparser)."""
    try:
        import casparser
    except ImportError:
        log("casparser not installed: mutual-fund CAS skipped (pip install casparser)")
        return []
    data = casparser.read_cas_pdf(str(path), password)
    data = data if isinstance(data, dict) else getattr(data, "model_dump", lambda: data)()
    out = []
    for folio in data.get("folios", []) or []:
        for s in folio.get("schemes", []) or []:
            val = s.get("valuation") or {}
            units = float(s.get("close") or 0)
            if units <= 0:
                continue
            out.append({"isin": s.get("isin") or "", "amfi": s.get("amfi"), "name": s.get("scheme"),
                        "qty": units, "rate": float(val.get("nav") or 0), "value": float(val.get("value") or 0),
                        "cost": float(val.get("cost") or 0) if val.get("cost") else None,
                        "folio": folio.get("folio"), "type": "mf"})
    for acct in data.get("accounts", []) or []:          # demat part of CDSL/NSDL CAS
        for e in (acct.get("equities") or []):
            if float(e.get("num_shares") or 0) > 0:
                out.append({"isin": e.get("isin"), "name": e.get("name"), "qty": float(e["num_shares"]),
                            "rate": float(e.get("price") or 0), "value": float(e.get("value") or 0), "type": "equity"})
    return out


# ------------------------------------------------------------------ Gmail (IMAP)
def _decode(s):
    parts = decode_header(s or "")
    return "".join(p.decode(c or "utf-8", "ignore") if isinstance(p, bytes) else p for p, c in parts)


def fetch_statements(max_per_source: int = 3) -> list[dict]:
    user, pwd = os.environ.get("EMAIL_USER"), os.environ.get("EMAIL_APP_PASSWORD")
    if not user or not pwd or "xxxx" in pwd:
        raise RuntimeError("Gmail not connected: put EMAIL_USER and EMAIL_APP_PASSWORD (Gmail App Password) in .env")
    got = []
    M = imaplib.IMAP4_SSL("imap.gmail.com")
    M.login(user, pwd.replace(" ", ""))
    M.select('"[Gmail]/All Mail"', readonly=True)
    for label, query, kind in SOURCES:
        typ, data = M.search(None, query)
        ids = (data[0].split() if data and data[0] else [])[-max_per_source:][::-1]   # newest first
        for mid in ids:
            typ, msg_data = M.fetch(mid, "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            date = email.utils.parsedate_to_datetime(msg["Date"]).date().isoformat() if msg["Date"] else ""
            for part in msg.walk():
                fn = _decode(part.get_filename())
                if fn and ".pdf" in fn.lower():
                    path = STMT_DIR / f"{date}_{label.replace(' ', '_')}_{re.sub(r'[^A-Za-z0-9._-]', '_', fn)}"
                    if not path.exists():
                        path.write_bytes(part.get_payload(decode=True))
                    got.append({"source": label, "kind": kind, "date": date, "path": str(path),
                                "subject": _decode(msg["Subject"])})
    M.logout()
    log(f"Gmail: {len(got)} statement PDFs found")
    return got


# ------------------------------------------------------------------ sync
def sync_portfolio(statements: list[dict] | None = None) -> dict:
    pan = (os.environ.get("STATEMENT_PAN") or "").strip()
    pw_extra = [p.strip() for p in (os.environ.get("CAS_PASSWORD") or "").split(",") if p.strip()]
    passwords = [pan.upper(), pan.lower(), *pw_extra]
    statements = statements if statements is not None else fetch_statements()
    holdings: dict[str, dict] = {}
    sources_used, problems = [], []
    # newest statement per source wins
    seen_src = set()
    for st in sorted(statements, key=lambda s: s["date"], reverse=True):
        if st["source"] in seen_src:
            continue
        p = Path(st["path"])
        try:
            if st["kind"] == "cas":
                rows = []
                for pw in passwords:
                    try:
                        rows = parse_cas(p, pw)
                        if rows:
                            break
                    except Exception:
                        continue
            else:
                text = open_pdf_text(p.read_bytes(), passwords)
                if text is None:
                    problems.append(f"{st['source']} ({st['date']}): could not open PDF — check STATEMENT_PAN in .env")
                    continue
                if st["kind"] == "ledger":
                    seen_src.add(st["source"]); sources_used.append({**st, "holdings": 0}); continue
                rows = parse_holding_statement(text)
                st["as_on"] = parse_statement_date(text) or st["date"]
        except Exception as e:
            problems.append(f"{st['source']}: {e}"); continue
        seen_src.add(st["source"])
        sources_used.append({k: st.get(k) for k in ("source", "date", "as_on", "subject")} | {"holdings": len(rows)})
        for r in rows:
            key = r["isin"] or r["name"]
            r["account"] = st["source"]
            if key in holdings and holdings[key]["account"] != st["source"]:
                # same security in two demat accounts -> add up
                if st["kind"] != "cas":
                    holdings[key]["qty"] += r["qty"]; holdings[key]["value"] += r["value"]
                    holdings[key]["account"] += " + " + st["source"]
            elif key not in holdings:
                holdings[key] = r
    pf = {"synced": f"{now_ist():%Y-%m-%d %H:%M}", "holdings": list(holdings.values()),
          "sources": sources_used, "problems": problems,
          "total_value": round(sum(h["value"] for h in holdings.values()), 2)}
    save_json(STATE / "portfolio.json", pf)
    log(f"Portfolio synced: {len(holdings)} holdings, value {pf['total_value']:,.0f}")
    return pf


def load_portfolio() -> dict:
    return load_json(STATE / "portfolio.json", {"holdings": [], "sources": [], "problems": [], "total_value": 0})
