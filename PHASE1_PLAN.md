> **Old plan, kept as history.** StockBot was rebuilt in December 2026. How it works now is in
> [CLAUDE.md](CLAUDE.md), and how to use it in [README.md](README.md).

# StockBot — Progress & Roadmap

Last updated: 2026-05-18
Status: **Phase 1 fully shipped** · **Phase 2 in progress** (Screener.in v1+v2 done · chart-read TA layer done + validated + re-weighted)

> Originally `PHASE1_PLAN.md` — kept the filename for git continuity. This file
> now tracks all phase progress, not just Phase 1.

---

## Phase 1 — DONE ✅

All five items from the original plan landed.

| # | Item | Where it lives |
|---|---|---|
| ✅ | Cross-run history layer | `core/history.py`, `data/scan_history.jsonl` |
| ✅ | EV/EBITDA in `score_valuation` | `core/analyzer.py` (factor 6: 3 → 4 fields) |
| ✅ | Free Cash Flow in `score_fundamentals` | `core/analyzer.py` (factor 1: 3 → 4 fields) |
| ✅ | Schema bump v1 → v2 | `core/history.py` `SCHEMA_VERSION = 2` |
| ✅ | Per-company Google News RSS | `core/analyzer.py` `_fetch_google_news`, `data/news_cache.json` |

**Architectural rule (do not break):** history *enriches* results, it never *influences scoring*.
Today's score is a deterministic function of today's data only. History is attached AFTER
scoring as an interpretation layer.

**Bank/NBFC handling:** FCF and EV/EBITDA are skipped with N/A tags for `sector ==
"Financial Services"`. They are NOT counted as missing — `total` for those factors
dynamically drops to 3 so confidence isn't penalized. Same treatment for negative
EV/EBITDA (already flagged via earnings/margin elsewhere).

**Field counts after Phase 1:** non-financials track **21** fields, banks/NBFCs track **19**.
(Pre-existing CLAUDE.md "20" was off-by-one; corrected during the schema-bump pass.)

**News sentiment is now two-source:**
- Static: 5 Indian market RSS feeds (macro/sector context — most stocks get zero hits)
- Per-company: Google News RSS query (catches the long tail), 6h disk cache, ±20 score cap,
  600/process fetch budget. Combined cap still ±30.

---

## Phase 2 — IN PROGRESS

### ✅ Screener.in fallback (v1) — `core/screener.py`

Triggered when yfinance returns None for any of `(marketCap, trailingPE, returnOnEquity,
priceToBook)`. Parses the `#top-ratios` block and merges into the info dict — yfinance
values always win on conflict. 24h disk cache at `data/screener_cache.json` with atomic
writes; empty results are also cached so delisted tickers don't get re-fetched every scan.

**Fields v1 covers (4 yfinance keys):** marketCap, trailingPE, returnOnEquity, priceToBook
(plus currentPrice, dividendYield as bonus).

Smoke test: JBMA (yfinance returnOnEquity=None) → after Screener merge, ROE = 16.1%.
Confidence improved without touching the fields yfinance already had.

### ✅ Screener.in fallback (v2) — `core/screener.py`

Extends v1 with parsers for `#profit-loss`, `#balance-sheet`, `#cash-flow`. Same trigger,
same merge rule (yfinance always wins). Cache schema bumped to `SCHEMA_VERSION = 2`, so
v1 entries are silently invalidated on read.

**New fields v2 fills (5 yfinance keys):**

| Field | Derived from |
|---|---|
| `debtToEquity` | `Borrowings / (Equity Capital + Reserves) × 100` (balance sheet) |
| `revenueGrowth` | latest-vs-prior-year `Sales` (P&L) |
| `earningsGrowth` | latest-vs-prior-year `Net Profit` (P&L) |
| `profitMargins` | `Net Profit / Sales`, latest year (P&L) |
| `freeCashflow` | direct `Free Cash Flow` row (cash-flow table), crores → rupees |
| `enterpriseToEbitda` | `(marketCap + Borrowings) / Operating Profit` — EV ignores cash (not in static HTML); Operating Profit ≈ EBITDA on Indian P&L (pre-D&A, pre-interest) |

**Still NOT covered:** `currentRatio` (current assets/liabilities are bucketed inside
"Other Assets +" / "Other Liabilities +", expanded only via a JS `showSchedule` AJAX call —
not in static HTML), `grossMargins` (Screener doesn't report COGS separately on Indian P&L).

Smoke test: JBMA after v2 → 86% confidence, only `Current Ratio`, `PEG Ratio`, `Analyst
Target Price` missing — i.e. only fields nobody can derive. All 5 new fields populated
cleanly. RELIANCE offline-parse cross-check: revenueGrowth 9.8%, profitMargins 9.06%,
debtToEquity 44.03%, EV/EBITDA 12.33 — all sensible.

### ✅ Chart-read TA layer — `core/technical_analysis.py`

New module that interprets the OHLCV DataFrame like a human reading the chart.
Eleven signals across trend / momentum / volatility / structure / volume / candles,
each producing a `{name, verdict, message}` triple. Surfaced verbatim in the
BUY/SELL cards as a "Chart Read" section, with verdict-coloured bullets.

`analyzer.get_stock_data` window bumped from `3mo` → `1y` so the 200-DMA + 1yr
ATR baseline have enough data. Same single yfinance call.

### ✅ Chart-read validation + per-signal weights — `validate_chart_signals.py`

Built a backtest that for each Nifty 500 ticker:
1. Pulls 2y of price history.
2. Rewinds to T-{30, 60, 90} trading days — no look-ahead.
3. Runs `analyze_chart()` against the truncated frame.
4. Measures excess return vs Nifty 50 from cutoff to today.
5. Aggregates by verdict + by individual signal.

**First-pass result** (equal-weighted confluence): chart layer was net-negative
across all three lookbacks — bullish bucket underperformed bearish by 1.5–5.5pp.

**Cause:** individual signals had wildly different predictive power; the
equal-weight confluence diluted the good ones with the bad ones. Notably:
Volume / Stochastic / Bollinger were strongly positive (edge +6–10pp); Breakout
was **anti-predictive** (−5pp edge — false-breakout phenomenon in Indian
small/mid caps); Candle / MA Cross / OBV were ~zero.

**Fix shipped:** `SIGNAL_WEIGHTS` dict in `core/technical_analysis.py` —
data-driven per-signal weights, Breakout flipped contrarian, useless signals
zeroed. Verdict now derived from the weighted bonus, not raw counts.

**Result after re-weighting** (same backtest, full Nifty 500):

| Lookback | Bull→bear beat-rate gap | Avg excess return gap |
|---|---|---|
| 30d | +8.9pp (n=90 vs n=6) | −1.66pp (bearish sample thin) |
| **60d** | **+40.4pp** (n=71 vs n=7) | **+12.60pp** |
| 90d | +1.9pp | +0.10pp |

The 60-day horizon is where the layer earns its weight: bullish stocks beat
Nifty 50 69% of the time with +9.2pp avg excess; bearish stocks beat it only
29% of the time with −3.4pp excess. Sweet spot matches the natural horizon of
Volume / Stochastic / Bollinger signals.

### ✅ Parallel scanning — `main.py` (Phase 2)

The scan loop now fans out across a `ThreadPoolExecutor` (default 8 workers,
`--workers N` to tune). Per-ticker work is mostly network I/O (yfinance +
Screener + Google News), so threads overlap well despite the GIL.

**Yahoo rate protection** moved from the old per-iteration `time.sleep(0.25)` to
a **global throttle** — `_throttle()` reserves a time-slot under a lock then
sleeps outside it, enforcing `_MIN_CALL_GAP = 0.12s` (~8 req/s) between yfinance
call starts regardless of worker count. The news cache (`analyzer._news_lock`)
and Screener cache (`screener._screener_lock`) are mutex-guarded; `history.enrich()`
runs in the main thread as results land via `as_completed`, so the history index
is never touched concurrently.

**Measured (24-stock benchmark, live yfinance each run):**

| Workers | Time | Speedup |
|---|---|---|
| 1 (sequential) | 97.0s | 1.0× |
| **8 (default)** | **17.4s** | **5.6×** |
| 16 | 13.8s | 7.0× (diminishing returns + higher ban risk) |

Extrapolated to full Nifty 500: **~34 min → ~6 min**. 8 is the default sweet spot.

### ✅ Finance-tuned VADER sentiment — `core/sentiment.py` (Phase 2)

Replaced the flat POSITIVE_WORDS / NEGATIVE_WORDS keyword counts with a VADER
layer boosted by a finance lexicon (Loughran-McDonald-inspired) and phrase
normalisation. Fixes the canonical "debt scores negative inside 'debt reduction'"
bug (now correctly positive), and adds negation/intensifier handling plus
finance terms VADER doesn't know (beat, downgrade, buyback, default, bleed,
selloff). `score_text()` returns net in ~[-3, 3], a drop-in for the old
`pos - neg` scale, so the ±15/±20/±30 caps are unchanged.

### ✅ Chart-read v2 — `core/technical_analysis.py` (Phase 2)

Added 4 signals: **RSI divergence**, **OBV divergence**, **trend-channel**
(least-squares fit + ±2σ band position), and **multi-bar candles** (morning/
evening star, three white soldiers / three black crows). They surface in the
BUY/SELL cards but are **display-only (weight 0)** — the score-bonus weights
were fitted on the original 11 signals, so the new ones stay out of the
weighted sum until a fresh `validate_chart_signals.py` run measures their edge.
This keeps the validated 60-day alpha intact while enriching the read.

### ✅ DCF own-derived target prices — `core/dcf.py` (Phase 2)

2-stage FCF DCF (5y growth at clamped 3–15%, Gordon terminal at 4%, discount
r = 7% + β×5% clamped 10–16%). Mirrors the Screener fallback: fills
`targetMeanPrice` only when yfinance has no analyst target **and** the estimate
is in a sane 0.5×–2.5× band vs price (FCF-DCF is meaningless for heavy-capex
names — RELIANCE prints "fair value" 87% below price). Always attached to the
result as a `dcf` block; the deep-dive panel shows it as a labelled "DCF
cross-check" when in a believable −50%…+150% band, suppressed otherwise so we
don't display model noise. Banks/NBFCs return None (no usable FCF).

### ✅ NSE corporate announcements — `core/nse_announcements.py` (Phase 2)

Folds issuer filings (orders, buyback, bonus, pledging, resignation, insolvency,
rating actions) into the score as a bounded ±8 tilt, surfaced in the cards.

**Design — one bulk fetch, match many.** Per-symbol queries would mean 500 NSE
calls and a fast ban; instead one cookie-seeded call pulls the trailing 7-day
window (~3k records across ~1.4k symbols), builds an in-memory `{symbol: [...]}`
map, and every ticker looks itself up locally. Disk-cached 6h
(`data/announcements_cache.json`), thread-safe (one fetch behind a lock under
the parallel scan), silent on failure (NSE block → empty store → no tilt, no
crash).

**Scoring is sparse by design.** Only material categories move the score (a
category/keyword classifier); routine filings — con-call transcripts, newspaper
copies, investor-meet intimations, SEBI-takeover disclosures — score 0. In
testing ~14% of symbols had a non-zero tilt, so the overlay only speaks when
something real happened. Verified live: RAILTEL +8 (order wins), FLFL −8
(insolvency resolution).

### ✅ Threshold validation backtest — `validate_thresholds.py` (Phase 2)

Built and **run** (the May 1 scan gave a ~38-day realised window to today). Buckets
the 2,138-stock May 1 scan by signal, fetches current prices, and compares
forward returns vs the Nifty 50.

**⚠️ RESULT — the signals did NOT validate in this window:**

| Signal (entry) | n | mean | %>0 | mean excess vs Nifty | % beat Nifty |
|---|---|---|---|---|---|
| STRONG BUY (≥28) | 698 | +0.2% | 39% | +4.1pp | 57% |
| BUY (≥20) | 609 | +0.6% | 41% | +4.6pp | 58% |
| HOLD (≥12) | 589 | +0.7% | 42% | +4.6pp | 59% |
| SELL (≥5) | 197 | +0.3% | 41% | +4.2pp | 57% |
| STRONG SELL (<5) | 42 | **+5.3%** | 62% | **+9.3pp** | 71% |

(Nifty 50 over the window: −4.0%.)

- **No monotonic signal→return relationship.** STRONG BUY (+0.2%) *underperformed*
  BUY (+0.6%) and HOLD (+0.7%). ≥28 and ≥20 are not justified by this data.
- **STRONG SELL was the best bucket** (+5.3%, beat Nifty 71%) — the opposite of
  what the model predicts. Strong hint the composite score is noise (or mildly
  contrarian) over this horizon.
- Every BUY/HOLD/SELL bucket beat the falling index by a near-identical ~4pp —
  i.e. "these stocks fell less than the Nifty," with **no discrimination by
  signal**.

**Caveats (don't over-read):** ONE window only (2026-05-01 → 2026-06-08, 38d), in
a *falling* market; 38d is shorter than the chart layer's validated 60d sweet
spot; STRONG SELL n=42 is thin; survivorship (delisted tickers dropped). But the
headline — no clean signal→return ordering, STRONG BUY ≤ BUY ≤ HOLD — is robust
to those caveats.

**Implication:** the tool is a solid research *aggregator/screener*, but its
BUY/SELL *labels* are not yet shown to predict returns. Treat the score as
context, not a verdict, until this is re-run across more windows and the factor
weights / thresholds are refit to whatever actually carries forward edge. This
is the #1 open item for Phase 2/3.

### ✅ Self-calibration loop — `refit_weights.py` + scheduled scan (Phase 2)

Closes the loop on the backtest above. Two pieces, both free/local:

1. **Headless scan + scheduler** — `main.py --no-prompt` runs without the budget
   prompt; `scripts/weekly_scan.sh` + `scripts/install_scheduler.sh` register a
   macOS launchd job (weekly, survives sleep) that appends one forward-return
   data point per stock to `scan_history.jsonl`. Each week = one more window.
2. **`refit_weights.py`** — pools every (entry-scan → forward-return) window,
   computes each factor's **Information Coefficient** (Spearman rank corr with
   market-relative forward return), and proposes weights ∝ positive IC. Refuses
   to endorse a refit on < 3 windows.

**First run (1 window, 2026-05-01 → today, 38d, 2,136 stocks):**

| Factor | IC | | Factor | IC |
|---|---|---|---|---|
| Fund | **+0.052** | | FinH | −0.024 |
| Macro | **+0.055** | | Sent | **−0.052** |
| Comp | +0.026 | | Fut | −0.037 |
| | | | **Val** | **−0.065** |

- Composite under **current** weights: IC **−0.036** (mildly anti-predictive —
  confirms the threshold backtest).
- Composite under **refit** weights: IC +0.066, +3.2pp top-vs-bottom quintile.
- The cruel irony: **Valuation (−0.065) and Sentiment (−0.052) were the *worst*
  predictors**, yet carry the *highest* current weights (Val 20%, Sent 15%).
  Fundamentals + Macro were the only positive factors.

**But:** ONE window. The refit (Macro 41%, Fund 39%) is almost certainly overfit
to a single falling-market window — Macro at 41% is not a credible durable weight.
The harness correctly flags it provisional and won't ship on <3 windows. This is
the loop working as intended: measure → propose → refuse to overfit.

### Phase 2 — what's left

Nothing blocking. The model-quality work is now a *passive accrual* job: let the
weekly scan run, re-run `refit_weights.py` monthly, and only refit
`core/analyzer.py` weights once an improvement holds across ≥3 windows.

---

## Phase 3 — not started

Multi-week items, mostly LLM/PDF-heavy:

- Annual report PDF ingestion (`pdfplumber`)
- Concall transcript analysis (Trendlyne / Researchbytes scrape)
- Management commentary diff (this quarter vs last)
- LLM-generated investment thesis (local Ollama: `llama3.1:8b` or `qwen2.5:7b`)

---

## Off-limits under "free + local" constraints

- Bloomberg / CapitalIQ
- Reliable FII/DII flow data
- Broker integration (out of scope by design)
- Bloomberg-quality 3-statement forecast model

---

## Rough quality scorecard (as of 2026-05-01)

| Dimension | Where we are | Cap under "free + local" |
|---|---|---|
| Fundamentals breadth | ~75% (FCF added in Phase 1) | ~85% (need FCF trend, dividend, peer data) |
| Valuation quality | ~80% (EV/EBITDA added in Phase 1) | ~90% (need own DCF, peer-relative) |
| Sentiment quality | ~55% (per-company Google News in Phase 1) | ~75% (need real NLP, not keyword counting) |
| Coverage of universe | ~70% (Screener v1 fills small/mid-cap gaps) | ~85% (Screener v2 closes more) |
| Signal validation | ~10% (thresholds still untested) | ~80% (history layer enables it once data accumulates) |
