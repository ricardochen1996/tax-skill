#!/usr/bin/env python3
"""Parse a Futu (富途) annual statement workbook into canonical transactions.

The annual statement is an .xlsx with sheets such as:
  证券-交易流水    trades
  证券-资金进出    cash movements (interest, fees, dividends)
  证券-持仓总览    year-end holdings (used for reconciliation)
  证券-资金总览    year-end cash (used for reconciliation)

The optional "利息股息及其他收入汇总" workbook provides annual totals by
currency for a second reconciliation check.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

try:
    import openpyxl
except ImportError as exc:  # pragma: no cover
    raise SystemExit("需要 openpyxl: pip install openpyxl") from exc


def _cell_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return C.iso_date(value)


def _sheet_rows(ws) -> Iterable[Dict[str, Any]]:
    headers = [C.normalize_text(c.value).strip() if c.value is not None else "" for c in ws[1]]
    for row in ws.iter_rows(min_row=2, values_only=True):
        if all(v is None or str(v).strip() == "" for v in row):
            continue
        yield dict(zip(headers, row))


def _market(value: Any) -> str:
    text = C.normalize_text(value).upper()
    if text in ("HK", "港股", "香港"):
        return "香港"
    return "美国"


def _currency(value: Any, market: str) -> str:
    text = C.normalize_text(value).upper()
    if text in ("USD", "HKD"):
        return text
    return "HKD" if market == "香港" else "USD"


def parse_trades(workbook_path: str | Path, year: str) -> List[Dict[str, Any]]:
    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    if "证券-交易流水" not in wb.sheetnames:
        raise ValueError(f"{workbook_path}: 找不到工作表 证券-交易流水")
    ws = wb["证券-交易流水"]
    records: List[Dict[str, Any]] = []
    seq = 0
    for row in _sheet_rows(ws):
        dt = _cell_date(row.get("成交时间"))
        if not dt.startswith(year):
            continue
        direction = C.normalize_text(row.get("方向")).strip()
        if not direction:
            continue
        is_buy = "买" in direction
        is_sell = "卖" in direction
        if not (is_buy or is_sell):
            continue
        market = _market(row.get("交易所/市场"))
        currency = _currency(row.get("币种"), market)
        qty = abs(C.dec(row.get("数量/面值")))
        if qty == 0:
            continue
        price = abs(C.dec(row.get("价格")))
        amount = C.dec(row.get("成交金额"))
        fee = abs(C.dec(row.get("总费用")))
        category = "期权" if "期权" in C.normalize_text(row.get("品类")) else "证券"
        code = C.normalize_text(row.get("代码名称")).strip().upper()
        record = {
            "date": dt,
            "broker": "富途",
            "market": market,
            "category": category,
            "code": code,
            "name": code,
            "type": "买入" if is_buy else "卖出",
            "currency": currency,
            "quantity": float(qty if is_buy else -qty),
            "price": float(price),
            "gross": float(-abs(amount) if is_buy else abs(amount)),
            "fee": float(-fee),
            "tax": 0.0,
            "remark": C.normalize_text(row.get("品类")).strip(),
            "source_id": f"{dt}|{code}|{direction}",
            "option_id": code if category == "期权" else "",
            "seq": seq,
        }
        if "开仓" in direction:
            record["effect"] = "开仓"
        elif "平仓" in direction:
            record["effect"] = "平仓"
        seq += 1
        records.append(record)
    wb.close()
    return records


def parse_cash(
    workbook_path: str | Path, year: str, include_coupons: bool = False
) -> Tuple[List[Dict[str, Any]], List[str]]:
    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    records: List[Dict[str, Any]] = []
    warnings: List[str] = []
    if "证券-资金进出" not in wb.sheetnames:
        wb.close()
        return records, ["缺少 证券-资金进出 工作表，未解析利息/分红"]
    ws = wb["证券-资金进出"]
    seq = 100000
    for row in _sheet_rows(ws):
        dt = _cell_date(row.get("日期"))
        if not dt.startswith(year):
            continue
        type_text = C.normalize_text(row.get("类型")).strip()
        note = C.normalize_text(row.get("备注")).strip()
        market_value = row.get("交易所/市场")
        currency_raw = C.normalize_text(row.get("币种")).upper()
        if market_value:
            market = _market(market_value)
            currency = _currency(currency_raw, market)
        elif currency_raw in ("USD", "HKD"):
            currency = currency_raw
            market = "香港" if currency == "HKD" else "美国"
        else:
            market = "美国"
            currency = "USD"
        amount = C.dec(row.get("变动金额"))
        if amount == 0:
            continue
        base = {
            "date": dt, "broker": "富途", "market": market, "category": "证券",
            "code": "", "name": type_text or "资金进出", "currency": currency,
            "quantity": 0.0, "price": 0.0, "gross": 0.0, "fee": 0.0, "tax": 0.0,
            "remark": note or type_text, "seq": seq,
        }
        if "利息" in type_text:
            base.update({"type": "利息", "gross": float(amount)})
            records.append(base)
        elif any(k in type_text for k in ("股息", "分红", "红利")):
            base.update({"type": "股息", "gross": float(amount)})
            records.append(base)
        elif "税" in type_text or "代扣" in type_text:
            base.update({"type": "股息", "tax": float(amount)})
            records.append(base)
        elif "卡券" in type_text:
            # Stock cash coupon: optional miscellaneous income.  The original
            # workflow excluded it, so it is opt-in.
            if include_coupons and amount > 0:
                base.update({"type": "利息", "gross": float(amount), "remark": "卡券入金"})
                records.append(base)
        # 出入金 / 货币兑换 / IPO / 新股 are cash movements, not taxable.
        seq += 1
    wb.close()
    return records, warnings


def parse_holdings(workbook_path: str | Path) -> List[Dict[str, Any]]:
    wb = openpyxl.load_workbook(workbook_path, data_only=True)
    out: List[Dict[str, Any]] = []
    if "证券-持仓总览" in wb.sheetnames:
        ws = wb["证券-持仓总览"]
        for row in _sheet_rows(ws):
            period = C.normalize_text(row.get("时期类型")).strip()
            if period and period not in ("期末", "期初"):
                continue
            qty = C.dec(row.get("数量/面值"))
            if qty == 0:
                continue
            market = _market(row.get("交易所/市场"))
            out.append({
                "period": period or "期末",
                "broker": "富途",
                "code": C.normalize_text(row.get("代码名称")).strip().upper(),
                "quantity": C.qty4(qty),
                "currency": _currency(row.get("币种"), market),
                "market": market,
                "price": C.price4(row.get("价格")),
                "value": C.money(row.get("市值")),
            })
    wb.close()
    return out


def parse_income_summary(path: str | Path) -> Dict[str, Dict[str, float]]:
    wb = openpyxl.load_workbook(path, data_only=True)
    out: Dict[str, Dict[str, float]] = {}
    for sheet_name in wb.sheetnames:
        if "股息" not in sheet_name and "利息" not in sheet_name:
            continue
        ws = wb[sheet_name]
        for row in _sheet_rows(ws):
            currency = C.normalize_text(row.get("币种")).upper()
            if currency not in ("USD", "HKD"):
                continue
            bucket = out.setdefault(currency, {"dividend": 0.0, "interest": 0.0, "other": 0.0})
            bucket["dividend"] += C.money(row.get("全年股息"))
            bucket["interest"] += C.money(row.get("全年利息"))
            bucket["other"] += C.money(row.get("全年其他收入"))
    wb.close()
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Parse Futu annual statement")
    parser.add_argument("--workbook", required=True)
    parser.add_argument("--year", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--income-summary", help="optional 利息股息及其他收入汇总 .xlsx")
    parser.add_argument("--include-coupons", action="store_true",
                        help="include 卡券入金 as interest income (default: exclude)")
    args = parser.parse_args(argv)

    trades = parse_trades(args.workbook, args.year)
    cash, warnings = parse_cash(args.workbook, args.year, include_coupons=args.include_coupons)
    holdings = parse_holdings(args.workbook)
    records = trades + cash
    records.sort(key=lambda r: (r["date"], r["seq"]))

    payload: Dict[str, Any] = {
        "transactions": [C.normalize_record(r, broker="富途", seq=i).copy() for i, r in enumerate(records)],
        "holdings": holdings,
        "warnings": warnings,
    }
    # Convert Decimals in the normalized records to JSON-friendly floats.
    for record in payload["transactions"]:
        for key in ("quantity", "price", "gross", "fee", "tax"):
            record[key] = float(C.dec(record[key]))
    if args.income_summary:
        payload["income_summary"] = parse_income_summary(args.income_summary)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)

    print(f"trades: {len(trades)}  cash: {len(cash)}  holdings: {len(holdings)}")
    print(f"wrote {args.out}")
    for warning in warnings:
        print(f"WARN: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
