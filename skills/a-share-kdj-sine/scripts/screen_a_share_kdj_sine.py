#!/usr/bin/env python3
import argparse
import csv
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed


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
            time.sleep(0.6 * (attempt + 1))
    raise last_error


def normalize_float(value):
    if value in (None, "-", ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_main_board_common_a_share(code):
    return code.startswith(("600", "601", "603", "605", "000", "001", "002", "003"))


def is_excluded_stock_name(name):
    normalized = re.sub(r"\s+", "", str(name or "")).upper()
    if not normalized:
        return False
    if "ST" in normalized:
        return True
    return normalized.startswith(("XD", "DX", "DR", "XR"))


def fetch_universe(limit=None):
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
                    "price": normalize_float(row.get("trade")),
                    "market_cap": normalize_float(row.get("mktcap")),
                    "turnover_rate": normalize_float(row.get("turnoverratio")),
                    "pct_change": normalize_float(row.get("changepercent")),
                }
            )
            if limit and len(stocks) >= limit:
                return stocks
        page += 1
    return stocks


def fetch_kline(symbol, days=140):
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
                "close": float(item["close"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
            }
        )
    return rows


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
        candidate = {
            "period": period,
            "r2": r2,
            "amplitude": amplitude,
            "score": r2 * min(1.0, amplitude / 30.0),
        }
        if best is None or candidate["score"] > best["score"]:
            best = candidate
    return best


def analyze_stock(stock, args):
    rows = fetch_kline(stock["symbol"], days=max(100, args.window + 50))
    if len(rows) < args.window + 9:
        return None
    kdj = calculate_kdj(rows)
    recent = kdj[-args.window :]
    j_values = [row["j"] for row in recent]
    latest = recent[-1]
    j_rank = sorted(j_values).index(latest["j"]) + 1
    if j_rank > args.low_rank:
        return None
    fit = fit_sine(j_values, args.min_period, args.max_period)
    if not fit or fit["r2"] < args.min_r2 or fit["amplitude"] < args.min_amplitude:
        return None
    return {
        "date": latest["date"],
        "code": stock["code"],
        "name": stock["name"],
        "price": stock["price"],
        "market_cap": stock["market_cap"],
        "turnover_rate": stock["turnover_rate"],
        "pct_change": stock["pct_change"],
        "j_rank_60": j_rank,
        "sine_r2": fit["r2"],
        "sine_amplitude": fit["amplitude"],
        "sine_period": fit["period"],
        "k": latest["k"],
        "d": latest["d"],
        "j": latest["j"],
    }


def pick_refined(rows, args):
    refined = [
        row
        for row in rows
        if row["price"] is not None
        and row["price"] <= args.refined_max_price
        and row["pct_change"] is not None
        and row["pct_change"] >= args.refined_min_pct_change
        and row["sine_period"] <= args.refined_max_period
        and row["turnover_rate"] is not None
        and row["turnover_rate"] <= args.refined_max_turnover
    ]
    refined.sort(key=lambda row: (-row["sine_amplitude"], -row["sine_r2"], row["code"]))
    return refined[: args.refined_count]


def pick_fixed_positive_rule(rows):
    fixed = [
        row
        for row in rows
        if row["turnover_rate"] is not None
        and row["turnover_rate"] <= 2
        and row["j_rank_60"] is not None
        and row["j_rank_60"] <= 2
    ]
    fixed.sort(key=lambda row: (row["sine_r2"], row["code"]))
    return fixed[:1]


def write_rows(fixed_rule_rows, refined_rows, all_rows, path):
    fields = [
        ("group", "分组"),
        ("date", "日期"),
        ("code", "代码"),
        ("name", "名称"),
        ("price", "价格"),
        ("market_cap", "市值"),
        ("turnover_rate", "换手率"),
        ("pct_change", "当天涨幅"),
        ("j_rank_60", "近60日J线低位排名"),
        ("sine_r2", "正弦拟合R方"),
        ("sine_amplitude", "正弦振幅"),
        ("sine_period", "正弦周期"),
        ("k", "K值"),
        ("d", "D值"),
        ("j", "J值"),
    ]
    headers = [header for _, header in fields]
    title_column = len(headers) // 2

    handle = open(path, "w", newline="", encoding="utf-8-sig") if path else sys.stdout
    try:
        writer = csv.writer(handle)
        writer.writerow(headers)

        def write_section_title(title):
            row = [""] * len(headers)
            row[title_column] = title
            writer.writerow(row)

        def write_blank_rows(count):
            for _ in range(count):
                writer.writerow([""] * len(headers))

        def format_value(value):
            return f"{value:.4f}" if isinstance(value, float) else value

        def write_data_rows(rows, group):
            for source_row in rows:
                row = dict(source_row, group=group)
                writer.writerow([format_value(row.get(key)) for key, _ in fields])

        write_section_title("固定策略精选")
        write_data_rows(fixed_rule_rows, "固定策略精选")
        write_blank_rows(3)
        write_section_title("精挑细选")
        write_data_rows(refined_rows, "精挑细选")
        write_blank_rows(3)
        write_section_title("原始命中")
        write_data_rows(all_rows, "原始命中")
    finally:
        if path:
            handle.close()


def parse_args():
    parser = argparse.ArgumentParser(description="Screen main-board A-share stocks by 60-day KDJ J-line sine pattern.")
    parser.add_argument("--out", help="CSV output path. Defaults to stdout.")
    parser.add_argument("--limit", type=int, help="Limit universe size for smoke tests.")
    parser.add_argument("--code", action="append", help="Analyze one or more stock codes instead of the full universe.")
    parser.add_argument("--window", type=int, default=60)
    parser.add_argument("--low-rank", type=int, default=3)
    parser.add_argument("--min-r2", type=float, default=0.55)
    parser.add_argument("--min-amplitude", type=float, default=15.0)
    parser.add_argument("--min-period", type=int, default=12)
    parser.add_argument("--max-period", type=int, default=45)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--refined-count", type=int, default=5)
    parser.add_argument("--refined-max-price", type=float, default=100.0)
    parser.add_argument("--refined-min-pct-change", type=float, default=-5.0)
    parser.add_argument("--refined-max-period", type=int, default=30)
    parser.add_argument("--refined-max-turnover", type=float, default=5.0)
    return parser.parse_args()


def main():
    args = parse_args()
    universe = fetch_universe(limit=args.limit)
    if args.code:
        wanted = {code.zfill(6) for code in args.code}
        universe = [stock for stock in universe if stock["code"] in wanted]

    matches = []
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(analyze_stock, stock, args): stock for stock in universe}
        for idx, future in enumerate(as_completed(futures), 1):
            stock = futures[future]
            try:
                result = future.result()
                if result:
                    matches.append(result)
            except Exception as exc:
                print(f"warn: {stock['code']} {stock['name']} failed: {exc}", file=sys.stderr)
            if idx % 300 == 0:
                print(f"processed {idx}/{len(universe)}, matches={len(matches)}", file=sys.stderr)

    matches.sort(key=lambda row: (-row["sine_r2"], row["j_rank_60"], row["code"]))
    fixed_rule = pick_fixed_positive_rule(matches)
    refined = pick_refined(matches, args)
    write_rows(fixed_rule, refined, matches, args.out)
    print(
        f"done: scanned={len(universe)} matches={len(matches)} fixed_rule={len(fixed_rule)} refined={len(refined)}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()

