#!/usr/bin/env python3
"""One-command pipeline: parse statements -> compute -> Excel workbook.

Example
  python3 scripts/run.py --year 2025 \
    --longbridge-text-json data/changqiao_full_text.json \
    --futu-workbook data/2025_年度账单.xlsx \
    --openings data/openings_2025.json \
    --rates USD=7.0288,HKD=0.90322 \
    --compare --out-dir out/2025

Outputs in --out-dir:
  transactions_长桥_2025.json
  transactions_富途_2025.json
  transactions_2025.json
  summary_weighted_2025.json
  summary_fifo_2025.json        (with --compare)
  openings_2026.json
  境外个税申报_2025.xlsx
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import compute as compute_mod  # noqa: E402
import make_openings  # noqa: E402
import parse_futu  # noqa: E402
import parse_longbridge  # noqa: E402
import build_workbook  # noqa: E402


def _parse_rates(text: str) -> Dict[str, float]:
    rates: Dict[str, float] = {}
    for part in text.split(","):
        if not part.strip():
            continue
        key, value = part.split("=", 1)
        rates[key.strip().upper()] = float(value)
    return rates


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Overseas securities tax pipeline")
    parser.add_argument("--year", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--rates", default="USD=7.0288,HKD=0.90322")
    parser.add_argument("--method", choices=["weighted", "fifo"], default="weighted")
    parser.add_argument("--compare", action="store_true", help="also compute the other method")
    parser.add_argument("--exclude-buy-fees", action="store_true")
    parser.add_argument("--legacy-netting", action="store_true")
    parser.add_argument("--carry-in", default="")
    parser.add_argument("--openings", help="opening carry-over JSON for the current year")
    parser.add_argument("--no-openings-out", action="store_true")

    lb = parser.add_mutually_exclusive_group()
    lb.add_argument("--longbridge-text-json")
    lb.add_argument("--longbridge-text-dir")
    lb.add_argument("--longbridge-pdf-dir")
    parser.add_argument("--ticker-map", help="JSON mapping statement names to tickers")
    parser.add_argument("--futu-workbook")
    parser.add_argument("--futu-income-summary")
    parser.add_argument("--include-coupons", action="store_true")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rates = _parse_rates(args.rates)
    ticker_map: Dict[str, str] = {}
    if args.ticker_map:
        with open(args.ticker_map, "r", encoding="utf-8") as fh:
            ticker_map = {C.normalize_text(k): v for k, v in json.load(fh).items()}

    transaction_files: List[str] = []

    # ---- Longbridge -------------------------------------------------------
    if args.longbridge_text_json or args.longbridge_text_dir or args.longbridge_pdf_dir:
        source = args.longbridge_text_json or args.longbridge_text_dir or args.longbridge_pdf_dir
        texts = parse_longbridge.load_texts(source, broker="长桥")
        records, warnings, months = parse_longbridge.parse_texts(
            texts, broker="长桥", ticker_map=ticker_map,
        )
        normalized = [
            C.normalize_record(r, broker="长桥", seq=i)
            for i, r in enumerate(records)
            if r.get("date", "").startswith(args.year)
        ]
        lb_path = out_dir / f"transactions_长桥_{args.year}.json"
        C.records_to_json(normalized, lb_path)
        transaction_files.append(str(lb_path))
        display_months = [m for m in months if m.startswith(args.year)]
        print(f"长桥: {len(normalized)} 条（{len(display_months)} 个月结单） -> {lb_path}")
        for warning in warnings[:20]:
            print(f"  WARN: {warning}")

    # ---- Futu -------------------------------------------------------------
    holdings_path: Optional[str] = None
    if args.futu_workbook:
        trades = parse_futu.parse_trades(args.futu_workbook, args.year)
        cash, futu_warnings = parse_futu.parse_cash(
            args.futu_workbook, args.year, include_coupons=args.include_coupons
        )
        holdings = parse_futu.parse_holdings(args.futu_workbook)
        payload: Dict[str, Any] = {
            "transactions": [
                C.normalize_record(r, broker="富途", seq=i)
                for i, r in enumerate(sorted(trades + cash, key=lambda x: (x["date"], x["seq"])))
            ],
            "holdings": holdings,
            "warnings": futu_warnings,
        }
        for record in payload["transactions"]:
            for key in ("quantity", "price", "gross", "fee", "tax"):
                record[key] = float(C.dec(record[key]))
        if args.futu_income_summary:
            payload["income_summary"] = parse_futu.parse_income_summary(args.futu_income_summary)
        futu_path = out_dir / f"transactions_富途_{args.year}.json"
        _write_json(futu_path, payload)
        transaction_files.append(str(futu_path))
        holdings_path = str(futu_path)
        print(f"富途: {len(trades)} 笔交易, {len(cash)} 条现金 -> {futu_path}")
        for warning in futu_warnings:
            print(f"  WARN: {warning}")

    if not transaction_files:
        parser.error("至少提供 --longbridge-* 或 --futu-workbook 之一")

    # ---- Merge ------------------------------------------------------------
    all_records: List[Dict[str, Any]] = []
    for path in transaction_files:
        all_records.extend(C.load_transactions(path))
    merged_path = out_dir / f"transactions_{args.year}.json"
    C.records_to_json(all_records, merged_path)
    print(f"合并: {len(all_records)} 条 -> {merged_path}")

    # ---- Compute ----------------------------------------------------------
    carry_in: Dict[str, float] = {}
    if args.carry_in:
        for part in args.carry_in.split(","):
            if not part.strip():
                continue
            key, value = part.split("=", 1)
            carry_in[key.strip()] = float(value)

    records_for_compute = C.load_transactions(merged_path)
    if args.openings:
        records_for_compute.extend(C.load_transactions(args.openings))

    summary = compute_mod.compute(
        records_for_compute,
        year=args.year,
        method=args.method,
        rates=rates,
        include_buy_fees=not args.exclude_buy_fees,
        include_funds=False,
        tax_rate=0.20,
        carry_in=carry_in,
        floor_negative=not args.legacy_netting,
    )
    summary_path = out_dir / f"summary_{args.method}_{args.year}.json"
    _write_json(summary_path, summary)
    print(f"计算: {args.method} -> {summary_path}")
    print(f"  应补缴: ¥{summary['totals']['owed']:,.2f}  "
          f"(美国 ¥{summary['totals']['owed_us']:,.2f} / 香港 ¥{summary['totals']['owed_hk']:,.2f})")
    for warning in summary["warnings"]:
        print(f"  WARN: {warning}")

    compare_path: Optional[str] = None
    if args.compare:
        other = "fifo" if args.method == "weighted" else "weighted"
        compare_summary = compute_mod.compute(
            records_for_compute,
            year=args.year,
            method=other,
            rates=rates,
            include_buy_fees=not args.exclude_buy_fees,
            include_funds=False,
            tax_rate=0.20,
            carry_in=carry_in,
            floor_negative=not args.legacy_netting,
        )
        compare_path = str(out_dir / f"summary_{other}_{args.year}.json")
        _write_json(Path(compare_path), compare_summary)
        print(f"对比: {other} -> {compare_path}")

    # ---- Openings for next year ------------------------------------------
    if not args.no_openings_out:
        openings = make_openings.build_openings(summary)
        openings_path = out_dir / f"openings_{int(args.year) + 1}.json"
        C.records_to_json(
            [C.normalize_record(r, broker=r.get("broker", ""), seq=i)
             for i, r in enumerate(openings)], openings_path
        )
        print(f"期初结转: {len(openings)} 个 lot -> {openings_path}")

    # ---- Workbook ---------------------------------------------------------
    workbook_path = out_dir / f"境外个税申报_{args.year}.xlsx"
    ledger_files = [str(merged_path)]
    if args.openings:
        ledger_files.append(args.openings)
    build_workbook.build_workbook(
        str(summary_path), ledger_files, str(workbook_path),
        compare_path=compare_path, holdings_path=holdings_path,
    )
    print(f"完成: {workbook_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
