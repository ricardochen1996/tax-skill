# 数据约定与字段说明

## 1. 标准交易记录

所有脚本最终都归一到下面这一种记录。JSON 可以是一个数组，也可以是 `{"transactions": [...]}`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `date` | string | 是 | `YYYY-MM-DD`；脚本也接受 `YYYY.MM.DD`、`YYYYMMDD` |
| `broker` | string | 是 | `长桥` / `富途` / 其他 |
| `market` | string | 是 | `美国` / `香港`；按国家（地区）分别计税 |
| `category` | string | 是 | `证券` / `期权` / `基金` |
| `code` | string | 交易必填 | 股票/ETF/期权代码；港股统一 5 位 + `.HK`，如 `00005.HK` |
| `name` | string | 否 | 证券名称 |
| `type` | string | 是 | 见下表 |
| `currency` | string | 是 | `USD` / `HKD` |
| `quantity` | number | 交易必填 | 买入/期初/送股为正，卖出为负；期权为合约张数 |
| `price` | number | 否 | 单价；期权为每张权利金报价 |
| `gross` | number | 是 | 买入为负，卖出/股息为正；期权已含 100 倍乘数 |
| `fee` | number | 是 | 手续费，通常 ≤ 0 |
| `tax` | number | 是 | 预扣税 ≤ 0；退税 > 0 |
| `remark` | string | 否 | 备注；`退税`/`预扣税退还` 等关键词用于人工核对 |
| `source_id` | string | 否 | 订单号/成交时间，用于去重 |
| `option_id` | string | 期权建议 | 合约描述，如 `260116 200 Call`、`XYZ250905P200` |
| `seq` | int | 否 | 同一天内的原始顺序，FIFO 匹配用 |

### type 取值

| type | 含义 | quantity | gross |
|---|---|---|---|
| `期初结转` | 上年末持仓转入 | 正 | 负（成本） |
| `买入` | 普通买入 / 平仓买入 / 买入平仓 | 正 | 负 |
| `卖出` | 普通卖出 / 沽空卖出 / 卖出平仓 | 负 | 正 |
| `行权买入` | 期权行权取得股票 | 正 | 负 |
| `行权卖出` | 期权行权交付股票 | 负 | 正 |
| `股息` | 现金分红或预扣税记录 | 0 | 分红为正；税记录 gross=0, tax≠0 |
| `利息` | 利息收入/支出、ADR 费、证券组合费 | 0 | 正或负 |
| `送股` | 送股/拆股调整 | 正 | 0 |

> `行权买入`/`行权卖出` 在计税上等同普通买卖，但保留类型便于核对。

## 2. 符号约定

```
买入:   quantity > 0, gross < 0, fee <= 0
卖出:   quantity < 0, gross > 0, fee <= 0
期初:   quantity > 0, gross < 0
股息:   gross > 0, tax = 0
预扣税: gross = 0, tax < 0
退税:   gross = 0, tax > 0
利息:   gross 可正可负
```

脚本对 `gross` 取绝对值计算成本，所以历史数据中个别港股买入 `gross` 为正也能兼容；但新数据请遵守上述约定。

## 3. 各类记录样例

```json
{"date":"2026-01-01","broker":"长桥","market":"美国","category":"证券","code":"MNO","name":"某黄金 ETF","type":"期初结转","currency":"USD","quantity":100,"price":150.0,"gross":-15000.0,"fee":0,"tax":0,"remark":"上年末结转"}
{"date":"2026-01-16","broker":"长桥","market":"美国","category":"证券","code":"JKL","name":"某能源","type":"股息","currency":"USD","quantity":0,"price":0,"gross":10.0,"fee":0,"tax":0,"remark":"现金分红"}
{"date":"2026-01-16","broker":"长桥","market":"美国","category":"证券","code":"JKL","name":"某能源","type":"股息","currency":"USD","quantity":0,"price":0,"gross":0,"fee":0,"tax":-1.0,"remark":"分红预扣税"}
{"date":"2026-02-25","broker":"长桥","market":"美国","category":"证券","code":"PQR","name":"PQR","type":"股息","currency":"USD","quantity":0,"price":0,"gross":0,"fee":0,"tax":1.0,"remark":"预扣税退还"}
{"date":"2026-03-24","broker":"长桥","market":"美国","category":"期权","code":"ABC","name":"ABC 260116 200 Put","type":"卖出","currency":"USD","quantity":-1,"price":2.0,"gross":200,"fee":-1.0,"tax":0,"option_id":"260116 200 Put"}
{"date":"2026-04-28","broker":"长桥","market":"美国","category":"期权","code":"ABC","name":"ABC 260116 200 Put","type":"买入","currency":"USD","quantity":1,"price":0,"gross":0,"fee":0,"tax":0,"remark":"期权行权/到期","option_id":"260116 200 Put"}
```

## 4. 类别推断（兼容旧 JSON）

旧 JSON 没有 `category` 时，`scripts/common.py` 按以下顺序推断：

1. `name`/`code` 含 `基金`、`Accumulation`，或代码以 `HK0000` 开头 → `基金`
2. 代码匹配 `XXXXXX[CP]XXXX`（如 `XYZ250905P200`）→ `期权`
3. 名称含 `Call`/`Put` 或 `DDMMYY strike Call/Put` → `期权`
4. `|gross/quantity| ≈ price × 100`（且明显不等于 price）→ `期权`
5. 其余 → `证券`

第 4 条用于识别长桥旧数据：期权行权价看起来像正股价格，但 `gross/quantity` 是报价的 100 倍。

## 5. 标的键（instrument）

同一代码可能同时有正股和期权，所以内部用 `instrument` 而不是 `code` 分组：

| 场景 | instrument |
|---|---|
| 正股 | `AAPL` |
| 长桥期权（代码+描述） | `XYZ\|OPT\|260116 200 Call` |
| 长桥期权（完整合约代码） | `XYZ\|OPT\|XYZ251114C200` 归一为 `XYZ\|OPT\|251114 200 Call`（有描述时） |
| 富途期权 | `XYZ\|OPT\|XYZ250905P200` |
| 基金 | `FUNDCODE\|FUND` |

期权开仓与行权/到期平仓必须落在同一个 `instrument`，否则期末会留下幽灵持仓。

## 6. 期初结转格式

### 6.1 单笔汇总（加权平均）

```json
[
  {
    "date": "2025-01-01",
    "broker": "长桥",
    "market": "美国",
    "category": "证券",
    "code": "MNO",
    "name": "某黄金 ETF",
    "type": "期初结转",
    "currency": "USD",
    "quantity": 25,
    "price": 227.1442,
    "gross": -5678.61,
    "fee": 0,
    "tax": 0,
    "remark": "上年末结转"
  }
]
```

### 6.2 分 lot（FIFO）

同一条记录可带 `lots`，或在文件中写多条同代码、不同 `price/gross` 的 `期初结转`：

```json
{
  "date": "2025-01-01",
  "broker": "长桥",
  "market": "美国",
  "category": "证券",
  "code": "DEF",
  "name": "某电商",
  "type": "期初结转",
  "currency": "USD",
  "quantity": 25,
  "price": 0,
  "gross": 0,
  "lots": [
    {"date": "2026-01-19", "quantity": 25, "unit_cost": 400.0},
    {"date": "2026-01-21", "quantity": 25, "unit_cost": 390.0}
  ]
}
```

`make_openings.py` 会按上一年度结果自动生成：FIFO 每个剩余 lot 一条，加权平均每个标的汇总一条。期末空头不会自动结转，需手工处理。

## 7. compute.py 输出

以下数字均为示例：

```json
{
  "year": "2026",
  "method": "weighted",
  "settings": {
    "include_buy_fees": true,
    "include_funds": false,
    "tax_rate": 0.2,
    "floor_negative": true,
    "carry_in": {"美国": 0}
  },
  "rates": {"USD": 7.0, "HKD": 0.91},
  "instruments": [
    {
      "broker": "长桥", "market": "美国", "code": "AAPL", "category": "证券",
      "instrument": "AAPL", "currency": "USD",
      "opening_qty": 100, "opening_cost": 15000,
      "buy_qty": 50, "buy_cost": 8000,
      "sell_qty": 100, "sell_proceeds": 20000, "sell_fees": 10,
      "realized_cost": 16000, "realized_pnl": 3990,
      "ending_qty": 50, "ending_cost": 7000,
      "ending_short_qty": 0, "ending_short_proceeds": 0,
      "dividends": 10, "withheld": 1, "refund": 0,
      "interest": 0,
      "method_used": "weighted",
      "notes": [],
      "ending_lots": []
    }
  ],
  "markets": {
    "美国": {
      "currency": "USD",
      "rate": 7.0,
      "dividends": 10,
      "interest": -20,
      "realized_pnl": 4000,
      "withheld": 1,
      "refund": 0,
      "net_paid": 1,
      "credit_limit": 5614,
      "paid_rmb": 7,
      "owed": 5607,
      "carry_out": 0,
      "chain": {
        "①_dividends_rmb": 70,
        "②_dividend_tax": 14,
        "③_interest_rmb": -140,
        "④_interest_tax": 0,
        "⑤_realized_pnl_rmb": 28000,
        "⑥_property_taxable_rmb": 28000,
        "⑦_property_tax": 5600,
        "⑧_loss_memo_rmb": 0,
        "⑨_credit_limit": 5614,
        "⑩_paid_rmb": 7,
        "⑪_current_credit": 7,
        "⑫_owed": 5607,
        "⑬_carry_out": 0
      },
      "brokers": {
        "富途": {"realized_pnl": 1000, "dividends": 0, "interest": 0, "withheld": 0, "refund": 0, "net_paid": 0},
        "长桥": {"realized_pnl": 3000, "dividends": 10, "interest": -20, "withheld": 1, "refund": 0, "net_paid": 1}
      }
    }
  },
  "totals": {"owed": 5607, "owed_us": 5607, "owed_hk": 0, "carry_out": 0},
  "warnings": []
}
```

## 8. 命令行参数速查

### parse_longbridge.py

| 参数 | 说明 |
|---|---|
| `--text-json` | `{"2025-202501": "text..."}` 映射 |
| `--text-dir` | `.txt` 目录 |
| `--pdf-dir` | 月结单 PDF 目录；自动优先 `_decrypted.pdf` |
| `--ticker-map` | 名称 → 代码 JSON |
| `--fee-source net\|detail` | 手续费取净现金流差额（默认）或费用明细合计 |
| `--year` | 只保留该年记录 |
| `--out` | 输出 JSON |

### parse_futu.py

| 参数 | 说明 |
|---|---|
| `--workbook` | 年度账单 xlsx |
| `--income-summary` | 可选收入汇总 xlsx |
| `--include-coupons` | 卡券入金是否计入利息（默认否） |
| `--year` / `--out` | 年度与输出 |

### compute.py

| 参数 | 说明 |
|---|---|
| `--transactions` | 一个或多个标准 JSON |
| `--openings` | 期初结转 JSON |
| `--method weighted\|fifo` | 核算方法 |
| `--rates USD=..,HKD=..` | 年末汇率 |
| `--exclude-buy-fees` | 不计买入手续费（旧模板口径） |
| `--legacy-netting` | 允许负利息冲减（旧模板口径） |
| `--carry-in 美国=..,香港=..` | 上年超限额结转 |
| `--tax-rate` | 默认 0.20 |
| `--include-funds` | 计入货币基金交易 |
| `--out` | 输出摘要 JSON |

### build_workbook.py

| 参数 | 说明 |
|---|---|
| `--summary` | compute 输出 |
| `--transactions` | 台账 JSON（可多个，含 openings） |
| `--compare-summary` | 可选第二种方法摘要 |
| `--holdings` | 可选券商持仓 JSON（parse_futu 输出） |
| `--out` | xlsx 路径 |

### plan.py（年末筹划）

| 参数 | 说明 |
|---|---|
| `--summary` | 1–11 月 YTD 的 compute 输出 |
| `--positions` | 当前持仓 JSON（模板 `assets/positions.example.json`） |
| `--as-of` | 报价日期 |
| `--rates` | 年末汇率估计 |
| `--method weighted\|fifo` | 成本口径；与 summary 保持一致 |
| `--carry-in 美国=..,香港=..` | 覆盖上年结转抵免（RMB） |
| `--cash-needed` | 12 月需要筹集的人民币现金 |
| `--max-sell-pct` | 每个标的最多卖出比例 |
| `--exclude` | 不参与卖出的代码 |
| `--fee-bps` | 预估卖出费用（万分之） |
| `--allow-fractional` | 允许碎股；默认整股/整张 |
| `--expected-dividends/interest/withholding/refund` | 12 月预计现金项（原币） |
| `--out` / `--report` / `--xlsx` | JSON / Markdown / Excel |

持仓字段：`broker/market/category/code/quantity/cost_basis/current_price/currency/side/multiplier/option_id/lots`。
详见 `references/tax-planning.md`。
