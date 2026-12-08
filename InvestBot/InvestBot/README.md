# ArthaVriddhi (अर्थवृद्धि, "growth of wealth"): formerly InvestBot

One place for your net worth, mutual funds, stocks, insurance, gold, bonds, REITs, UAE stocks and crypto,
with a daily review, WhatsApp alerts and an AI adviser (Vriddhi) that also diagnoses and repairs the app.

## What's new
| Tab | What it does |
|---|---|
| **Net Worth** | Demat + MFs (synced) + insurance (read from Policy Tracker) + everything you type in: 9 bank accounts, FDs, NPS, gold, property, loans. Anything with a ticker (BTC-INR, EMAAR.AE, GOLDBEES.NS) re-prices itself daily, AED/USD converted to ₹. Daily history chart. |
| **Review** | Policy-Tracker-style findings with severity and one action each: regular vs direct plans, overlapping funds, inactive demats, large premiums due, idle bank cash, allocation vs target for your age. |
| **Opportunities** | Gold/SGB, silver, G-secs (RBI Retail Direct), corporate & tax-free bonds, REITs/InvITs, UAE (DFM), Nasdaq FoF, crypto, AIF/PMS: live trend, how to buy, minimum, tax, main risk. |
| **Vriddhi AI** | Chat adviser that sees all your data. Uses free OmniAI first, then any key in .env. "🩺 Diagnose & repair" reads the error logs and offers one-click safe repairs. |
| **WhatsApp** | Daily digest at 08:45 and 18:30 (Windows tasks "ArthaVriddhi Morning/Evening"). |
| **Phone / iPad** | Installable web app (Add to Home Screen). Turn on remote access below. |

### WhatsApp in 2 minutes (free, CallMeBot)
1. Save **+34 644 51 95 23** in your phone contacts.
2. Send it on WhatsApp: `I allow callmebot to send me messages`. It replies with an API key.
3. In `.env`: `WHATSAPP_PHONE=+91XXXXXXXXXX` and `CALLMEBOT_APIKEY=<key>`. Click **📲 Send WhatsApp summary now** to test.

### Use it from your phone or iPad when away from the laptop
1. Install **Tailscale** (free) on the laptop and on the phone/iPad, sign in with the same account.
2. In `.env`: `REMOTE_ACCESS=1` and `ACCESS_PIN=<6+ digits>`. Restart the app.
3. On the phone open `http://<laptop's Tailscale IP>:8777`, enter the PIN, then *Add to Home Screen*. It works like an app on Android, iPad and Windows.
The laptop must be on (the data and the AI live there). Don't port-forward 8777 on your router.

### Daily automation
`python main.py schedule` registers the two daily tasks; `python main.py unschedule` removes them. `python main.py morning` runs one now.

---


## Start it
Double-click the **ArthaVriddhi** Desktop shortcut (START_ARTHAVRIDDHI.bat). The first run takes 2–3 minutes to install. After that, your browser opens the dashboard at http://127.0.0.1:8777. The dashboard runs only on this PC.

Click **▶ Run my full daily check**. In 2–5 minutes it:
1. reads your demat and mutual fund statements from Gmail (HDFC Bank demat, Aditya Birla Money, CDSL/NSDL/CAMS/KFintech CAS)
2. prices everything live (Yahoo Finance for NSE shares, AMFI for fund NAVs)
3. scores every stock you hold, plus a watchlist, on trend, momentum, RSI, MACD, volume and strength against Nifty
4. ranks mutual funds and tells you whether to HOLD, SWITCH or INVEST MORE in each fund you own
5. scans market news
6. asks the **AI council** (Claude, ChatGPT and Gemini, each allowed to search the web) and combines their answers by vote
7. emails you the report

## One-time setup: open `.env` in Notepad
| Line | Unlocks |
|---|---|
| `EMAIL_APP_PASSWORD` | Reading statements from Gmail and emailing the report. Create one at myaccount.google.com → Security → 2-Step Verification → App passwords. |
| `STATEMENT_PAN` | Opening your statement PDFs, which are locked with your PAN. Only this PC uses it; it never goes into reports, logs or to any AI. |
| `CAS_PASSWORD` | The password you chose when you requested a CAMS or KFintech CAS |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY` | AI council members. Add at least 2 for real consensus. |
| `BREEZE_API_KEY/SECRET` | Optional live auto-trading, ICICI Direct only |

The **Settings & Help** tab shows a health check of what works and how to fix what doesn't.

**Mutual funds:** to get every fund you own, request a CAS once a month. Go to camsonline.com → Investors → Statements → CAS. Choose "All schemes", "Detailed", and set a password, then put that password in `CAS_PASSWORD`. The CAS arrives in Gmail and the next sync reads it.

## How decisions are made
- **Rules first.** Each stock gets a transparent 0–100 score with its reasons. Stop-losses (2×ATR, trailing) and loss caps are fixed rules.
- **AI council second.** A BUY or SELL counts only when 2 of the 3 AIs agree. If you've connected only one AI, it must agree with the rules. A split vote becomes HOLD.
- **The bot's own new buys need both** a rules BUY and an AI-council BUY. Exits never wait for the AI.

## Trading
- **Paper mode** is the default: real prices, simulated money. Start it from the Trading tab. It runs until 15:30.
- Set **trading capital** on the Budget tab. Your current answers leave ₹0 monthly surplus, so the plan gives the bot ₹0 unless you override it.
- **Live auto-trading** needs a broker that offers an API. ICICI Breeze is built in. Your Gmail shows HDFC Bank and Aditya Birla Money accounts, which this version doesn't trade through. For those accounts, the bot advises and you place the order in your broker's app.
- SEBI rules for live API trading: you need a static IP registered with the broker and a 2-factor login every day.
- **EMERGENCY STOP** is on the Trading tab, and EMERGENCY_STOP.bat does the same.

## Command line (optional)
```
python main.py doctor     health check
python main.py sync       read statements from Gmail
python main.py daily      full daily check without the dashboard
python main.py backtest   test the stock rules on past data
```

No tool can avoid every loss. Stop-losses limit losses, and prices can still gap past them. InvestBot is not a SEBI-registered adviser, and you make the final decision on every investment.
