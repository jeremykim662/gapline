# Skeptic's review: Track A on development data

Written 2026-12-17 by the skeptic, from the code, the tests and the result files only. I read `RESEARCH_LOG.md` for the rule. I did not read `docs/`, the terminal code, or any price dated 2024 or later (the lock stayed on; I never opened `data/raw/`).

## Verdict

**PASS WITH OBJECTIONS.**

The backtest does what the pre-registered rule says. I found no look-ahead, no rule drift, no holdout leak and no cost mistake. The numbers in the summary files are the numbers the trades give.

That is a statement about the backtest, not about the strategy. **What the backtest shows is no edge.** On the ETF run the average trade makes $27 with an interval from -$122 to +$176, loses money at double costs, loses money in basis points, loses money in 16 of 21 years, and turns negative if the two best trades out of 395 are taken away. The futures cross-check loses money outright. A passing review does not mean the strategy makes money, and here the development data says it does not.

One objection below (number 3) is a real mistake in a label in the summary file. It does not change any number, but it should be fixed before the holdout run.

## 1. My own re-implementation

I wrote the rule again in my own script (`reimpl.py`, in the scratch folder listed at the end). It does not import `strategy.py`, `model.py` or anything under `backtest/`. It uses a different regression method (normal equations instead of `lstsq`), its own "latest futures close on or before" lookup, its own third-Friday calendar, and its own P&L and cost arithmetic.

| Dataset | Their trades | My trades | Match on every field |
|---|---|---|---|
| ETF (primary) | 395 | 395 | **395 of 395** |
| Futures (cross-check) | 418 | 418 | **418 of 418** |

"Every field" means signal day, entry day, exit day, exit reason, direction, hedge count, bars held, roll-window flag (exact), and gap, threshold, b1, notional, gross, cost and net at 1x and 2x (to within one part in a million; the largest difference in gross was $0.0000000001). The counters match too: 573 signals seen and 178 skipped for the ETF run, 605 and 187 for futures. There are no mismatches to explain.

One honest limit: I had read `strategy.py` before writing my script, so where the rule's text can be read two ways I knew which way the builder went. The arithmetic is independent; the reading of the words is not. The places where someone working from the text alone might differ are the six "readings" the builder listed in the run's log entry, mainly (b): a signal at the close that decides an exit is skipped. See objection 5.

## 2. Headline numbers, recomputed from the trades files

I recomputed these from `dev_etf_trades.csv` and `dev_futures_trades.csv`, not from the summary. They agree with the summary to the cent. The bootstrap uses the pre-registered method (10,000 resamples of trades, percentile, seed 0). "bp" is basis points of the Nasdaq leg's size.

| | Trades | Mean net | Total net | Mean net (bp) | 95% interval for the mean | Best 5% of trades |
|---|---|---|---|---|---|---|
| ETF, 1x costs | 395 | $27.43 | $10,833.02 | -9.22 | -$121.86 to $175.69 | 20 trades made $78,633.79, which is 7.26 times the total |
| ETF, 2x costs | 395 | -$45.58 | -$18,004.48 | -20.28 | -$194.64 to $102.54 | not defined (no profit) |
| Futures, all, 1x | 418 | -$130.32 | -$54,471.93 | -17.82 | -$259.48 to -$4.56 | not defined |
| Futures, all, 2x | 418 | -$202.55 | -$84,665.43 | -29.89 | -$331.99 to -$76.80 | not defined |
| Futures, no roll-window trades, 1x | 330 | -$153.25 | -$50,572.15 | -19.46 | -$298.14 to -$9.54 | not defined |
| Futures, no roll-window trades, 2x | 330 | -$225.44 | -$74,395.15 | -31.51 | -$370.51 to -$81.41 | not defined |

Other checks on the files, all passed for every row: net = gross - cost; cost = 2 sides x (10 MNQ x $1.50 + hedge x $2.25); 2x cost is exactly double; bp = dollars / notional x 10,000; entry is after the signal day and exit after entry; no two positions overlap; every |gap| is at or above its threshold; the direction is the opposite sign of the gap. Trades per year (19.3), largest drawdown ($45,689 at 1x) and the yearly totals also match.

Before costs, the ETF trades average +1.85 bp with a standard deviation of 107.5 bp (interval -9.0 to +12.6 bp). So there is nothing there before costs either; costs only decide how negative it is.

## 3. The five kill criteria on development data

These decide nothing here (the holdout decides). This is what the development data says and how firmly.

| # | Criterion | ETF reading | How robust is that reading |
|---|---|---|---|
| 1 | Average net profit per trade must be above zero | $27.43: not dead, barely | **Weak.** In basis points the average is -9.22, so the sign depends on the unit. Take away the best 2 trades and the total is -$3,033. It is negative in 16 of 21 years. See below. |
| 2 | Bootstrap interval must not include zero | -$121.86 to $175.69: **dead** | **Firm.** Every cut I tried either includes zero or sits wholly below it. A different seed and a normal approximation give the same interval within $4. |
| 3 | At least 100 trades (development plus holdout) | 395: fine | Firm on count. But only 88 trades come after micro contracts existed (May 2019), and 61% of all dollars won or lost come from the 83 trades of 2020 to 2023. |
| 4 | Profit must survive 2x costs | -$18,004: **dead** | Fairly firm. Among my cuts it is positive at 2x only for the recent years (2020 to 2023: +$28,661) and for long-Nasdaq trades (+$3,931). Removing the 3 worst trades would bring it to +$1,366. |
| 5 | Best 5% of trades must hold at most half the profit | 7.26 times the total: **dead** | Firm on the wording as coded. The number is huge mostly because the total is close to zero. Read another way (best 5% as a share of all winning dollars) it is 0.45. The wording should be pinned down before the holdout. |

Futures (all trades): 1 dead (-$130.32), 2 the interval is wholly below zero, 3 fine (418), 4 dead, 5 cannot be worked out (no profit). Leaving out roll-window trades changes nothing: it gets slightly worse.

### The cuts behind that table (ETF, 1x costs)

By year of exit: 5 years made money, 16 lost. 2020 made $15,312 and 2022 made $28,445. Every other year together lost $32,924.

| Cut | Trades | Mean net | Total net | Mean net (bp) | Interval for the mean |
|---|---|---|---|---|---|
| Entered before 2019-05-06 (no micro contracts yet) | 307 | -$82.94 | -$25,463 | -15.25 | -$149.70 to -$16.71 |
| Entered on or after 2019-05-06 | 88 | $412.45 | $36,296 | +11.84 | -$187.92 to $1,016.19 |
| 2003 to 2009 | 122 | -$74.50 | -$9,089 | -25.54 | -$145.94 to -$3.97 |
| 2010 to 2019 | 190 | -$88.33 | -$16,782 | -8.34 | -$192.49 to $10.64 |
| 2020 to 2023 | 83 | $442.21 | $36,704 | +12.77 | -$218.93 to $1,078.82 |
| Without 2022 | 374 | -$47.09 | -$17,612 | -12.46 | -$192.95 to $96.86 |
| Without 2020 and 2022 | 343 | -$95.99 | -$32,924 | -14.59 | -$210.82 to $14.60 |
| Long Nasdaq, short S&P | 202 | $92.64 | $18,712 | -1.89 | -$111.47 to $299.98 |
| Short Nasdaq, long S&P | 193 | -$40.83 | -$7,879 | -16.89 | -$249.69 to $168.40 |
| Target exits | 194 | $728.80 | $141,387 | +59.24 | (wins by construction) |
| Stop exits | 92 | -$1,449.05 | -$133,313 | -142.40 | (loses by construction) |
| Time exits | 109 | $25.31 | $2,758 | -18.64 | -$137.00 to $224.57 |
| Without the best 1 trade | 394 | $9.53 | $3,754 | -9.98 | -$132.54 to $150.99 |
| Without the best 2 | 393 | -$7.72 | -$3,033 | -10.83 | -$146.31 to $129.00 |
| Without the best 5 | 390 | -$46.01 | -$17,945 | -12.48 | -$179.51 to $85.90 |
| Without the best 20 | 375 | -$180.80 | -$67,801 | -18.22 | -$297.53 to -$67.69 |
| Without the worst 5 | 390 | $102.84 | $40,108 | -5.73 | -$27.14 to $238.26 |
| Without the 20 largest wins or losses | 375 | $23.65 | $8,868 | -9.22 | -$72.75 to $121.37 |

Splitting by exit reason tells you nothing about an edge: sorting trades by how they ended sorts them by whether they won.

Why dollars and basis points disagree: the trade is always 10 MNQ, and the Nasdaq futures price went from about 1,200 to about 16,000 over the period. A 2022 trade is roughly ten times the size of a 2004 trade. So "mean dollars per trade" is close to "what happened in 2020 to 2023", and "mean bp per trade" is weighted towards early years, where the fixed dollar cost is heavy (about 18 bp a trade before 2010, about 4 bp after 2020). Neither is a fair single number. The pre-registration said this would happen.

The tempting story is "it works since 2019". Three reasons not to believe it yet: it was picked after seeing the results; its interval runs from -$188 to +$1,016; and the futures run over the same years says the opposite (objection 2).

## 4. The seven checks

**1. Look-ahead: none found.** I read the path from prices to every entry and exit. The fit for day t uses moves t-250 to t-1 (`model.py:99`), the gap uses day t's close, entry is the next row's open (`strategy.py:133`), each exit test uses closes up to t+k with the day-t fit (`strategy.py:86-95`), and the exit is the next row's open (`strategy.py:134`). Then I tested the builder's code on the real development data two ways, at 12 cut points per dataset (random rows, plus rows on and just after real exits): (a) run on only the first N rows; (b) scramble every price and every sizing price from row N onward. In all 24 + 24 cases every trade that finished before row N came out identical, and no extra trade appeared.

**2. Rule drift: none found.** The 395-of-395 match from a script written against the log text is the evidence. Small choices the text leaves open and the code makes: linear-interpolation percentile; Python rounding for the hedge; "best 5%" is rounded up (20 of 395); the top-5% share is "not defined" when there is no profit; the six readings (a) to (f) in the run's log entry.

**3. Holdout leak: none found.** The latest date in either trades file is 2023-12-21, the panels end 2023-12-29, and the charts stop at the end of 2023. The only code that opens a raw price file is `prices.py:97`, and everything it returns passes through the lock. `run.py` refuses any period but "dev" before loading. See objection 8 for two hygiene points.

**4. Cost realism: applied correctly; the level is fair to slightly kind.** Every contract on both legs pays $1.00 plus one tick on each side; I checked the formula on all 813 rows. $1.00 is in the range retail brokers charge all-in for a micro contract (the spec already says to confirm it against a real fee schedule). One tick of slippage is reasonable for an order this small, though at the 9:30 bell the MNQ spread can be 2 ticks or more. The 2x column covers that, and the result is already negative at 2x, so worse fills only make the same answer more negative. Section 5 covers the open-fill and dollar-conversion questions.

**5. Fragile profit: yes.** See section 3. The ETF's positive dollar total rests on 2 trades out of 395, or on 2 years out of 21.

**6. Data problems: nothing that changes the result.** ETF bars are clean (no open outside the day's range, no zero-volume days, almost no filled-in opens; the largest moves fall on known crisis days). Two ETF trading days have no NQ=F or ES=F bar (2016-10-10 and 2016-11-11); no trade was signalled on either. The log's clarification says 15 days; that figure counts days missing from the three-contract futures panel, not from the two series the sizing actually uses. Eight ETF trades were signalled on a quarterly third Friday, when the futures close used for sizing is unreliable; together they net -$0.92. The futures data has the problems `data_notes.md` lists (filled-in opens on 8% of NQ=F days and 14% of ES=F days since mid-2002, roll jumps), which is why it is only a cross-check.

**7. Too few trades: enough to see there is no large edge, too few to see a small one.** 395 trades give an interval about $300 wide in total, or about 22 bp. For the holdout, see objection 7.

## 5. Fills at the open and the dollar conversion

The design: the signal comes from ETF closes at 4 pm; the trade is assumed to be done in MNQ and MES at the next 9:30 open; the profit is the ETF's open-to-open return times a dollar size taken from the futures close on the signal day.

Does anything here flatter the result? I looked for four effects and found none that matters.

- **Financing.** ETF returns include dividends and interest; futures returns do not include the interest. The hedge is a bit larger in dollars than the Nasdaq leg, so the two legs do not cancel exactly. Using rough yearly interest rates, the correction is about **-$99 over all 395 trades** (largest single trade $83). Immaterial.
- **Sizing at the signal close, not the entry open.** The overnight move between them averages 0.63% (largest 6.7%). Re-scaling every trade by it changes total gross by **-$72**. Immaterial.
- **Hedge rounding.** Hedge dollars divided by Nasdaq dollars differs from b1 by 0.007 on average and never by more than 0.10. Fine.
- **Does the gap close before we get in?** From the signal close to the entry open the spread moves, on average, 2.4 bp in the direction of the gap, against an average gap of 106 bp. So waiting for the open neither helps nor hurts much.

What is uncertain rather than biased: the ETF's opening print is a stand-in for where MNQ and MES could really be traded at 9:30:00. In the ETF data the overnight and daytime moves of the QQQ-minus-SPY spread are slightly negatively related before 2019, which is what a noisy opening print looks like, by roughly 8 to 10 bp per fill. From 2019 on there is no sign of it. That noise has no reason to line up with the trade's direction, since the signal comes from closes, so it widens the spread of results without shifting the average. It does mean a single trade's real fill could differ from the assumed one by far more than the one tick charged.

Micro contracts did not exist before May 2019, so 307 of the 395 trades could not have been done as written. The pre-registration says so.

## 6. Tests that pass without testing what they name

All 156 tests pass. To see what they really pin down, I broke one behaviour at a time in memory (no file edited) and re-ran them.

| Behaviour broken | Did a test fail? |
|---|---|
| Exit uses each later day's own refit instead of the day-t fit | Yes (`test_exit_uses_the_fit_frozen...`). A real test. |
| Hedge sized from the day after the signal day | Yes, but only by the scramble test at `test_strategy.py:353`. The test named for it, `test_hedge_is_sized_from_the_reference_prices_on_the_signal_day` (`test_strategy.py:165`), still passed: the made-up sizing prices give 20 contracts on either day. |
| Roll window loses the third Friday and the 4 days after (clarification 1) | **No.** `strategy.py:175` passes `days_after=5`, and no test places a trade in that part of the window. |
| "Leaving out roll-window trades" leaves nothing out | **No.** `test_futures_report_repeats_the_headline_without_roll_window_trades` (`test_strategy.py:497`) asserts `<= 3` on data where no trade is near a roll, so it passes with or without the filter (`run.py:140`). |
| A gap that overshoots through zero no longer counts as closed | **No.** Every exit test uses a negative gap that closes part-way. No test covers a positive-gap target or stop, or an overshoot (`strategy.py:86-93`). |
| `<=` and `>=` in the exit tests changed to `<` and `>` | **No.** The exact boundaries of rule 7 are untested (`strategy.py:71-73`). |
| Sizing price taken from the next futures bar instead of the latest one on or before | **No.** `futures_closes_on` and `load_inputs` (`run.py:81-106`) have no test at all. |

None of these gaps hides a mistake in the results: my re-implementation covers all of them on real data except the last, and there the code reads correctly (`method="ffill"`) and no trade fell on a day where it matters. They are gaps in the safety net for the next change.

Also thin: `test_summary_has_the_agreed_numbers_and_is_strict_json` checks that keys exist, not that drawdown, trades per year or yearly totals are right (I checked those by hand; they are). `test_counts_have_the_agreed_names` checks three of the four names. `test_kill.py` never looks at criterion 2 on a losing ledger (objection 3).

## 7. Objections, each with the test that would settle it

1. **The positive dollar average is an accident of sizing, not a result.** +$27.43 a trade and -9.22 bp a trade are the same trades. The dollar total turns negative without the best 2 of 395 trades and without 2022.
   *Settles it:* before the holdout, log which unit decides criterion 1 (my suggestion: it must be positive in both). Add a "without the best 1% of trades" line to the summary. Test: a made-up ledger that is positive in dollars and negative in bp must not read as passing.

2. **The cross-check disagrees with the primary where it matters.** For trades entered after May 2019 the ETF run makes +$412 a trade and the futures run loses $270 a trade; 2020 alone is +$15,312 against -$22,256. Only 223 of the 395 ETF signal days are also futures signal days. On those 223 the two agree well (gross results correlate 0.81; net -7.3 bp against -8.4 bp), and the futures-only trades are the bad ones (195 trades, -$259 each, only 48 of them in a roll window). So the futures run is mostly testing different signals, at a different entry time (going by `data_notes.md`, Yahoo's futures "open" looks like the evening re-open, not 9:30).
   *Settles it:* re-price the ETF run's own trades with real futures prices at 9:30 for 2019-05 onward (one-minute NQ/ES or MNQ/MES bars for the entry and exit days). That is new data, likely paid, so it needs Jeremy's approval; and it is a new run, so it is logged first.

3. **A label in the summary is wrong for losing results.** `kill.py:47-48` marks criterion 2 as passed whenever zero is outside the interval, including when the whole interval is below zero. `dev_futures_summary.json` therefore shows `"2_bootstrap_interval_excludes_zero": passed: true` for an interval of -$259 to -$5. The overall answer is still right, because criterion 1 fails in that case, but a reader skimming the five flags is misled.
   *Settles it:* a test that feeds `evaluate` an all-losing ledger (the `healthy_net(-300)` one already in `test_kill.py`) and requires criterion 2 not to be `True`; pass only when the lower end is above zero.

4. **Five behaviours have no test** (section 6): the after-expiry half of the roll window, the roll-window filter in the report, overshoot and positive-gap exits, the exact exit boundaries, and the latest-on-or-before sizing lookup.
   *Settles it:* (a) a trade with `day0="2019-03-18"` must be flagged; (b) a report on a panel with one roll-window trade must show a strictly smaller count that equals the unflagged rows; (c) planted `{0: -100, 1: +260}` must exit at target, and `{0: +100, 1: -60}` / `{0: +100, 1: +110}` must give target / stop; (d) call `exit_reason_at` at exactly 0.5 and 2.0 times the gap; (e) a futures series with a missing day must give the previous day's close for that day, never the next; (f) give `make_ref` a jump between rows so the hedge count differs by day.

5. **The six readings (a) to (f) were logged in the same commit as the results** (`80c1b25`), so the record cannot show they were fixed before the run. Reading (b) is the one that could move the trade list. I did not run the other reading, because that would be an unlogged variant.
   *Settles it:* nothing can for this run. From now on, readings get their own log entry and commit before the code runs. If anyone wants to know how much (b) matters, log it as a named variant first.

6. **A real 9:30 fill is not the ETF's opening print.** No bias found, but 8 to 10 bp of noise per fill in the older data against one tick (well under 1 bp today) charged.
   *Settles it:* the same intraday data as objection 2; compare, trade by trade, the ETF open-to-open spread return with the futures 9:30-to-9:30 return.

7. **The holdout can fail this rule but can hardly confirm it.** At about 19 trades a year the holdout (2024 to now) holds roughly 55 to 60 trades. With the 2020 to 2023 spread of results (134 bp per trade), the average would need to be about +35 bp a trade for its interval to clear zero. The best four-year stretch in development averaged +12.8 bp; the whole sample averaged -9.2.
   *Settles it:* write that power sum into the log before unlocking, and let Jeremy decide whether spending the one holdout run on this rule is worth it.

8. **The lock is a filter, not a wall.** The raw files hold 2024 onward; `prices.py:97` reads the whole file and `prices.py:106` tidies and sorts all of it before the lock is applied. The comment at `prices.py:103` ("locked rows are never inspected") says more than the code does. Nothing leaks into any output.
   *Settles it:* save development and holdout rows to separate files at download time, and add a test that the development file's last date is on or before 2023-12-31.

9. **Criterion 5's wording allows two answers** (7.26 as coded; 0.45 as a share of winning dollars), and it is "not defined" when there is no profit.
   *Settles it:* a clarification entry in the log before the holdout saying which reading counts.

## What I did not do

- I ran no variant of the rule. Every number above comes from the two existing trade files or from data checks.
- I did not re-run `quantdesk.track_a.run`, edit anything under `src/`, `tests/` or the result files, or commit.
- I did not read the terminal code, so I cannot say whether it respects the lock.
- I could not check Yahoo's prices against a second source.

## Where my working is

Scripts used for this review (temporary, not kept):

- `reimpl.py`: the independent re-implementation
- `compare.py`: trade-by-trade comparison with the builder's files
- `analyse.py`: headline numbers and every cut in section 3
- `lookahead.py`: the cut-off and scramble tests on real data
- `mutants.py`: the break-one-thing test checks in section 6
- `diag.py`: data, fill and conversion checks in sections 4 and 5
