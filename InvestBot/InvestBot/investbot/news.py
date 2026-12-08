"""Internet survey: market news from RSS feeds, keyword sentiment, optional AI daily commentary."""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET

from .util import log

POS = ("surge", "rally", "gain", "jump", "record high", "upgrade", "beat", "rise", "soar", "bull", "inflow", "rate cut", "strong")
NEG = ("fall", "drop", "crash", "slump", "plunge", "downgrade", "miss", "loss", "selloff", "sell-off", "bear",
       "outflow", "war", "tariff", "inflation", "weak", "fraud", "probe", "default")


def fetch_headlines(feeds: list[str], limit: int = 40) -> list[dict]:
    import requests
    items = []
    for url in feeds:
        try:
            r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 InvestBot"})
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                t = (it.findtext("title") or "").strip()
                if t:
                    items.append({"title": re.sub(r"\s+", " ", t), "link": it.findtext("link") or "",
                                  "source": url.split("/")[2]})
        except Exception as e:
            log(f"news feed {url}: {e}")
    seen, out = set(), []
    for i in items:
        k = i["title"].lower()[:80]
        if k not in seen:
            seen.add(k); out.append(i)
    return out[:limit]


def score_sentiment(headlines: list[dict], watch: list[str] | None = None) -> dict:
    total, per_sym = 0, {}
    for h in headlines:
        t = h["title"].lower()
        s = sum(w in t for w in POS) - sum(w in t for w in NEG)
        h["sentiment"] = s
        total += s
        for sym in watch or []:
            if sym.lower() in t:
                per_sym[sym] = per_sym.get(sym, 0) + s
    n = max(1, len(headlines))
    mood = total / n
    label = "positive" if mood > 0.15 else "negative" if mood < -0.15 else "mixed"
    return {"score": round(mood, 2), "label": label, "by_symbol": per_sym}


def ai_commentary(cfg: dict, context: dict) -> str | None:
    """Optional: ask Claude to write a short daily market note from the facts the bot gathered."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not cfg["news"].get("use_ai_summary"):
        return None
    import requests
    prompt = ("You are a cautious Indian markets analyst writing a daily note for one retail investor. "
              "Using ONLY the data below, write 6-8 short bullet points: market mood, key risks today, "
              "what the signals suggest, and one risk-management reminder. Do not promise returns. "
              "Flag anything that looks like elevated risk.\n\nDATA:\n" + json.dumps(context, default=str)[:12000])
    try:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=60,
                          headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": cfg["news"]["ai_model"], "max_tokens": 700,
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []))
    except Exception as e:
        log(f"AI commentary failed: {e}")
        return None
