#!/usr/bin/env python3
"""Turn a computed year-end result into next year's opening carry-over records.

Usage:
  python3 make_openings.py --result out/summary_2024.json --out out/openings_2025.json

For FIFO results each remaining lot becomes its own 期初结转 record, preserving
the lot order.  (If a result carries no lots, one aggregate lot per instrument is
written as a fallback.)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402


def _option_fields(instrument: Dict[str, Any]) -> Dict[str, str]:
    code = instrument.get("code", "")
    key = instrument.get("instrument", "")
    category = instrument.get("category", "")
    if category != "期权":
        return {}
    if "|OPT" not in key:
        return {"option_id": code, "name": code}
    parts = key.split("|OPT", 1)
    descriptor = parts[1].lstrip("|").strip()
    if not descriptor:
        return {"option_id": code, "name": code}
    return {"option_id": descriptor, "name": f"{code} {descriptor}".strip()}


def build_openings(result: Dict[str, Any], date: Optional[str] = None) -> List[Dict[str, Any]]:
    year = str(result.get("year", ""))
    open_date = date or (f"{int(year) + 1:04d}-01-01" if year.isdigit() else "")
    records: List[Dict[str, Any]] = []
    for inst in result.get("instruments", []):
        lots = inst.get("ending_lots") or []
        qty = float(inst.get("ending_qty", 0) or 0)
        cost = float(inst.get("ending_cost", 0) or 0)
        if not lots and qty > 0:
            lots = [{
                "date": f"{year}-12-31",
                "quantity": qty,
                "unit_cost": (cost / qty) if qty else 0,
            }]
        for lot in lots:
            lot_qty = float(lot.get("quantity", 0) or 0)
            unit_cost = float(lot.get("unit_cost", 0) or 0)
            if lot_qty <= 0:
                continue
            record: Dict[str, Any] = {
                "date": open_date,
                "broker": inst.get("broker", ""),
                "market": inst.get("market", ""),
                "category": inst.get("category", "证券"),
                "code": inst.get("code", ""),
                "name": inst.get("name", inst.get("code", "")),
                "type": "期初结转",
                "currency": inst.get("currency", ""),
                "quantity": C.qty4(lot_qty),
                "price": C.price4(unit_cost),
                "gross": C.money(-lot_qty * unit_cost),
                "fee": 0.0,
                "tax": 0.0,
                "remark": "上年末结转",
            }
            record.update(_option_fields(inst))
            records.append(record)
    records.sort(key=lambda r: (r["market"], r["broker"], r["code"], r["date"]))
    return records


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build next-year opening carry-over records")
    parser.add_argument("--result", required=True, help="compute.py output JSON")
    parser.add_argument("--out", required=True)
    parser.add_argument("--date", help="opening date, default YYYY+1-01-01")
    args = parser.parse_args(argv)

    with open(args.result, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    records = build_openings(result, date=args.date)
    C.records_to_json([C.normalize_record(r, broker=r.get("broker", ""), seq=i)
                       for i, r in enumerate(records)], args.out)

    print(f"openings: {len(records)} lots")
    print(f"wrote {args.out}")
    for inst in result.get("instruments", []):
        if float(inst.get("ending_short_qty", 0) or 0) > 0:
            print(f"WARN: {inst.get('broker')} {inst.get('code')} 期末为空头 "
                  f"{inst.get('ending_short_qty')}，期初结转暂不支持空头，请手工处理")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
