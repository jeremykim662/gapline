# Skeptic's review: Track A variants, development data

Reviewed 2026-12-17. The skeptic's agent file does not let it write files, so the lead session wrote this down from its report. Its scratch scripts were kept outside the repo and are not committed.

## Verdict: PASS WITH OBJECTIONS

The backtest is sound and no variant clears the bar. That is a pass of the arithmetic, not of the strategy: the development evidence says there is no edge.

## What was checked

- **Rebuild from the log text**, with no imports from the project's strategy, variants, run or model code: all 12 rule versions match trade for trade on every field, including the signal counters. Largest dollar difference: $0.0000000001. Counts: P00 395/395, V01 722/722, V02 480/480, V03 332/332, V04 658/658, V05 430/430, V06 273/273, V07 633/633, V08 229/229, V09 482/482, V10 329/329, V11 397/397.
- **The table** was recomputed from the trade files, including the 99.583% interval (100,000 resamples, seed 0): zero disagreements.
- **The primary did not move:** code from commit `e895b71` and the current code give byte-identical ETF (395) and futures (418) trade tables, equal to the committed files.
- **Look-ahead:** prices were scrambled after 12 random cut days per variant; no earlier trade changed. No date from 2024 on appears in any result file or chart.

## Recomputed table

Mean net is per trade at 1x costs. The interval is the one adjusted for 12 tries, in dollars.

| Row | Trades | Per year | Mean $ | Mean bp | Adjusted interval $ | Parts failed |
|---|---|---|---|---|---|---|
| P00 primary | 395 | 19.3 | +27 | -9.2 | -187 to 244 | a b c d |
| V01 w60_p80 | 722 | 34.1 | -19 | -12.4 | -150 to 115 | a b c d |
| V02 w60_p90 | 480 | 22.7 | -72 | -10.5 | -242 to 99 | a b c d |
| V03 w60_p95 | 332 | 15.7 | -46 | -9.7 | -252 to 159 | a b c d |
| V04 w120_p80 | 658 | 31.4 | -89 | -14.6 | -229 to 49 | a b c d |
| V05 w120_p90 | 430 | 20.5 | -53 | -11.6 | -236 to 125 | a b c d |
| V06 w120_p95 | 273 | 13.0 | -5 | -4.5 | -235 to 229 | a b c d |
| V07 w250_p80 | 633 | 31.0 | +3 | -10.1 | -144 to 150 | a b c d |
| V08 w250_p95 | 229 | 11.2 | +109 | +3.5 | -149 to 381 | b d |
| V09 time1 | 482 | 23.6 | -120 | -17.0 | -253 to 11 | a b c d |
| V10 time5 | 329 | 16.1 | +211 | +0.6 | -60 to 506 | b d |
| V11 iwm_spy | 397 | 19.4 | -79 | -15.0 | -197 to 37 | a b c d |

None cleared. The candidate list is empty.

## Holdout candidates: none

V10 is the nearest and it breaks:

- Its mean is 0.6 bp. The dollar profit comes after the fact: -$8,001 over 258 trades before May 2019, +$77,305 over 71 after.
- Without 2020 and 2022 the total is -$11,681. Without the best 10 trades it is $823.
- Without the 7 trades touching the February to April 2020 crisis opens, the mean is -3.6 bp.
- V08 goes negative without its best 5 trades.

## Objections, each with the test that would settle it

1. **Bad SPY opens.** The SPY development file is 109 to 336 bp off what QQQ and IWM imply on 2008-12-16, 2009-10-01, 2016-11-07 and 2017-05-17, and `clean` in `prices.py` does not catch them. Repairing them moves totals by at most $2,000 (nothing for P00, V08, V10) and flips no result. Test: check opens against a second source.
2. **The adjustment for 12 tries cuts both ways.** The variants overlap (V10 shares 93% of the primary's signal days), which makes 12 tries too strict. Resampling single trades in dollars is too lenient, because trade size grew about tenfold over the period. A joint quarter-block bootstrap puts V10 at a family-wise p of about 0.17. Test: pre-register part (b) in basis points with a block bootstrap.
3. **Split date.** `variants.py` uses 2019-05-01; micro contracts launched 2019-05-06. One trade sits in the wrong half in 8 rows of the before/after columns.
4. **V11's data was never checked before use.** IWM and ^RUT were downloaded during the run and are not in `reports/data_notes.md`. No missing days; IWM has one bad open (2002-11-12), before the first trade; IWM closes stray from ^RUT by 20 to 40 bp a day before 2010; the 17 trades in index-reconstitution windows average -32 bp against -14 for the rest; one M2K tick of slippage is kind. Test: rerun the signal on ^RUT closes.
5. **Weak tests in `tests/track_a/test_variants.py`:** one asserts nothing for the five window-250 variants (zero trades in its fixture); one accepts any first row from 61 to 250; the runner tests never see a cleared variant; one checks the interval against the function it calls.
