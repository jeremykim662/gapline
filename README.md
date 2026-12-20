# 📉 Gapline

I saw a couple of videos of someone running trading strategies on these cool terminals and wanted to know if the ideas actually make money. So I rebuilt them, gave each one $1,000 of fake money, and let them trade by themselves.

Spoiler: they don't make money. But now I can show you exactly why.

### 👉 [Try the live demo](https://jeremykim662.github.io/gapline/)

<p align="center">
  <img src="pictures/nasdaq-gap.jpg" alt="The Nasdaq gap terminal with price charts, entry checks and the paper account" width="90%">
</p>
<p align="center">
  <img src="pictures/how-far.jpg" alt="The How far tab, where wider bars mean the model expected a bigger hour" width="90%">
</p>

(Both accounts happen to be up a few dollars in these pictures. Leave it running and that goes away.)

> ⚠️ Paper money only. It can't place a real trade and never asks for a login. This is a research / for-fun project, not financial advice.

## 🧩 The two ideas

**Nasdaq gap.** The Nasdaq usually moves in step with the S&P 500 and Treasury bonds. When it suddenly moves way more than those two say it should, bet that the gap closes. It buys one and sells the other, so it doesn't care if the whole market goes up or down.

**How far.** After a big hour, the next hour is usually big too. You can't tell which way, but you can guess how far. Wider bars mean the model expected a bigger hour. First I added a separate guess for direction (follow the last hour) and traded that. It lost. So now it buys a **straddle** instead: two options, one that pays if the market goes up and one that pays if it goes down. It doesn't matter which way, the move just has to be bigger than what the options cost.

## 📊 Results

On real past prices, after trading costs:

| | Nasdaq gap (daily version) | How far, guessing direction | How far, buying straddles |
|---|---|---|---|
| Years tested | 2003 to 2023 | Sep 2024 to Jun 2026 | May 2022 to Jun 2026 |
| Trades | 395 | 529 | 398 |
| Average trade | +$27 | −$5.28 | −$65 |
| Likely range | −$122 to +$176 | −$13 to +$3 | −$90 to −$38 |
| Verdict | ❌ Can't tell it from luck | ❌ No edge | ❌ Lost money |

- 🎲 That +$27 looks nice until you see that it lost money in 16 of the 21 years. If costs are twice what I assumed, it turns into −$46.
- 🎯 The straddle prices are my estimate from [VIX1D](https://www.cboe.com/insights/posts/what-the-vix-and-vix-1-d-indices-attempt-to-measure-and-how-they-differ), not real quotes. If real options were 15% cheaper, the average trade would be +$8 (likely range −$12 to +$30), so that still doesn't beat luck. The bigger problem: the option market guessed the size of the next day better than my model did.
- 🔧 I also tried 11 other versions of the Nasdaq gap idea. None of them passed.
- 💸 I ran the fast 5-minute version through 500 made-up markets. It lost money in all 500. It makes about $1.59 a trade and pays $12 in costs.

## 🙅 How I keep myself honest

It's really easy to fool yourself with this stuff, so there are rules:

- The exact strategy gets written in [RESEARCH_LOG.md](RESEARCH_LOG.md) **before** it runs.
- Every result goes in the log, including the bad ones.
- Nasdaq gap prices from 2024 on are locked away. They get used once, at the very end, if anything is good enough to deserve it.
- Every backtest gets a second review that only sees the code and the results, and tries to break them.

## 🖥️ What's on the site

GitHub can only host plain files, so there's no server. The page loads Python into your browser and runs the same trading code I run on my computer. The first load takes a bit because of that.

The prices on the site are **made up**. My own copy of the How far tab replays real S&P 500 hours (with estimated option prices), but that data isn't mine to share. So what you see there shows how the strategies work, not how they'd do in real life. The table above is the real answer.

## 🚀 Run it yourself

You need Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
.venv/bin/python -m quantdesk.terminal
```

Then open http://127.0.0.1:8765. The How far tab needs a price file that isn't in here, so use the website for that one.

```bash
# tests
.venv/bin/python -m pytest

# the daily Nasdaq gap test on real prices (downloads them from Yahoo)
.venv/bin/python -m quantdesk.track_a.run --dataset etf --period dev

# trade 500 made-up bars with no screen
.venv/bin/python -m quantdesk.terminal.autotrade --bars 500 --seed 1
```

## 📁 What's in here

| Path | What it is |
|---|---|
| `src/quantdesk/terminal/` | The terminal: fake market, entry checks, paper account |
| `src/quantdesk/how_far/` | The How far tab: the straddle trade, and the old direction rule |
| `src/quantdesk/track_a/` | The daily Nasdaq gap test on real prices |
| `src/quantdesk/backtest/` | Trades, costs and the statistics |
| `web/` | The parts only the website needs |
| `docs/` | The finished website, built from `web/` and `src/` |
| `reports/` | Every result, good or bad |
| `RESEARCH_LOG.md` | What I tried, in order |

The log also mentions a League of Legends idea. That one is on pause, so it isn't in here.

## 🆕 What's new

See [CHANGELOG.md](CHANGELOG.md).
