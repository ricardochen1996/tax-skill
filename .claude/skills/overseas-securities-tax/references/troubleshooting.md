# 常见问题与排查

## 1. 解析结果数量与旧数据不一致

先按类别对账，不要只看总数：

```bash
python3 - <<'PY'
import json, collections
for p in ["work/transactions_长桥_2025.json", "work/transactions_富途_2025.json"]:
    data = json.load(open(p))
    rows = data["transactions"] if isinstance(data, dict) else data
    print(p, len(rows), collections.Counter(r["type"] for r in rows))
PY
```

常见原因：

| 差异 | 原因 | 处理 |
|---|---|---|
| 少几笔期权 | 旧数据把期权行权/到期混在正股 | 新解析会补 `期权行权/到期` 平仓记录 |
| 多几笔 IPO | 旧数据手工加，解析器也从现金活动合成 | 只保留一套；不要同时用手工 IPO 和解析 IPO |
| 股息多/少 | 预扣税行被当成独立股息 | 检查 `gross=0, tax≠0` 的记录 |
| 利息多/少 | ADR 费、卡券入金是否计入 | 统一口径；ADR 计入利息，卡券默认排除 |
| 基金交易 | 旧数据排除，新解析默认也排除 | 检查 `category=基金` 的记录 |

## 2. 手续费与旧模板不一致

旧模板只取部分费用（常见是漏平台费/期权交易所费用），新解析默认用净现金流差额，通常更大、更接近实际成本。

```bash
# 复刻旧口径：累加费用明细
python3 scripts/parse_longbridge.py ... --fee-source detail

# 复刻旧模板：不计买入手续费
python3 scripts/compute.py ... --exclude-buy-fees
```

建议以净现金流为准，并在申报底稿中说明；不要为了和旧表一致而少计费用。

## 3. 期权与正股混在一起

症状：某只正股的期初/期末数量出现小数、成本异常，或同一代码有多个价格量级。

检查：

```bash
python3 - <<'PY'
import json
s = json.load(open("work/summary_2025.json"))
for i in s["instruments"]:
    if i["category"] == "期权":
        print(i["broker"], i["code"], i["instrument"], i["opening_qty"], i["ending_qty"])
PY
```

处理：

- 确保期权记录有 `category=期权` 和 `option_id`。
- 长桥旧数据没有描述时，只能按 `gross/quantity ≈ price × 100` 识别；同一标的多份合约可能仍被合并，建议重新解析月结单。
- 期权行权/到期必须有 0 价值平仓记录，否则期末留下幽灵持仓。

## 4. 期末持仓与券商不一致

按以下顺序查：

1. **期初结转是否正确**：上一年度期末数量、成本是否与本年度开头一致。
2. **是否漏月**：长桥应有 12 个月；开户不足一年按实际月份。
3. **是否重复解析**：同月 `xxx.pdf` 和 `xxx_decrypted.pdf` 都跑了。
4. **期权行权/到期**：是否已平仓。
5. **IPO**：中签新股是否入账，成本是否用了总对价。
6. **基金/余额通**：是否误计入证券。
7. **卖空**：期末空头是否被当成多头。

用 `--holdings` 对账：

```bash
python3 scripts/build_workbook.py ... --holdings work/transactions_富途_2025.json
```

富途的 `holdings` 含 `broker`、`market`、`code`、`quantity`；长桥无自动持仓页，需要手工提供同结构 JSON。

## 5. 负利息/负股息

症状：`美国: 利息净额为负` 警告，④ 为 0。

这是有意的：分类所得分项计算，负利息不能冲减股息或财产转让所得。旧模板的 `--legacy-netting` 只用于复刻历史表，不建议用于新申报。

如果确认某笔“负利息”其实是投资费用（如融资利息），应作为费用在对应项目内处理；不要让它产生负税额。

## 6. 退税超过预扣

症状：`退税超过当年预扣税，已按净已缴 0 计算`。

常见于上一年预扣税在本年退回（`Reversal ... Withholding TAX`）。处理：

- 本年净已缴税 = max(本年预扣 - 本年退税, 0)。
- 如果退税属于上一年度，严格来说应更正上一年度申报，或在本年抵免时与税务机关确认。
- 不要把退税正数直接加到“已缴税”里，否则会虚增抵免。
- 如果同时更正上一年度申报，要注意同一笔预扣税不能在两年重复抵免：上一年已抵免的税额被退回后，本年应相应冲减可抵免额，或按税务机关要求调整上一年度。

## 7. 卖空/卖出超持仓

症状：`卖出数量超过多头持仓，超出部分按卖空处理`。

原因：

- 真的卖空（沽空卖出/卖出开仓）；
- 期初结转缺失；
- 同一天先卖后买，但被按日终持仓判断为卖空。

本 skill 的 `_detect_short_activity` 按**日终净持仓**判断，不会把日内先卖后买误判为卖空。若仍有警告：

- 检查期初结转；
- 检查是否有 `沽空卖出`/`卖出开仓`；
- 检查卖出数量是否超过持仓。

FIFO 引擎支持多头/空头 lot；加权平均引擎对期末空头不适用，会自动切到 FIFO。

## 8. 长桥代码是中文/未识别

症状：`未能识别证券代码`。

处理：

1. 在 `assets/ticker-map.zh.json` 增加 `"中文名称": "TICKER"`。
2. 港股代码用 5 位 + `.HK`，如 `"某物流": "00700.HK"`。
3. 重新运行解析器。
4. 如果是新标的且没有 ticker，先查交易所代码；不要用中文名当代码。

## 9. PDF 解析失败

`parse_longbridge.py` 依次尝试：

1. `pdftotext -layout`
2. `pypdf`
3. 报错并提示

安装：

```bash
brew install poppler          # macOS
pip install pypdf             # 纯 Python 备选
```

如果 PDF 加密，先用券商密码解密，或使用 `_decrypted.pdf`。不要尝试破解他人 PDF。

如果 `pdftotext`/`pypdf` 都不可用，可以用 Claude 的 Read 工具直接读取 PDF 页面，按 `references/data-schema.md` 整理成标准 JSON；保留订单号/成交时间作为 `source_id`，并抽样核对金额。

## 10. 富途工作表读不到数据

症状：`max_row=1, max_column=1`，或只读到第一列。

原因：富途工作表的 dimension 元数据不完整，`openpyxl` 的 `read_only=True` 会出错。

处理：用普通模式 `load_workbook(path, data_only=True)`。`parse_futu.py` 已这样做。

## 11. 富途利息归错市场

症状：香港利息被算到美国。

原因：`证券-资金进出` 没有市场列，脚本按账户主币种猜。

处理：按币种归市场（HKD → 香港，USD → 美国）。2025 年 `月度利息扣除` 是 HKD，应归香港。

## 12. IPO 价格放大 100 倍

症状：IPO 买入 gross 是几百万。

原因：把 `@HKD 2,394.00` 当成每股价格，又乘了股数。

处理：`@` 后面是**总对价**；`price = 总对价 / 股数`。`parse_longbridge.py` 已修正。

## 13. 方法对比差异很大

加权平均 vs FIFO 的差异来源：

- 期初/买入 lot 价格差异；
- 部分卖出时，FIFO 先卖老 lot；
- 卖空/平仓；
- 期权多合约；
- 期初结转是汇总成本还是分 lot。

如果差异 > 100 美元，检查该标的的 lot 结构和期权/卖空记录。不要盲目选“税低”的方法；要与上一年度口径一致，并保留计算底稿。

## 14. Excel 打不开/格式错乱

- 确认 `openpyxl` 已安装：`python3 -c "import openpyxl; print(openpyxl.__version__)"`。
- 生成时如果工作表名含 `[]:*?/\\`，openpyxl 会报错；本 skill 的表名是固定的。
- 数字显示为 `#`：列宽不够，调整列宽或缩小字号。
- 合并单元格后再写值会报错；先写左上角单元格，再合并。

## 15. 旧表显示应补 0

这是负利息把 ⑨ 抵成负数的结果。按分项单独计税口径：

- 负利息的 ④ 应为 0，不能产生负税额；
- 财产转让亏损只备查，不抵股息/利息；
- 应补税额 = max(⑨ - ⑩, 0)。

具体金额取决于你的股息、预扣税和汇率；用 `compute.py` 重算后以工作簿为准。如果旧表已申报，建议与主管税务机关/专业顾问确认是否需要更正。
