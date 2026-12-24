#!/usr/bin/env python3
"""Build the positions JSON consumed by plan.py from a compute summary + live quotes.

Cost basis = summary ending_cost / ending_qty (so it matches the skill's own FIFO cost
basis; the summary's ending lots are attached when present).
Prices come from the CLI snapshot: Longbridge quotes.json (last) and Futu positions.json
(nominal_price).  The output matches assets/positions.example.json.

Only 证券 instruments are emitted: 基金/货币基金 trades are part of the summary's 财产转让
所得 but are cash-management units, not something the planner buys/sells.

Usage:
  python3 scripts/build_positions.py --summary work/2026/summary_fifo_2026.json \
      --snapshot data/2026-12-22 --out work/2026/positions_2026-12-22.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path



def load(p, default=None):
    return json.loads(Path(p).read_text()) if Path(p).exists() else default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=None)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--method", choices=["fifo"], default="fifo")
    ap.add_argument("--as-of", default=None)
    args = ap.parse_args()

    snap = Path(args.snapshot) if args.snapshot else sorted(Path("data").glob("20*"))[-1]
    summary = load(args.summary)
    as_of = args.as_of or snap.name

    # live prices
    prices = {}
    q = load(snap / "longbridge" / "quotes.json", []) or []
    for x in q:
        prices[("长桥", x["symbol"].split(".")[0])] = float(x["last"])
    fdir = snap / "futu"
    accounts = load(fdir / "accounts.json", []) or []
    acc = next((a["account_id"] for a in accounts if any(m in a.get("enable_market", []) for m in (1, 2))), None)
    if acc:
        for p in load(fdir / acc / "positions.json", []) or []:
            code = p["code"].split(".", 1)[1]
            prices[("富途", code)] = float(p["nominal_price"])

    out = []
    for inst in summary.get("instruments", []):
        if inst.get("category") != "证券":
            continue
        qty = float(inst.get("ending_qty", 0) or 0)
        if qty <= 0:
            continue
        broker = inst["broker"]
        code = inst["code"]
        key = (broker, code)
        if key not in prices:
            # try numeric HK normalisation
            alt = (broker, str(int(code.split(".")[0])) if code.split(".")[0].isdigit() else code)
            if alt in prices:
                key = alt
        if key not in prices:
            raise SystemExit(f"no live price for {broker} {code}")
        cost = float(inst.get("ending_cost", 0) or 0)
        pos = {
            "broker": broker,
            "market": inst["market"],
            "category": "证券",
            "code": code,
            "name": inst.get("name", ""),
            "currency": inst.get("currency", "USD"),
            "side": "long",
            "quantity": round(qty, 4),
            "cost_basis": round(cost / qty, 4),
            "current_price": prices[key],
        }
        if inst.get("ending_lots"):
            pos["lots"] = [
                {"date": l.get("date", ""), "quantity": float(l["quantity"]), "cost": float(l["unit_cost"])}
                for l in inst["ending_lots"]
            ]
        out.append(pos)

    doc = {"as_of": as_of, "method": args.method, "positions": out}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    print(f"wrote {len(out)} positions -> {args.out}")
    for p in out:
        mv = p["quantity"] * p["current_price"]
        print(f"  {p['broker']:3s} {p['market']} {p['code']:10s} qty={p['quantity']:<10g} cost={p['cost_basis']:<10g} px={p['current_price']:<10g} mv={mv:,.2f} unreal={mv - p['quantity']*p['cost_basis']:,.2f}")


if __name__ == "__main__":
    main()
