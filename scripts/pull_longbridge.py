#!/usr/bin/env python3
"""Pull a Longbridge (长桥) account snapshot into a dated folder.

Data pulled:
  auth_status.json, assets.json, positions.json, portfolio.json, quotes.json
  profit_analysis.json, profit_by_market.json, profit_detail/<symbol>.json
  executions.json, orders.json, cash_flow.json
  deposits.json, withdrawals.json
  statements/monthly_list.json + statements/monthly/<YYYYMM>/*.csv
  statements/daily_list.json   + statements/daily/<YYYYMMDD>/*.csv (last 30 days)
  calendar/{trading_days_US,trading_days_HK,closed_US,closed_HK}.json

Usage:
  python3 scripts/pull_longbridge.py [--out data/YYYY-MM-DD/longbridge] [--since 2024-01-01]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

TZ = dt.timezone(dt.timedelta(hours=8))


def find_lb() -> str:
    exe = os.environ.get("LONGBRIDGE_CLI") or shutil.which("longbridge") or "/opt/homebrew/bin/longbridge"
    if not Path(exe).exists():
        sys.exit("longbridge CLI not found. Install: brew install --cask longbridge/tap/longbridge-terminal")
    return exe


LB = find_lb()


def run(args: list[str], json_out: bool = True, check: bool = True):
    cmd = [LB, *args] + (["--format", "json"] if json_out else [])
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        err = "\n".join(l for l in p.stderr.splitlines() if "SGInject" not in l and "Dobby" not in l)
        if check:
            raise RuntimeError(f"longbridge {' '.join(args)} failed: {err[-600:]}")
        return {"_error": err[-600:]}
    out = p.stdout.strip()
    if not json_out:
        return out
    try:
        return json.loads(out) if out else None
    except json.JSONDecodeError:
        return {"_raw": out[:2000]}


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))


def paginate(args: list[str], key: str, count_flag: str, count: int, max_pages: int = 100):
    items, page = [], 1
    while page <= max_pages:
        r = run([*args, "--page", str(page), count_flag, str(count)])
        if isinstance(r, dict) and "_error" in r:
            break
        batch = (r or {}).get(key) or []
        items.extend(batch)
        if not (r or {}).get("has_more"):
            break
        page += 1
    return items


def export_statements(out: Path, list_path: Path, kind: str) -> int:
    listing = run(["statement", "list", "--type", kind, "--start-date", "2024-01-01", "--limit", "100"])
    if isinstance(listing, dict) and "_error" in listing:
        save(list_path, listing)
        return 0
    save(list_path, listing)
    n = 0
    for item in listing or []:
        date = item.get("date", "")
        dest = out / "statements" / kind / date
        if dest.exists() and any(dest.iterdir()):
            n += 1
            continue
        dest.mkdir(parents=True, exist_ok=True)
        r = run(["statement", "export", "--file-key", item["file_key"], "--all",
                 "--export-format", "csv", "-o", str(dest)], json_out=False, check=False)
        if isinstance(r, dict) and "_error" in r:
            print(f"  statement {kind} {date}: ERROR {r['_error'][:160]}")
        else:
            n += 1
        time.sleep(0.05)
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=f"data/{dt.datetime.now(TZ).strftime('%Y-%m-%d')}/longbridge")
    ap.add_argument("--since", default="2024-01-01", help="start date for full history")
    ap.add_argument("--daily-since", default=None, help="start date for daily statements (default: 30 days ago)")
    ap.add_argument("--fund-ids", default="UT/FD/HK0000584737,UT/FD/HK0000478872",
                    help="comma-separated fund counter ids to snapshot (comma-separated; pass '' to skip)")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    daily_since = args.daily_since or (now - dt.timedelta(days=30)).strftime("%Y-%m-%d")
    manifest = {"pulled_at": now.isoformat(), "since": args.since, "counts": {}}
    print(f"[longbridge] snapshot -> {out}")

    save(out / "auth_status.json", run(["auth", "status"]))
    save(out / "check.json", run(["check"], check=False))
    save(out / "assets.json", run(["assets"]))
    positions = run(["positions"])
    save(out / "positions.json", positions)
    save(out / "portfolio.json", run(["portfolio"]))
    # money-market / mutual funds live in the fund account and are not in assets/portfolio
    save(out / "fund_positions.json", run(["fund", "positions"], check=False))
    for fid in [x for x in args.fund_ids.split(",") if x]:
        save(out / "fund_positions" / f"{fid.split('/')[-1]}.json", run(["fund", "position", fid], check=False))
    symbols = [p["symbol"] for p in (positions or []) if p.get("symbol")]
    if symbols:
        save(out / "quotes.json", run(["quote", *symbols], check=False))

    pa = run(["profit-analysis", "--start", f"{today[:4]}-01-01", "--end", today], check=False)
    save(out / "profit_analysis.json", pa)
    save(out / "profit_by_market.json", run(["profit-analysis", "by-market"], check=False))

    items = (((pa or {}).get("sublist") or {}).get("items")) or []
    detail_dir = out / "profit_detail"
    detail_dir.mkdir(parents=True, exist_ok=True)
    nd = 0
    for it in items:
        sym = it.get("symbol") or ""
        if not sym or it.get("type") != "stock":
            continue
        r = run(["profit-analysis", "detail", sym, "--start", f"{today[:4]}-01-01", "--end", today], check=False)
        save(detail_dir / f"{sym.replace('/', '_')}.json", r)
        nd += 1
    print(f"  profit detail: {nd} symbols")

    ex = run(["order", "executions", "--history", "--start", args.since, "--end", today], check=False)
    save(out / "executions.json", ex)
    manifest["counts"]["executions"] = len(ex) if isinstance(ex, list) else 0
    print(f"  executions: {manifest['counts']['executions']}")

    od = run(["order", "--history", "--start", args.since, "--end", today], check=False)
    save(out / "orders.json", od)
    manifest["counts"]["orders"] = len(od) if isinstance(od, list) else 0
    print(f"  orders: {manifest['counts']['orders']}")

    cf = run(["cash-flow", "--start", args.since, "--end", today], check=False)
    save(out / "cash_flow.json", cf)
    manifest["counts"]["cash_flow"] = len(cf) if isinstance(cf, list) else 0
    print(f"  cash flow: {manifest['counts']['cash_flow']}")

    dep = paginate(["deposits", "--start", args.since, "--end", today], "items", "--count", 20)
    save(out / "deposits.json", dep)
    wd = paginate(["withdrawals", "--start", args.since, "--end", today], "list", "--count", 50)
    save(out / "withdrawals.json", wd)
    manifest["counts"]["deposits"], manifest["counts"]["withdrawals"] = len(dep), len(wd)
    print(f"  deposits: {len(dep)}, withdrawals: {len(wd)}")

    cal = out / "calendar"
    save(cal / "trading_days_US.json", run(["trading", "days", "US"], check=False))
    save(cal / "trading_days_HK.json", run(["trading", "days", "HK"], check=False))
    save(cal / "closed_US.json", run(["finance-calendar", "closed", "--market", "US"], check=False))
    save(cal / "closed_HK.json", run(["finance-calendar", "closed", "--market", "HK"], check=False))

    nm = export_statements(out, out / "statements" / "monthly_list.json", "monthly")
    # daily statements: list only the recent window then export
    daily = run(["statement", "list", "--type", "daily", "--start-date", daily_since, "--limit", "100"])
    save(out / "statements" / "daily_list.json", daily)
    ndaily = 0
    for item in (daily if isinstance(daily, list) else []):
        date = item.get("date", "")
        dest = out / "statements" / "daily" / date
        if dest.exists() and any(dest.iterdir()):
            ndaily += 1
            continue
        dest.mkdir(parents=True, exist_ok=True)
        r = run(["statement", "export", "--file-key", item["file_key"], "--all", "--export-format", "csv", "-o", str(dest)], json_out=False, check=False)
        if isinstance(r, dict) and "_error" in r:
            print(f"  statement daily {date}: ERROR {r['_error'][:160]}")
        else:
            ndaily += 1
    manifest["counts"]["statements_monthly"], manifest["counts"]["statements_daily"] = nm, ndaily
    print(f"  statements: monthly {nm}, daily {ndaily}")

    save(out / "manifest.json", manifest)
    print(f"[longbridge] snapshot saved to {out}")


if __name__ == "__main__":
    main()
