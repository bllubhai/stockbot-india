# StockBot commands

On **Windows** use `python` instead of `python3`, and `venv\Scripts\activate` instead of
`source venv/bin/activate`.

## Every day

| Command | What it does |
|---|---|
| `stockbot` | Update, show the best picks, open the page |
| `Ctrl + C` | Stop. During an update it keeps everything it has read |

## Without the shortcut

First go to StockBot's folder, for example `cd ~/Desktop/StockBot/stockbot`, and run `source venv/bin/activate`.

| Command | What it does |
|---|---|
| `python3 main.py` | Update if there are newer prices, show the picks, open the page |
| `python3 main.py --top 10` | Show 10 picks instead of 5 |
| `python3 main.py --no-page` | The same, without opening the page |
| `python3 main.py --no-prompt` | Update and print only, no questions |

## One stock

| Command | What it does |
|---|---|
| `python3 main.py --ticker TCS` | BUY or DON'T BUY for one company, with the reasons |
| `python3 main.py --ticker "tata motors"` | A company name works too |
| `python3 main.py --terminal` | Discover in Terminal: `B` buy, `S` save, `N` next, `Q` quit |

## Your stocks

| Command | What it does |
|---|---|
| `python3 main.py --mine` | Your stocks with KEEP, WATCH or SELL |
| `python3 main.py --buy TCS --qty 5 --price 2900` | Write down a purchase. Add `--date 2026-12-24` for another day |
| `python3 main.py --sold TCS --qty 5 --price 3100` | Write down a sale |
| `python3 main.py --new` | Companies that joined NSE recently |

These only write things down. You buy and sell in your broker's app.

## Does the rule work?

| Command | What it does |
|---|---|
| `python3 -m core.track` | The record of every answer so far, and a practice run on the old scans |

## Setup and tests

| Command | What it does |
|---|---|
| `bash setup.sh` | First-time setup (Windows: `setup.bat`) |
| `python3 -m unittest discover -s tests -t .` | Run the tests |

## Saving your changes with git

| Command | What it does |
|---|---|
| `git status` | See what changed |
| `git add -A` then `git commit -m "what changed"` | Save a version |
| `git push` | Upload it |

Your purchases, money plan and StockBot's answers are never included: git ignores those folders.
