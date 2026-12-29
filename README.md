# StockBot India

**Finds NSE stocks for you, gives a final answer (BUY or DON'T BUY), and then
follows the ones you buy and tells you when to sell.** It runs on your own
computer. No paid services, no API keys, no broker login.

> ⚠️ **Not investment advice.** StockBot is a personal research tool. It is not
> SEBI-registered and it never places an order. Its BUY rule is **on trial**: it has
> not yet proved that it beats a simple index fund. The Scoreboard shows its record,
> losses included.

![The Discover page: one stock at a time, stamped BUY, with the reasons and what to watch out for](docs/discover.png)

![The My stocks page: a stock you own, stamped SELL, with the reason](docs/my-stocks.png)

*The companies in these pictures are invented.*

---

## Start it

```bash
stockbot
```

It gets the newest prices, shows the best picks in Terminal and opens the page in
your browser. Press `Ctrl + C` in Terminal when you are done. Nothing keeps running.

The first update reads every company on NSE and takes about 25 minutes. Later ones
take a minute or two. You can stop it at any time: it carries on where it left off.

New computer? See [Install](#install). All commands are in [COMMANDS.md](COMMANDS.md).

---

## What you can do

| Page | What it is for |
|---|---|
| **Discover** | One stock at a time, best first, with a BUY stamp, the reasons and what to watch out for. Ask about any other company in the search box. |
| **My stocks** | Press **Buy** on a stock after buying it in your broker app. StockBot follows its price and says **KEEP**, **WATCH** or **SELL**, and why. |
| **New on NSE** | Companies that just joined the exchange. They are added to the list by themselves. |
| **Scoreboard** | Did the BUY answers turn out well? Compared with the average stock and a real index fund. |
| **Money plan** | About ten questions, then: what your money should do first, and how much is safe in shares. |
| **All stocks** | Every company with its answer, to sort and filter. |

"Buy" only writes down what you bought. You always buy and sell in your broker's app.

---

## How it decides

Three questions, each answered with a rank from 0 to 100 among all stocks:

1. **Is the company strong?** Growth, profit, cash, debt. Banks are compared with banks.
2. **Is the price fair?** Price against profit, book value and cash earnings.
3. **Is the price rising steadily?** Over 6 and 12 months.

**BUY** means the three together rank in the best 5%, none of the three is weak, and
nothing blocks it. These block a BUY: NSE's watch lists and insolvency lists, fewer
than 6 months of prices, missing facts, losses in 2 of the last 4 years, more than
half of the promoters' shares pledged, and lenders whose bad loans can't be checked.

Everything else is **DON'T BUY**, always with the main reason and what would change it.
News, expert targets and sectors are shown, but they never change an answer.

**SELL** is for long-term owners. It needs a real reason: the company is among the
weakest in two checks in a row, NSE lists it for insolvency, or a big loss together
with a broken trend. One bad day is never enough.

The exact numbers are in [`core/rules.json`](core/rules.json), with the date they were
fixed. If they change, the record starts again from zero.

---

## Is it any good?

Nobody knows yet, and it says so. What was tested before the rule was fixed:

- The old "STRONG BUY" labels did about as well as the average stock.
- Weak companies did worse than average after every one of the 10 old scans. That is
  the best-supported part, so avoiding them comes first.
- The new rule did better than the average stock on most of the old dates, but did not
  reliably beat the index. A few months of data can't prove a rule.

---

## Install

You need **Python 3.11 or newer** and **git**.

```bash
git clone https://github.com/bllubhai/stockbot-india.git
cd stockbot-india
bash setup.sh
source venv/bin/activate
python3 main.py
```

On Windows run `setup.bat`, then `venv\Scripts\activate`, then `python main.py`.

For the one-word command on a Mac, add this line to `~/.zshrc`. Change the folder if yours is
somewhere else:

```bash
alias stockbot="cd ~/Desktop/StockBot/stockbot && source venv/bin/activate && python3 main.py --all"
```

---

## Your data

What you own and your money plan are saved in `data/private/`, on this computer only.
Git ignores that folder, so it can't be uploaded by accident. Every change is also
written to a log there, so a mistake can be undone.

Sources, all free: NSE's daily price files, lists and filings; Yahoo Finance for company
facts; Screener.in to fill gaps; AMFI for the index fund's price; Google News for
headlines. These sites can limit or change their pages. StockBot asks slowly, keeps what
it has read, and tells you when something is missing or old. Their terms allow personal
use at most, so don't republish the data.

If you share StockBot's BUY and SELL answers with other people, SEBI's rules for research
analysts may apply to you. Keep them to yourself.

---

## For developers

`CLAUDE.md` explains how the code is organised. Tests need no internet:

```bash
python3 -m unittest discover -s tests -t .
```

MIT licence, see [LICENSE](LICENSE).
