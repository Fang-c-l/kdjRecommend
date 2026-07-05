#!/usr/bin/env python3
import csv
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "virtual_disk.sqlite3"
PORT = 8765
INITIAL_CASH = 500000.0
SLOT_COUNT = 5

QUOTE_URL = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData"
KLINE_URL = "https://quotes.sina.cn/cn/api/jsonp.php/var%20data=/CN_MarketDataService.getKLineData"


def http_text(url, timeout=20, retries=4):
    last_error = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", "ignore")
        except Exception as exc:
            last_error = exc
            time.sleep(0.5 * (attempt + 1))
    raise last_error


def normalize_float(value):
    if value in (None, "-", ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_main_board_common_a_share(code):
    return str(code).startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def is_excluded_stock_name(name):
    normalized = re.sub(r"\s+", "", str(name or "")).upper()
    if not normalized:
        return False
    if "ST" in normalized:
        return True
    return normalized.startswith(("XD", "DX", "DR", "XR"))


def fetch_universe():
    stocks = []
    page = 1
    while True:
        params = {
            "page": page,
            "num": 80,
            "sort": "symbol",
            "asc": 1,
            "node": "hs_a",
            "symbol": "",
            "_s_r_a": "page",
        }
        text = http_text(QUOTE_URL + "?" + urllib.parse.urlencode(params))
        rows = json.loads(text)
        if not rows:
            break
        for row in rows:
            code = str(row.get("code", "")).strip()
            name = row.get("name", "")
            if not is_main_board_common_a_share(code) or is_excluded_stock_name(name):
                continue
            stocks.append(
                {
                    "code": code,
                    "symbol": row["symbol"],
                    "name": name,
                    "current_price": normalize_float(row.get("trade")),
                    "market_cap": normalize_float(row.get("mktcap")),
                    "turnover_rate": normalize_float(row.get("turnoverratio")),
                }
            )
        page += 1
    return stocks


def fetch_kline(symbol, days=190):
    params = {"symbol": symbol, "scale": 240, "ma": "no", "datalen": days}
    text = http_text(KLINE_URL + "?" + urllib.parse.urlencode(params))
    match = re.search(r"var data=\((\[.*\])\)", text, re.S)
    if not match:
        return []
    rows = []
    for item in json.loads(match.group(1)):
        rows.append(
            {
                "date": item["day"],
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume": float(item.get("volume") or 0),
            }
        )
    return rows


def fetch_5min_price_map(symbol, bars=1600):
    params = {"symbol": symbol, "scale": 5, "ma": "no", "datalen": bars}
    text = http_text(KLINE_URL + "?" + urllib.parse.urlencode(params))
    match = re.search(r"var data=\((\[.*\])\)", text, re.S)
    if not match:
        return {}
    out = {}
    for item in json.loads(match.group(1)):
        day = str(item.get("day", ""))
        if " " not in day:
            continue
        date, clock = day.split(" ", 1)
        if clock in ("09:35:00", "09:40:00"):
            out.setdefault(date, {})[clock] = normalize_float(item.get("close"))
    return out


def calculate_kdj(rows, n=9):
    k = 50.0
    d = 50.0
    out = []
    for idx, row in enumerate(rows):
        window = rows[max(0, idx - n + 1) : idx + 1]
        high_n = max(x["high"] for x in window)
        low_n = min(x["low"] for x in window)
        rsv = 50.0 if high_n == low_n else (row["close"] - low_n) / (high_n - low_n) * 100
        k = k * 2 / 3 + rsv / 3
        d = d * 2 / 3 + k / 3
        j = 3 * k - 2 * d
        out.append({**row, "k": k, "d": d, "j": j})
    return out


def solve_3x3(matrix, vector):
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        div = a[col][col]
        for j in range(col, 4):
            a[col][j] /= div
        for r in range(3):
            if r == col:
                continue
            factor = a[r][col]
            for j in range(col, 4):
                a[r][j] -= factor * a[col][j]
    return [a[i][3] for i in range(3)]


def fit_sine(values, min_period=12, max_period=45):
    n = len(values)
    mean_y = sum(values) / n
    sst = sum((y - mean_y) ** 2 for y in values)
    if sst <= 1e-9:
        return None
    best = None
    for period in range(min_period, max_period + 1):
        w = 2 * math.pi / period
        cols = [(1.0, math.sin(w * t), math.cos(w * t)) for t in range(n)]
        xtx = [[sum(c[i] * c[j] for c in cols) for j in range(3)] for i in range(3)]
        xty = [sum(cols[t][i] * values[t] for t in range(n)) for i in range(3)]
        coef = solve_3x3(xtx, xty)
        if coef is None:
            continue
        pred = [coef[0] + coef[1] * c[1] + coef[2] * c[2] for c in cols]
        sse = sum((values[i] - pred[i]) ** 2 for i in range(n))
        r2 = 1 - sse / sst
        amplitude = math.sqrt(coef[1] ** 2 + coef[2] ** 2)
        score = r2 * min(1.0, amplitude / 30.0)
        candidate = {"period": period, "r2": r2, "amplitude": amplitude, "score": score}
        if best is None or candidate["score"] > best["score"]:
            best = candidate
    return best


def analyze_for_date(stock, kdj_rows, idx):
    if idx < 68:
        return None
    recent = kdj_rows[idx - 59 : idx + 1]
    latest = kdj_rows[idx]
    j_values = [row["j"] for row in recent]
    j_rank = sorted(j_values).index(latest["j"]) + 1
    if j_rank > 3:
        return None
    fit = fit_sine(j_values)
    if not fit or fit["r2"] < 0.55 or fit["amplitude"] < 15:
        return None
    prev_close = kdj_rows[idx - 1]["close"] if idx > 0 else None
    pct_change = None if not prev_close else (latest["close"] - prev_close) / prev_close * 100
    return {
        "date": latest["date"],
        "code": stock["code"],
        "name": stock["name"],
        "price": latest["close"],
        "market_cap": stock["market_cap"],
        "turnover_rate": stock["turnover_rate"],
        "pct_change": pct_change,
        "j_rank_60": j_rank,
        "sine_r2": fit["r2"],
        "sine_amplitude": fit["amplitude"],
        "sine_period": fit["period"],
        "k": latest["k"],
        "d": latest["d"],
        "j": latest["j"],
    }


def pick_refined(rows):
    refined = [
        row
        for row in rows
        if row["price"] is not None
        and row["price"] <= 100
        and row["pct_change"] is not None
        and row["pct_change"] >= -5
        and row["sine_period"] <= 30
        and row["turnover_rate"] is not None
        and row["turnover_rate"] <= 5
    ]
    refined.sort(key=lambda row: (-row["sine_amplitude"], -row["sine_r2"], row["code"]))
    return refined[:5]


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn):
    conn.executescript(
        """
        drop table if exists picks;
        drop table if exists trades;
        drop table if exists equity_curve;
        drop table if exists meta;

        create table meta(key text primary key, value text not null);
        create table picks(
            date text not null,
            code text not null,
            name text,
            price real,
            market_cap real,
            turnover_rate real,
            pct_change real,
            j_rank_60 integer,
            sine_r2 real,
            sine_amplitude real,
            sine_period integer,
            k real,
            d real,
            j real,
            primary key(date, code)
        );
        create table trades(
            id integer primary key autoincrement,
            buy_date text not null,
            sell_date text not null,
            code text not null,
            name text,
            buy_price real,
            sell_price real,
            sell_price_5m real,
            sell_price_10m real,
            sell_date_3d text,
            sell_price_3d real,
            sell_price_3d_5m real,
            sell_price_3d_10m real,
            shares real,
            buy_amount real,
            sell_amount real,
            profit real,
            return_rate real,
            market_cap real,
            turnover_rate real,
            pct_change real,
            j_rank_60 integer,
            sine_r2 real,
            sine_amplitude real,
            sine_period integer,
            k real,
            d real,
            j real
        );
        create table equity_curve(
            date text primary key,
            daily_profit real not null,
            cumulative_profit real not null,
            invested real not null,
            return_rate real not null
        );
        """
    )
    conn.commit()


def load_market_data(workers=12):
    stocks = fetch_universe()
    results = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_kline, stock["symbol"]): stock for stock in stocks}
        for idx, future in enumerate(as_completed(futures), 1):
            stock = futures[future]
            try:
                rows = future.result()
                if len(rows) >= 90:
                    results.append((stock, rows, calculate_kdj(rows)))
            except Exception as exc:
                print(f"warn: {stock['code']} {stock['name']} failed: {exc}", file=sys.stderr)
            if idx % 300 == 0:
                print(f"loaded {idx}/{len(stocks)} stocks", file=sys.stderr)
    return results


def simulate(conn, market_data):
    all_dates = sorted({row["date"] for _, rows, _ in market_data for row in rows})
    if len(all_dates) < 61:
        raise RuntimeError("not enough trading dates for a 60-day simulation")
    trading_dates = all_dates[-61:]
    next_date = {all_dates[i]: all_dates[i + 1] for i in range(len(all_dates) - 1)}
    scheduled_sells = {}
    cash = INITIAL_CASH
    previous_curve_value = INITIAL_CASH
    minute_price_cache = {}

    index_by_stock = []
    for stock, rows, kdj_rows in market_data:
        by_date = {row["date"]: idx for idx, row in enumerate(kdj_rows)}
        index_by_stock.append((stock, rows, kdj_rows, by_date))
    stock_by_code = {stock["code"]: (stock, rows, kdj_rows, by_date) for stock, rows, kdj_rows, by_date in index_by_stock}

    for day_no, buy_date in enumerate(trading_dates, 1):
        profit_today = 0.0
        for sale in scheduled_sells.pop(buy_date, []):
            cash += sale["sell_amount"]
            profit_today += sale["profit"]

        if day_no > 1:
            account_value = cash
            cumulative = account_value - INITIAL_CASH
            return_rate = cumulative / INITIAL_CASH * 100
            conn.execute(
                "insert or replace into equity_curve values(?,?,?,?,?)",
                (buy_date, profit_today, cumulative, account_value, return_rate),
            )
            previous_curve_value = account_value

        matches = []
        for stock, rows, kdj_rows, by_date in index_by_stock:
            idx = by_date.get(buy_date)
            if idx is None:
                continue
            result = analyze_for_date(stock, kdj_rows, idx)
            if result:
                matches.append(result)
        matches.sort(key=lambda row: (-row["sine_r2"], row["j_rank_60"], row["code"]))
        picks = pick_refined(matches)
        sell_date = next_date.get(buy_date)
        sell_date_3d = next_date.get(sell_date) if sell_date else None
        slot_amount = cash / SLOT_COUNT if cash > 0 else 0.0

        for pick in picks:
            conn.execute(
                """
                insert or replace into picks values(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    pick["date"],
                    pick["code"],
                    pick["name"],
                    pick["price"],
                    pick["market_cap"],
                    pick["turnover_rate"],
                    pick["pct_change"],
                    pick["j_rank_60"],
                    pick["sine_r2"],
                    pick["sine_amplitude"],
                    pick["sine_period"],
                    pick["k"],
                    pick["d"],
                    pick["j"],
                ),
            )

            if not sell_date:
                continue
            stock_tuple = stock_by_code.get(pick["code"])
            if not stock_tuple:
                continue
            _, rows, _, by_date = stock_tuple
            sell_idx = by_date.get(sell_date)
            if sell_idx is None:
                continue
            sell_price = rows[sell_idx]["open"]
            sell_price_3d = None
            if sell_date_3d:
                sell_idx_3d = by_date.get(sell_date_3d)
                if sell_idx_3d is not None:
                    sell_price_3d = rows[sell_idx_3d]["open"]
            if pick["code"] not in minute_price_cache:
                try:
                    minute_price_cache[pick["code"]] = fetch_5min_price_map(stock_tuple[0]["symbol"])
                except Exception as exc:
                    print(f"warn: {pick['code']} {pick['name']} 5m failed: {exc}", file=sys.stderr)
                    minute_price_cache[pick["code"]] = {}
            minute_prices = minute_price_cache.get(pick["code"], {}).get(sell_date, {})
            sell_price_5m = minute_prices.get("09:35:00")
            sell_price_10m = minute_prices.get("09:40:00")
            minute_prices_3d = minute_price_cache.get(pick["code"], {}).get(sell_date_3d, {}) if sell_date_3d else {}
            sell_price_3d_5m = minute_prices_3d.get("09:35:00")
            sell_price_3d_10m = minute_prices_3d.get("09:40:00")
            buy_price = pick["price"]
            buy_amount = min(slot_amount, cash)
            if buy_amount <= 0 or buy_price <= 0 or sell_price <= 0:
                continue
            shares = buy_amount / buy_price
            sell_amount = shares * sell_price
            profit = sell_amount - buy_amount
            return_rate = profit / buy_amount * 100
            cash -= buy_amount
            scheduled_sells.setdefault(sell_date, []).append({"sell_amount": sell_amount, "profit": profit})
            conn.execute(
                """
                insert into trades(
                    buy_date, sell_date, code, name, buy_price, sell_price,
                    sell_price_5m, sell_price_10m, sell_date_3d,
                    sell_price_3d, sell_price_3d_5m, sell_price_3d_10m, shares,
                    buy_amount, sell_amount, profit, return_rate, market_cap, turnover_rate,
                    pct_change, j_rank_60, sine_r2, sine_amplitude, sine_period, k, d, j
                ) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    buy_date,
                    sell_date,
                    pick["code"],
                    pick["name"],
                    buy_price,
                    sell_price,
                    sell_price_5m,
                    sell_price_10m,
                    sell_date_3d,
                    sell_price_3d,
                    sell_price_3d_5m,
                    sell_price_3d_10m,
                    shares,
                    buy_amount,
                    sell_amount,
                    profit,
                    return_rate,
                    pick["market_cap"],
                    pick["turnover_rate"],
                    pick["pct_change"],
                    pick["j_rank_60"],
                    pick["sine_r2"],
                    pick["sine_amplitude"],
                    pick["sine_period"],
                    pick["k"],
                    pick["d"],
                    pick["j"],
                ),
            )

        print(f"simulated {min(day_no, 60)}/60 {buy_date} picks={len(picks)} cash={cash:.2f}", file=sys.stderr)

    conn.execute("insert into meta values(?,?)", ("generated_at", time.strftime("%Y-%m-%d %H:%M:%S")))
    conn.execute("insert into meta values(?,?)", ("stock_count", str(len(market_data))))
    conn.execute("insert into meta values(?,?)", ("initial_cash", f"{INITIAL_CASH:.2f}"))
    conn.commit()


def rebuild_database():
    conn = connect()
    try:
        init_db(conn)
        market_data = load_market_data()
        simulate(conn, market_data)
    finally:
        conn.close()


def rows_to_dicts(rows):
    return [dict(row) for row in rows]


STRATEGY_FIELDS = {
    "sine_amplitude",
    "sine_r2",
    "sine_period",
    "j_rank_60",
    "j",
    "k",
    "d",
    "pct_change",
    "turnover_rate",
    "price",
    "market_cap",
}

SELL_PRICE_FIELDS = {
    "open": "sell_price",
    "5m": "sell_price_5m",
    "10m": "sell_price_10m",
    "open3": "sell_price_3d",
    "5m3": "sell_price_3d_5m",
    "10m3": "sell_price_3d_10m",
}

SELL_DATE_FIELDS = {
    "open": "sell_date",
    "5m": "sell_date",
    "10m": "sell_date",
    "open3": "sell_date_3d",
    "5m3": "sell_date_3d",
    "10m3": "sell_date_3d",
}

SELL_MODE_LABELS = {
    "open": "第二天开盘",
    "5m": "第二天5分钟",
    "10m": "第二天10分钟",
    "open3": "第三天开盘",
    "5m3": "第三天5分钟",
    "10m3": "第三天10分钟",
}

FIXED_RULE_STRATEGY = {
    "field": "sine_r2",
    "dir": "asc",
    "count": 1,
    "sell_mode": "10m",
    "filter": "positive_rule_v1",
    "name": "固定正收益规则",
    "description": "换手率<=2，J低位排名<=2，按R方从低到高，每天买1只，第二天10分钟价卖出",
}


def parse_strategy_params(params):
    field = (params.get("field") or ["sine_amplitude"])[0]
    if field not in STRATEGY_FIELDS:
        field = "sine_amplitude"
    direction = (params.get("dir") or ["desc"])[0]
    if direction not in ("asc", "desc"):
        direction = "desc"
    try:
        count = int((params.get("count") or ["5"])[0])
    except ValueError:
        count = 5
    sell_mode = (params.get("sellMode") or ["open"])[0]
    if sell_mode not in SELL_PRICE_FIELDS:
        sell_mode = "open"
    return {
        "field": field,
        "dir": direction,
        "count": max(0, min(SLOT_COUNT, count)),
        "sell_mode": sell_mode,
        "filter": None,
        "name": "当前选择策略",
    }


def sort_candidates(rows, strategy):
    reverse = strategy["dir"] == "desc"

    def key(row):
        value = row.get(strategy["field"])
        if value is None:
            return float("-inf") if reverse else float("inf")
        return value

    return sorted(rows, key=lambda row: (key(row), row["code"]), reverse=reverse)


def passes_strategy_filter(row, strategy):
    if strategy.get("filter") == "positive_rule_v1":
        turnover = row.get("turnover_rate")
        j_rank = row.get("j_rank_60")
        return turnover is not None and turnover <= 2 and j_rank is not None and j_rank <= 2
    return True


def simulate_strategy(conn, strategy):
    trade_rows = rows_to_dicts(
        conn.execute(
            """
            select
                t.buy_date, t.sell_date, t.code, t.name, t.buy_price, t.sell_price,
                t.sell_price as sell_price_open, t.sell_price_5m, t.sell_price_10m,
                t.sell_date_3d, t.sell_price_3d, t.sell_price_3d_5m, t.sell_price_3d_10m,
                t.market_cap, t.turnover_rate, t.pct_change, t.j_rank_60, t.sine_r2,
                t.sine_amplitude, t.sine_period, t.k, t.d, t.j
            from trades t
            order by t.buy_date, t.sine_amplitude desc
            """
        ).fetchall()
    )
    pick_rows = rows_to_dicts(
        conn.execute(
            """
            select
                date as buy_date, code, name, price, market_cap, turnover_rate,
                pct_change, j_rank_60, sine_r2, sine_amplitude, sine_period, k, d, j
            from picks
            order by date, sine_amplitude desc
            """
        ).fetchall()
    )
    curve_dates = [row["date"] for row in conn.execute("select date from equity_curve order by date").fetchall()]
    meta = {row["key"]: row["value"] for row in conn.execute("select key, value from meta").fetchall()}

    trade_by_key = {(row["buy_date"], row["code"]): row for row in trade_rows}
    buy_groups = {}
    for row in pick_rows:
        trade = trade_by_key.get((row["buy_date"], row["code"]), {})
        row["price"] = row["price"]
        row["buy_price"] = row["price"]
        row["sell_date"] = trade.get("sell_date")
        row["sell_price_open"] = trade.get("sell_price_open")
        row["sell_price_5m"] = trade.get("sell_price_5m")
        row["sell_price_10m"] = trade.get("sell_price_10m")
        row["sell_date_3d"] = trade.get("sell_date_3d")
        row["sell_price_3d"] = trade.get("sell_price_3d")
        row["sell_price_3d_5m"] = trade.get("sell_price_3d_5m")
        row["sell_price_3d_10m"] = trade.get("sell_price_3d_10m")
        selected_field = SELL_PRICE_FIELDS[strategy["sell_mode"]]
        selected_price = trade.get(selected_field)
        selected_date = trade.get(SELL_DATE_FIELDS[strategy["sell_mode"]])
        if selected_price:
            row["sell_date"] = selected_date
            row["sell_price"] = selected_price
            row["sell_price_source"] = SELL_MODE_LABELS[strategy["sell_mode"]]
        else:
            row["sell_price"] = trade.get("sell_price_open")
            row["sell_price_source"] = "开盘"
        buy_groups.setdefault(row["buy_date"], []).append(row)

    cash = INITIAL_CASH
    scheduled_sells = {}
    curve = []
    day_records = {}
    trade_count = 0
    timeline = sorted(set(curve_dates) | set(buy_groups))
    final_date = timeline[-1] if timeline else None

    for date in timeline:
        sells = scheduled_sells.pop(date, [])
        daily_profit = sum(row["profit"] for row in sells)
        if sells:
            cash += sum(row["sell_amount"] for row in sells)
            trade_count += len(sells)
        day_records.setdefault(date, {"date": date, "buys": [], "sells": []})["sells"] = sells

        if date in curve_dates:
            cumulative = cash - INITIAL_CASH
            curve.append(
                {
                    "date": date,
                    "daily_profit": daily_profit,
                    "cumulative_profit": cumulative,
                    "invested": cash,
                    "return_rate": cumulative / INITIAL_CASH * 100,
                }
            )

        filtered = [row for row in buy_groups.get(date, []) if passes_strategy_filter(row, strategy)]
        candidates = sort_candidates(filtered, strategy)[: strategy["count"]]
        slot_amount = cash / SLOT_COUNT if cash > 0 else 0.0
        buys = []
        for candidate in candidates:
            buy_price = candidate["buy_price"]
            sell_price = candidate["sell_price"]
            buy_amount = min(slot_amount, cash)
            if buy_amount <= 0 or buy_price <= 0:
                continue
            shares = buy_amount / buy_price
            has_sell = candidate.get("sell_date") and sell_price and sell_price > 0
            if not has_sell and date != final_date:
                continue
            sell_amount = shares * sell_price if has_sell else None
            profit = sell_amount - buy_amount if has_sell else None
            return_rate = profit / buy_amount * 100 if has_sell else None
            cash -= buy_amount
            trade = dict(candidate)
            trade.update(
                {
                    "shares": shares,
                    "buy_amount": buy_amount,
                    "sell_amount": sell_amount,
                    "profit": profit,
                    "return_rate": return_rate,
                }
            )
            buys.append(trade)
            if has_sell:
                scheduled_sells.setdefault(trade["sell_date"], []).append(trade)
        day_records.setdefault(date, {"date": date, "buys": [], "sells": []})["buys"] = buys

    latest = curve[-1] if curve else {"cumulative_profit": 0.0, "return_rate": 0.0}
    return {
        "curve": curve,
        "trade_count": trade_count,
        "total_profit": latest["cumulative_profit"],
        "return_rate": latest["return_rate"],
        "generated_at": meta.get("generated_at"),
        "stock_count": meta.get("stock_count"),
        "strategy": strategy,
        "days": day_records,
    }


def api_summary(params=None):
    conn = connect()
    try:
        result = simulate_strategy(conn, parse_strategy_params(params or {}))
        result.pop("days", None)
        return result
    finally:
        conn.close()


def api_day(date, params=None):
    conn = connect()
    try:
        result = simulate_strategy(conn, parse_strategy_params(params or {}))
        return result["days"].get(date, {"date": date, "buys": [], "sells": []})
    finally:
        conn.close()


def api_rule_summary():
    conn = connect()
    try:
        result = simulate_strategy(conn, dict(FIXED_RULE_STRATEGY))
        result.pop("days", None)
        return result
    finally:
        conn.close()


def api_rule_day(date):
    conn = connect()
    try:
        result = simulate_strategy(conn, dict(FIXED_RULE_STRATEGY))
        return result["days"].get(date, {"date": date, "buys": [], "sells": []})
    finally:
        conn.close()


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>A股KDJ虚拟盘</title>
  <style>
    :root { color-scheme: light; --bg:#f7f8fb; --panel:#fff; --ink:#17202a; --muted:#657080; --line:#d9dee7; --accent:#0f766e; --rule:#c2410c; --red:#b42318; --green:#067647; }
    * { box-sizing: border-box; }
    body { margin:0; font-family: "Microsoft YaHei", "Segoe UI", Arial, sans-serif; background:var(--bg); color:var(--ink); }
    header { padding:22px 28px 12px; border-bottom:1px solid var(--line); background:var(--panel); }
    h1 { margin:0 0 12px; font-size:24px; font-weight:700; letter-spacing:0; }
    .metrics { display:grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap:12px; }
    .metric { border:1px solid var(--line); background:#fbfcfe; padding:12px; border-radius:8px; }
    .metric span { display:block; color:var(--muted); font-size:12px; margin-bottom:6px; }
    .metric strong { font-size:21px; }
    main { padding:18px 28px 28px; }
    .panel { background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:14px; margin-bottom:16px; }
    .chartwrap { position:relative; }
    .legend { display:flex; gap:16px; align-items:center; margin-bottom:8px; color:var(--muted); font-size:12px; }
    .legend span { display:inline-flex; align-items:center; gap:6px; }
    .legend i { width:22px; height:3px; border-radius:999px; display:inline-block; }
    .legend .current i { background:var(--accent); }
    .legend .rule i { background:var(--rule); }
    canvas { width:100%; height:340px; display:block; cursor:crosshair; }
    .charttip { display:none; position:absolute; min-width:180px; padding:9px 10px; border:1px solid var(--line); border-radius:8px; background:rgba(255,255,255,0.96); box-shadow:0 8px 24px rgba(17,24,39,0.12); color:var(--ink); font-size:12px; line-height:1.65; pointer-events:none; z-index:2; }
    .daybar { display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:10px; }
    .daybar h2 { margin:0; font-size:18px; }
    .operation-block { margin-top:14px; }
    .operation-block:first-child { margin-top:0; }
    .operation-title { display:flex; align-items:center; gap:8px; margin:0 0 8px; font-size:15px; font-weight:700; color:var(--ink); }
    .operation-count { color:var(--muted); font-size:12px; font-weight:400; }
    .strategy-record { border-top:1px solid var(--line); padding-top:14px; margin-top:14px; }
    .strategy-record:first-child { border-top:0; padding-top:0; margin-top:0; }
    .strategy-heading { display:flex; flex-wrap:wrap; align-items:baseline; gap:8px; margin:0 0 10px; font-size:16px; }
    .strategy-heading small { color:var(--muted); font-weight:400; }
    .rule-heading { color:var(--rule); }
    .day-summary { display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:10px; margin-bottom:14px; }
    .day-summary div { border:1px solid var(--line); border-radius:8px; background:#fbfcfe; padding:10px 12px; }
    .day-summary span { display:block; color:var(--muted); font-size:12px; margin-bottom:4px; }
    .day-summary strong { font-size:17px; }
    .strategybar { display:flex; flex-wrap:wrap; align-items:end; gap:12px; }
    .control { display:flex; flex-direction:column; gap:5px; min-width:150px; }
    .control label { color:var(--muted); font-size:12px; }
    select { border:1px solid var(--line); border-radius:6px; background:#fff; color:var(--ink); padding:8px 10px; font:inherit; }
    button { border:1px solid var(--line); background:#fff; color:var(--ink); padding:7px 12px; border-radius:6px; cursor:pointer; }
    button.active { background:var(--accent); border-color:var(--accent); color:#fff; }
    table { width:100%; border-collapse:collapse; font-size:13px; }
    th, td { padding:8px 7px; border-bottom:1px solid #edf0f5; text-align:right; white-space:nowrap; }
    th:nth-child(1), td:nth-child(1), th:nth-child(2), td:nth-child(2) { text-align:left; }
    th { color:#4b5563; font-weight:600; background:#fafafa; position:sticky; top:0; }
    th.sortable { cursor:pointer; user-select:none; }
    th.sortable:hover { color:#0f766e; }
    .tablewrap { max-height:420px; overflow:auto; border:1px solid var(--line); border-radius:8px; }
    .pos { color:var(--red); }
    .neg { color:var(--green); }
    .empty { padding:24px; color:var(--muted); text-align:center; }
    @media (max-width: 760px) { .metrics, .day-summary { grid-template-columns:1fr 1fr; } header, main { padding-left:14px; padding-right:14px; } canvas { height:280px; } }
  </style>
</head>
<body>
  <header>
    <h1>A股KDJ虚拟盘</h1>
    <div class="metrics">
      <div class="metric"><span>累计收益金额</span><strong id="totalProfit">--</strong></div>
      <div class="metric"><span>整体收益率</span><strong id="returnRate">--</strong></div>
      <div class="metric"><span>交易笔数</span><strong id="tradeCount">--</strong></div>
      <div class="metric"><span>生成时间</span><strong id="generatedAt">--</strong></div>
    </div>
  </header>
  <main>
    <section class="panel">
      <div class="strategybar">
        <div class="control">
          <label for="strategyField">买入排序字段</label>
          <select id="strategyField">
            <option value="sine_amplitude">正弦振幅</option>
            <option value="sine_r2">正弦拟合R方</option>
            <option value="sine_period">正弦周期</option>
            <option value="j_rank_60">近60日J线低位排名</option>
            <option value="j">J值</option>
            <option value="k">K值</option>
            <option value="d">D值</option>
            <option value="pct_change">当天涨幅</option>
            <option value="turnover_rate">换手率</option>
            <option value="price">价格</option>
            <option value="market_cap">市值</option>
          </select>
        </div>
        <div class="control">
          <label for="strategyDir">排序方向</label>
          <select id="strategyDir">
            <option value="desc">从高到低</option>
            <option value="asc">从低到高</option>
          </select>
        </div>
        <div class="control">
          <label for="strategyCount">每天买入数量</label>
          <select id="strategyCount">
            <option value="5">前5只</option>
            <option value="4">前4只</option>
            <option value="3">前3只</option>
            <option value="2">前2只</option>
            <option value="1">前1只</option>
            <option value="0">不买入</option>
          </select>
        </div>
        <div class="control">
          <label for="sellMode">卖出价格口径</label>
          <select id="sellMode">
            <option value="open">第二天开盘价</option>
            <option value="5m">第二天开盘后5分钟价</option>
            <option value="10m">第二天开盘后10分钟价</option>
            <option value="open3">第三天开盘价</option>
            <option value="5m3">第三天开盘后5分钟价</option>
            <option value="10m3">第三天开盘后10分钟价</option>
          </select>
        </div>
        <button id="applyStrategy">应用策略</button>
      </div>
    </section>
    <section class="panel">
      <div class="chartwrap">
        <div class="legend">
          <span class="current"><i></i>当前选择策略</span>
          <span class="rule"><i></i>固定正收益规则</span>
        </div>
        <canvas id="chart"></canvas>
        <div id="chartTip" class="charttip"></div>
      </div>
    </section>
    <section class="panel">
      <div class="daybar">
        <h2 id="dayTitle">交易记录</h2>
      </div>
      <div id="daySummary" class="day-summary"></div>
      <div id="table"></div>
    </section>
  </main>
  <script>
    const fmtMoney = v => Number(v || 0).toLocaleString("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
    const fmtPct = v => `${Number(v || 0).toFixed(2)}%`;
    const fmtNum = v => v === null || v === undefined ? "" : Number(v).toFixed(4);
    const state = {
      curve: [],
      ruleCurve: [],
      selectedDate: null,
      hoverIndex: null,
      day: null,
      ruleDay: null,
      ruleSummary: null,
      strategy: { field: "sine_amplitude", dir: "desc", count: 5, sellMode: "open" },
      sort: {
        sells: { key: "profit", dir: "desc" },
        buys: { key: "sine_amplitude", dir: "desc" }
      }
    };

    function strategyQuery() {
      return new URLSearchParams(state.strategy).toString();
    }

    async function load() {
      const [summary, ruleSummary] = await Promise.all([
        fetch(`/api/summary?${strategyQuery()}`).then(r => r.json()),
        fetch(`/api/rule_summary`).then(r => r.json())
      ]);
      state.curve = summary.curve;
      state.ruleCurve = ruleSummary.curve;
      state.ruleSummary = ruleSummary;
      state.selectedDate = state.curve[state.curve.length - 1]?.date;
      state.hoverIndex = null;
      document.getElementById("totalProfit").textContent = fmtMoney(summary.total_profit);
      document.getElementById("returnRate").textContent = fmtPct(summary.return_rate);
      document.getElementById("tradeCount").textContent = summary.trade_count;
      document.getElementById("generatedAt").textContent = summary.generated_at || "--";
      drawChart();
      await selectDate(state.selectedDate);
    }

    async function selectDate(date) {
      if (!date) return;
      state.selectedDate = date;
      [state.day, state.ruleDay] = await Promise.all([
        fetch(`/api/day?date=${encodeURIComponent(date)}&${strategyQuery()}`).then(r => r.json()),
        fetch(`/api/rule_day?date=${encodeURIComponent(date)}`).then(r => r.json())
      ]);
      document.getElementById("dayTitle").textContent = `${date} 交易记录`;
      renderDaySummary();
      renderTable();
      drawChart();
    }

    function selectedPoint() {
      return state.curve.find(p => p.date === state.selectedDate) || null;
    }

    function pointAt(curve, date) {
      return curve.find(p => p.date === date) || null;
    }

    function renderDaySummary() {
      const point = selectedPoint();
      const rulePoint = pointAt(state.ruleCurve, state.selectedDate);
      const el = document.getElementById("daySummary");
      if (!point) {
        el.innerHTML = "";
        return;
      }
      const profitClass = Number(point.cumulative_profit || 0) >= 0 ? "pos" : "neg";
      const dailyClass = Number(point.daily_profit || 0) >= 0 ? "pos" : "neg";
      const ruleProfitClass = Number(rulePoint?.cumulative_profit || 0) >= 0 ? "pos" : "neg";
      el.innerHTML = `
        <div><span>当天收益</span><strong class="${dailyClass}">${fmtMoney(point.daily_profit)}</strong></div>
        <div><span>第一天到当天累计收益</span><strong class="${profitClass}">${fmtMoney(point.cumulative_profit)}</strong></div>
        <div><span>当天账户金额</span><strong>${fmtMoney(point.invested)}</strong></div>
        <div><span>固定规则累计收益</span><strong class="${ruleProfitClass}">${fmtMoney(rulePoint?.cumulative_profit)}</strong></div>
        <div><span>固定规则收益率</span><strong class="${ruleProfitClass}">${fmtPct(rulePoint?.return_rate)}</strong></div>
        <div><span>固定规则交易笔数</span><strong>${state.ruleSummary?.trade_count ?? "--"}</strong></div>
      `;
    }

    function drawChart() {
      const canvas = document.getElementById("chart");
      const dpr = window.devicePixelRatio || 1;
      const rect = canvas.getBoundingClientRect();
      canvas.width = rect.width * dpr;
      canvas.height = rect.height * dpr;
      const ctx = canvas.getContext("2d");
      ctx.scale(dpr, dpr);
      const w = rect.width, h = rect.height;
      ctx.clearRect(0, 0, w, h);
      const pad = {l:58, r:18, t:24, b:34};
      const values = [...state.curve, ...state.ruleCurve].map(x => x.cumulative_profit);
      const min = Math.min(...values, 0), max = Math.max(...values, 1);
      const span = max - min || 1;
      const x = i => pad.l + (w - pad.l - pad.r) * i / Math.max(1, state.curve.length - 1);
      const y = v => pad.t + (h - pad.t - pad.b) * (1 - (v - min) / span);
      ctx.strokeStyle = "#d9dee7"; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(pad.l, pad.t); ctx.lineTo(pad.l, h-pad.b); ctx.lineTo(w-pad.r, h-pad.b); ctx.stroke();
      ctx.fillStyle = "#657080"; ctx.font = "12px Microsoft YaHei";
      for (let i=0; i<=4; i++) {
        const v = min + span * i / 4, yy = y(v);
        ctx.strokeStyle = "#eef1f5"; ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(w-pad.r, yy); ctx.stroke();
        ctx.fillText(fmtMoney(v), 6, yy + 4);
      }
      function drawLine(curve, color, width) {
        if (!curve.length) return;
        ctx.strokeStyle = color; ctx.lineWidth = width; ctx.beginPath();
        curve.forEach((p, i) => { const xx=x(i), yy=y(p.cumulative_profit); i ? ctx.lineTo(xx, yy) : ctx.moveTo(xx, yy); });
        ctx.stroke();
      }
      drawLine(state.curve, "#0f766e", 2.5);
      drawLine(state.ruleCurve, "#c2410c", 2);
      const idx = state.curve.findIndex(p => p.date === state.selectedDate);
      if (idx >= 0) {
        const p = state.curve[idx], xx=x(idx), yy=y(p.cumulative_profit);
        ctx.fillStyle = "#0f766e"; ctx.beginPath(); ctx.arc(xx, yy, 5, 0, Math.PI*2); ctx.fill();
        const rulePoint = state.ruleCurve[idx];
        if (rulePoint) {
          ctx.fillStyle = "#c2410c"; ctx.beginPath(); ctx.arc(xx, y(rulePoint.cumulative_profit), 4.5, 0, Math.PI*2); ctx.fill();
        }
        ctx.fillStyle = "#17202a"; ctx.fillText(p.date, Math.max(60, Math.min(w-100, xx-38)), h-10);
      }
      if (state.hoverIndex !== null && state.hoverIndex >= 0 && state.curve[state.hoverIndex]) {
        const p = state.curve[state.hoverIndex], xx=x(state.hoverIndex), yy=y(p.cumulative_profit);
        const rulePoint = state.ruleCurve[state.hoverIndex];
        ctx.save();
        ctx.strokeStyle = "#94a3b8";
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(xx, pad.t);
        ctx.lineTo(xx, h - pad.b);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = "#17202a";
        ctx.beginPath();
        ctx.arc(xx, yy, 4.5, 0, Math.PI * 2);
        ctx.fill();
        if (rulePoint) {
          ctx.fillStyle = "#c2410c";
          ctx.beginPath();
          ctx.arc(xx, y(rulePoint.cumulative_profit), 4.5, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }

    function nearestChartIndex(event) {
      if (!state.curve.length) return -1;
      const rect = event.currentTarget.getBoundingClientRect();
      const padL = 58, padR = 18;
      const ratio = (event.clientX - rect.left - padL) / Math.max(1, rect.width - padL - padR);
      return Math.max(0, Math.min(state.curve.length - 1, Math.round(ratio * (state.curve.length - 1))));
    }

    function updateChartTip(event) {
      const idx = nearestChartIndex(event);
      const point = state.curve[idx];
      const tip = document.getElementById("chartTip");
      if (!point) {
        tip.style.display = "none";
        return;
      }
      state.hoverIndex = idx;
      const rulePoint = state.ruleCurve[idx];
      tip.innerHTML = `日期：${point.date}<br>当前策略累计收益：${fmtMoney(point.cumulative_profit)}<br>当前策略收益率：${fmtPct(point.return_rate)}${rulePoint ? `<br>固定规则累计收益：${fmtMoney(rulePoint.cumulative_profit)}<br>固定规则收益率：${fmtPct(rulePoint.return_rate)}` : ""}`;
      tip.style.display = "block";
      const rect = event.currentTarget.getBoundingClientRect();
      const left = Math.max(8, Math.min(rect.width - 188, event.clientX - rect.left + 12));
      const top = Math.max(8, Math.min(rect.height - 92, event.clientY - rect.top - 14));
      tip.style.left = `${left}px`;
      tip.style.top = `${top}px`;
      drawChart();
    }

    document.getElementById("chart").addEventListener("click", e => {
      const idx = nearestChartIndex(e);
      selectDate(state.curve[idx].date);
    });
    document.getElementById("chart").addEventListener("mousemove", updateChartTip);
    document.getElementById("chart").addEventListener("mouseleave", () => {
      state.hoverIndex = null;
      document.getElementById("chartTip").style.display = "none";
      drawChart();
    });

    document.getElementById("applyStrategy").onclick = async () => {
      state.strategy = {
        field: document.getElementById("strategyField").value,
        dir: document.getElementById("strategyDir").value,
        count: Number(document.getElementById("strategyCount").value),
        sellMode: document.getElementById("sellMode").value
      };
      await load();
    };

    function tableHtml(day, type, title, strategyKey) {
      const rows = day?.[type] || [];
      const isSell = type === "sells";
      const columns = isSell
        ? [
            ["code","代码"],["name","名称"],["buy_amount","买入金额"],["buy_price","买入价"],["sell_price_open","次日开盘价"],["sell_price_5m","次日5分钟价"],["sell_price_10m","次日10分钟价"],["sell_date_3d","第三天日期"],["sell_price_3d","第三天开盘价"],["sell_price_3d_5m","第三天5分钟价"],["sell_price_3d_10m","第三天10分钟价"],["sell_price","本次卖出价"],["sell_price_source","卖出口径"],["profit","收益"],["return_rate","收益率"],
            ["market_cap","市值"],["turnover_rate","换手率"],["pct_change","当天涨幅"],["j_rank_60","J排名"],["sine_r2","R方"],
            ["sine_amplitude","振幅"],["sine_period","周期"],["k","K"],["d","D"],["j","J"]
          ]
        : [
            ["code","代码"],["name","名称"],["buy_amount","买入金额"],["price","买入价"],["sell_price_open","次日开盘价"],["sell_price_5m","次日5分钟价"],["sell_price_10m","次日10分钟价"],["sell_date_3d","第三天日期"],["sell_price_3d","第三天开盘价"],["sell_price_3d_5m","第三天5分钟价"],["sell_price_3d_10m","第三天10分钟价"],["sell_price","本次卖出价"],["sell_price_source","卖出口径"],["market_cap","市值"],["turnover_rate","换手率"],["pct_change","当天涨幅"],
            ["j_rank_60","J排名"],["sine_r2","R方"],["sine_amplitude","振幅"],["sine_period","周期"],["k","K"],["d","D"],["j","J"]
          ];
      const sort = state.sort[type];
      const sortedRows = [...rows].sort((a, b) => {
        const av = a[sort.key], bv = b[sort.key];
        const an = Number(av), bn = Number(bv);
        let result;
        if (!Number.isNaN(an) && !Number.isNaN(bn) && av !== null && bv !== null) {
          result = an - bn;
        } else {
          result = String(av ?? "").localeCompare(String(bv ?? ""), "zh-CN");
        }
        return sort.dir === "asc" ? result : -result;
      });
      const head = columns.map(([key, label]) => {
        const mark = sort.key === key ? (sort.dir === "asc" ? " ↑" : " ↓") : "";
        return `<th class="sortable" data-type="${type}" data-key="${key}" data-strategy="${strategyKey}">${label}${mark}</th>`;
      }).join("");
      const body = rows.length ? sortedRows.map(r => {
        const profitClass = Number(r.profit || 0) >= 0 ? "pos" : "neg";
        return isSell
          ? `<tr><td>${r.code}</td><td>${r.name}</td><td>${fmtMoney(r.buy_amount)}</td><td>${fmtNum(r.buy_price)}</td><td>${fmtNum(r.sell_price_open)}</td><td>${fmtNum(r.sell_price_5m)}</td><td>${fmtNum(r.sell_price_10m)}</td><td>${r.sell_date_3d || ""}</td><td>${fmtNum(r.sell_price_3d)}</td><td>${fmtNum(r.sell_price_3d_5m)}</td><td>${fmtNum(r.sell_price_3d_10m)}</td><td>${fmtNum(r.sell_price)}</td><td>${r.sell_price_source || ""}</td><td class="${profitClass}">${fmtMoney(r.profit)}</td><td class="${profitClass}">${fmtPct(r.return_rate)}</td><td>${fmtNum(r.market_cap)}</td><td>${fmtNum(r.turnover_rate)}</td><td>${fmtNum(r.pct_change)}</td><td>${r.j_rank_60}</td><td>${fmtNum(r.sine_r2)}</td><td>${fmtNum(r.sine_amplitude)}</td><td>${r.sine_period}</td><td>${fmtNum(r.k)}</td><td>${fmtNum(r.d)}</td><td>${fmtNum(r.j)}</td></tr>`
          : `<tr><td>${r.code}</td><td>${r.name}</td><td>${fmtMoney(r.buy_amount)}</td><td>${fmtNum(r.price)}</td><td>${fmtNum(r.sell_price_open)}</td><td>${fmtNum(r.sell_price_5m)}</td><td>${fmtNum(r.sell_price_10m)}</td><td>${r.sell_date_3d || ""}</td><td>${fmtNum(r.sell_price_3d)}</td><td>${fmtNum(r.sell_price_3d_5m)}</td><td>${fmtNum(r.sell_price_3d_10m)}</td><td>${fmtNum(r.sell_price)}</td><td>${r.sell_price_source || ""}</td><td>${fmtNum(r.market_cap)}</td><td>${fmtNum(r.turnover_rate)}</td><td>${fmtNum(r.pct_change)}</td><td>${r.j_rank_60}</td><td>${fmtNum(r.sine_r2)}</td><td>${fmtNum(r.sine_amplitude)}</td><td>${r.sine_period}</td><td>${fmtNum(r.k)}</td><td>${fmtNum(r.d)}</td><td>${fmtNum(r.j)}</td></tr>`;
      }).join("") : `<tr><td colspan="${columns.length}" class="empty">当天没有${title}记录</td></tr>`;
      return `<div class="operation-block"><h3 class="operation-title">${title}<span class="operation-count">${rows.length} 笔</span></h3><div class="tablewrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div></div>`;
    }

    function strategyRecordHtml(day, title, subtitle, strategyKey, headingClass="") {
      return `
        <div class="strategy-record">
          <h3 class="strategy-heading ${headingClass}">${title}<small>${subtitle}</small></h3>
          ${tableHtml(day, "sells", "开盘卖出", strategyKey)}
          ${tableHtml(day, "buys", "尾盘买入", strategyKey)}
        </div>
      `;
    }

    function renderTable() {
      const ruleDesc = "换手率<=2，J排名<=2，R方从低到高，买1只，10分钟价卖出";
      document.getElementById("table").innerHTML =
        strategyRecordHtml(state.day, "当前选择策略", "按上方控件实时计算", "current") +
        strategyRecordHtml(state.ruleDay, "固定正收益规则", ruleDesc, "rule", "rule-heading");
      document.querySelectorAll("th.sortable").forEach(th => {
        th.onclick = () => {
          const key = th.dataset.key;
          const current = state.sort[th.dataset.type];
          current.dir = current.key === key && current.dir === "desc" ? "asc" : "desc";
          current.key = key;
          renderTable();
        };
      });
    }
    window.addEventListener("resize", drawChart);
    load();
  </script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode("utf-8"))
            return
        if parsed.path == "/api/summary":
            self.send_json(api_summary(urllib.parse.parse_qs(parsed.query)))
            return
        if parsed.path == "/api/day":
            params = urllib.parse.parse_qs(parsed.query)
            self.send_json(api_day(params.get("date", [""])[0], params))
            return
        if parsed.path == "/api/rule_summary":
            self.send_json(api_rule_summary())
            return
        if parsed.path == "/api/rule_day":
            params = urllib.parse.parse_qs(parsed.query)
            self.send_json(api_rule_day(params.get("date", [""])[0]))
            return
        self.send_error(404)

    def log_message(self, fmt, *args):
        return

    def send_json(self, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(open_browser=True):
    if not DB_PATH.exists():
        print("database not found, rebuilding...", file=sys.stderr)
        rebuild_database()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/"
    print(url)
    if open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    server.serve_forever()


def main():
    if "--refresh" in sys.argv:
        rebuild_database()
        if "--serve" not in sys.argv:
            return
    serve(open_browser="--no-open" not in sys.argv)


if __name__ == "__main__":
    main()

