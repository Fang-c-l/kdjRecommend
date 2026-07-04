---
name: a-share-kdj-sine
description: Screen Shanghai and Shenzhen main-board A-share stocks for 60-day KDJ/J-line patterns. Use when the user asks to fetch A-share KDJ lines, compute 60-day KDJ, find daily recommended stocks, output the fixed positive-rule recommendation, or list stocks where today's J is one of the lowest values in the recent 60 trading days with code, name, price, market cap, turnover, and daily change. The script uses Sina market data by default and writes Chinese CSV headers with fixed-rule, refined, and original sections.
---

# A-Share KDJ Sine Screener

## Quick Start

Use the bundled script for the full workflow:

```powershell
python <skill-dir>\scripts\screen_a_share_kdj_sine.py --out results.csv
```

The script:

- Fetches the current Shanghai and Shenzhen main-board common A-share universe from Sina.
- Excludes ChiNext/创业板 (`300`, `301`), STAR Market/科创板 (`688`, `689`), and Beijing Stock Exchange stocks.
- Fetches daily OHLC data for each stock from Sina.
- Calculates KDJ with the standard `KDJ(9,3,3)` formula.
- Keeps the most recent 60 trading-day J values.
- Tests whether the 60-day J series is sine-like.
- Requires today's J value to rank as the lowest, second-lowest, or third-lowest value in the 60-day window.
- Writes one CSV containing a fixed positive-rule section first, a refined section second, and all original matches after it.

## Output

CSV headers are Chinese:

```text
分组,日期,代码,名称,价格,市值,换手率,当天涨幅,近60日J线低位排名,正弦拟合R方,正弦振幅,正弦周期,K值,D值,J值
```

The CSV uses visual section separators:

- Write a centered `固定策略精选` section-title row first, then the fixed-rule recommendation rows.
- Insert three blank rows.
- Write a centered `精挑细选` section-title row, then the refined stock rows.
- Insert three blank rows.
- Write a centered `原始命中` section-title row, then the full unrefined result set.
- Keep the `分组` column on data rows for filtering in spreadsheet tools.

## Defaults
Use these defaults unless the user specifies otherwise:

- Market: Shanghai and Shenzhen main-board common A shares only.
- Data source: Sina quote and daily K-line endpoints.
- KDJ parameters: `n=9`, `k_smooth=3`, `d_smooth=3`, initial `K=D=50`.
- J window: most recent 60 valid trading days.
- Low-rank condition: today's J rank is `1`, `2`, or `3` when sorted ascending within the 60-day window.
- Sine-like condition: fit periods from 12 to 45 trading days and require `R^2 >= 0.55` and amplitude `>= 15`.

## Refined Picks

After the original KDJ/sine screen, build a refined list using these filters:

- Price `<= 100`.
- Daily percent change `>= -5`; filter out stocks down more than 5%.
- Sine period `<= 30`.
- Turnover rate `<= 5`.
- Sort by sine amplitude descending.
- Return the top 5; if fewer than 5 pass, return all passing rows.

## Fixed Positive-Rule Recommendation

Every run must also output a `固定策略精选` section before the normal refined section. Build it from the original KDJ/sine matches using this fixed rule:

- Turnover rate `<= 2`.
- 60-day J low-rank `<= 2`.
- Sort by sine-fit R^2 ascending.
- Return the first `1` stock; if none pass, output an empty fixed-rule section.

This rule came from a local 60-day historical simulation. Report it as a technical/backtest-derived recommendation, not a future profit guarantee.
## Running Options

Useful script options:

```powershell
python <skill-dir>\scripts\screen_a_share_kdj_sine.py --limit 300 --out sample.csv
python <skill-dir>\scripts\screen_a_share_kdj_sine.py --min-r2 0.65 --min-amplitude 20 --workers 12
python <skill-dir>\scripts\screen_a_share_kdj_sine.py --refined-max-price 80 --refined-max-turnover 4 --out results.csv
python <skill-dir>\scripts\screen_a_share_kdj_sine.py --code 600916 --code 000001
```

Use `--limit` for quick smoke tests. Use `--code` to inspect selected stocks without scanning the whole market.

## Interpretation

Treat results as technical screening candidates, not trading advice. A strong result means:

- The J line has recently behaved like a reasonably regular oscillation.
- The current J value is at one of the three lowest points in the 60-day window.
- The refined section passed extra liquidity/price/decline/period filters and is sorted by sine amplitude.

When reporting results, include the data date and the thresholds used. If no stocks match, say so and mention the strictness of `R^2`, amplitude, J-rank, and refined filters.

