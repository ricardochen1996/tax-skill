---
name: overseas-securities-tax
description: 中国居民个人境外证券所得个税计算、申报与年末税务筹划。解析富途/长桥月结单和年度账单，生成交易台账、逐笔 FIFO 盈亏、分国分项境外税款抵免、可结转余额和申报 Excel；在年度未结束时，根据 1-11 月已实现交易和当前报价，评估持有/买入/卖出以降低当年税额。当用户提到境外所得、个税申报、富途/长桥账单、美股/港股报税、FIFO 成本、境外抵免、报税模板、年末税务筹划、持有还是卖出时使用。Overseas securities tax filing and year-end planning for Chinese residents: Futu/Longbridge statements, US/HK stocks, FIFO cost basis, foreign tax credit, hold/buy/sell tax optimization, Excel workpapers.
---

# 境外证券所得个税申报

把券商月结单/年度账单变成一份可复核的申报工作底稿：交易台账 → 个税计算 → Excel。
适用对象：中国居民个人；境外券商（富途、长桥等）；美股/港股/ETF/期权。

> 本 skill 是计算与核对工具，不构成税务意见。涉及跨境抵免、亏损、期权、退税归属等事项，申报前请与主管税务机关或专业税务顾问确认。

## 快速开始

以下命令均在 skill 目录下执行（安装后通常是 `~/.claude/skills/overseas-securities-tax`）：

```bash
# 1) 自检（不依赖任何个人数据）
python3 scripts/selftest.py

# 2) 一年全流程（推荐）
python3 scripts/run.py --year 2025 \
  --longbridge-text-json work/changqiao_full_text.json \
  --ticker-map assets/ticker-map.zh.json \
  --futu-workbook work/2025_年度账单.xlsx \
  --openings work/openings_2025.json \
  --rates USD=7.0288,HKD=0.90322 \
  --out-dir work/out_2025

# 3) 分步执行（需要手工调整交易时）
python3 scripts/parse_longbridge.py --pdf-dir work/2025/长桥 \
  --ticker-map assets/ticker-map.zh.json --year 2025 \
  --out work/transactions_长桥_2025.json
python3 scripts/parse_futu.py --workbook work/2025_年度账单.xlsx --year 2025 \
  --out work/transactions_富途_2025.json
python3 scripts/compute.py \
  --transactions work/transactions_长桥_2025.json work/transactions_富途_2025.json \
  --openings work/openings_2025.json --year 2025 \
  --method fifo --rates USD=7.0288,HKD=0.90322 \
  --out work/summary_fifo_2025.json
python3 scripts/build_workbook.py --summary work/summary_fifo_2025.json \
  --transactions work/transactions_长桥_2025.json work/transactions_富途_2025.json work/openings_2025.json \
  --out work/境外个税申报_2025.xlsx
```

输出目录（`run.py`）：

| 文件 | 用途 |
|---|---|
| `transactions_长桥_YYYY.json` / `transactions_富途_YYYY.json` | 分券商解析结果，便于逐笔核对 |
| `transactions_YYYY.json` | 合并后的标准交易台账 |
| `summary_fifo_YYYY.json` | 计算明细（含分市场、分标的、校验警告） |
| `openings_YYYY+1.json` | 下一年度期初结转（按剩余 lot） |
| `境外个税申报_YYYY.xlsx` | 4 张表 |

## 输入清单

开始前确认以下信息，缺失的不要猜：

1. **年度**：申报年度 `YYYY`。
2. **券商文件**
   - 长桥：每月 `statement-monthly-YYYYMM-*.pdf`；优先使用 `_decrypted.pdf`，同月不要重复解析。
   - 富途：`YYYY_年度账单_*.xlsx`；可选 `YYYY_利息股息及其他收入汇总_*.xlsx` 做对账。
   - 或者（推荐，若已安装官方 CLI）：用 `scripts/pull_futu.py` / `scripts/pull_longbridge.py` 拉取 JSON/CSV 快照，再用 `scripts/parse_cli.py` 转成同一套标准交易 JSON——免去 PDF 解密与手工映射，见「CLI 直连流程」。
3. **年末汇率**：当年 12 月 31 日中国人民银行人民币汇率中间价。
   - 2024 示例：USD 7.1884，HKD 0.92604
   - 2025 示例：USD 7.0288，HKD 0.90322
   - 每年必须重新确认，不要沿用。
4. **上年度期初结转**：`openings_YYYY.json`；首次使用该 skill 的年度，从上一年度期末持仓/成本手工生成。
5. **核算方法**：只支持 **FIFO（逐笔先进先出）**——官方认可口径；年度加权平均已从本 skill 移除。
   - `compute.py` / `plan.py` / `run.py` / `build_positions.py` 的 `--method` 只接受 `fifo`（传 `weighted` 会直接报错）。
6. **ticker map**：长桥交易行只印证券名称，不印代码。用 `assets/ticker-map.zh.json` 起步，新增标的时补充映射。

## 工作流程

### Step 0 — 建立工作目录

```bash
mkdir -p work/out_2025
```

不要在原账单目录里写文件；不要把账单、姓名、账号、地址提交到 git。

### Step 1 — 盘点文件与月份

- 长桥：应有 12 个月结单；开户不足一年时按月核对，不要假定缺月。
- 富途：年度账单通常含 `证券-交易流水`、`证券-资金进出`、`证券-持仓总览`、`证券-资金总览`。
- 同月同时存在 `xxx.pdf` 和 `xxx_decrypted.pdf` 时，只解析 `_decrypted.pdf`。

### Step 2 — 解析长桥

```bash
python3 scripts/parse_longbridge.py --pdf-dir work/2025/长桥 \
  --ticker-map assets/ticker-map.zh.json --year 2025 \
  --out work/transactions_长桥_2025.json
```

解析器识别：股票/ETF 买卖、期权买卖与行权/到期、基金/货币基金（计入，按财产转让所得）、现金分红、预扣税、退税、融资/融券利息、ADR 费、IPO 中签。
`pdftotext -layout` 和 `pypdf` 两种抽取结果都可以解析；解析器会自动拼接被拆到多行的名称和数字。
若输出里出现“未能识别证券代码”，把名称补进 ticker map 后重跑。

### Step 3 — 解析富途

```bash
python3 scripts/parse_futu.py --workbook work/2025_年度账单.xlsx --year 2025 \
  --out work/transactions_富途_2025.json
```

富途的 `证券-交易流水` 提供完整代码、方向、成交金额、总费用；`证券-资金进出` 提供利息/分红。
`月度利息扣除` 是港币就从香港市场扣，不要按账户主币种想当然归到美国。

### Step 4 — 合并与检查

`run.py` 会自动合并。手工合并时确保：

- 同一标的、同一方向、同一天的多笔交易保留 `source_id`（订单号/成交时间），不要误删。
- 期初结转单独放在 `openings_YYYY.json`，不要和本年交易混在一起重复计算。
- 基金/货币基金默认计入（`category=基金`，按“基金份额赎回差价 → 财产转让所得”与股票同池）；确需排除时加 `--exclude-funds` 并在底稿记录。

### Step 5 — 计算

```bash
python3 scripts/compute.py \
  --transactions work/transactions_2025.json \
  --openings work/openings_2025.json --year 2025 \
  --method fifo --rates USD=7.0288,HKD=0.90322 \
  --out work/summary_fifo_2025.json
```

- 成本核算固定为逐笔 FIFO（`--method` 仅接受 `fifo`）；买入手续费计入成本；负利息/负股息按分项 floor 至 0；期权与正股分开核算。
- 复刻旧模板：加 `--exclude-buy-fees --legacy-netting`（会少计买入费用、允许负利息冲减，税务口径存疑）。
- 有上年度超限额结转抵免：加 `--carry-in 美国=<上年结转金额>,香港=0`。

### Step 6 — 生成 Excel

```bash
python3 scripts/build_workbook.py --summary work/summary_fifo_2025.json \
  --transactions work/transactions_2025.json work/openings_2025.json \
  --holdings work/transactions_富途_2025.json \
  --out work/境外个税申报_2025.xlsx
```

### Step 7 — 生成下年期初

```bash
python3 scripts/make_openings.py --result work/summary_fifo_2025.json \
  --out work/openings_2026.json
```

FIFO 结果按剩余 lot 逐笔结转（顺序即 FIFO 顺序；结果没有 lots 时按平均成本兜底一条）。期末空头暂不支持自动结转，脚本会提示。

### Step 8 — 人工复核

至少核对：

- [ ] 12 个月结单/年度账单是否齐全；缺月是否有合理解释。
- [ ] 期末持仓与券商年末持仓页逐项一致（数量、成本）。
- [ ] 分红总额、预扣税与券商年度收入汇总/月结单一致。
- [ ] 负利息、退税、卖空、期权行权/到期等警告逐条处理。
- [ ] 汇率来源与日期正确（12 月 31 日中间价）。
- [ ] 申报表 B 表 + 境外所得抵免明细表口径与本表一致。



## CLI 直连流程（可选，推荐）

已安装富途 `futu` / 长桥 `longbridge` 官方 CLI 时，可以跳过 PDF / xlsx 解析，直接拉数：

```bash
python3 scripts/pull_futu.py       --out data/2026-12-22/futu
python3 scripts/pull_longbridge.py --out data/2026-12-22/longbridge
python3 scripts/parse_cli.py --snapshot data/2026-12-22 --year 2026 --out work/2026
python3 scripts/compute.py --transactions work/2026/transactions_2026.json \
  --openings work/2026/openings_2026.json --year 2026 --method fifo \
  --rates USD=6.7060,HKD=0.85631 --out work/2026/summary_fifo_2026.json
python3 scripts/make_openings.py --result work/2025/summary_fifo_2025.json --out work/2026/openings_2026.json  # 逐 lot 结转
python3 scripts/build_positions.py --summary work/2026/summary_fifo_2026.json \
  --snapshot data/2026-12-22 --method fifo --out work/2026/positions_2026-12-22.json
python3 scripts/plan.py --summary work/2026/summary_fifo_2026.json --positions work/2026/positions_2026-12-22.json \
  --as-of 2026-12-22 --method fifo --rates USD=6.7060,HKD=0.85631 --out work/2026/tax_plan.json --report work/2026/tax_plan.md
```

- 富途 CLI：`deal history` ≤ ~90 天/次、`page-size` ≤ 50、`cash-logs` ≤ ~1 年/次（HTTP 439 限流，脚本已重试）；长桥 JSON 月结单从 2024-08 起，更早月份用 `executions` + 现金流费用重建。
- 期权行权/到期、IPO 中签、Stock Card Reward、卖空、货币基金（默认计入，按财产转让所得）的映射规则见 `references/data-schema.md` §9。
- `parse_cli.py` 的 `openings_<year>.json` 是“上一年 12 月结单汇总成本”版本；逐 lot FIFO 请用上一年的 `make_openings.py` 结果覆盖。
- 可拿 `YYYY_年度账单_*.xlsx`（富途）与快照交叉核对；年度账单的成交时间是香港时间，`parse_cli.py` 用美东交易日（盘后成交日期可能差一天，不影响年度合计）。

## 年末税务筹划（年度未结束）

当用户提供 **1–11 月的已实现交易 + 当前未平仓报价**，目标不是申报，而是“持有 / 加仓 / 卖出，哪种 2026 年交税最少”：

1. **先算 YTD 基线**：用 `compute.py` 对 1–11 月交易生成 summary（含已实现盈亏、股息、利息、预扣税、结转抵免）。
2. **整理当前持仓**：`positions.json`，至少包含代码、市场、数量、成本、现价、币种、类别、多空；期权加 `multiplier`/`option_id`，FIFO 加 `lots`。模板见 `assets/positions.example.json`。
3. **跑筹划**：

```bash
python3 scripts/plan.py \
  --summary work/2026/summary_ytd_2026.json \
  --positions work/2026/positions_2026-11-30.json \
  --as-of 2026-11-30 \
  --rates USD=7.00,HKD=0.91 \
  --cash-needed 0 \
  --out work/2026/tax_plan.json \
  --report work/2026/tax_plan.md \
  --xlsx work/2026/tax_plan.xlsx
```

4. **先问清约束**：年底是否需要现金、金额；是否必须保留某些持仓；是否允许卖出后买回；是否只做单向交易；成本口径固定 FIFO；2025 年结转抵免是否为本表假设的 0；12 月预计分红/利息。
5. **读报告**：先看持有 vs 推荐组合的应补税差，再看每个标的的“建议数量/预计税影响/理由”，最后看情景对比和风险。不要直接把“税最少”当成“应该交易”。

核心规则：

- 财产转让亏损只能抵消同市场、同项目的当年收益；不能抵股息/利息，不能结转。超过可抵消额度的亏损会被浪费。
  （同一国家内不同证券盈亏合并是原模板口径；如主管税务机关要求按笔/按标的，需调整。）
- 超额境外税额（已缴+结转 > 抵免限额）可以吸收新增收益；免税空间内实现收益不增加税额，适合调仓。
- 买入本身不产生当年税额；FIFO 下新 lot 在队尾，不影响已持有老 lot 的卖出成本。
- 卖后立即买回、或仅为税务目的安排交易，可能触发一般反避税条款；不要依赖。
- 年末汇率/12 月价格/12 月分红都是估计值；用实际数据重跑。

详细公式、阈值和示例见 `references/tax-planning.md`。

## 核心计税口径

按**国家（地区）**分别计算，同一国家内**分项**计算；美国、香港不互相抵减。

| 序号 | 项目 | 公式 |
|---|---|---|
| ① | 分红总额（RMB） | 股息总额 × 汇率 |
| ② | 股息应纳税额 | max(股息, 0) × 20% |
| ③ | 利息总额（RMB） | 利息净额 × 汇率 |
| ④ | 利息应纳税额 | max(利息, 0) × 20% |
| ⑤ | 实际净盈亏（RMB） | 已实现净盈亏 × 汇率 |
| ⑥ | 财产转让应纳税所得 | max(⑤, 0) |
| ⑦ | 转让应纳税额 | ⑥ × 20% |
| ⑧ | 当年净亏损（备查） | \|min(⑤, 0)\|；不抵减其他所得、不结转 |
| ⑨ | 该国抵免限额 | ② + ④ + ⑦ |
| ⑩ | 实际已缴境外个税（RMB） | (预扣税 - 退税) × 汇率，净额不小于 0 |
| ⑪ | 当年可抵免税额 | min(⑨, ⑩) |
| ⑫ | 当年应补缴税额 | max(⑨ - ⑩, 0) |
| ⑬ | 可结转以后年度抵免余额 | max(⑩ - ⑨, 0)，最长 5 年 |

关键点：

- **分项 floor**：利息净额为负时，④ 按 0，不允许负利息冲减股息或财产转让所得。
- **财产转让亏损**：不得抵减股息/利息，也不得结转以后年度（分类所得分项计算）。
- **超限额抵免**：只有“实际已缴税额超过抵免限额”的部分可以结转 5 年，不是亏损结转。
- **退税**：`Reversal ... Withholding TAX` 冲减当年已缴境外税，不能当成“多缴的税”再加一遍。
- **期权**：行权买入的股票成本是行权价；权利金在期权标的上单独确认损益，不要混入正股成本。
- **基金/货币基金**：赎回/转让基金份额的差价按财产转让所得 20%（持有期分配按利息股息红利）；境内公募基金/香港互认基金的暂免不适用于境外券商直接持有的基金。默认计入，`--exclude-funds` 可排除。

## 数据约定

标准交易字段：

```json
{
  "date": "2025-01-16",
  "broker": "长桥",
  "market": "美国",
  "category": "证券",
  "code": "JKL",
  "name": "某能源",
  "type": "股息",
  "currency": "USD",
  "quantity": 0,
  "price": 0,
  "gross": 10.0,
  "fee": 0,
  "tax": 0,
  "remark": "现金分红",
  "source_id": "optional",
  "option_id": "optional"
}
```

- `type`：`期初结转` / `买入` / `卖出` / `行权买入` / `行权卖出` / `股息` / `利息` / `送股`
- `category`：`证券` / `期权` / `基金`
- 买入 `quantity > 0`、`gross < 0`；卖出 `quantity < 0`、`gross > 0`
- `fee <= 0`；`tax < 0` 为预扣，`tax > 0` 为退税
- 期权用 `option_id` 区分合约；正股与期权即使代码相同也分开核算

详细字段、期初结转格式、各类记录的样例见 `references/data-schema.md`。

## 常见坑

| 现象 | 原因 | 处理 |
|---|---|---|
| 长桥交易名称对、代码是中文 | 交易行不印代码 | 补 `assets/ticker-map.zh.json`，重跑 |
| 期权和正股成本混在一起 | 旧 JSON 用同一 `code` | 加 `category`/`option_id`；本 skill 自动分离 |
| 买入费用与净现金流对不上 | 月结单费用明细与净额列不一致 | 默认用净现金流差额（`--fee-source net`）；需要逐项核对时用 `detail` |
| 负利息把税算成负数 | 旧模板允许负项冲减 | 默认分项 floor；`--legacy-netting` 仅用于复刻旧表 |
| 退税被当成“已缴税” | 把 `tax > 0` 直接加总 | 净已缴 = 预扣 - 退税，且不小于 0 |
| 旧表显示应补 0 | 负利息把 ⑨ 抵成负数 | 按分项口径重算（④ floor 至 0），会有小额补税，需人工确认是否更正 |
| 期初持仓把已到期期权带进下一年 | 未解析期权行权/到期 | 解析 `期权行权/期权到期` 行，按 0 价值平仓 |
| 富途利息市场归属错误 | 月度利息扣除是 HKD | 按币种归香港，不按账户主币种 |
| IPO 价格放大 100 倍 | `@HKD 2,394.00` 是总额不是单价 | 用总额 ÷ 股数 |
| 同一天先卖后买被当成卖空 | 月结单排序 | FIFO 按逐笔先后匹配：先卖后买按空头开仓、买入回补处理 |
| 月末 PDF 重复 | `xxx.pdf` + `xxx_decrypted.pdf` | 只解析 `_decrypted.pdf` |
| 文本出现乱码/控制字符 | PDF 抽取的 `\x01`、康熙部首 | `normalize_text` 统一处理；不要手改原文 |

更多排查见 `references/troubleshooting.md`。

## 输出说明

`境外个税申报_YYYY.xlsx`：

1. **全交易明细台账**：逐笔日期、券商、市场、品类、代码、类型、数量、单价、原币金额、费用、预扣税、净现金流、人民币。
2. **个股盈亏分红核算表**：按市场/标的/券商列示期初、买入、卖出、已实现成本、净盈亏、分红、预扣税、退税、期末持仓。
3. **年度个税汇总计算表**：原币汇总 → ①~⑬ 人民币计税链 → 年度汇总 → 口径与假设。
4. **申报提示与校验**：申报时间、渠道、凭证、数据校验结果、待人工确认事项、免责声明。

## 隐私与合规

- 账单含姓名、账号、地址、交易记录；只在本地临时目录处理，不提交、不上传。
- 输出 Excel 也含个人信息；分享前脱敏。
- 不要为了“凑数”修改原始交易；所有调整必须留下 remark 和依据。
- 申报前用券商原始月结单/年度账单复核；本工具只做辅助计算。

## 参考文件

- `references/data-schema.md` — 字段、符号、期初结转、工具函数
- `references/broker-formats.md` — 长桥/富途账单格式与解析规则
- `references/tax-rules.md` — 中国境外所得个税规则与来源
- `references/workbook-spec.md` — Excel 各表列定义与口径
- `references/troubleshooting.md` — 常见差异与修复
- `references/changelog.md` — 口径修正记录（含第 14 条：移除年度加权平均，只保留 FIFO）
- `references/tax-planning.md` — 年末持有/买入/卖出筹划的公式、阈值与示例
- `scripts/plan.py` — 年末筹划：YTD summary + 当前持仓 → 持有/卖出/加仓建议
- `scripts/pull_futu.py` / `scripts/pull_longbridge.py` — 官方 CLI 快照拉取（可选）
- `scripts/parse_cli.py` — CLI 快照 → 标准交易 JSON + 期初结转（可选）
- `scripts/build_positions.py` — summary + 快照报价 → `plan.py` 持仓 JSON（可选）
- `assets/positions.example.json` — 当前持仓输入模板
- `scripts/selftest.py` — 合成数据自检
