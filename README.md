# overseas-securities-tax

中国居民个人境外证券所得个税计算、申报与年末税务筹划 skill。输入富途/长桥月结单、年度账单，输出可复核的交易台账、FIFO/加权平均盈亏、分国分项境外税款抵免和申报 Excel；年度未结束时，可根据 1–11 月已实现交易和当前报价，评估持有/买入/卖出的税负。

## 位置

```
.claude/skills/overseas-securities-tax/
├── SKILL.md                     # 技能入口（触发条件、流程、口径、坑）
├── assets/
│   ├── ticker-map.zh.json       # 长桥名称 → 代码映射
│   └── positions.example.json   # 年末筹划持仓模板
├── references/
│   ├── data-schema.md           # 字段、符号、期初结转、CLI
│   ├── broker-formats.md        # 长桥/富途账单格式与解析规则
│   ├── tax-rules.md             # 中国境外所得个税规则与来源
│   ├── workbook-spec.md         # Excel 各表列定义
│   ├── troubleshooting.md       # 常见差异与修复
│   └── tax-planning.md          # 年末筹划公式、阈值与示例
└── scripts/
    ├── selftest.py              # 合成数据自检
    ├── run.py                   # 一年全流程
    ├── parse_longbridge.py      # 长桥 PDF/文本 → 标准 JSON
    ├── parse_futu.py            # 富途年度账单 xlsx → 标准 JSON
    ├── compute.py               # FIFO / 加权平均 + 税额链
    ├── make_openings.py         # 期末 → 下年期初结转
    ├── build_workbook.py        # 生成 4~5 张表的 Excel
    ├── plan.py                  # 年末税务筹划：持有/买入/卖出情景
    └── common.py                # 共享字段/文本/校验工具
```

## 快速开始

```bash
python3 .claude/skills/overseas-securities-tax/scripts/selftest.py

python3 .claude/skills/overseas-securities-tax/scripts/run.py --year 2025 \
  --longbridge-text-json work/changqiao_full_text.json \
  --ticker-map .claude/skills/overseas-securities-tax/assets/ticker-map.zh.json \
  --futu-workbook work/2025_年度账单.xlsx \
  --openings work/openings_2025.json \
  --rates USD=7.0288,HKD=0.90322 \
  --compare --out-dir work/out_2025
```

年末筹划（需要 1–11 月 summary + 当前持仓）：

```bash
python3 .claude/skills/overseas-securities-tax/scripts/plan.py \
  --summary work/2026/summary_ytd_2026.json \
  --positions work/2026/positions_2026-11-30.json \
  --as-of 2026-11-30 --rates USD=7.00,HKD=0.91 \
  --out work/2026/tax_plan.json --report work/2026/tax_plan.md
```

依赖：

- Python 3.9+
- `openpyxl`（读写 xlsx）
- `pdftotext`（poppler）或 `pypdf`（解析 PDF）

## 主要口径

- 分国（美国/香港）不分项计算抵免限额；同一国家内利息、股息、财产转让分项计算。
- 股息、利息、财产转让均按 20%。
- 负利息/负股息 floor 至 0，不跨项目抵减。
- 财产转让亏损只备查，不抵减其他所得、不结转。
- 超限额境外税额可结转 5 年（`--carry-in`）。
- 默认买入手续费计入成本；期权与正股分开核算。
- 汇率使用年末中国人民银行中间价。
- 年末筹划：亏损只抵同市场同项目当年收益、不结转；超额境外税额可吸收新增收益；买入本身不产生当年税额。

## 隐私

账单和输出含姓名、账号、地址、交易记录。只在本地临时目录处理，不要提交到 git，不要上传。仓库内的 `assets/ticker-map.zh.json` 只含公开证券名称，不含个人信息。

## 免责声明

本工具是计算与核对辅助，不构成税务意见。申报前请核对券商原始凭证，并就跨境抵免、亏损、期权、退税归属等事项咨询主管税务机关或专业税务顾问。
