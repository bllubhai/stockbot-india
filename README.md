# StockBot India

**A free, fully-local research tool for the Indian (NSE) stock market.** It scans
every Nifty 500 stock, scores each across **7 research factors** with live data
(Yahoo Finance, Screener.in, news + NSE corporate filings), reads the price chart,
and — once you enter a budget — suggests how to split it across the strongest BUY
signals. Runs entirely on your machine. No paid services, no API keys, no broker.

> ⚠️ **Not investment advice.** StockBot is an educational/research tool. It is not
> SEBI-registered, does not execute trades, and its signals are **not yet proven to
> beat the market** (see [Self-calibration](#self-calibration-the-honest-part)).
> Always do your own research before risking real money.

---

📋 **New here? See [COMMANDS.md](COMMANDS.md) for the full command cheat-sheet** (every
scan mode, options, back-testing, and scheduling — grouped by task, Mac & Windows).

---

## What you get

- A ranked table of every stock with a **BUY / HOLD / SELL** signal + a **data-confidence %**
- **Detailed cards** per BUY: why it scored well, chart read, recent news, NSE filings
- **Red-flag warnings** for SELLs
- A **budget allocation** across the top BUYs (share counts, ₹ amounts, analyst upside)

---

## Quick start

You need **Python 3.10+** and **git**.

### Mac / Linux
```bash
git clone https://github.com/bllubhai/stockbot-india.git
cd stockbot-india
bash setup.sh            # one-time: creates venv, installs dependencies
source venv/bin/activate
python3 main.py
```

### Windows
```bash
git clone https://github.com/bllubhai/stockbot-india.git
cd stockbot-india
setup.bat
venv\Scripts\activate
python main.py
```

After the scan finishes, the tool will prompt:
```
Enter your investment budget (₹): _
```
Type any amount (₹ symbol and commas are stripped automatically) and it will allocate
across the top BUY signals.

---

## Run modes

| Command | What it does | Time |
|---|---|---|
| `python3 main.py` | Default — live NSE Nifty 500 (500 stocks) | ~6 min |
| `python3 main.py --all` | Full NSE equity universe (~2,150 stocks) | ~25 min |
| `python3 main.py --top 100` | First 100 from Nifty 500 | ~1 min |
| `python3 main.py --ticker RELIANCE` | Single-stock deep dive | ~10 sec |

Scans run in parallel across **8 worker threads** by default. Tune with
`--workers N` (e.g. `--workers 4` if you hit Yahoo Finance rate limits, or
`--workers 16` on a fast connection). Timings above are with the default 8.

Convenience aliases (in `~/.zshrc`):
```bash
alias stockbot="cd ~/Desktop/Projects/stockbot && source venv/bin/activate && python3 main.py --all"
alias stockbot-quick="cd ~/Desktop/Projects/stockbot && source venv/bin/activate && python3 main.py --top 100"
```

---

## Web dashboard (local, interactive)

A read-only web view over your latest scan — charts, sectors, and a per-stock deep dive
in the browser. It never scans or trades; run a scan first, then:

```bash
python3 web_dashboard.py        # opens http://localhost:8501
```

Five tabs: **Market Pulse** (KPIs, signal donut, score histogram, movers), **Sectors**
(treemap, avg-score bars, signal heatmap), **Changes** (upgrades/downgrades and biggest
score moves since the last scan), **Explorer** (filterable/sortable table + CSV export),
and **Deep Dive** (factor radar, live candlestick, score history, chart-read, news,
filings). A sidebar filters everything by sector, signal, confidence, or search.

---

## Voice control (hands-free, offline)

Talk to StockBot and it talks back — fully offline (Vosk speech recognition + macOS `say`),
no API keys. Say **"Hey StockBot"** (or **"computer"**), then a command:

```bash
python3 voice.py --wake          # listens; wake word + spoken replies
```

| Say (after waking) | Does |
|---|---|
| "scan the market" | quick scan + spoken summary |
| "full scan" | full NSE scan |
| "summary" / "what's the latest" | speaks the last scan's results |
| "open dashboard" | launches the web dashboard |
| "quit" | turns the assistant off |

**Always-on at login** (macOS launchd service):
```bash
./scripts/voice_service.sh install     # start now + every login
./scripts/voice_service.sh status      # 🟢 / ⚪
./scripts/voice_service.sh stop        # pause   (start = resume)
./scripts/voice_service.sh uninstall   # remove autostart
```

📄 **Full walkthrough:** [docs/VOICE_AND_DASHBOARD_GUIDE.md](docs/VOICE_AND_DASHBOARD_GUIDE.md)
(also available as a [PDF](docs/StockBot-Voice-and-Dashboard-Guide.pdf)).

> The voice features need the optional `streamlit`, `plotly`, `vosk`, and `sounddevice`
> packages (all in `requirements.txt`). The offline speech model (~68 MB) auto-downloads
> on first run. Voice control is macOS-only (uses the built-in `say` voice).

---

## Self-calibration (the honest part)

The signal thresholds and 7-factor weights were originally **hand-picked, never
validated**. Two tools close that loop — both fully local, no cost:

```bash
python3 validate_thresholds.py      # do ≥28 STRONG BUYs actually beat ≥20 BUYs?
python3 refit_weights.py            # which factors carry real forward edge?
```

`validate_thresholds.py` buckets a past scan by signal and measures realised
returns vs the Nifty 50. `refit_weights.py` computes each factor's Information
Coefficient (forward-return rank correlation) and searches for weights that beat
the current ones.

**First run (one 38-day window) was sobering and is worth stating plainly:** the
current composite weights had a slightly *negative* IC — i.e. higher scores did
not predict higher returns. Treat the BUY/SELL labels as a research filter, not a
verdict, until the weights are re-fit against several forward windows.

To accumulate those windows automatically, schedule the headless weekly scan
(native macOS launchd, survives sleep):
```bash
bash scripts/install_scheduler.sh          # weekly Sun 18:00; --uninstall to remove
python3 main.py --no-prompt                # one headless scan by hand
```
Each weekly scan appends a forward-return data point to `data/scan_history.jsonl`.
Re-run `refit_weights.py` monthly; ship new weights only once an improvement holds
across ≥3 windows.

---

## How it works — 7 scoring factors

Each stock is scored across these factors, weighted to a final 0–100 score:

| # | Factor | Weight | What it checks | Fields |
|---|---|---|---|---|
| 1 | **Company Fundamentals** | 20% | Revenue/earnings growth, profit margins, **free cash flow** | 4 |
| 2 | **Industry & Competitive Position** | 10% | Market cap moat, gross margins, beta | 3 |
| 3 | **Macroeconomic Fit** | 5% | Sector tailwinds vs headwinds | 1 |
| 4 | **Market Sentiment & Technicals** | 15% | RSI, 50-DMA, volume, 52-week position | 4 |
| 5 | **Financial Structure** | 15% | Debt/Equity, current ratio, ROE | 3 |
| 6 | **Valuation Metrics** | 20% | P/E, PEG, P/B, **EV/EBITDA** | 4 |
| 7 | **Future Potential** | 15% | R&D-intensive sector, scalable model, analyst target | 2 |

**Total: 21 tracked fields** (banks/NBFCs track 19 — FCF and EV/EBITDA are N/A for them).

Every stock also gets a **data confidence %** showing how many of the 21 fields actually
came back from Yahoo Finance. Missing fields are skipped, never scored as 0 — so a
small-cap with no analyst coverage isn't punished as if it were a bad business.

### Signal thresholds
```
≥ 28  →  STRONG BUY  🟢🟢
≥ 20  →  BUY         🟢
≥ 12  →  HOLD        🟡
≥  5  →  SELL        🔴
<  5  →  STRONG SELL 🔴🔴
```

---

## Live news overlay

Two sources, combined and capped at ±30 added to the score:

**Static feeds** (macro/sector context):
- Economic Times Markets
- MoneyControl
- NDTV Profit
- Business Standard
- LiveMint Markets

**Per-company Google News** (per-stock query, 6h disk cache):
```
https://news.google.com/rss/search?q="{COMPANY}"+NSE+stock&hl=en-IN&gl=IN&ceid=IN:en
```

Sentiment is keyword-based (positive/negative word counts in titles + summaries).

---

## Output

A sortable terminal table per scan with signal, score, data confidence, P/E, ROE,
D/E, sector, plus:

- **Detailed BUY cards** — confidence %, top reason per factor, missing fields, news headlines
- **Red-flag SELL warnings** — what's broken
- **Backtest panel** — how BUYs from ~30 days ago performed (uses the cross-run history layer)
- **Portfolio allocation** — share count, ₹ amount, % of budget, analyst upside per stock
  (max 30% in any one stock, top 7 BUYs, score-weighted)

---

## Data sources (all free, no API keys)

| Source | What it provides |
|---|---|
| Yahoo Finance (`yfinance`) | OHLCV history, fundamentals, analyst targets |
| NSE Archives CSV | Live Nifty 500 list and full NSE equity list (24h cached) |
| Screener.in (scraped) | Fallback fundamentals for sparse yfinance data (24h cached) |
| 5 static RSS feeds | Macro/sector market news |
| Google News RSS | Per-company news, queried per-ticker (6h cached) |

---

## Project layout

```
stockbot/
├── main.py                    Entry point — all CLI modes
├── web_dashboard.py           Launcher for the local web dashboard
├── voice.py                   Offline voice assistant (Vosk + macOS `say`)
├── requirements.txt
├── setup.sh / setup.bat       One-time venv setup
├── watchlist_500.py           Static fallback list (~280 stocks, only used if NSE unreachable)
├── CLAUDE.md                  AI agent context file (read first if you're an LLM)
├── PHASE1_PLAN.md             Multi-phase progress and roadmap
├── README.md                  This file
│
├── docs/                      Web dashboard & voice guide (Markdown + PDF)
│
├── web/                       Local web dashboard (read-only view over the latest scan)
│   ├── app.py                 Streamlit + Plotly UI (4 tabs)
│   └── data.py                Loader over last_scan.json / scan_history.jsonl
│
├── scripts/
│   └── voice_service.sh       Install/start/stop the always-on voice service (launchd)
│
├── core/
│   ├── analyzer.py            7-factor scoring engine + news sentiment
│   ├── nse_loader.py          Live NSE list fetchers
│   ├── portfolio.py           Score-weighted budget allocation
│   ├── history.py             Cross-run scan history + trend + backtest
│   ├── screener.py            Screener.in fallback for sparse fundamentals
│   └── market_timer.py        NSE open/close time helpers (IST)
│
├── dashboard/
│   └── display.py             Terminal UI (Rich library)
│
└── data/                      Auto-created on first run
    ├── last_scan.json         Full results from the most recent scan
    ├── scan_history.jsonl     Append-only log, one record per ticker per scan
    ├── nifty500.json          Cached Nifty 500 list (24h TTL)
    ├── nse_all_stocks.json    Cached full NSE equity list (24h TTL)
    ├── news_cache.json        Per-company Google News cache (6h TTL)
    └── screener_cache.json    Screener.in fundamentals cache (24h TTL)
```

The watchlist is **live-fetched** from NSE on every scan (24h cached). No need to
hand-edit a list of tickers — `watchlist_500.py` is only used if both NSE endpoints fail.

---

## Disclaimer

StockBot uses publicly available data for **educational and analytical purposes only**.
It is not SEBI-registered financial advice. Always cross-check before committing real capital.
Markets carry inherent risk.
