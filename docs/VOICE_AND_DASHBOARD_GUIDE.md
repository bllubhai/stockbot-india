# StockBot India — Web Dashboard & Voice Assistant Guide

*Everything you can do with the new local web dashboard and the offline voice agent.
All of it runs on your machine — no API keys, no cloud, no internet (after a one-time
speech-model download).*

---

## Part 1 — The Web Dashboard

A local, interactive web view over your **latest scan**. It is **read-only**: it never
runs scans or trades, it just displays `data/last_scan.json` and `data/scan_history.jsonl`
in the browser. Run a scan first (`python3 main.py`), then launch the dashboard.

### Launch it

```bash
cd ~/Desktop/Projects/stockbot
python3 web_dashboard.py
```

It opens in your browser at **http://localhost:8501**. Equivalent: `streamlit run web/app.py`.
Stop it with **Ctrl+C** in the terminal. Run a fresh scan anytime and just refresh the page.

### The four tabs

| Tab | What it shows |
|---|---|
| **🌡️ Market Pulse** | KPI cards (stocks shown, bullish/bearish counts, market breadth), an interactive signal-distribution donut, a score histogram coloured by signal, and tables of the top gainers / losers / highest scores. |
| **🧭 Sectors** | A **sector treemap** (box size = number of stocks, colour = average score), an average-score-by-sector bar chart, and a **sector × signal heatmap** showing each sector's bullish/bearish mix. |
| **📈 Changes** | What moved **since the previous scan**: counts of upgrades / downgrades / new STRONG BUYs, tables of every signal upgrade and downgrade, the biggest score gains and drops, and freshly-appeared STRONG BUYs. (Needs at least two scans on record.) |
| **🔎 Explorer** | The full universe in a sortable table with a score progress-bar column, plus a one-click **CSV download** of whatever you've filtered. |
| **🔬 Deep Dive** | Pick any stock: a **factor radar chart** (all 7 factors), a **live 6-month candlestick** (pulled fresh from Yahoo Finance), a **score-history line** from your accumulated scans, plus the chart-read signals, recent news, and NSE filings. |

### Sidebar filters (apply to every tab)

- **Sector** — show/hide sectors
- **Signal** — STRONG BUY … STRONG SELL
- **Min data confidence %** — hide low-confidence stocks
- **Search** — by company name or ticker

---

## Part 2 — The Voice Assistant

Talk to StockBot, it does the work and **talks back**. Speech recognition is **fully
offline** (Vosk), and the voice is macOS's built-in `say` command. No keys, no cloud.

### One-time setup

1. **Grant microphone permission.** Run it once by hand so macOS shows the mic permission
   popup — click **Allow**:
   ```bash
   cd ~/Desktop/Projects/stockbot
   python3 voice.py --wake
   ```
   On first launch it also downloads a ~68 MB offline speech model into `data/vosk-model/`.
2. You'll hear *"Always on. Say Hey StockBot to wake me."* — it's ready.

### How to talk to it

1. Say the **wake word** to get its attention:
   - **"Hey StockBot"** — it replies *"Yes?"*
   - **"computer"** — the most reliable wake word (use this if "Hey StockBot" ever misses)
2. Then say a **command** within ~8 seconds. It runs the command, talks back, and goes
   back to sleep until you wake it again.

### Voice commands

| Say (after waking) | What it does |
|---|---|
| **"scan the market"** / "run stockbot" | Quick scan (top 100), then speaks a summary |
| **"full scan"** / "scan everything" | Full NSE scan (~25–35 min) |
| **"summary"** / "what's the latest" | Speaks the last scan's results (no rescan) |
| **"open dashboard"** / "show dashboard" | Launches the web dashboard in your browser |
| **"quit"** / "stop listening" | Turns the assistant off |

> **Tip:** say the **full phrases** ("scan the market", "open dashboard") — they recognise
> far better than single words on the small offline model.

### Why "Hey StockBot" is heard as "stock bot"

The small offline model has no word for "stockbot", so internally the wake phrase is
*"hey stock bot"*. The assistant runs in **grammar mode** — recognition is locked to the
command list, which makes it very accurate and turns any unrelated speech into "unknown"
(ignored). This is why random conversation won't trigger a scan.

---

## Part 3 — Always-On Service (autostart at login)

Turn the assistant into a background service that starts automatically every time you log
in and listens for "Hey StockBot" — no terminal needed.

```bash
cd ~/Desktop/Projects/stockbot

./scripts/voice_service.sh install     # enable + start; also starts at every login
./scripts/voice_service.sh status      # is it running?  🟢 / ⚪
./scripts/voice_service.sh stop        # pause it (stays installed)
./scripts/voice_service.sh start       # resume it
./scripts/voice_service.sh logs        # live view of what it's hearing/doing
./scripts/voice_service.sh uninstall   # remove autostart completely
```

### What "quit" does

Saying **"quit"** genuinely turns the service **off** (it does not auto-restart). The
service stays installed, so it **comes back automatically at your next login**. To bring
it back sooner without restarting your Mac, run `./scripts/voice_service.sh start`. To stop
it from ever auto-starting again, run `./scripts/voice_service.sh uninstall`.

### Under the hood

- macOS **launchd** LaunchAgent at `~/Library/LaunchAgents/com.stockbot.voice.plist`
- Runs `voice.py --wake` with `RunAtLoad` (start at login) and `KeepAlive` (restart on crash)
- Logs to `data/voice.log`

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| It hears nothing | System Settings → Privacy & Security → **Microphone** → enable **Python** (or Terminal). Then `voice_service.sh stop && voice_service.sh start`. |
| Wake word keeps missing | Say **"computer"** instead — it's the most reliable trigger. Speak within a few feet of the Mac. |
| `status` says ⚪ right after install | Give it a second and re-check; if still off, look at `data/voice.log`. |
| Want to see exactly what it heard | `./scripts/voice_service.sh logs` — you'll see `heard: "…"` lines as you talk. |
| Dashboard says "No scan data" | Run a scan first: `python3 main.py` (or `python3 main.py --top 100`). |

---

## Files these features added

| File | Purpose |
|---|---|
| `web/app.py` | The Streamlit + Plotly dashboard UI |
| `web/data.py` | Read-only loader over the scan files |
| `web_dashboard.py` | One-command dashboard launcher |
| `voice.py` | Offline voice assistant (Vosk + macOS `say`) |
| `scripts/voice_service.sh` | Install/start/stop/status/logs/uninstall the autostart service |

**Optional dependencies** (in `requirements.txt`): `streamlit`, `plotly` (dashboard);
`vosk`, `sounddevice` (voice). The rest of StockBot runs without them.

---

## Quick reference card

```
WEB DASHBOARD
  python3 web_dashboard.py            open the dashboard  → http://localhost:8501

VOICE — run by hand
  python3 voice.py --wake            always-on, wake-word gated
  python3 voice.py --list-mics       list microphones, then  --mic N
  python3 voice.py --once "summary"  run one command, no mic (testing)

VOICE — always-on service
  ./scripts/voice_service.sh install   enable + autostart at login
  ./scripts/voice_service.sh status    running?
  ./scripts/voice_service.sh stop      pause
  ./scripts/voice_service.sh start     resume
  ./scripts/voice_service.sh logs      live log
  ./scripts/voice_service.sh uninstall remove autostart

SAY (after "Hey StockBot" / "computer")
  "scan the market"   quick scan + spoken summary
  "full scan"         full NSE scan
  "summary"           speak last results
  "open dashboard"    launch the web UI
  "quit"              turn the assistant off
```

*StockBot India is an educational research tool. It is not SEBI-registered financial
advice, does not execute trades, and its BUY/SELL signals are not proven to beat the
market. Always do your own research.*
