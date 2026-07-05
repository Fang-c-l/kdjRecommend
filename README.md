# KDJ Recommend

本仓库包含 A 股 KDJ/J 线正弦规律筛选 skill、SQLite 虚拟盘工具，以及本次生成的示例输出结果。

## 目录结构

```text
skills/
  a-share-kdj-sine/              # A 股 KDJ/J 线筛选 Codex skill
  a-share-kdj-virtual-disk/      # 虚拟盘 Codex skill
tools/
  a_share_virtual_disk_tool/     # 可直接运行的本地虚拟盘 Web 工具
outputs/                        # 示例 CSV、策略回测报告
```

## 功能

### A 股 KDJ 筛选

`skills/a-share-kdj-sine` 会：

- 拉取新浪 A 股行情和日 K。
- 只筛选沪深主板普通 A 股。
- 过滤创业板、科创板、北交所，以及 `ST`、`*ST`、`XD`、`DX`、`DR`、`XR` 等名称标记票。
- 计算 `KDJ(9,3,3)`。
- 查找最近 60 日 J 线具备正弦规律、且当天 J 值处于近 60 日最低/次低/第三低的股票。
- 输出三段结果：
  - `固定策略精选`
  - `精挑细选`
  - `原始命中`

固定策略精选规则：

- 换手率 `<= 2`
- 近 60 日 J 线低位排名 `<= 2`
- 按正弦拟合 R 方从低到高排序
- 取第 1 只

精挑细选规则：

- 价格 `<= 100`
- 当天涨幅 `>= -5`
- 正弦周期 `<= 30`
- 换手率 `<= 5`
- 按正弦振幅倒序取前 5 只

### 虚拟盘

`tools/a_share_virtual_disk_tool` 是本地 Web 工具：

- 初始资金 `500000`
- 每天卖出后将账户资金分成 5 份
- 尾盘买入当天推荐股
- 次日按选择的卖出口径卖出：
  - 第二天开盘价
  - 第二天开盘后 5 分钟价，即 `09:35` 这根 5 分钟 K 线的收盘价
  - 第二天开盘后 10 分钟价，即 `09:40` 这根 5 分钟 K 线的收盘价
  - 第三天开盘价
  - 第三天开盘后 5 分钟价，即第三个交易日 `09:35` 这根 5 分钟 K 线的收盘价
  - 第三天开盘后 10 分钟价，即第三个交易日 `09:40` 这根 5 分钟 K 线的收盘价
- 页面显示收益曲线、当天买入/卖出记录、当前策略和固定正收益规则策略对比。

固定正收益规则策略：

- 换手率 `<= 2`
- 近 60 日 J 线低位排名 `<= 2`
- 按正弦拟合 R 方从低到高排序
- 每天买 1 只
- 第二天 10 分钟价卖出，分钟价缺失时回退开盘价

## 使用方法

### 1. 运行 KDJ 推荐股筛选

```powershell
python .\skills\a-share-kdj-sine\scripts\screen_a_share_kdj_sine.py --out .\outputs\today_kdj_recommendations.csv --workers 12
```

常用参数：

```powershell
python .\skills\a-share-kdj-sine\scripts\screen_a_share_kdj_sine.py --code 600916 --out .\outputs\single_stock.csv
python .\skills\a-share-kdj-sine\scripts\screen_a_share_kdj_sine.py --limit 300 --out .\outputs\sample.csv
```

### 2. 刷新虚拟盘数据库

```powershell
cd .\tools\a_share_virtual_disk_tool
python app.py --refresh
```

### 3. 启动虚拟盘页面

```powershell
cd .\tools\a_share_virtual_disk_tool
python app.py
```

打开页面：

```text
http://127.0.0.1:8765/
```

也可以双击：

```text
tools/a_share_virtual_disk_tool/启动虚拟盘.bat
```

## 示例输出

`outputs/` 中包含本次生成的示例结果：

- `today_kdj_recommendations_with_fixed_rule.csv`
- `today_kdj_recommendations.csv`
- `strategy_backtest_report.md`
- `positive_filtered_strategy_backtest.csv`
- `positive_strategy_backtest.csv`

## 注意

所有结果都是技术筛选和历史回测模拟，不构成投资建议，也不保证未来收益。
