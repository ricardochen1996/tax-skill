# overseas-securities-tax

中国居民个人境外证券所得个税计算、申报与年末税务筹划 skill。输入富途/长桥月结单、年度账单，输出可复核的交易台账、逐笔 FIFO 盈亏、分国分项境外税款抵免和申报 Excel；年度未结束时，可根据 1–11 月已实现交易和当前报价，评估持有/买入/卖出的税负。

`SKILL.md` 在仓库根目录，因此这个仓库本身就是一个可直接安装的 skill 包。

## 安装

### 方式一：clone 到 Claude skills 目录（推荐）

```bash
git clone https://github.com/ricardochen1996/tax-skill.git \
  ~/.claude/skills/overseas-securities-tax
```

目录名 `overseas-securities-tax` 与 `SKILL.md` 的 `name` 一致。

### 方式二：下载 zip

下载 `dist/overseas-securities-tax.zip`，解压到 `~/.claude/skills/`：

```bash
unzip overseas-securities-tax.zip -d ~/.claude/skills/
```

zip 的根目录是 `overseas-securities-tax/`，里面直接是 `SKILL.md`、`scripts/`、`references/`、`assets/`。

### 方式三：本地安装脚本

```bash
./install.sh
# 默认安装到 ~/.claude/skills/overseas-securities-tax
# 可用 CLAUDE_SKILLS_DIR 覆盖父目录
```

## 结构

```
overseas-securities-tax/
├── SKILL.md                     # 技能入口（触发条件、流程、口径、坑）
├── assets/
│   ├── ticker-map.zh.json       # 长桥名称 → 代码映射（通用起步表）
│   └── positions.example.json   # 年末筹划持仓模板
├── references/
│   ├── data-schema.md           # 字段、符号、期初结转、CLI
│   ├── broker-formats.md        # 长桥/富途账单格式与解析规则
│   ├── tax-rules.md             # 中国境外所得个税规则与来源
│   ├── tax-planning.md          # 年末筹划公式、阈值与示例
│   ├── workbook-spec.md         # Excel 各表列定义
│   ├── troubleshooting.md       # 常见差异与修复
│   └── changelog.md             # 相对原始脚本的口径修正
├── scripts/
│   ├── selftest.py              # 合成数据自检
│   ├── run.py                   # 一年全流程
│   ├── parse_longbridge.py      # 长桥 PDF/文本 → 标准 JSON
│   ├── parse_futu.py            # 富途年度账单 xlsx → 标准 JSON
│   ├── pull_longbridge.py       # 长桥官方 CLI 快照拉取（可选）
│   ├── pull_futu.py             # 富途官方 CLI 快照拉取（可选）
│   ├── parse_cli.py             # CLI 快照 → 标准交易 JSON + 期初结转（可选）
│   ├── build_positions.py       # summary + 快照报价 → plan.py 持仓 JSON（可选）
│   ├── compute.py               # 逐笔 FIFO + 税额链
│   ├── make_openings.py         # 期末 → 下年期初结转
│   ├── build_workbook.py        # 生成 4 张表的 Excel
│   ├── plan.py                  # 年末税务筹划：持有/买入/卖出情景
│   └── common.py                # 共享字段/文本/校验工具
├── requirements.txt
├── install.sh
├── package.sh                   # 构建 dist/overseas-securities-tax.zip
└── README.md
```

## 快速开始

在 skill 目录下执行：

```bash
python3 scripts/selftest.py

python3 scripts/run.py --year 2025 \
  --longbridge-text-json work/changqiao_full_text.json \
  --ticker-map assets/ticker-map.zh.json \
  --futu-workbook work/2025_年度账单.xlsx \
  --openings work/openings_2025.json \
  --rates USD=7.0288,HKD=0.90322 \
  --out-dir work/out_2025
```

年末筹划（需要 1–11 月 summary + 当前持仓）：

```bash
python3 scripts/plan.py \
  --summary work/2026/summary_ytd_2026.json \
  --positions work/2026/positions_2026-11-30.json \
  --as-of 2026-11-30 --rates USD=7.00,HKD=0.91 \
  --out work/2026/tax_plan.json --report work/2026/tax_plan.md
```

依赖：

- Python 3.9+
- `openpyxl`（读写 xlsx）
- `pdftotext`（poppler）或 `pypdf`（解析 PDF）


## CLI 直连流程（可选，推荐）

除了解析月结单 PDF / 年度账单 xlsx，也可以直接用富途、长桥的**官方 CLI** 拉取 JSON/CSV 快照，再用
`parse_cli.py` 转成同一套标准交易 JSON（口径与 PDF/xlsx 解析器一致，但免去 PDF 解密与手工映射）。

```bash
# 0) 安装并登录官方 CLI（只需一次）
#    富途：curl -fsSL https://raw.githubusercontent.com/FutunnOpen/futu-cli/main/scripts/install.sh | sh && futu auth login
#    长桥：brew install --cask longbridge/tap/longbridge-terminal && longbridge auth login

# 1) 拉取快照 -> data/<YYYY-MM-DD>/{futu,longbridge}
python3 scripts/pull_futu.py       --out data/2026-12-22/futu
python3 scripts/pull_longbridge.py --out data/2026-12-22/longbridge

# 2) 快照 -> 标准交易 JSON + 期初结转（work/<year>/）
python3 scripts/parse_cli.py --snapshot data/2026-12-22 --year 2026 --out work/2026

# 3) 计算（逐笔 FIFO；汇率用当年 12/31 央行中间价，年末前先用最新中间价估算）
python3 scripts/compute.py --transactions work/2026/transactions_2026.json \
  --openings work/2026/openings_2026.json --year 2026 --method fifo \
  --rates USD=6.7060,HKD=0.85631 --out work/2026/summary_fifo_2026.json

# 4) 跨年期初：用上一年的结果生成逐 lot 结转（比 parse_cli 的“上一年 12 月结单”版本更准）
python3 scripts/make_openings.py --result work/2025/summary_fifo_2025.json --out work/2026/openings_2026.json

# 5) 年末筹划：summary + 快照实时报价 -> positions JSON -> plan.py
python3 scripts/build_positions.py --summary work/2026/summary_fifo_2026.json \
  --snapshot data/2026-12-22 --method fifo --out work/2026/positions_2026-12-22.json
python3 scripts/plan.py --summary work/2026/summary_fifo_2026.json \
  --positions work/2026/positions_2026-12-22.json --as-of 2026-12-22 --method fifo \
  --rates USD=6.7060,HKD=0.85631 --expected-dividends 美国=2.93 --allow-fractional \
  --out work/2026/tax_plan.json --report work/2026/tax_plan.md --xlsx work/2026/tax_plan.xlsx

# 6) 申报底稿
python3 scripts/build_workbook.py --summary work/2026/summary_fifo_2026.json \
  --transactions work/2026/transactions_2026.json work/2026/openings_2026.json \
  --out work/2026/境外个税申报_2026.xlsx
```

CLI 模式要点（细节见 `references/data-schema.md` §9）：

- **富途 CLI 限制**：`deal history` 单次时间窗 ≤ ~90 天（HTTP 400）、`page-size` ≤ 50、`cash-logs` 单次 ≤ ~1 年（HTTP 439，且会限流）→ `pull_futu.py` 已按 85 天 / 360 天分段并退避重试。
- **长桥 JSON 月结单从 2024-08 起才有**；更早月份 `statement export` 只能导出加密 PDF。`parse_cli.py` 对这些月份改用 `executions.json` + 现金流费用行（按“次日盘前过账、归属上一美股交易日”的规律）重建，并与 12 月结单持仓核对。
- **期权行权/到期**：正股腿按行权价记为 `行权买入/行权卖出`，期权按 0 价值在到期日（合约代码 YYMMDD）平仓；**IPO 中签**按对价+申请费入成本；**Stock Card Reward** 按 0 成本买入；**卖空**由 FIFO 引擎处理。
- **货币基金/余额通**在长桥的基金账户里，不在 `assets`/`portfolio`/`positions` 中（`longbridge fund position UT/FD/<ISIN>` 可查）；`parse_cli.py` 把它们记为 `基金` 类别，`compute.py` 默认计入并按“基金份额赎回差价 → 财产转让所得”并入所在市场（`--exclude-funds` 可排除）。
- 富途年度账单的“成交时间”是香港时间，`parse_cli.py` 用美东交易日（盘后成交的日期标签可能差一天，不影响年度合计）；对账时可与 `YYYY_年度账单_*.xlsx` 交叉核对。
- `parse_cli.py` 生成的 `openings_<year>.json` 取自上一年 12 月结单的汇总成本；要做逐 lot 的 FIFO 结转链，请用上一步的 `make_openings.py` 覆盖它。

## 主要口径

- 分国（美国/香港）不分项计算抵免限额；同一国家内利息、股息、财产转让分项计算。
- 股息、利息、财产转让均按 20%。
- 负利息/负股息 floor 至 0，不跨项目抵减。
- 财产转让亏损只备查，不抵减其他所得、不结转。
- 超限额境外税额可结转 5 年（`--carry-in`）。
- **成本核算只用逐笔 FIFO**（官方认可口径）；年度加权平均口径已从本 skill 移除。
- 基金/货币基金默认计入：赎回差价按“财产转让所得”20% 与股票同池（持有期分配按利息股息红利）；境内公募基金/香港互认基金的暂免不适用于境外券商直接持有的基金。`--exclude-funds` 可排除。
- 默认买入手续费计入成本；期权与正股分开核算。
- 汇率使用年末中国人民银行中间价。
- 年末筹划：亏损只抵同市场同项目当年收益、不结转；超额境外税额可吸收新增收益；买入本身不产生当年税额。

## 隐私

账单和输出含姓名、账号、地址、交易记录。只在本地临时目录处理，不要提交到 git，不要上传。仓库中的示例和 ticker map 均为通用示例，不含个人信息；`.gitignore` 已排除 `work/`、`out/`、`*.xlsx`、`*.pdf`。

## 免责声明

本工具是计算与核对辅助，不构成税务意见或投资建议。申报前请核对券商原始凭证，并就跨境抵免、亏损、期权、退税归属等事项咨询主管税务机关或专业税务顾问。
