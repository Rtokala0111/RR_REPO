# InvestBot: your trading and mutual fund dashboard

## Start it
Double-click **START_INVESTBOT.bat**. The first run takes 2–3 minutes to install. After that, your browser opens the dashboard at http://127.0.0.1:8777. The dashboard runs only on this PC.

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
