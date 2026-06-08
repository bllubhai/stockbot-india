# StockBot India — Command Cheat-Sheet

Every command, grouped by what you're trying to do.

> **macOS / Linux** is shown below. On **Windows**: use `python` instead of `python3`,
> and activate the environment with `venv\Scripts\activate` instead of `source venv/bin/activate`.

---

## 1 · One-time setup

| Command | What it does |
|---|---|
| `git clone https://github.com/bllubhai/stockbot-india.git` | Download the project to your computer |
| `cd stockbot-india` | Go into the project folder |
| `bash setup.sh` | Create the environment & install all dependencies *(run once)* |

## 2 · Start a session (every time)

| Command | What it does |
|---|---|
| `cd ~/Desktop/Projects/stockbot` | Open the project folder |
| `source venv/bin/activate` | Switch on the project's Python environment |
| `deactivate` | Exit the environment when you're done |

## 3 · Scan the market

| Command | What it does | Time |
|---|---|---|
| `python3 main.py` | **Nifty 500** — the main 500 stocks | ~6 min |
| `python3 main.py --all` | **Full market** — all ~2,150 NSE stocks | ~25 min |
| `python3 main.py --top 100` | Just the first 100 stocks — quick look | ~1 min |
| `python3 main.py --top 200` | First 200 stocks | ~2 min |
| `python3 main.py --ticker RELIANCE` | Deep dive on **one stock** (swap in any symbol) | ~10 sec |

## 4 · Scan options

| Command | What it does |
|---|---|
| `python3 main.py --workers 4` | Fewer parallel workers — gentler if you hit rate limits |
| `python3 main.py --workers 16` | More workers — faster on a strong connection |
| `python3 main.py --all --workers 4` | Combine any options — full scan, 4 workers |
| `python3 main.py --no-prompt` | Headless — scan & save, skip the budget question |

## 5 · Shortcuts (aliases)

| Command | What it does |
|---|---|
| `stockbot` | One word = full market scan (does setup + activate + `--all`) |
| `stockbot-quick` | One word = quick top-100 scan |

## 6 · Does it actually work? (back-testing)

| Command | What it does |
|---|---|
| `python3 validate_thresholds.py` | Checks whether higher-scored stocks actually beat the market |
| `python3 refit_weights.py` | Measures which factors carry real predictive edge |
| `python3 refit_weights.py --min-days 21` | Same, but require a 21-day forward window |

## 7 · Automate a weekly scan

| Command | What it does |
|---|---|
| `bash scripts/install_scheduler.sh` | Run the scan automatically every Sunday (builds back-test data) |
| `launchctl start com.stockbot.weeklyscan` | Trigger the scheduled scan right now (test it) |
| `bash scripts/install_scheduler.sh --uninstall` | Turn the weekly automation off |

## 8 · Publish / update on GitHub

| Command | What it does |
|---|---|
| `git add -A && git commit -m "what changed"` | Save your changes as a version |
| `git push` | Upload those changes to GitHub |
| `git status` | See what you've changed since the last save |

## 9 · Handy

| Command | What it does |
|---|---|
| *(type)* `50000` | At `Enter your investment budget (₹):` type any amount for an allocation |
| `Ctrl + C` | Stop a scan early at any time |
| `open ~/Desktop/Projects/Advertisement.pdf` | Open a file from the terminal |

---

> Educational / research tool — **not** investment advice. Always do your own research.
