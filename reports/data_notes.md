# Data notes

Written 2026-12-17 by the data-engineer. Everything below describes the **development period only** (through 2023-12-29, the last trading day of 2023). No price dated 2024 or later was read back, printed or summarised.

## 1. Where the prices come from

- **Source:** Yahoo Finance daily bars, fetched with the `yfinance` library (`period="max"`, `auto_adjust=True`). One request per ticker, six requests in total, made once on 2026-12-17.
- **Terms and limits:** Yahoo has no official public data API and publishes no rate limit. `yfinance` reads the same public pages the website uses, and its own documentation says the data is for personal and research use. That fits this project (private research, paper results only). Two consequences: the files in `data/` are not committed or shared, and we keep requests to one per ticker and reuse the saved copy. I did not re-read Yahoo's terms page in this session.
- **No personal details** are sent: no account, no key, no name or email.
- **Saved copies:** two files per ticker under `data/raw/` (with `=` written as `_`): `<ticker>_1d_dev.csv` holds the development period and `<ticker>_1d_locked.csv` holds 2024 onward, because Yahoo sends the whole history in one answer. A development load opens only the first file. Do not open the locked files in a spreadsheet or read them with pandas directly. Always go through `prices.load_daily(...)`, which applies the holdout lock.

## 2. What we have (development period)

| Ticker | Role | First date | Last date | Rows kept | Rows dropped |
|---|---|---|---|---|---|
| QQQ | ETF stand-in for NQ | 1999-03-10 | 2023-12-29 | 6,244 | 0 |
| SPY | ETF stand-in for ES | 1993-01-29 | 2023-12-29 | 7,786 | 0 |
| IEF | ETF stand-in for ZN | 2002-07-30 | 2023-12-29 | 5,393 | 0 |
| NQ=F | Nasdaq 100 futures | 2000-09-18 | 2023-12-29 | 5,882 | 0 |
| ES=F | S&P 500 futures | 2000-09-18 | 2023-12-29 | 5,882 | 0 |
| ZN=F | 10-year Treasury note futures | 2000-09-21 | 2023-12-29 | 5,844 | 0 |

"Rows dropped" counts rows removed by `prices.clean`: a missing, zero or negative open or close, or a repeated date. There were none.

**Panels** (`prices.load_panel` keeps only dates all three tickers share):

- ETF panel: 5,393 rows, 2002-07-30 to 2023-12-29. It starts when IEF starts. No date was lost for being missing in one ETF. With a 250-bar warm-up the first possible signal is in late July 2003.
- Futures panel: 5,840 rows, 2000-09-21 to 2023-12-29. 43 dates were lost because one contract had no bar: 39 from ZN=F (bond-market holidays, plus a hole from 2008-06-20 to 2008-06-30 where Yahoo has no ZN=F data), and 4 from ES=F and NQ=F (three days after 2001-09-11, and 2007-01-02).
- The two panels do not have identical calendars. Since 2002-07-30, 15 dates are in the ETF panel only and 2 are in the futures panel only (2004-06-11 and 2023-11-23, days the stock market was shut but futures traded a short session).

## 3. What `auto_adjust=True` does to ETF prices

An ETF's price drops on the day it pays a dividend, even though the holder lost nothing (they got the cash). `auto_adjust=True` removes those drops by scaling all earlier prices down a little each time a dividend is paid. Open, high, low and close are all scaled the same way.

What that means in practice:

- **Day-to-day percentage moves are right** and include dividends. This is what the strategy uses, so the adjusted prices are the correct choice. Without the adjustment, SPY would show a fake drop on its dividend day, which is the third Friday of March, June, September and December, exactly when futures roll.
- **Price levels are not real.** Old adjusted prices are lower than what actually traded that day. Never use an adjusted ETF price as a dollar price. (The plan already sizes trades from the futures index level, not from ETF prices.)
- **Levels change every time the data is downloaded again**, because each new dividend rescales the whole history. The saved files are a snapshot from 2026-12-17. A refresh may change results in the last decimal places.
- The scaling applied to development-period prices includes dividends paid after 2023. That only multiplies the whole development series by one constant, so percentage moves are unaffected and nothing about the holdout leaks into the signal.
- Futures pay no dividends, so the setting changes nothing for NQ=F, ES=F and ZN=F.

## 4. Futures: how contract rolls show up

A futures contract expires every three months. A "continuous" series like `ES=F` glues one contract after another. When the glue point is not adjusted, the series jumps there by the price difference between the old and new contract. That jump is not a real gain or loss.

Yahoo does not say which contract each bar comes from or what rule it uses. So I checked the development data by comparing each futures series with its ETF, day by day. On a normal day the two move almost together (typical miss: about 5 basis points for ES=F against SPY, 9 for NQ=F against QQQ, 6 for ZN=F against IEF). Roll jumps stand out against that.

### What the data shows

**ES=F and NQ=F**

- **The series is not back-adjusted.** There are jumps at every quarterly expiry.
- **The jump lands on the third Friday and the next trading day**, not before. On those two days the typical miss against the ETF is 30 to 90 basis points. In the 10 trading days before the third Friday, and from the second day after it, the miss is back to normal. Out of 94 quarterly rolls, the largest miss in the surrounding four weeks fell on one of those two days in 86 cases for ES=F and 73 for NQ=F.
- **The size and direction match an unadjusted switch.** The two-day jump is positive when interest rates are above the dividend yield (adding up to about +3% to +4.5% a year in 2006, 2007 and 2023) and negative when rates are near zero (about -2% a year for ES=F in 2009 to 2014). On all other days the futures drift the opposite way by about the same amount, as expected.
- **Volume falls away in the five trading days before the third Friday**, to roughly a fifth to a quarter of normal on the day before, then returns to normal on the third Friday. So Yahoo stays with the expiring contract after most traders have moved to the next one. Prices on those thin days still track the ETF normally.
- **The third Friday's own close is unreliable.** On some rolls the jump is already in Friday's close; on others it arrives on Monday; on a few, Friday's close matches neither side and is undone on Monday (in March 2020 the miss was about +5.8% on the Friday and -6.8% on the Monday).
- **This matters for the strategy's signal.** On those two days, the NQ=F-minus-ES=F move differs from the QQQ-minus-SPY move by 25 to 35 basis points on a typical roll and by more than 90 on one roll in ten. On a normal day it is about 7. That is large enough to create signals that are not real.

**ZN=F**

- ZN does not expire on the third Friday. Its last trading day is about the 19th to 22nd of March, June, September and December.
- **The jump lands on the trading day after that last trading day**, the 20th to 23rd of the month. Measured from the third Friday, that is anywhere from one trading day before it to four trading days after it. In 63 of the 83 rolls since 2003, the largest miss against IEF in the surrounding weeks fell on exactly that day. Typical size: 45 to 75 basis points down in 2003 to 2015, about 25 down in 2016 to 2021, mixed in 2022 and 2023.
- **Volume in ZN=F is close to zero for about 14 trading days before the last trading day** (1 to 2% of normal). Traders leave the expiring Treasury contract at the start of its delivery month, but Yahoo stays on it to the end. So for roughly three weeks in every quarter, ZN=F is the price of a contract almost nobody is trading. Its closes still track IEF in that stretch.
- One thing I cannot explain: volume is back to normal on the last trading day itself, one day before the price jump shows.

### What I can and cannot confirm

Can confirm from the data: there is no back-adjustment; where the jumps land; their rough size and sign; the volume pattern.

Cannot confirm:

- **Which contract any bar is.** "Yahoo follows the front contract until it expires" is my reading of the pattern above, not something Yahoo states.
- **What the third-Friday close of ES=F and NQ=F actually is.** My guess is that it is sometimes the expiring contract's final settlement price, which is fixed at that morning's stock-market open, and sometimes already the next contract. I cannot tell them apart from this data.
- **The exact clock time of each bar's open and close.** The data is consistent with the close being near the 4 pm New York stock close (futures and ETF moves line up on the same day) and the open being shortly after the previous close (the futures' overnight gap is typically 2 to 7 basis points, against 25 to 35 for the ETFs). Treasury futures normally settle an hour before stocks close; the data hints at this for ZN=F (a small part of yesterday's IEF move shows up in today's ZN=F move) but the effect is weak.
- **Anything about 2024 onward.** Not looked at.
- I had no second source (exchange settlement files or single-contract data) to compare against.

### What to do about it

- **Use the ETFs for signal research**, as the spec already decided. They have no rolls.
- **For the futures cross-check, the plan's roll window misses the jumps.** `prices.roll_window_dates(index)` returns the 5 trading days before the third Friday, as the plan asks. Those are the thin-volume days, but the price jumps come on the third Friday and after. I added two optional settings, leaving the default as the plan wrote it:
  - `roll_window_dates(index, days_after=2)` adds the third Friday and the next trading day (the ES=F and NQ=F jumps).
  - `roll_window_dates(index, days_after=5)` adds the third Friday and the four trading days after it, which also covers the ZN=F jump.
  - The lead decides which window the "with and without roll-window trades" report uses. My suggestion is `days_before=5, days_after=5`: ten trading days per quarter, about 16% of all days.
- **Sizing reference:** the primary ETF run uses NQ=F and ES=F closes as the index level for sizing. Roll jumps move that level by under 1% on a normal roll, which rarely changes the hedge count, but the odd third-Friday closes can be several percent off in a crisis (March 2020).

## 5. Other things that could mislead a backtest

- **Futures opens in the early years may not be real trades.** ES=F's open is exactly equal to the previous close on 23% of days in 2003 to 2008, 15% in 2009 to 2015 and 5% in 2016 to 2023 (NQ=F: 15%, 8%, 2%). That looks like a filled-in value. The rule enters at the open, so futures results before about 2016 deserve less trust than later ones. ETF opens do not have this problem.
- **Some futures bars contradict themselves** (the high is below the open or close, or the low is above them): 24 in NQ=F, 10 in ES=F, 17 in ZN=F, all between 2000 and 2011. They are kept, because the strategy uses only open and close. Do not build anything on futures highs and lows from those years without cleaning them first.
- **Zero-volume days are kept:** 5 in NQ=F, 5 in ES=F, 4 in ZN=F. ZN=F also has 7 bars in 2002 to 2005 where open, high, low and close are all the same.
- **Holiday sessions.** ES=F and NQ=F have bars on 26 days when the stock market was closed (mostly 2002 to 2006, plus 2023-11-23). Only two of them survive into the futures panel. They are thin sessions.
- **Missing days.** Stock markets were closed 2001-09-11 to 2001-09-14. ZN=F has the 2008 hole noted above; it sits right on the June 2008 roll.
- **IEF is a stand-in, not ZN.** IEF holds Treasuries with 7 to 10 years left; ZN follows a bond with about 6.5 to 7 years left. ZN=F moves about 0.75 to 0.9 times as much as IEF. IEF's adjusted moves also include its monthly interest payments, which a futures position does not receive in that form.
- **ETF moves include dividends; futures moves do not.** Over a year this makes the ETFs drift up against the futures by roughly the interest rate. Day to day it is under 2 basis points and mostly cancels between the QQQ and SPY legs.
- **Picking instruments in hindsight.** These three ETFs and three contracts were chosen today, knowing they survived and are heavily traded. That is a small bias here because the rule does not pick among many instruments, but it is not zero.
- **The last row of each saved file may be an unfinished day**, because the download ran on 2026-12-17 during the day. It is far inside the holdout and does not touch development results. Before the holdout run, download again after a market close.
- **Rows dropped by cleaning are not errors fixed.** `clean` only removes impossible prices. It does not catch a wrong but plausible price. The largest one-day moves in all six series fall on known crisis dates (2001-01-03, 2008-10-13, 2009-03-18, 2020-03-16), so nothing looked like a bad tick, but I did not check every bar.

## 6. How to repeat this

From the project folder:

```
.venv/bin/python -m pytest tests/data -q
.venv/bin/python -c "from quantdesk.data import prices; print(prices.summarise('SPY'))"
```

`prices.summarise(ticker)` gives the first date, last date, rows kept and rows dropped for the development period. `prices.load_daily(ticker, refresh=True)` downloads a fresh copy (one request).

## Added 2026-12-17 after the variants review

Found by the skeptic, not by the first data check:

- **Four SPY opening prices look wrong.** On 2008-12-16, 2009-10-01, 2016-11-07 and 2017-05-17 the SPY open is 109 to 336 bp away from what QQQ and IWM imply. `clean` does not catch this kind of error (the price is positive, just wrong). Repairing them moves Track A totals by at most $2,000 and changes no result. Not yet checked against a second source.
- **IWM and ^RUT** (used by variant V11) were downloaded during the variants run and were not checked first. Afterwards: no missing days; one bad IWM open on 2002-11-12, before the first trade; IWM closes differ from ^RUT by 20 to 40 bp a day before 2010; late-June index reconstitution days are noisier.
