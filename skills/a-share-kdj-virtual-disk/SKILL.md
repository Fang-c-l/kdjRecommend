---
name: a-share-kdj-virtual-disk
description: Build, refresh, or explain a SQLite-backed A-share virtual trading dashboard using the KDJ refined-pick strategy. Use when the user asks for a 虚拟盘, virtual portfolio, backtest dashboard, SQLite trading simulation, desktop tool, or 60-day收益曲线 based on the a-share-kdj-sine refined picks: start with 500000 cash, split current account cash into five equal slots each day, buy refined stocks at same-day close, leave unused slots as cash when fewer than five stocks pass, sell at next trading day's open, repeat daily, and show buy/sell records with the same stock fields as the screener.
---

# A-Share KDJ Virtual Disk

## Quick Start

Use the bundled script to create a local desktop-style tool:

```powershell
python <skill-dir>\scripts\virtual_disk_app.py --refresh
python <skill-dir>\scripts\virtual_disk_app.py
```

The script creates a SQLite database and serves a local browser dashboard at:

```text
http://127.0.0.1:8765/
```

## Trading Rule

Apply this rule exactly unless the user requests changes:

- Use the same refined-pick logic as `$a-share-kdj-sine`.
- Simulate the latest 60 trading days.
- Initial account cash is `500000`.
- For the first trading day, split the initial cash into five equal `100000` slots.
- For each trading day, take that day's refined picks, at most 5 stocks.
- Buy each picked stock at that day's close using one slot.
- If fewer than 5 stocks pass, leave unused slot cash idle.
- Sell the next trading day at the open.
- The user-selected sell scheme must support six options: next trading day's open price, next trading day's open-after-5-minute price, next trading day's open-after-10-minute price, third trading day's open price, third trading day's open-after-5-minute price, and third trading day's open-after-10-minute price.
- Treat the open-after-5-minute price as the `09:35` 5-minute K-line close, and the open-after-10-minute price as the `09:40` 5-minute K-line close. Fall back to the next trading day's open when selected minute or third-day data is unavailable.
- After selling, split the updated total cash into five equal slots and buy that day's refined picks at the close.
- Repeat daily: morning sells yesterday's holdings, closing buys today's latest refined picks.
- The profit curve shows account value change relative to the initial `500000`, not simple fixed-notional cumulative trade profit.

## Fixed Positive Rule Strategy

Also maintain a fixed historical-positive rule strategy alongside the user-selected dynamic strategy:

- Filter candidates to turnover rate `<= 2`.
- Filter candidates to 60-day J low-rank `<= 2`.
- Sort remaining candidates by sine-fit R^2 ascending.
- Buy the first `1` candidate per day.
- Sell using the next trading day's 10-minute price, represented by the `09:40` 5-minute K-line close when available; fall back to the next trading day's open when minute data is unavailable.
- Display this fixed rule as a second colored equity curve and distinguish its daily buy/sell records from the user-selected strategy records.

This rule came from the local 60-day historical simulation and must be reported as a backtest result, not as a future profit guarantee.

## Data And Storage

- Store data in SQLite: `virtual_disk.sqlite3`.
- Python's standard `sqlite3` module is enough; do not install SQLite if Python already imports `sqlite3`.
- If Python cannot import `sqlite3`, install or repair the local Python/SQLite runtime before continuing.
- Use Sina market data endpoints by default, matching the current `$a-share-kdj-sine` implementation.
- Use Shanghai and Shenzhen main-board common A shares only.

## Dashboard Requirements

Create or update a local browser dashboard that shows:

- A 60-day cumulative profit curve.
- Overall profit amount.
- Overall return rate.
- Trade count and generation time.
- Clickable curve dates; selecting a date switches the lower records panel.
- Two record views: opening sells and closing buys.
- Clickable table headers for sorting buy/sell records by any displayed field, toggling descending/ascending order.
- Strategy controls for dynamically recalculating the account curve by choosing the refined-pick sort field, ascending/descending direction, and how many of the five daily picks to buy. Unused cash slots stay idle.
- A second curve for the fixed positive rule strategy, visually distinct from the current selected strategy curve.
- Daily records separated by strategy: current selected strategy and fixed positive rule strategy.
- Records include the same stock information fields as the screener output: code, name, price, market cap, turnover rate, daily percent change, J rank, sine R^2, sine amplitude, sine period, K, D, J.

## Script Resource

Use `scripts/virtual_disk_app.py` as the canonical implementation. When creating a user-facing deliverable:

1. Copy `virtual_disk_app.py` into the deliverable folder as `app.py`.
2. Add a simple launcher such as `启动虚拟盘.bat` that runs `python app.py`.
3. Run `python app.py --refresh` once to build the SQLite database.
4. Run `python app.py` or start it in the background to serve the page.
5. Create a desktop shortcut only when the user asks for a desktop tool or shortcut.

## Reporting

When reporting completion, include:

- Tool folder path.
- SQLite database path.
- Local URL.
- Simulated date range.
- Trade count.
- Cumulative profit and return rate.

Mention that this is a historical simulation, not trading advice.
