# StockBot: notes for whoever changes the code

A personal, local tool for one long-term owner of Indian (NSE) shares who is not a
finance expert. It finds stocks, says BUY or DON'T BUY, writes down what the owner
bought, and says KEEP, WATCH or SELL. `README.md` explains it to users.

## What the owner decided (don't undo these)

- One final answer per stock: **BUY** or **DON'T BUY**, never five shades of it.
- **Any size** of company may be a BUY. Small or hard-to-sell ones get a clear warning.
- They invest **long term** and do not know when to sell, so StockBot must say it.
- Alerts appear **only inside the app**. Nothing runs in the background after closing it.
- The voice assistant was removed for good.
- The page has the dark share-certificate look. `stockbot` updates, prints, opens the page.
- "Buy" only records a purchase. No broker login, no orders, ever.

## Rules that keep it honest

1. **A missing number is `None`**, never 0, and it is neither good nor bad.
2. **"The site refused" is never saved as "no data".** `core/net.py` raises `Blocked`.
3. **The rule has a date.** All its numbers are in `core/rules.json`. Changing one means a
   new `name`, and the record starts again from zero.
4. **No claim that the picks beat the market** until the Scoreboard shows it over at least
   12 separate 2-month periods. News, filings, sectors and targets never change an answer.
5. **An incomplete update never replaces a complete one**, and says so.
6. Everything a person reads is short, plain English, with the reason.

## How an update flows (`core/scan.py`)

```
universe        NSE's list, new listings, renames         one file a day
surveillance    insolvency, GSM, ASM, BZ                  watch lists
nse_calendar    holidays, results days, dividends
nse_announcements   filings, serious trouble
nse_daily       one official price file per trading day   data/market/prices/
prices          the same prices, corrected for splits, bonuses and demergers
fundamentals    facts per company (Yahoo, then Screener)  data/market/company.db
  clean_facts   raw answers -> usable figures; units, currencies, old balance sheets
  bank_quality  bad loans and capital from banks' own filings
factors         the seven checks, each scored only on the facts that exist
decide          three ranks (company, price, trend) -> BUY or DON'T BUY, in words
track           saves every verdict, later compares it with an index fund
```

Then `my_stocks` joins `holdings` (what was bought), live `prices`, the two newest checks
and `sell_rules` into KEEP / WATCH / SELL. `money_profile`, `planner` and `portfolio` make
the money plan and suggest amounts. `my_week` writes the summary on My stocks.

`paths` owns every file location and all saving (one step, so a crash can't leave half a
file). `net` and `yahoo` own every download, with shared speed limits.

- **Terminal:** `main.py` decides, `dashboard/display.py` draws (rich).
- **Page:** `web/server.py` (Python's own server, this computer only), `web/api.py` (one
  function per address, decides nothing), `web/static/` (plain HTML, CSS and JS, no build).

## The BUY and SELL rules

Ranks run from 0 to 100. *Company* and *price* are ranked among similar companies (banks
with banks), *trend* among all stocks: 6 and 12-month return divided by how much the price
swings. The mean of the three is ranked again. BUY needs the best 5%, no weak part, and no
blocker (`decide.CODES`, the most important first).

SELL needs a reason that matters to a long-term owner: danger lists, a company among the
weakest 20% in two checks a week or more apart, a weak company whose price stayed under its
200-day average for 60 sessions, or 35% below cost while under that average.

Where the numbers come from:
- Weak companies trailed the average stock after all 10 old scans (May to September 2026).
- Over 2021 to 2026, stocks with the best 20% trend beat the average stock by about 7 points
  in 12 months, and the weakest 40% trailed it. The best 5% were *not* better than the best 20%.
- On 52,140 purchases held for 3 years, the 35% rule improved the worst 1-in-20 result from
  -69% to -39% at almost no cost to the average. Tighter stops cost too much, and selling
  only because the price is under its average would sell 90% of everything.
- None of this proves the BUY rule beats an index fund. That is what the Scoreboard is for.

## Things that will bite you

- NSE's price file for a holiday is the *previous* day's file. Trust the date inside it.
- NSE prices are not corrected for splits. Never compare raw prices across days.
- Yahoo reports Infosys and HCLTech in dollars. `clean_facts` converts them.
- After about 5,000 requests Yahoo starts refusing. One request per company, saved at once.
- `data/scan_history.jsonl` (the old scans) can't be made again. It is read only.
- `data/private/` and `data/track/` are never committed.
- NSE's, Yahoo's and Screener's terms allow little automation: stay slow, ask once, keep it.

## Working on it

```bash
source venv/bin/activate
python3 -m unittest discover -s tests -t .     # no internet needed
python3 main.py --no-page                       # an update and the result
python3 -m core.track                           # the record and the practice run
```

Tests use `paths.set_data_root(tempfile.mkdtemp())` and never touch real data. New
third-party packages need a good reason: there are few on purpose.
