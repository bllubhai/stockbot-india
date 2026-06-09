# StockBot India — AI Agent Context File

This file exists so any AI agent (Claude, GPT, Gemini, etc.) picking up this project
gets full context immediately without needing to read every source file.

---

## What This Project Does

StockBot India is a **fully local, free-to-run Python tool** for the Indian stock market that:
- Default scan: official **NSE Nifty 500** (live-fetched from NSE indices CSV — exactly 500 stocks)
- Full scan (`--all`): all ~2,150 NSE-listed equities (live-fetched from NSE EQUITY_L.csv)
- Scores each stock across **7 research factors** using live data from Yahoo Finance
- Overlays **live news sentiment** from 5 Indian financial RSS feeds
- Shows a **data confidence %** per stock — missing fields are skipped, not scored as 0
- Outputs clear **BUY / SELL / HOLD** recommendations with full reasoning per factor
- After results, **prompts the user to enter their budget** and allocates it across BUY signals

It does **not** execute trades, connect to a broker, or run on a schedule.
It is a research and advisory tool only.

---

## Project Location

```
~/stockbot/   (wherever you cloned it)
```

---

## How to Run (Shell Aliases — already configured in ~/.zshrc)

```bash
stockbot              # Full NSE scan — all ~2,150 stocks (~35-40 min)
stockbot-quick        # Top 100 from Nifty 500 (~8 min)
```

### Web dashboard (optional, read-only)
```bash
python3 web_dashboard.py        # launches the Streamlit app in your browser
# equivalently:  streamlit run web/app.py
```
A local, interactive view over the **latest** scan (`data/last_scan.json`) with four tabs:
Market Pulse (KPIs, signal donut, score histogram, movers), Sectors (treemap, avg-score bars,
signal heatmap), Explorer (filterable/sortable table + CSV export), and Deep Dive (factor radar,
live candlestick, score-history line, chart-read, news, filings). Run a scan first so there's
data. Code lives in `web/` (`app.py` UI, `data.py` loader). It never scans or trades.

### Voice control (optional, offline)
```bash
python3 voice.py                 # start listening
python3 voice.py --list-mics     # pick an input device, then pass --mic N
python3 voice.py --once "scan"   # run one command from text, no mic (testing)
```
`voice.py` is a fully-offline voice assistant: speech recognition is **Vosk** (a ~40 MB model
auto-downloads on first run to `data/vosk-model/`), microphone capture is **sounddevice**, and
the spoken replies use macOS's built-in **`say`** (no API keys, no cloud). Spoken commands:
"scan"/"run stockbot" → quick scan, "full scan" → `--all`, "summary"/"what's the latest" →
speaks the last scan's summary, "open dashboard" → launches the web UI, "quit" → stop. Scans
are fired via `main.py --no-prompt` (headless, no budget question). The intent matcher
(`match_intent`) and `summarize_last_scan` are pure functions, unit-testable without a mic.
First run triggers a macOS microphone-permission prompt — allow it. vosk/sounddevice are
optional deps (in requirements.txt); the rest of StockBot runs without them.

**Grammar-constrained recognition (important):** the listener runs Vosk in **grammar mode** —
`KaldiRecognizer(model, rate, json.dumps(GRAMMAR))` — constraining output to the `GRAMMAR`
phrase list plus `"[unk]"`. On the small offline model this is the difference between working
and not: free recognition heard "hey stockbot" as "hey stop but" and "open dashboard" as "open
dashwood"; grammar mode pins them to the right phrases and turns random speech into `[unk]`
(ignored). **Every word in `GRAMMAR` must be in the model's lexicon** — the model has no token
for "stockbot", so the wake word is the phrase **"hey stock bot"** (what it hears), and
**"computer"** is included as a rock-solid alternate wake word. Verified end-to-end by
synthesizing each phrase with `say`, recognizing it, and asserting `match_wake`/`match_intent`
(see the closed-loop `say`→`afconvert`→`KaldiRecognizer` test pattern). If you swap in a larger
Vosk model, you can drop grammar mode for free-form recognition.

**Always-on wake word (`--wake`):** `python3 voice.py --wake` stays dormant until it hears
"Hey StockBot" / "computer" (see `WAKE_PHRASES` / `match_wake`), then listens for one command
for `--wake-timeout` seconds (default 8) before sleeping again. This gates the assistant so
random speech can't trigger a scan when it runs all day.

**Autostart at login (`scripts/voice_service.sh`):** installs a launchd LaunchAgent
(`~/Library/LaunchAgents/com.stockbot.voice.plist`, label `com.stockbot.voice`) that runs
`voice.py --wake` with `RunAtLoad`+`KeepAlive`. Subcommands: `install` (enable + start),
`uninstall` (remove), `start`/`stop` (toggle without removing), `status`, `logs` (tails
`data/voice.log`). The plist's Python + project paths are generated from the script's own
location, so it's clone-portable. **Gotcha:** grant Microphone permission by running
`python3 voice.py` manually once *before* `install` — a launchd background agent can't always
raise the TCC mic prompt itself; if the agent gets no audio, approve the venv python under
System Settings → Privacy & Security → Microphone.

**"quit" actually stops the service:** because `KeepAlive` is true, a plain process exit would
be respawned by launchd. So the plist sets `STOCKBOT_SERVICE=1`, and `dispatch("quit")` calls
`_stop_service()` → `launchctl bootout gui/$UID/com.stockbot.voice`, which stops it without a
respawn. Run by hand (no `STOCKBOT_SERVICE`), `_stop_service()` is a no-op and quit just exits.
The plist stays installed, so a voice "quit" turns it off **until the next login** (RunAtLoad)
or an explicit `voice_service.sh start`; use `voice_service.sh uninstall` to disable autostart
entirely.

These aliases are defined in `~/.zshrc`:
```bash
alias stockbot="cd ~/Desktop/Projects/stockbot && source venv/bin/activate && python3 main.py --all"
alias stockbot-quick="cd ~/Desktop/Projects/stockbot && source venv/bin/activate && python3 main.py --top 100"
```

Direct `python3` commands (from inside the project folder with venv active):
```bash
python3 main.py                    # default — live Nifty 500 (500 stocks, ~12 min)
python3 main.py --all              # all ~2,150 NSE-listed equities (~40 min)
python3 main.py --top 100          # first 100 from Nifty 500
python3 main.py --top 200          # first 200 from Nifty 500
python3 main.py --ticker RELIANCE  # deep dive single stock
python3 main.py --ticker TCS
```

---

## File Structure

```
stockbot/
├── main.py                  ← Entry point. All CLI modes handled here.
├── requirements.txt         ← Python dependencies
├── setup.sh / setup.bat     ← One-time venv setup scripts
├── watchlist_500.py         ← Static offline fallback (~280 stocks, only used if NSE is unreachable)
├── CLAUDE.md                ← This file
│
├── core/
│   ├── analyzer.py             ← 7-factor scoring engine + news sentiment (main logic)
│   ├── nse_loader.py           ← Two NSE fetchers: fetch_nifty500() and fetch_all_nse_stocks()
│   ├── portfolio.py            ← Budget allocation across BUY signals
│   ├── history.py              ← Cross-run history: enrich results with trend, backtest BUYs
│   ├── screener.py             ← Screener.in fallback for sparse yfinance data (Phase 2)
│   ├── technical_analysis.py   ← Chart-read signals (MA cross, MACD, Bollinger, S/R, breakouts, OBV, candles)
│   └── market_timer.py         ← NSE open/close time helpers (IST)
│
├── dashboard/
│   └── display.py           ← All terminal output via Rich library
│
└── data/
    ├── last_scan.json        ← Full results saved after every scan (overwritten)
    ├── scan_history.jsonl    ← Append-only log of every scan; one record per ticker per scan
    ├── nifty500.json         ← Cached Nifty 500 list (auto-refreshes every 24h)
    ├── news_cache.json       ← Per-company Google News, 6h TTL
    ├── screener_cache.json   ← Screener.in fundamentals fallback, 24h TTL
    └── nse_all_stocks.json   ← Cached full NSE list (auto-refreshes every 24h)
```

### Important note on `watchlist_500.py`
This file is a **last-resort offline fallback** with ~280 hand-typed Nifty 500 entries. It is
only used if **both** NSE fetches fail (Nifty 500 CSV and the full equity CSV). Default and
`--all` modes always pull live from NSE — no static maintenance needed. Stale entries that
were causing 404s (`INFOSYS.NS`, `TATAMOTORS.NS`, `ZOMATO.NS`, `MINDTREE.NS`, etc.) have been
replaced with current symbols (`INFY.NS`, `TMCV.NS`/`TMPV.NS`, `ETERNAL.NS`, `LTIM.NS`).

---

## CLI Modes (`main.py`)

| Flag | Behaviour |
|---|---|
| *(no flag)* | Live-fetch official **NSE Nifty 500** list (500 stocks) and scan all of them |
| `--all` | Live-fetch the **full NSE equity list** (~2,150 stocks) and scan all of them |
| `--top N` | Take first N stocks from whichever list was fetched (default: from Nifty 500) |
| `--ticker SYMBOL` | Single-stock deep dive — full factor breakdown + missing data column |

After every scan (any mode), the tool prompts:
```
Enter your investment budget (₹): _
```
The user types any amount (commas and ₹ symbol are stripped automatically).
Portfolio allocation is then shown for that exact budget.

---

## The 7 Scoring Factors

Each scoring function signature:
```python
(score, reasons, missing_fields, fields_available, fields_total)
```

| # | Factor | Weight | Yahoo Finance fields used | Fields tracked |
|---|--------|--------|--------------------------|----------------|
| 1 | Company Fundamentals | 20% | revenueGrowth, earningsGrowth, profitMargins, **freeCashflow** (+ totalRevenue for FCF margin) | 4 |
| 2 | Industry & Competitive Position | 10% | marketCap, grossMargins, beta | 3 |
| 3 | Macroeconomic Fit | 5% | sector | 1 |
| 4 | Market Sentiment & Technicals | 15% | price history → RSI, 50-DMA, volume, 52-week position | 4 |
| 5 | Financial Structure | 15% | debtToEquity, currentRatio, returnOnEquity | 3 |
| 6 | Valuation Metrics | 20% | trailingPE / forwardPE, pegRatio, priceToBook, **enterpriseToEbitda** | 4 |
| 7 | Future Potential | 15% | sector/industry (R&D proxy), targetMeanPrice | 2 |

**Total tracked fields: 21** (banks/NBFCs track **19** — FCF and EV/EBITDA are skipped as N/A
for `sector == "Financial Services"`. They are NOT counted as missing — `total` for those
factors dynamically drops to 3 so confidence isn't penalized. Negative EV/EBITDA also drops
total to 3 since it's already flagged via earnings/margin.)

Score formula:
```
final_score = (f1×0.20) + (f6×0.20) + (f4×0.15) + (f5×0.15) + (f7×0.15) + (f2×0.10) + (f3×0.05)
            + news_sentiment_overlay  (range: −30 to +30)
```

Signal thresholds:
```
≥ 28  →  STRONG BUY  🟢🟢
≥ 20  →  BUY         🟢
≥ 12  →  HOLD        🟡
≥  5  →  SELL        🔴
<  5  →  STRONG SELL 🔴🔴
```

---

## Data Confidence System

**The problem it solves:**
Previously, any missing Yahoo Finance field defaulted to `0`, which scored identically to
a genuinely bad value. A small-cap with no analyst coverage was penalised the same as a
money-losing company. This was unfair and produced misleading signals.

**How it works now:**
- Every scoring function tracks `fields_available` and `fields_total`
- If a field is `None` or `NaN` from Yahoo Finance, it is **skipped entirely** — not scored
- `confidence = (total fields available across all 7 factors / 21) × 100` (banks/NBFCs: ÷ 19)
- The result dict always includes `confidence` (int 0–100) and `missing_data` (list of field names)

**Confidence color coding in the results table:**
```
Green  ≥ 80%  — data complete, trust the score
Yellow 50–79% — partial data, use with caution
Red    < 50%  — very limited data, treat as rough estimate only
```

**Common missing-field patterns:**
| Stock type | Typically missing |
|---|---|
| Banks / NBFCs | Debt/Equity Ratio, Current Ratio, Gross Margins |
| New IPOs < 1yr | Earnings Growth, PEG Ratio, Return on Equity |
| Loss-making | P/E Ratio, Profit Margins |
| No analyst coverage | Analyst Target Price, PEG Ratio |
| Delisted / bad ticker | Everything — confidence = 0%, signal = STRONG SELL |

A 0% confidence score with STRONG SELL means Yahoo Finance returned no data at all —
it does not mean the stock is actually bad.

---

## News Sentiment System

**Two sources, augmenting each other** (combined score capped at ±30):

### Source 1 — 5 static RSS feeds (macro/sector context)

Fetched with browser User-Agent via `requests`, then parsed by `feedparser`:
```
Economic Times Markets    https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms
MoneyControl              https://www.moneycontrol.com/rss/buzzingstocks.xml
NDTV Profit               https://feeds.feedburner.com/ndtvprofit-latest
Business Standard         https://www.business-standard.com/rss/markets-106.rss
LiveMint Markets          https://www.livemint.com/rss/markets
```

**Why `requests` is used before `feedparser`:**
`feedparser.parse(url)` sends no User-Agent header — all 5 sites block it and return empty
responses. Fetch with `requests.get(url, headers=_RSS_HEADERS)` first, then pass
`response.content` to `feedparser.parse()`. Do not undo this.

**Dead feed (do not restore):** `feeds.reuters.com` no longer resolves. Replaced with LiveMint.

**Matching logic:** company matched by ticker symbol or meaningful words from the company
name (strips "limited", "industries", "india", "ltd", "corp" before matching). Most stocks
get zero hits because the feeds are general-market — that's why source 2 exists.

### Source 2 — Per-company Google News RSS (Item 3, Phase 1)

Per-stock query against Google News:
```
https://news.google.com/rss/search?q="{company_name}"+NSE+stock&hl=en-IN&gl=IN&ceid=IN:en
```
The query uses quoted company name + "NSE stock" to anchor results to the right company
(reduces false positives like "Asian Paints" matching paint articles globally). Every result
is presumed about the company — no per-article matching needed (the query already filters).

**Disk cache: `data/news_cache.json`**
```json
{
  "RELIANCE.NS": {
    "fetched_at": "2026-05-01T10:56:20",
    "score": 8,
    "headlines": ["✅ ...", "⚠️ ..."]
  }
}
```
TTL 6 hours (24h is too stale for news; 1h is too aggressive on Google). After day 1, most
re-scans should be 70%+ cache hits. Atomic write via `tmp + replace` so a corrupt write can't
nuke the file.

**Per-process fetch budget: 600.** Covers a full Nifty 500 scan with margin. After exhausted,
silently skip — static feeds still cover that ticker. The budget is per-process, not
per-cache: across a few `--all` runs the cache fills up incrementally.

**Score caps (recalibrated in Phase 2 for the VADER scorer):**
- Per article: ±15
- Google News total: **±10** (was ±20)
- Combined news score: **±15** (was ±30) — `_NEWS_COMBINED_CAP` in `analyzer.py`

Why tightened: the finance-tuned VADER scorer (`core/sentiment.py`) finds sentiment in
far more headlines than the old keyword matcher, so it saturated the old ±20/±30 caps
constantly and news dominated the ~27-point factor sum (RELIANCE flipped BUY→STRONG BUY
on news alone). The smaller caps keep news a meaningful *tilt* rather than the headline
driver. **Known characteristic:** even at ±15, well-covered stocks still tend to hit the
cap (VADER rarely returns exactly neutral) — news is effectively a ±15 binary tilt. A
future refinement is non-saturating scaling (scale by article count / confidence) instead
of a hard clip; defer until the scoring thresholds themselves get backtested.

**Failure handling:** any HTTP/parse failure on the Google call returns `(0, [])` — that
ticker still gets the static-feed score for the scan. No retry, no crash.

**Known limitations:**
- Reads titles + RSS summaries only, not full article text
- Sentiment scoring is finance-tuned VADER (`core/sentiment.score_text`) — VADER + a
  finance lexicon + phrase normalisation. Handles negation/intensifiers and finance terms;
  `"debt reduction"` now scores correctly positive. (Replaced the old keyword counter.)
- If no articles mention the company in either source, news score = 0 (neutral)

---

## NSE Stock List Loader (`core/nse_loader.py`)

Two fetchers, both live from NSE:

### `fetch_nifty500()` — default mode
Fetches the official **NSE Nifty 500** index constituents from:
```
https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv
```
- No session/cookie dance needed (this CSV is freely accessible)
- Columns are stripped of leading whitespace (NSE CSV quirk)
- Cache: `data/nifty500.json`, 24-hour TTL

### `fetch_all_nse_stocks()` — `--all` mode
Fetches the complete NSE equity list from:
```
https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv
```

**Session flow:**
1. Hit NSE homepage first to seed session cookies (NSE requires this)
2. Wait 1.5 seconds
3. Fetch the CSV with Referer header set to NSE market data page
4. **Strip leading whitespace from column names** — NSE ships them as `' SERIES'`, `' ISIN NUMBER'`, etc. Without `df.columns = df.columns.str.strip()` the SERIES filter raises KeyError and the loader silently falls back to the static list (this was the bug behind the "only ~280 stocks" symptom).
5. Filter for `SERIES == "EQ"` (regular equities only, excludes debt/ETF series)
6. Build `{"TICKER.NS": "Company Name"}` dict

**Caching:**
- Saved to `data/nse_all_stocks.json` with a timestamp
- Re-used for 24 hours before re-fetching
- If fetch fails for any reason, falls back to `watchlist_500.py` static list

---

## Screener.in Fallback (`core/screener.py`) — Phase 2

**Why it exists:** small/mid-cap stocks frequently come back from yfinance with critical
fundamentals missing (often P/E, ROE, marketCap return None). Without a fallback those stocks
get a low data confidence and a misleadingly weak score. Screener.in publishes the same data
on its company page; we scrape the **top-ratios block** to fill yfinance gaps.

**URL pattern:** `https://www.screener.in/company/{SYMBOL}/consolidated/`
(strip `.NS` from the ticker; uppercased symbol).

**Fields covered (v1 — `#top-ratios` block):**
| Screener label | Yfinance key filled | Unit conversion |
|---|---|---|
| Market Cap | `marketCap` | crore × 10⁷ → rupees |
| Current Price | `currentPrice` | ₹ → float |
| Stock P/E | `trailingPE` | direct |
| Book Value | (used to derive `priceToBook`) | currentPrice / bookValue |
| Dividend Yield | `dividendYield` | percent → fraction |
| ROE | `returnOnEquity` | percent → fraction |

**Fields covered (v2 — `#profit-loss`, `#balance-sheet`, `#cash-flow` tables):**
| Yfinance key filled | Derivation |
|---|---|
| `debtToEquity` | `Borrowings / (Equity Capital + Reserves) × 100` (balance sheet) |
| `revenueGrowth` | latest-vs-prior-year `Sales` (P&L) |
| `earningsGrowth` | latest-vs-prior-year `Net Profit` (P&L) |
| `profitMargins` | `Net Profit / Sales`, latest year (P&L) |
| `freeCashflow` | direct `Free Cash Flow` row (cash-flow table), crores → rupees |
| `enterpriseToEbitda` | `(marketCap + Borrowings) / Operating Profit`. EV ignores cash (bucketed inside "Other Assets +" — not in static HTML). Operating Profit ≈ EBITDA on Indian P&L (it's pre-D&A, pre-interest; Sales − Expenses, with Depreciation deducted later to reach PBT). |

Cache schema bumped to `SCHEMA_VERSION = 2` when v2 landed — v1 cache entries are silently
ignored on read and re-fetched.

**Fields STILL NOT covered (genuinely unavailable from the static HTML):**
- `currentRatio` — current assets/liabilities are aggregated inside `Other Assets +` /
  `Other Liabilities +`. Expanding them fires a JS `Company.showSchedule` AJAX call;
  not worth a second HTTP request per stock for one field.
- `grossMargins` — Screener's Indian P&L lumps everything into `Expenses`, no separate COGS.
- `beta`, `pegRatio`, `targetMeanPrice` — none of these are reported on Screener at all.

**Trigger condition (in `analyzer.get_stock_data`):**
```python
critical = ("marketCap", "trailingPE", "returnOnEquity", "priceToBook")
if any(_get(info, k) is None for k in critical):
    screener = fetch_screener_data(ticker)
```
Large-caps with full yfinance data skip the call entirely. Sparse-data stocks pay the cost.

**Merge rule:** yfinance values always win. Screener fields only fill where yfinance returned
None — never overwrites real yfinance data.

**Caching:** `data/screener_cache.json`, 24h TTL (fundamentals don't move daily). Empty
results are also cached so we don't retry delisted/broken tickers every scan. Atomic write
via `tmp + os.replace`.

**Per-process budget:** 600 fetches max per scan (covers Nifty 500 with margin). After
exhausted, silent fall-through — yfinance data still there.

**Failure handling:** any HTTP/parse failure returns `{}`. Yfinance data is unaffected.

**Politeness:** Screener has been scrape-tolerant in our testing. We rely on the existing
0.25s sleep between yfinance calls in the main loop to space out Screener requests too.
If Screener starts returning 429s, add an explicit sleep inside `fetch_screener_data`.

**Known data divergences from yfinance:**
- Banks/financial services may show P/E from standalone vs consolidated reporting (HDFCBANK
  showed yfinance 17.5 vs Screener 15.6 in our smoke test — same ballpark, treat as
  confirmation rather than authoritative truth).
- Live yfinance prices update intraday; Screener prices may lag by ~15 min.

---

## Chart Analysis Layer (`core/technical_analysis.py`)

**What it does:** reads the same OHLCV DataFrame a human reads off a price chart
and emits sentence-form interpretations — no images, no LLM, just pandas math on
the price history we already fetch.

**Why it's separate from `score_sentiment`:** `score_sentiment` is locked into the
±15 weight slot of the factor sum. The chart-read layer is a richer, ~11-signal
read that surfaces verbatim in the BUY/SELL cards. Its net direction also feeds
back into `score_sentiment` as a small confluence bonus (capped ±10), so the
recommendation reflects the chart, but the chart-read text remains the primary
UI surface.

**Signals (each returns `{name, verdict, message}` or `None` on insufficient data):**

| Family | Signal | What it checks |
|---|---|---|
| Trend | MA Cross | Golden/death cross in last 30 sessions (50 vs 200 DMA), else current configuration |
| Trend | Price vs MAs | Where current price sits relative to 50-DMA and 200-DMA |
| Momentum | MACD | 12/26/9 MACD line vs signal — crossover detection over last 10 sessions |
| Momentum | Stochastic | 14-day %K — overbought/oversold zones |
| Volatility | Bollinger | Position within 20-day, 2σ bands (0=lower, 100=upper) |
| Volatility | ATR Regime | 14d ATR vs 1yr median — vol regime (compression vs blow-out) |
| Structure | Support/Resistance | Nearest pivot high above + pivot low below current price |
| Structure | Breakout | 30-day high/low breaks, volume-aware |
| Volume | OBV | On-Balance Volume trend over last 20 sessions (accumulation/distribution) |
| Volume | Volume | Latest bar's volume vs 20d average, in the context of the day's close |
| Candles | Candle | Hammer / shooting star / bullish-or-bearish engulfing / doji on last 1-2 bars |

**Master entrypoint:** `analyze_chart(hist)` returns:
```python
{
  "signals":        [ {name, verdict, message}, ... ],
  "bullish_count":  int,
  "bearish_count":  int,
  "neutral_count":  int,
  "net":            bullish - bearish,
  "verdict":        "bullish" | "bearish" | "neutral",
  "score_bonus":    int — +/-10 added to score_sentiment based on net direction
}
```

**Score-bonus formula (capped ±10):** each signal contributes `weight × direction`
to a running total, then clipped. Weights are **empirical**, derived from the
backtest in `validate_chart_signals.py` (30/60/90-day market-relative returns
vs Nifty 50 across the full Nifty 500). See `SIGNAL_WEIGHTS` in
`core/technical_analysis.py`:

| Signal | Weight | Avg edge (bullish−bearish excess, all lookbacks) | Note |
|---|---|---|---|
| Volume | +3 | +9.9pp | strongest signal |
| Stochastic | +3 | +7.5pp | oversold-bounce alpha |
| Bollinger | +2 | +6.0pp | band position predictive |
| MACD | +1 | +1.6pp | weak but consistent |
| Breakout | **−2** | **−5.0pp** | **contrarian — false-breakout phenomenon in Indian small/mid caps** |
| Candle | 0 | mixed | 5–10d signal; wrong horizon |
| MA Cross | 0 | ~0 | describes state, no forward predictive |
| Price vs MAs | 0 | ~0 | same |
| OBV | 0 | ~0 | too noisy across windows |
| Volatility, S/R | 0 | small n | sample too thin to weight |

Direction multiplier: `bullish` → +weight, `bearish` → −weight,
`caution` → −0.5×weight (overextended states).

`verdict` is derived from the bonus: `≥+3 → bullish`, `≤−3 → bearish`, else neutral.

**Validation status (Nifty 500 backtest, ran 2026-05-17, see `validate_chart_signals.py`):**
After applying these weights, the layer adds genuine market-relative alpha,
especially at the 60-day horizon — bullish-verdict stocks beat Nifty 50
**69% of the time** with +9.2pp avg excess return; bearish-verdict stocks
beat Nifty 50 only **29% of the time** with −3.4pp excess. A +40pp beat-rate
gap. The 30d window shows a smaller positive gap (+8.9pp beat-rate, n=6 bearish
sample is thin); 90d is roughly flat as signal value decays. **Sweet spot is
~2 months out**, which matches the natural horizon of Volume / Stochastic /
Bollinger signals.

**Fetch window matters:** `analyze_chart` needs ≥200 bars for the MA-cross signal
and ~60 bars minimum for the ATR-regime signal. `analyzer.get_stock_data` now uses
`period="1y"` (was `"3mo"`) for exactly this reason. yfinance returns the whole
window in one HTTP call, so this isn't measurably slower than `3mo`.

**Architectural rule:** `core/technical_analysis.py` does NOT import from
`analyzer.py` or anything that depends on it — it's a pure pandas computation
layer that can be unit-tested with a synthetic DataFrame.

**Display:** rendered as a "Chart Read" section inside each BUY card
(`render_buy_recommendations`) and SELL card (`render_sell_warnings`), via the
`_format_chart_read` helper. Verdicts are color-coded: bullish=green,
bearish=red, caution=yellow, neutral=dim.

---

## Scan History Layer (`core/history.py`)

**Architectural rule (do not break this):** history *enriches* results, it never *influences scoring*.
A score is a deterministic function of today's data alone. History is attached AFTER scoring as
an interpretation layer. If past scores fed back into today's score, you'd get runaway feedback
loops (today's BUY → "consistency bonus" → tomorrow's STRONG BUY → "consistency bonus" → …).

**Storage:** `data/scan_history.jsonl` — JSON Lines, append-only, one record per ticker per scan.

**Schema (v2 — bumped when FCF + EV/EBITDA landed; total fields 20 → 22):**
```json
{
  "schema_version": 2,
  "scan_date":      "2026-05-01T15:30:00",
  "ticker":         "RELIANCE.NS",
  "signal":         "BUY",
  "score":          24.3,
  "confidence":     85,
  "price":          2845.50,
  "factor_scores":  {"Fund": 35, "Comp": 28, "Macro": 15,
                     "Sent": 45, "FinH": 30, "Val": 28, "Fut": 25}
}
```
Bump `SCHEMA_VERSION` in `core/history.py` when factor field counts change. Backtests can then choose same-schema-only or accept cross-schema noise.

**`HistoryStore` API:**
- `enrich(result)` — mutates one result, attaching a `history` block:
  ```
  trend, score_delta, confidence_delta, price_change_pct,
  consecutive_signal, first_seen, scans_recorded
  ```
  Trend is `↑` / `↓` / `→` based on monotone movement over the last 3 scans, with a fallback to a 1-point delta threshold for the second scan onwards.
- `append_all(results, scan_date=None)` — writes today's records to the JSONL file. Skips records with an `error` key. Returns rows written.
- `backtest(results, days_back=30)` — finds BUYs from a window centred ~N days ago (±3 day tolerance), computes return vs today's prices, returns `{evaluated, winners, win_rate, avg_return, best, worst}`. Empty dict if not enough history yet.

**Where it's wired in (`main.py`):**
1. `HistoryStore` is instantiated once at scan start (cheap — JSONL load is in-memory).
2. `enrich()` runs immediately after each `analyzer.analyze(ticker)`.
3. `append_all()` runs after the scan completes — but BEFORE display, so the in-memory index includes today (matters for the deep-dive path which appends a single ticker).
4. `backtest()` runs once after the scan; result goes to `render_backtest_summary()`.
5. Single-ticker `--ticker` runs also enrich + append, so the history grows even from deep dives.

**UI surface area:**
- `render_results_table` has a "Trend" column (↑/↓/→ + delta).
- `render_buy_recommendations` shows a History line per BUY card: trend, consecutive-signal count, price change since last scan, first-seen date.
- `render_backtest_summary` panel prints below SELL warnings: "30 BUYs from 30d ago — 64% hit rate, avg +2.4%".
- Single-stock deep-dive panel adds a "Trend:" line when prior history exists.

**Why JSONL not JSON:**
Append-only, no parse-rewrite cycle, easy to grep/tail, robust to partial writes. A corrupt line is silently skipped on load instead of nuking the whole file. Storage cost: ~250 bytes/record × 500 stocks/day ≈ 45 MB/year, trivial.

---

## Portfolio Allocation (`core/portfolio.py`)

Triggered after every scan — user is prompted for budget amount.

**Logic:**
- Filters results to STRONG BUY and BUY signals only
- Sorts by score, takes top 7
- Allocates score-weighted budget amounts, hard cap of 30% per stock
- Computes exact share count = `floor(allocation / current_price)`
- Shows analyst target upside % if available

**`portfolio_summary()` takes `budget` as a parameter** — no hardcoded amount anywhere.
The ₹45,000 default in `core/portfolio.py` is never used in practice (always overridden by
the user's input).

---

## Terminal Output (`dashboard/display.py`)

Built with the `rich` library. Key render functions:

| Function | What it shows |
|---|---|
| `render_results_table()` | Full sortable table: signal, score, Data %, price, P/E, ROE, D/E, sector |
| `render_simple_advice()` | Plain-English BUY / SELL / HOLD summary panels |
| `render_buy_recommendations()` | Detailed card per BUY stock: confidence, missing fields, factor breakdown, news |
| `render_sell_warnings()` | Red flag cards for SELL/STRONG SELL stocks |
| `render_portfolio()` | Allocation table: shares, amount, portfolio %, analyst upside |

---

## Data Sources

| Source | What it provides | Cost | API key |
|--------|-----------------|------|---------|
| Yahoo Finance (`yfinance`) | OHLCV history, fundamentals, analyst targets | Free | None |
| NSE Archives CSV | Complete NSE equity list (Nifty 500 + full equity list) | Free | None |
| 5 static RSS feeds | Macro/sector news (Economic Times, MoneyControl, NDTV, Business Standard, LiveMint) | Free | None |
| Google News RSS (per-company) | Per-stock news, 6h cached at `data/news_cache.json` | Free | None |
| Screener.in (scraped, top-ratios block) | Fundamentals fallback for sparse yfinance data, 24h cached at `data/screener_cache.json` | Free | None |

**Everything runs fully locally. No paid services. No API keys.**

---

## Dependencies

```
yfinance        — Yahoo Finance data (price history, fundamentals, info)
pandas          — DataFrame operations on price history
numpy           — numerical helpers (currently minimal usage)
requests        — HTTP fetching for NSE loader and RSS feeds
beautifulsoup4  — Screener.in HTML parsing (core/screener.py)
rich            — terminal UI tables, panels, progress bars
feedparser      — RSS XML parsing (content passed from requests, not fetched directly)
colorama        — terminal colour support on Windows
pytz            — IST timezone for market status display
```

---

## Known Gaps / Future Improvements

> See `PHASE1_PLAN.md` (renamed in spirit to a multi-phase roadmap) for the full ranked
> backlog with effort estimates. Quick highlights:

1. ~~**NSE Corporate Announcements**~~ ✅ **DONE (Phase 2)** — `core/nse_announcements.py`.
   One bulk fetch of NSE's 7-day announcements feed → in-memory `{symbol: [...]}` map
   (avoids per-stock calls/bans), 6h disk cache (`data/announcements_cache.json`),
   thread-safe, silent on failure. A sparse category classifier adds a bounded **±8**
   score tilt only for material filings (orders, buyback, pledging, insolvency, rating
   actions); routine filings score 0. Score now = factor sum + news (±15) + announcements
   (±8). Surfaced as "NSE Filings" in cards + deep-dive.

3. ~~**Parallel scanning**~~ ✅ **DONE (Phase 2)** — `ThreadPoolExecutor` in `main.py`
   (default 8 workers, `--workers N` to tune). Global `_throttle()` keeps yfinance
   request rate Yahoo-safe; news/Screener caches are lock-guarded. Measured 5.6×
   speedup at 8 workers (24-stock benchmark: 97s → 17.4s). Full Nifty 500 drops
   from ~34 min to ~6 min. 16 workers gives only 7× (diminishing returns + higher
   ban risk), so 8 is the default.

4. ~~**Real NLP for sentiment**~~ ✅ **DONE (Phase 2)** — `core/sentiment.py`: finance-tuned
   VADER (lexicon boost + phrase normalisation). "debt reduction" now scores positive.
   News caps tightened ±20/±30 → ±10/±15 so the stronger scorer doesn't dominate the
   factor sum. Also done in Phase 2: chart-read v2 signals (display-only) and DCF
   target prices (`core/dcf.py`).

5. **Threshold validation backtest**
   The history layer (`core/history.py`) already supports `backtest()`. Use it to verify
   `≥28 = STRONG BUY` actually outperforms `≥20 = BUY`. Defer until enough v2-schema records
   accumulate (a few weeks).

6. **Deprecate `watchlist_500.py` entirely**
   Now that both `fetch_nifty500()` and `fetch_all_nse_stocks()` pull live from NSE,
   the static file is rarely exercised. It could be deleted once we're confident the
   two NSE endpoints are stable across network conditions.

---

## Important Constraints

- Yahoo Finance rate-limits aggressive requests. The scan is parallel (Phase 2 — `ThreadPoolExecutor`, default 8 workers in `main.py`). Rate protection is now a **global throttle** (`_throttle()` in `main.py`, `_MIN_CALL_GAP = 0.12s` between yfinance call starts ≈ 8 req/s ceiling), NOT the old per-iteration `time.sleep(0.25)`. **Do not remove the throttle.** If Yahoo starts returning 429/empty data, lower `--workers` or raise `_MIN_CALL_GAP`. The news cache (`analyzer._news_lock`) and Screener cache (`screener._screener_lock`) are mutex-guarded so they're safe under parallel scan — do not remove those locks.
- The NSE EQUITY_L.csv fetch requires hitting the homepage first for session cookies — do not simplify this
- The NSE EQUITY_L.csv ships with leading-space column headers — **do not remove `df.columns = df.columns.str.strip()`** in `nse_loader.py` (this is what was silently dropping us to the 280-stock fallback)
- `feedparser.parse(url)` is blocked by all 5 news sites — **always pass `response.content`**
- `feeds.reuters.com` is a dead domain — do not add it back
- yfinance prints per-ticker 404 spam through the `yfinance` logger — `core/analyzer.py` silences it via `logging.getLogger("yfinance").setLevel(logging.CRITICAL)`. Don't undo this, the messages are noise (we already track failures via `error` keys and the data confidence %).
- `get_stock_data()` treats `.info` failure as non-fatal: if price history loads, the stock is still scored on technical factors (RSI, 50-DMA, etc.) — only stocks where **both** history and info are empty are marked `error`.
- Results are always saved to `data/last_scan.json` after every scan
- NSE Nifty 500 is cached for 24h in `data/nifty500.json`
- Full NSE list is cached for 24h in `data/nse_all_stocks.json`
- The CLI scan output is terminal-only (Rich). An **optional local web dashboard** (`web/`,
  Streamlit + Plotly) is a **read-only viewer** over `data/last_scan.json` +
  `data/scan_history.jsonl` — it never scans, writes, or trades. No database, no broker integration.

---

## Disclaimer

StockBot uses publicly available data for **educational and analytical purposes only**.
It is not SEBI-registered financial advice. Always cross-check before committing real capital.
Markets carry inherent risk.
