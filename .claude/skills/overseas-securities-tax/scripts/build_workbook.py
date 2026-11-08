#!/usr/bin/env python3
"""Generate the 4-sheet overseas tax workbook from a compute.py summary.

Sheets
  1. 全交易明细台账
  2. 个股盈亏分红核算表
  3. 年度个税汇总计算表
  4. 申报提示与校验
  5. 方法对比 (optional, when --compare-summary is supplied)
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError as exc:  # pragma: no cover
    raise SystemExit("需要 openpyxl: pip install openpyxl") from exc


FONT_NAME = "微软雅黑"
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
FILL_HEADER = PatternFill("solid", fgColor="1F4E79")
FILL_SECTION = PatternFill("solid", fgColor="E2EFDA")
FILL_TOTAL = PatternFill("solid", fgColor="FFF2CC")
FILL_BLUE = PatternFill("solid", fgColor="D9E2F3")
FILL_WARN = PatternFill("solid", fgColor="FCE4D6")
FILL_GREY = PatternFill("solid", fgColor="F2F2F2")
WHITE_FONT = Font(name=FONT_NAME, size=10, bold=True, color="FFFFFF")
BOLD = Font(name=FONT_NAME, size=10, bold=True)
NORMAL = Font(name=FONT_NAME, size=10)
SMALL = Font(name=FONT_NAME, size=9, color="666666")
TITLE = Font(name=FONT_NAME, size=14, bold=True)
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
LEFT = Alignment(horizontal="left", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="center")
FMT_MONEY = '#,##0.00;[Red]-#,##0.00'
FMT_QTY = '#,##0.####;[Red]-#,##0.####'
FMT_PRICE = '#,##0.0000'
FMT_INT = '#,##0'
FMT_PCT = '0.00%'


def _set_widths(ws, widths: Dict[int, int]) -> None:
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width


def _cell(ws, row: int, col: int, value: Any = None, *, bold: bool = False,
          fill: Optional[PatternFill] = None, font_color: Optional[str] = None,
          fmt: Optional[str] = None, align: Optional[Alignment] = None,
          border: bool = True) -> None:
    cell = ws.cell(row=row, column=col)
    if value is not None:
        cell.value = value
    cell.font = Font(name=FONT_NAME, size=10, bold=bold,
                     color=font_color or "000000")
    cell.alignment = align or CENTER
    if fill is not None:
        cell.fill = fill
    if fmt:
        cell.number_format = fmt
    if border:
        cell.border = BORDER


def _merge(ws, row1: int, col1: int, row2: int, col2: int, value: Any = None, *,
           bold: bool = False, fill: Optional[PatternFill] = None,
           font_color: Optional[str] = None, align: Optional[Alignment] = None) -> None:
    ws.merge_cells(start_row=row1, start_column=col1, end_row=row2, end_column=col2)
    _cell(ws, row1, col1, value, bold=bold, fill=fill, font_color=font_color,
          align=align or CENTER)
    for r in range(row1, row2 + 1):
        for c in range(col1, col2 + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = BORDER
            if fill is not None:
                cell.fill = fill
            cell.font = Font(name=FONT_NAME, size=10, bold=bold,
                             color=font_color or "000000")


def _header_row(ws, row: int, headers: Sequence[str], start_col: int = 1) -> None:
    for i, header in enumerate(headers):
        _cell(ws, row, start_col + i, header, bold=True, fill=FILL_HEADER,
              font_color="FFFFFF", align=CENTER)


def _value(data: Dict[str, Any], key: str, default: float = 0.0) -> float:
    value = data.get(key, default)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _load_transactions(paths: Sequence[str]) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for path in paths:
        records.extend(C.load_transactions(path))
    return records


def _year_records(records: Iterable[Dict[str, Any]], year: str) -> List[Dict[str, Any]]:
    out = [r for r in records if r["date"].startswith(year)]
    out.sort(key=lambda r: (r["date"], r["broker"], r["seq"]))
    return out


# ---------------------------------------------------------------------------
# Sheet 1
# ---------------------------------------------------------------------------
def write_ledger(ws, summary: Dict[str, Any], records: List[Dict[str, Any]]) -> None:
    year = summary["year"]
    rates = summary.get("rates", {})
    _merge(ws, 1, 1, 1, 17, f"{year}年 全交易明细台账", bold=True)
    ws.cell(row=1, column=1).font = TITLE

    _cell(ws, 2, 1, "年末汇率", bold=True, fill=FILL_BLUE)
    _cell(ws, 2, 2, "USD/CNY", bold=True, fill=FILL_TOTAL)
    _cell(ws, 2, 3, _value(rates, "USD"), fmt=FMT_PRICE, fill=FILL_TOTAL)
    _cell(ws, 2, 4, "HKD/CNY", bold=True, fill=FILL_TOTAL)
    _cell(ws, 2, 5, _value(rates, "HKD"), fmt=FMT_PRICE, fill=FILL_TOTAL)
    _merge(ws, 2, 6, 2, 10, f"（{year}年12月31日中国人民银行中间价）", align=LEFT)
    ws.cell(row=2, column=6).font = SMALL

    headers = [
        "序号", "日期", "券商", "市场", "品类", "代码", "名称", "类型", "币种",
        "数量", "单价", "原币总额", "手续费", "预扣税", "净现金流", "人民币", "备注",
    ]
    _header_row(ws, 3, headers)
    row = 4
    for idx, r in enumerate(records, 1):
        currency = r.get("currency", "")
        rate = _value(rates, currency, 0.0)
        gross = C.dec(r.get("gross"))
        fee = C.dec(r.get("fee"))
        tax = C.dec(r.get("tax"))
        net = gross + fee + tax
        rmb = net * C.dec(rate)
        _cell(ws, row, 1, idx, fmt=FMT_INT)
        _cell(ws, row, 2, r.get("date", ""))
        _cell(ws, row, 3, r.get("broker", ""))
        _cell(ws, row, 4, r.get("market", ""))
        _cell(ws, row, 5, r.get("category", ""))
        _cell(ws, row, 6, r.get("code", ""), align=LEFT)
        _cell(ws, row, 7, r.get("name", ""), align=LEFT)
        _cell(ws, row, 8, r.get("type", ""))
        _cell(ws, row, 9, currency)
        _cell(ws, row, 10, float(C.dec(r.get("quantity"))), fmt=FMT_QTY, align=RIGHT)
        _cell(ws, row, 11, float(C.dec(r.get("price"))), fmt=FMT_PRICE, align=RIGHT)
        _cell(ws, row, 12, float(gross), fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 13, float(fee), fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 14, float(tax), fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 15, float(net), fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 16, float(rmb), fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 17, r.get("remark", ""), align=LEFT)
        row += 1

    if row > 4:
        total_row = row
        _merge(ws, total_row, 1, total_row, 15, "合计（人民币）", bold=True, fill=FILL_TOTAL,
               align=RIGHT)
        total_rmb = sum(float(C.dec(ws.cell(row=r, column=16).value or 0))
                        for r in range(4, total_row))
        _cell(ws, total_row, 16, total_rmb, bold=True, fill=FILL_TOTAL,
              fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, total_row, 17, "", fill=FILL_TOTAL)

    ws.auto_filter.ref = f"A3:Q{max(row - 1, 4)}"
    ws.freeze_panes = "A4"
    _set_widths(ws, {1: 6, 2: 12, 3: 8, 4: 7, 5: 7, 6: 14, 7: 24, 8: 10,
                     9: 6, 10: 11, 11: 13, 12: 14, 13: 12, 14: 12, 15: 14,
                     16: 14, 17: 26})


# ---------------------------------------------------------------------------
# Sheet 2
# ---------------------------------------------------------------------------
METRICS: List[Tuple[str, str, str]] = [
    ("opening_qty", "期初持仓股数", "qty"),
    ("opening_cost", "期初持仓成本", "money"),
    ("buy_qty", "年内买入股数", "qty"),
    ("buy_cost", "年内买入成本", "money"),
    ("sell_qty", "年内卖出股数", "qty"),
    ("sell_proceeds", "卖出总收入", "money"),
    ("sell_fees", "卖出费用", "money"),
    ("realized_cost", "已实现成本", "money"),
    ("realized_pnl", "已实现净盈亏", "money"),
    ("loss_memo", "净亏损（备查）", "money"),
    ("dividends", "全年分红", "money"),
    ("withheld", "分红预扣税", "money"),
    ("refund", "预扣税退还", "money"),
    ("bonus_qty", "送股调整", "qty"),
    ("ending_qty", "期末持仓股数", "qty"),
    ("ending_cost", "期末持仓成本", "money"),
    ("ending_short_qty", "期末空头股数（备查）", "qty"),
]


def _brokers(summary: Dict[str, Any]) -> List[str]:
    found = set()
    for market in summary.get("markets", {}).values():
        found.update(market.get("brokers", {}).keys())
    found.update(i.get("broker", "") for i in summary.get("instruments", []))
    found.discard("")
    return sorted(found)


def write_instruments(ws, summary: Dict[str, Any]) -> None:
    year = summary["year"]
    rates = summary.get("rates", {})
    brokers = _brokers(summary)
    ncols = 1 + 2 * len(brokers) + 2
    _merge(ws, 1, 1, 1, ncols, f"{year}年 个股盈亏分红核算表", bold=True)
    ws.cell(row=1, column=1).font = TITLE
    _cell(ws, 2, 1, "汇率", bold=True, fill=FILL_BLUE)
    col = 2
    for currency in ("USD", "HKD"):
        _cell(ws, 2, col, f"{currency}/CNY", bold=True, fill=FILL_TOTAL)
        _cell(ws, 2, col + 1, _value(rates, currency), fmt=FMT_PRICE, fill=FILL_TOTAL)
        col += 2
    _merge(ws, 2, col, 2, max(col, ncols), "金额单位：原币 / 人民币", align=LEFT)
    ws.cell(row=2, column=col).font = SMALL

    header = ["项目"]
    for broker in brokers:
        header.extend([f"{broker}-原币", f"{broker}-人民币"])
    header.extend(["合计-原币", "合计-人民币"])
    _header_row(ws, 3, header)

    row = 4
    instruments = summary.get("instruments", [])
    for market in ("美国", "香港"):
        market_insts = [i for i in instruments if i.get("market") == market]
        if not market_insts:
            continue
        _merge(ws, row, 1, row, ncols, f"═══ {market}市场 ═══", bold=True,
               fill=FILL_SECTION, align=LEFT)
        row += 1
        rate = _value(rates, "HKD" if market == "香港" else "USD")
        for inst in sorted(market_insts, key=lambda x: (x.get("code", ""), x.get("category", ""))):
            notes = f"  [{inst.get('method_used', '')}]"
            if inst.get("notes"):
                notes += "  " + "；".join(inst["notes"][:2])
            _merge(ws, row, 1, row, ncols,
                   f"{inst.get('code')}  [{market}]  [{inst.get('category')}]  [{inst.get('broker')}]"
                   f"{'  ' + inst.get('instrument','') if inst.get('category') == '期权' else ''}{notes}",
                   bold=True, fill=FILL_BLUE, align=LEFT)
            row += 1
            broker_map = {b: inst for b in brokers if b == inst.get("broker")}
            for key, label, kind in METRICS:
                _cell(ws, row, 1, label, align=LEFT)
                total = 0.0
                for b_idx, broker in enumerate(brokers):
                    value = _value(broker_map.get(broker, {}), key) if broker in broker_map else 0.0
                    total += value
                    c = 2 + b_idx * 2
                    fmt = FMT_QTY if kind == "qty" else FMT_MONEY
                    _cell(ws, row, c, value, fmt=fmt, align=RIGHT)
                    if kind == "qty":
                        _cell(ws, row, c + 1, "", fill=FILL_GREY)
                    else:
                        _cell(ws, row, c + 1, value * rate, fmt=FMT_MONEY, align=RIGHT)
                c = 2 + len(brokers) * 2
                _cell(ws, row, c, total, bold=True,
                      fmt=FMT_QTY if kind == "qty" else FMT_MONEY, align=RIGHT,
                      fill=FILL_TOTAL)
                if kind == "qty":
                    _cell(ws, row, c + 1, "", fill=FILL_TOTAL)
                else:
                    _cell(ws, row, c + 1, total * rate, bold=True, fmt=FMT_MONEY,
                          align=RIGHT, fill=FILL_TOTAL)
                row += 1
            row += 1

        # Market summary (cash items are market-level).
        _merge(ws, row, 1, row, ncols, f"── {market}市场汇总 ──", bold=True,
               fill=FILL_SECTION, align=LEFT)
        row += 1
        summary_rows = [
            ("sell_proceeds", "全年卖出总收入"),
            ("realized_cost", "全年已实现成本"),
            ("realized_pnl", "全年已实现净盈亏"),
            ("dividends", "全年总分红"),
            ("withheld", "全年分红预扣税"),
            ("refund", "全年预扣税退还"),
            ("interest", "全年利息净额"),
            ("net_paid", "全年净已缴税"),
        ]
        broker_data = summary.get("markets", {}).get(market, {}).get("brokers", {})
        for key, label in summary_rows:
            _cell(ws, row, 1, label, bold=True, align=LEFT, fill=FILL_GREY)
            total = 0.0
            for b_idx, broker in enumerate(brokers):
                value = _value(broker_data.get(broker, {}), key)
                total += value
                c = 2 + b_idx * 2
                _cell(ws, row, c, value, fmt=FMT_MONEY, align=RIGHT)
                _cell(ws, row, c + 1, value * rate, fmt=FMT_MONEY, align=RIGHT)
            c = 2 + len(brokers) * 2
            _cell(ws, row, c, total, bold=True, fmt=FMT_MONEY, align=RIGHT, fill=FILL_TOTAL)
            _cell(ws, row, c + 1, total * rate, bold=True, fmt=FMT_MONEY,
                  align=RIGHT, fill=FILL_TOTAL)
            row += 1
        row += 1

    ws.freeze_panes = "A4"
    widths = {1: 34}
    for i in range(len(brokers) * 2 + 2):
        widths[2 + i] = 14
    _set_widths(ws, widths)


# ---------------------------------------------------------------------------
# Sheet 3
# ---------------------------------------------------------------------------
CHAIN_LABELS = [
    ("①_dividends_rmb", "① 分红总额（RMB）", "股息总额 × 汇率"),
    ("②_dividend_tax", "② 股息应纳税额", "max(股息,0) × 20%"),
    ("③_interest_rmb", "③ 利息总额（RMB）", "利息净额 × 汇率"),
    ("④_interest_tax", "④ 利息应纳税额", "max(利息,0) × 20%"),
    ("⑤_realized_pnl_rmb", "⑤ 实际净盈亏（RMB）", "已实现净盈亏 × 汇率"),
    ("⑥_property_taxable_rmb", "⑥ 财产转让应纳税所得", "max(⑤,0)"),
    ("⑦_property_tax", "⑦ 转让应纳税额", "⑥ × 20%"),
    ("⑧_loss_memo_rmb", "⑧ 当年净亏损（备查）", "|min(⑤,0)|，不抵减其他所得、不结转"),
    ("⑨_credit_limit", "⑨ 该国抵免限额", "② + ④ + ⑦"),
    ("⑩_paid_rmb", "⑩ 实际已缴境外个税（RMB）", "净预扣税 × 汇率"),
    ("⑪_current_credit", "⑪ 当年可抵免税额", "min(⑨, ⑩)"),
    ("⑫_owed", "⑫ 当年应补缴税额", "max(⑨ - ⑩, 0)"),
    ("⑬_carry_out", "⑬ 可结转以后年度抵免余额", "max(⑩ - ⑨, 0)，最长5年"),
]


def write_tax(ws, summary: Dict[str, Any]) -> None:
    year = summary["year"]
    rates = summary.get("rates", {})
    markets = summary.get("markets", {})
    _merge(ws, 1, 1, 1, 5, f"{year}年 年度个税汇总计算表", bold=True)
    ws.cell(row=1, column=1).font = TITLE
    _cell(ws, 2, 1, "年末汇率", bold=True, fill=FILL_BLUE)
    _cell(ws, 2, 2, "USD/CNY", bold=True, fill=FILL_TOTAL)
    _cell(ws, 2, 3, _value(rates, "USD"), fmt=FMT_PRICE, fill=FILL_TOTAL)
    _cell(ws, 2, 4, "HKD/CNY", bold=True, fill=FILL_TOTAL)
    _cell(ws, 2, 5, _value(rates, "HKD"), fmt=FMT_PRICE, fill=FILL_TOTAL)
    _cell(ws, 3, 1, "核算方法", bold=True, fill=FILL_BLUE)
    _merge(ws, 3, 2, 3, 5,
           {"weighted": "年度加权平均成本法", "fifo": "逐笔先进先出（FIFO）"}.get(
               summary.get("method"), summary.get("method")), align=LEFT)

    row = 5
    _merge(ws, row, 1, row, 5, "▎原币汇总（与券商账单对账用）", bold=True,
           fill=FILL_SECTION, align=LEFT)
    row += 1
    brokers = _brokers(summary)
    _header_row(ws, row, ["市场", "项目"] + brokers + ["合计"])
    row += 1
    for market in ("美国", "香港"):
        data = markets.get(market, {})
        broker_data = data.get("brokers", {})
        _merge(ws, row, 1, row, 3 + len(brokers), market, bold=True,
               fill=FILL_BLUE, align=LEFT)
        row += 1
        for key, label in [
            ("dividends", "股息总额"),
            ("interest", "利息总额"),
            ("realized_pnl", "已实现净盈亏"),
            ("withheld", "分红预扣税"),
            ("refund", "预扣税退还"),
            ("net_paid", "净已缴税"),
        ]:
            _cell(ws, row, 1, "", fill=FILL_GREY)
            _cell(ws, row, 2, label, align=LEFT)
            total = 0.0
            for b_idx, broker in enumerate(brokers):
                value = _value(broker_data.get(broker, {}), key)
                total += value
                _cell(ws, row, 3 + b_idx, value, fmt=FMT_MONEY, align=RIGHT)
            _cell(ws, row, 3 + len(brokers), total, bold=True, fmt=FMT_MONEY,
                  align=RIGHT, fill=FILL_TOTAL)
            row += 1
        row += 1

    _merge(ws, row, 1, row, 5, "▎折算人民币计税区（分国不分项）", bold=True,
           fill=FILL_SECTION, align=LEFT)
    row += 1
    _header_row(ws, row, ["序号", "项目", "美国（USD）", "香港（HKD）", "计算说明"])
    row += 1
    for key, label, note in CHAIN_LABELS:
        _cell(ws, row, 1, label.split(" ", 1)[0], bold=True)
        _cell(ws, row, 2, label.split(" ", 1)[1] if " " in label else label, align=LEFT)
        for c, market in ((3, "美国"), (4, "香港")):
            value = markets.get(market, {}).get("chain", {}).get(key, 0.0)
            _cell(ws, row, c, value, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 5, note, align=LEFT)
        ws.cell(row=row, column=5).font = SMALL
        row += 1

    row += 1
    _merge(ws, row, 1, row, 5, "▎年度汇总", bold=True, fill=FILL_SECTION, align=LEFT)
    row += 1
    totals = summary.get("totals", {})
    summary_rows = [
        ("全年合计应补缴个税", _value(totals, "owed")),
        ("其中：美国应补缴", _value(totals, "owed_us")),
        ("其中：香港应补缴", _value(totals, "owed_hk")),
        ("可结转以后年度抵免税款总额", _value(totals, "carry_out")),
    ]
    for label, value in summary_rows:
        _merge(ws, row, 1, row, 2, label, bold=True, align=LEFT, fill=FILL_TOTAL)
        _cell(ws, row, 3, value, bold=True, fmt=FMT_MONEY, align=RIGHT, fill=FILL_TOTAL)
        _merge(ws, row, 4, row, 5, "", fill=FILL_TOTAL)
        row += 1

    row += 1
    _merge(ws, row, 1, row, 5, "▎口径与假设", bold=True, fill=FILL_SECTION, align=LEFT)
    row += 1
    settings = summary.get("settings", {})
    assumptions = [
        ("成本核算", {"weighted": "年度加权平均（原模板口径）", "fifo": "逐笔 FIFO"}.get(
            summary.get("method"), summary.get("method"))),
        ("买入手续费", "计入成本" if settings.get("include_buy_fees") else "未计入成本（legacy 口径）"),
        ("货币基金/余额通", "已排除" if not settings.get("include_funds") else "已计入"),
        ("期权", "按独立标的核算，不与正股成本混算"),
        ("负利息/负股息", "分项 floor 至 0，不跨项目抵减" if settings.get("floor_negative")
         else "允许负项冲减（legacy 口径，税务口径存疑）"),
        ("上年结转抵免", json.dumps(settings.get("carry_in", {}), ensure_ascii=False)),
        ("汇率", "年末最后一日人民币汇率中间价"),
    ]
    for label, value in assumptions:
        _cell(ws, row, 1, label, bold=True, align=LEFT, fill=FILL_GREY)
        _merge(ws, row, 2, row, 5, value, align=LEFT)
        row += 1

    _set_widths(ws, {1: 8, 2: 40, 3: 18, 4: 18, 5: 44})
    ws.freeze_panes = "A5"


# ---------------------------------------------------------------------------
# Sheet 4
# ---------------------------------------------------------------------------
def write_tips(ws, summary: Dict[str, Any], records: List[Dict[str, Any]],
               holdings: Optional[Dict[str, Any]] = None) -> None:
    year = summary["year"]
    _merge(ws, 1, 1, 1, 4, f"{year}年 境外个税申报操作提示与校验", bold=True)
    ws.cell(row=1, column=1).font = TITLE
    row = 3

    tips = [
        ("申报时间", f"{int(year) + 1}年3月1日 - 6月30日（取得境外所得的次年）"),
        ("申报渠道", "自然人电子税务局（网页端）→ 境外所得申报；B表 + 境外所得抵免明细表"),
        ("凭证留存", "券商月结单/年度账单、境外完税证明、汇率来源，保存5年"),
        ("多券商合并", "同一国家（地区）的所有券商所得合并计算抵免限额（分国不分项）"),
        ("未实现浮盈", "未卖出的持仓浮盈不缴税；期末空头/未平仓期权按未实现处理"),
        ("汇率", "年度最后一日人民币汇率中间价；本表已按输入汇率折算"),
        ("亏损", "财产转让亏损不得抵减股息/利息等其他所得，也不得结转以后年度（分类所得分项计算）"),
        ("期权", "行权/到期按独立标的核算；行权买入的股票成本为行权价，期权权利金单独确认损益"),
        ("核对", "请将本表期末持仓与券商年末持仓页逐项核对；差异优先查期初结转与漏单"),
    ]
    _merge(ws, row, 1, row, 4, "▎申报提示", bold=True, fill=FILL_SECTION, align=LEFT)
    row += 1
    for title, content in tips:
        _cell(ws, row, 1, f"● {title}", bold=True, align=LEFT)
        _merge(ws, row, 2, row, 4, content, align=LEFT)
        row += 1

    row += 1
    _merge(ws, row, 1, row, 4, "▎数据校验", bold=True, fill=FILL_SECTION, align=LEFT)
    row += 1
    _header_row(ws, row, ["检查项", "结果", "说明", ""])
    row += 1

    warnings = summary.get("warnings", [])
    months = sorted({r["date"][:7] for r in records if r.get("date")})
    unresolved = [w for w in warnings if "未能识别" in w]
    duplicates = [w for w in warnings if "重复" in w]
    negative_interest = [w for w in warnings if "利息净额为负" in w]
    refund_excess = [w for w in warnings if "退税超过" in w]
    short_warnings = [w for w in warnings if "空头" in w or "卖空" in w]
    short_instruments = []
    for inst in summary.get("instruments", []):
        if any(("卖空" in note or "空头" in note) for note in inst.get("notes", [])):
            short_instruments.append(f"{inst.get('broker')} {inst.get('code')}")
    if short_instruments:
        short_warnings.extend(dict.fromkeys(short_instruments))

    checks: List[Tuple[str, str, str]] = [
        ("有交易记录月份", f"{len(months)} 个月",
         ("、".join(months) + "（不代表结单缺失）") if months else "无（不代表结单缺失）"),
        ("交易记录数", str(len(records)), "含股息、利息、期初结转"),
        ("未识别证券代码", "通过" if not unresolved else f"{len(unresolved)} 条",
         "；".join(unresolved[:3]) if unresolved else "全部已映射"),
        ("疑似重复交易", "通过" if not duplicates else "关注",
         "；".join(duplicates[:3]) if duplicates else "未发现同日同量同额重复"),
        ("负利息/负股息", "关注" if negative_interest else "通过",
         "负项已按分项 floor 至 0" if negative_interest else "无"),
        ("退税超过预扣", "关注" if refund_excess else "通过",
         "净已缴税按 0 计，退税归属年度需人工确认" if refund_excess else "无"),
        ("空头/卖出超持仓", "关注" if short_warnings else "通过",
         "；".join(short_warnings[:3]) if short_warnings else "未发现"),
        ("汇率完整性", "通过" if all(_value(summary.get("rates", {}), c) > 0 for c in ("USD", "HKD"))
         else "需人工", "USD/HKD 年末中间价"),
    ]
    for name, result, note in checks:
        _cell(ws, row, 1, name, bold=True, align=LEFT)
        _cell(ws, row, 2, result, fill=FILL_WARN if result not in ("通过",) else FILL_SECTION)
        _merge(ws, row, 3, row, 4, note, align=LEFT)
        row += 1

    # Holdings reconciliation
    if holdings:
        rows = holdings.get("holdings", holdings if isinstance(holdings, list) else [])
        if isinstance(rows, list) and rows:
            holdings_map = {}
            for h in rows:
                if (isinstance(h, dict) and h.get("quantity") is not None
                        and (not h.get("period") or h.get("period") == "期末")):
                    holdings_map[(h.get("broker", ""), h.get("market", ""), h.get("code", ""))] = float(h["quantity"])
            diffs = []
            for inst in summary.get("instruments", []):
                if inst.get("category") != "证券":
                    continue
                exp = holdings_map.get((inst.get("broker"), inst.get("market"), inst.get("code")))
                if exp is None:
                    exp = holdings_map.get(("", inst.get("market"), inst.get("code")))
                if exp is None:
                    continue
                act = float(inst.get("ending_qty", 0))
                if abs(exp - act) > 0.01:
                    diffs.append(f"{inst.get('broker')} {inst.get('code')}: 券商{exp:g} / 表{act:g}")
            _cell(ws, row, 1, "期末持仓对账", bold=True, align=LEFT)
            _cell(ws, row, 2, "通过" if not diffs else f"{len(diffs)} 项差异",
                  fill=FILL_SECTION if not diffs else FILL_WARN)
            _merge(ws, row, 3, row, 4, "；".join(diffs[:6]) if diffs else "与券商年末持仓一致",
                   align=LEFT)
            row += 1

    if warnings:
        row += 1
        _merge(ws, row, 1, row, 4, "▎待人工确认事项", bold=True, fill=FILL_SECTION, align=LEFT)
        row += 1
        for warning in warnings:
            _merge(ws, row, 1, row, 4, f"• {warning}", align=LEFT)
            row += 1

    row += 1
    _merge(ws, row, 1, row, 4,
           "免责声明：本表为基于券商账单的辅助计算，不构成税务意见。申报前请核对原始凭证；"
           "涉及跨境抵免、亏损、期权、退税归属等事项，建议咨询主管税务机关或专业税务顾问。",
           align=LEFT)
    ws.cell(row=row, column=1).font = SMALL
    _set_widths(ws, {1: 24, 2: 18, 3: 60, 4: 30})
    ws.freeze_panes = "A5"


# ---------------------------------------------------------------------------
# Sheet 5
# ---------------------------------------------------------------------------
def write_compare(ws, summary: Dict[str, Any], compare: Dict[str, Any]) -> None:
    year = summary["year"]
    _merge(ws, 1, 1, 1, 7, f"{year}年 成本核算方法对比", bold=True)
    ws.cell(row=1, column=1).font = TITLE
    _cell(ws, 2, 1, "方法A", bold=True, fill=FILL_BLUE)
    _merge(ws, 2, 2, 2, 3, summary.get("method", ""), align=LEFT)
    _cell(ws, 2, 4, "方法B", bold=True, fill=FILL_BLUE)
    _merge(ws, 2, 5, 2, 6, compare.get("method", ""), align=LEFT)

    row = 4
    _merge(ws, row, 1, row, 7, "▎市场汇总（原币）", bold=True, fill=FILL_SECTION, align=LEFT)
    row += 1
    _header_row(ws, row, ["市场", "方法A净盈亏", "方法B净盈亏", "差异", "方法A应补缴", "方法B应补缴", "应补缴差异"])
    row += 1
    for market in ("美国", "香港"):
        a = summary.get("markets", {}).get(market, {})
        b = compare.get("markets", {}).get(market, {})
        ap = _value(a, "realized_pnl")
        bp = _value(b, "realized_pnl")
        ao = _value(a, "owed")
        bo = _value(b, "owed")
        _cell(ws, row, 1, market, bold=True)
        _cell(ws, row, 2, ap, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 3, bp, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 4, bp - ap, fmt=FMT_MONEY, align=RIGHT, fill=FILL_TOTAL)
        _cell(ws, row, 5, ao, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 6, bo, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 7, bo - ao, fmt=FMT_MONEY, align=RIGHT, fill=FILL_TOTAL)
        row += 1

    row += 1
    _merge(ws, row, 1, row, 7, "▎个股差异（按绝对差异排序）", bold=True,
           fill=FILL_SECTION, align=LEFT)
    row += 1
    _header_row(ws, row, ["券商", "代码", "品类", "方法A净盈亏", "方法B净盈亏", "差异", "备注"])
    row += 1
    a_map = {(i.get("broker"), i.get("code"), i.get("category")): i for i in summary.get("instruments", [])}
    b_map = {(i.get("broker"), i.get("code"), i.get("category")): i for i in compare.get("instruments", [])}
    keys = set(a_map) | set(b_map)
    diffs = []
    for key in keys:
        a = a_map.get(key, {})
        b = b_map.get(key, {})
        ap = _value(a, "realized_pnl")
        bp = _value(b, "realized_pnl")
        diffs.append((abs(bp - ap), key, ap, bp))
    diffs.sort(reverse=True)
    for diff, key, ap, bp in diffs[:80]:
        broker, code, category = key
        _cell(ws, row, 1, broker)
        _cell(ws, row, 2, code, align=LEFT)
        _cell(ws, row, 3, category)
        _cell(ws, row, 4, ap, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 5, bp, fmt=FMT_MONEY, align=RIGHT)
        _cell(ws, row, 6, bp - ap, fmt=FMT_MONEY, align=RIGHT, fill=FILL_TOTAL)
        note = ""
        if abs(diff) > 100:
            note = "差异较大，检查期权/卖空/期初结转"
        _cell(ws, row, 7, note, align=LEFT)
        row += 1

    _set_widths(ws, {1: 8, 2: 16, 3: 8, 4: 16, 5: 16, 6: 14, 7: 36})
    ws.freeze_panes = "A4"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def build_workbook(summary_path: str, transactions_paths: Sequence[str], out_path: str,
                   compare_path: Optional[str] = None,
                   holdings_path: Optional[str] = None) -> None:
    with open(summary_path, "r", encoding="utf-8") as fh:
        summary = json.load(fh)
    year = summary["year"]
    records = _year_records(_load_transactions(transactions_paths), year)
    holdings = None
    if holdings_path:
        with open(holdings_path, "r", encoding="utf-8") as fh:
            holdings = json.load(fh)

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "全交易明细台账"
    write_ledger(ws1, summary, records)

    ws2 = wb.create_sheet("个股盈亏分红核算表")
    write_instruments(ws2, summary)

    ws3 = wb.create_sheet("年度个税汇总计算表")
    write_tax(ws3, summary)

    ws4 = wb.create_sheet("申报提示与校验")
    write_tips(ws4, summary, records, holdings)

    if compare_path:
        with open(compare_path, "r", encoding="utf-8") as fh:
            compare = json.load(fh)
        ws5 = wb.create_sheet("方法对比")
        write_compare(ws5, summary, compare)

    # Print setup
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.sheet_properties.pageSetUpPr.fitToPage = True

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    print(f"wrote {out_path}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build the overseas tax workbook")
    parser.add_argument("--summary", required=True, help="compute.py output JSON")
    parser.add_argument("--transactions", nargs="+", required=True,
                        help="canonical transactions JSON (one or more)")
    parser.add_argument("--out", required=True)
    parser.add_argument("--compare-summary", help="optional second compute result (e.g. FIFO)")
    parser.add_argument("--holdings", help="optional holdings JSON from parse_futu.py")
    args = parser.parse_args(argv)
    build_workbook(args.summary, args.transactions, args.out,
                   compare_path=args.compare_summary, holdings_path=args.holdings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
