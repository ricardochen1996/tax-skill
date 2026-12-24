#!/usr/bin/env python3
"""Build canonical transactions + openings from a broker-CLI snapshot (no PDF/xlsx parsing).

This is the CLI counterpart of parse_longbridge.py / parse_futu.py: instead of parsing
monthly PDFs or the annual workbook it consumes the JSON/CSV snapshots produced by
``scripts/pull_longbridge.py`` and ``scripts/pull_futu.py``.

Snapshot layout (default: newest ``data/20*`` directory under the current directory):
  <snapshot>/futu/accounts.json
  <snapshot>/futu/<account_id>/deals_<MARKET>.json, orders_<MARKET>.json, order_fees.json,
      cash_logs.json, positions.json, funds_*.json, trading_days_*.json
  <snapshot>/longbridge/executions.json, orders.json, cash_flow.json, positions.json,
      portfolio.json, quotes.json, profit_analysis.json,
      statements/monthly/<YYYYMM>/*.csv, statements/daily/<YYYYMMDD>/*.csv

Outputs (default work/<year>/):
  transactions_富途_<year>.json
  transactions_长桥_<year>.json
  transactions_<year>.json      (merged)
  openings_<year>.json          (期初结转; prior-December statement / Futu deal book)
  build_notes.json              (conversion notes & assumptions)

Mapping rules (see references/data-schema.md §9):
  * Futu deals -> 买入/卖出, per-order fees (order_fees.json) allocated pro rata by notional;
    options use the 100x multiplier and keep their contract code as option_id.
  * Longbridge statement rows -> trades with fee = |clear_amount - trade_amount|; orders without
    a statement row (e.g. 2024-04..07, which exist only as encrypted PDFs) are rebuilt from
    executions.json and the cash-flow fee rows (allocated by US trading session).
  * Option exercises / expiries: the stock leg is marked 行权买入/行权卖出 and the option is
    closed at 0 on its expiry date (from the contract code YYMMDD).
  * IPO allotments (equity_holding_changes "IPO Allotted" + cash-flow allotted amount/handling fee)
    become 买入 at the allotment price with fees capitalised.
  * "Stock Card Reward" shares are zero-cost 买入 (gross 0).
  * Dividends / withholding / refunds / interest / ADR fees come from the cash-flow logs;
    money-market funds are category 基金 and are included by compute.py as 财产转让所得
    (基金份额赎回差价); pass --exclude-funds to drop them.
  * Opening lots for year N come from year N-1's December statement. For a chained FIFO
    run (N-1 FIFO -> make_openings.py -> openings_N.json) use make_openings.py output instead,
    see README "CLI workflow".

Usage:
  python3 scripts/parse_cli.py --snapshot data/2026-12-22 --year 2026 --out work/2026
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
HKT = ZoneInfo("Asia/Hong_Kong")
OPT_CODE_RE = re.compile(r"^([A-Z]+)(\d{6})([CP])(\d+)$")


def load(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def f(x) -> float:
    try:
        return float(str(x).replace(",", ""))
    except Exception:
        return 0.0


def r2(x: float) -> float:
    return round(x + 0.0, 2)


def r4(x: float) -> float:
    return round(x + 0.0, 4)


def norm_hk(code: str) -> str:
    code = code.strip()
    if code.endswith(".HK"):
        code = code[:-3]
    if code.isdigit():
        return f"{int(code):05d}.HK"
    return code


def norm_lb_code(code: str, market: str) -> str:
    return norm_hk(code) if market == "HK" else code.strip().upper()



_US_HOLIDAYS = {
    (2024, 1, 1), (2024, 1, 15), (2024, 2, 19), (2024, 3, 29), (2024, 5, 27), (2024, 6, 19), (2024, 7, 4),
    (2024, 9, 2), (2024, 11, 28), (2024, 12, 25),
    (2025, 1, 1), (2025, 1, 20), (2025, 2, 17), (2025, 4, 18), (2025, 5, 26), (2025, 6, 19), (2025, 7, 4),
    (2025, 9, 1), (2025, 11, 27), (2025, 12, 25),
    (2026, 1, 1), (2026, 1, 19), (2026, 2, 16), (2026, 4, 3), (2026, 5, 25), (2026, 6, 19), (2026, 7, 3),
    (2026, 9, 7), (2026, 11, 26), (2026, 12, 25),
}


def _us_session(d: dt.date) -> dt.date:
    """US trading session a timestamp belongs to (after-hours >=16:00 ET rolls to the next session)."""
    while d.weekday() >= 5 or (d.year, d.month, d.day) in _US_HOLIDAYS:
        d += dt.timedelta(days=1)
    return d


def _prev_us_session(d: dt.date) -> dt.date:
    d -= dt.timedelta(days=1)
    while d.weekday() >= 5 or (d.year, d.month, d.day) in _US_HOLIDAYS:
        d -= dt.timedelta(days=1)
    return d

def rec(date, broker, market, category, code, name, typ, currency, qty=0.0, price=0.0,
        gross=0.0, fee=0.0, tax=0.0, remark="", source_id="", option_id=None, seq=0):
    r = {
        "date": date, "broker": broker, "market": market, "category": category, "code": code,
        "name": name, "type": typ, "currency": currency, "quantity": r4(qty), "price": r4(price),
        "gross": r2(gross), "fee": r2(fee), "tax": r2(tax), "remark": remark,
        "source_id": source_id, "seq": seq,
    }
    if option_id:
        r["option_id"] = option_id
    return r


# --------------------------------------------------------------------------- #
# Futu
# --------------------------------------------------------------------------- #
def futu_records(snap: Path, year: int):
    fdir = snap / "futu"
    accounts = load(fdir / "accounts.json", []) or []
    acc = next((a["account_id"] for a in accounts if any(m in a.get("enable_market", []) for m in (1, 2))), None)
    if not acc:
        return [], []
    adir = fdir / acc
    orders = (load(adir / "orders_US.json", []) or []) + (load(adir / "orders_HK.json", []) or [])
    otype = {o["order_id"]: o for o in orders}
    fees = load(adir / "order_fees.json", {}) or {}
    deals = (load(adir / "deals_US.json", []) or []) + (load(adir / "deals_HK.json", []) or [])

    by_order = defaultdict(list)
    for d in deals:
        by_order[d["order_id"]].append(d)

    out = []
    for oid, ds in by_order.items():
        o = otype.get(oid, {})
        stype = (o.get("security_type") or "STOCK").upper()
        is_opt = stype == "OPTION"
        mult = 100.0 if is_opt else 1.0
        fee_total = f(fees.get(oid, {}).get("total_fee")) if isinstance(fees.get(oid), dict) else 0.0
        notional = sum(f(d["price"]) * f(d["qty"]) * mult for d in ds)
        for d in ds:
            px, qty = f(d["price"]), f(d["qty"])
            n = px * qty * mult
            fee = fee_total * (n / notional) if notional else 0.0
            ts = d["time"] / 1e6
            market = "US" if d["symbol"].startswith("US.") else "HK"
            tz = ET if market == "US" else HKT
            date = dt.datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")
            if int(date[:4]) != year:
                continue
            raw = d["symbol"].split(".", 1)[1]
            code = raw if market == "US" else norm_hk(raw)
            side = d["side"].upper()
            typ = "买入" if side == "BUY" else "卖出"
            sign = 1 if typ == "买入" else -1
            out.append(dict(
                _ts=ts,
                rec=rec(date, "富途", "美国" if market == "US" else "香港", "期权" if is_opt else "证券",
                        code, d.get("stock_name", ""), typ, "USD" if market == "US" else "HKD",
                        qty=sign * qty, price=px, gross=-sign * n, fee=-fee, tax=0.0,
                        remark="期权" if is_opt else "", source_id=d["deal_id"],
                        option_id=raw if is_opt else None),
            ))

    # cash items: dividends, withholding, refund, interest
    logs = load(adir / "cash_logs.json", []) or []
    for x in logs:
        try:
            dtime = dt.datetime.strptime(x["created_time"], "%m/%d/%Y %H:%M:%S")
        except Exception:
            continue
        if dtime.year != year:
            continue
        date = dtime.strftime("%Y-%m-%d")
        ccy = "HKD" if "HKD" in x.get("balance", "") else "USD"
        market = "香港" if ccy == "HKD" else "美国"
        sym = (x.get("symbol") or "").strip()
        code = sym.upper() if sym else ""
        name = x.get("stock_name", "")
        amt = f(x["cash_change"])
        nm = x["transaction_name"]
        ts = dtime.replace(tzinfo=HKT).timestamp()
        if "Dividend" in nm:
            out.append(dict(_ts=ts, rec=rec(date, "富途", market, "证券", code, name, "股息", ccy,
                                            gross=amt, remark="现金分红", source_id=f"futu-cash-{date}-{nm}")))
        elif "Withholding" in nm or "Tax" in nm:
            if amt < 0:
                out.append(dict(_ts=ts, rec=rec(date, "富途", market, "证券", code, name, "股息", ccy,
                                                tax=amt, remark="分红预扣税", source_id=f"futu-cash-{date}-{nm}")))
            elif amt > 0:
                out.append(dict(_ts=ts, rec=rec(date, "富途", market, "证券", code, name, "股息", ccy,
                                                tax=amt, remark="预扣税退还", source_id=f"futu-cash-{date}-{nm}")))
        elif "Interest" in nm:
            out.append(dict(_ts=ts, rec=rec(date, "富途", market, "证券", code, name, "利息", ccy,
                                            gross=amt, remark=nm, source_id=f"futu-cash-{date}-{nm}")))

    out.sort(key=lambda x: x["_ts"])
    for i, x in enumerate(out):
        x["rec"]["seq"] = i
    return [x["rec"] for x in out], []


# --------------------------------------------------------------------------- #
# Longbridge
# --------------------------------------------------------------------------- #
def lb_statement_rows(ldir: Path, year: int):
    stmt = ldir / "statements"
    rows = []
    seen = set()

    def add(path: Path, src: str, kind: str):
        if not path.exists():
            return
        for r in csv.DictReader(open(path)):
            td = r.get("trade_date", "")
            if not (td.startswith(f"{year}.") or td.startswith(f"{year}-")):
                continue
            key = (r.get("contract_no"), r.get("code"), r.get("direction"))
            if key in seen:
                continue
            seen.add(key)
            r["_src"] = src
            r["_kind"] = kind
            rows.append(r)

    for m in sorted(p.name for p in (stmt / "monthly").glob("*") if p.is_dir()):
        if not m.startswith(str(year)):
            continue
        add(stmt / "monthly" / m / "stock_trades.csv", f"monthly/{m}", "STOCK")
        add(stmt / "monthly" / m / "option_trades.csv", f"monthly/{m}", "OPTION")
    for ddir in sorted(p for p in (stmt / "daily").glob("*") if p.is_dir()):
        if not ddir.name.startswith(str(year)):
            continue
        add(ddir / "stock_trades.csv", f"daily/{ddir.name}", "STOCK")
        add(ddir / "option_trades.csv", f"daily/{ddir.name}", "OPTION")
    return rows


def lb_records(snap: Path, year: int):
    ldir = snap / "longbridge"
    notes = []
    execs = load(ldir / "executions.json", []) or []
    cf = load(ldir / "cash_flow.json", []) or []
    stmt_rows = lb_statement_rows(ldir, year)

    # --- order aggregates from executions (for timestamps / ordering) ---
    orders = defaultdict(list)
    for x in execs:
        orders[x["order_id"]].append(x)
    order_agg = []
    for oid, fills in orders.items():
        x0 = fills[0]
        sym = x0["symbol"]
        raw, mkt = sym.rsplit(".", 1)
        mkt = mkt.upper()
        tz = ET if mkt == "US" else HKT
        ts = dt.datetime.fromisoformat(x0["trade_done_at"].replace("Z", "+00:00")).timestamp()
        date = dt.datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")
        if not date.startswith(str(year)):
            continue
        is_opt = bool(OPT_CODE_RE.match(raw))
        mult = 100.0 if is_opt else 1.0
        qty = sum(f(x["quantity"]) for x in fills)
        amt = sum(f(x["quantity"]) * f(x["price"]) for x in fills) * mult
        et_dt = dt.datetime.fromtimestamp(ts, ET) if mkt == "US" else None
        if et_dt is not None:
            sess = _us_session(et_dt.date() + (dt.timedelta(days=1) if et_dt.time() >= dt.time(16, 0) else dt.timedelta(0)))
        else:
            sess = dt.datetime.fromtimestamp(ts, HKT).date()
        order_agg.append(dict(oid=oid, date=date, ts=ts, raw=raw, mkt=mkt, side=x0["side"].upper(),
                              qty=qty, amt=amt, is_opt=is_opt, price=amt / (qty * mult) if qty else 0.0,
                              session=sess))

    # --- match statement rows to execution orders ---
    used_orders = set()
    matched = []  # (order, stmt row)
    unmatched_rows = []
    for r in stmt_rows:
        code = r["code"].strip()
        mkt = r.get("market", "US")
        side = "BUY" if r["direction"].upper() == "BUY" else "SELL"
        qty = f(r["trade_quantity"])
        amt = f(r["trade_amount"])
        d = r["trade_date"].replace(".", "-")
        kind = r["_kind"]
        best = None
        cands = []
        for o in order_agg:
            if o["oid"] in used_orders:
                continue
            if o["raw"] != code or o["side"] != side:
                continue
            if abs(o["qty"] - qty) > 1e-6:
                continue
            if abs(o["amt"] - amt) > max(0.02, abs(amt) * 0.002):
                continue
            dd = abs((dt.date.fromisoformat(o["date"]) - dt.date.fromisoformat(d)).days)
            if dd > 4:
                continue
            cands.append((dd, abs(o["amt"] - amt), o))
        if cands:
            cands.sort(key=lambda t: (t[0], t[1]))
            best = cands[0][2]
            used_orders.add(best["oid"])
            matched.append((best, r))
        else:
            unmatched_rows.append(r)

    out = []

    def stmt_fee(r):
        return -abs(abs(f(r["clear_amount"])) - f(r["trade_amount"]))

    # matched records (use statement trade date; execution ts only for ordering)
    for o, r in matched:
        code_raw = r["code"].strip()
        mkt = r.get("market", "US")
        is_opt = r["_kind"] == "OPTION"
        ccy = r.get("currency") or ("HKD" if mkt == "HK" else "USD")
        market_cn = "香港" if mkt == "HK" else "美国"
        date = r["trade_date"].replace(".", "-")
        side = r["direction"].upper()
        qty = f(r["trade_quantity"])
        amt = f(r["trade_amount"])
        fee = stmt_fee(r)
        if is_opt:
            code = code_raw
            m = OPT_CODE_RE.match(code_raw)
            desc = f"{m.group(2)[2:]} {int(m.group(4)) / 1000:g} {'Call' if m.group(3) == 'C' else 'Put'}" if m else code_raw
            name = r.get("name") or code
            option_id = desc
            category = "期权"
            typ = "买入" if side == "BUY" else "卖出"
            sign = 1 if typ == "买入" else -1
            out.append(dict(_ts=o["ts"], rec=rec(date, "长桥", market_cn, category, code, name, typ, ccy,
                                                   qty=sign * qty, price=f(r["trade_price"]), gross=-sign * amt,
                                                   fee=fee, remark="期权", source_id=r.get("contract_no", ""),
                                                   option_id=option_id)))
            continue
        code = norm_lb_code(code_raw, mkt)
        name = r.get("name", "")
        typ = "买入" if side == "BUY" else "卖出"
        sign = 1 if typ == "买入" else -1
        out.append(dict(_ts=o["ts"], rec=rec(date, "长桥", market_cn, "证券", code, name, typ, ccy,
                                               qty=sign * qty, price=f(r["trade_price"]), gross=-sign * amt,
                                               fee=fee, remark="", source_id=r.get("contract_no", ""))))

    for r in unmatched_rows:
        notes.append(f"statement row without matching execution: {r['trade_date']} {r['direction']} {r['code']} {r['trade_quantity']}")

    # --- orders without a statement row: 2024-04..07 (statements only as encrypted PDFs) and late trades ---
    matched_oids = {o["oid"] for o, _ in matched}
    late = [o for o in order_agg if o["oid"] not in matched_oids]
    # fee rows from cash flow (option fees carry the contract in the description: "OP/US/<CODE>")
    fee_rows = []
    for x in cf:
        if not x["time"].startswith(str(year)):
            continue
        nm = x["flow_name"]
        if nm in ("Option Purchase Fee", "Option Sell Fee"):
            desc = (x.get("description") or "").strip()
            code = desc.split("/")[-1] if "/" in desc else ""
            if not code:
                code = (x.get("symbol") or "").split("/")[-1]
        elif nm in ("Stock Trade Fee", "Stock Sell Commission"):
            code = (x.get("symbol") or "").split(".")[0]
        else:
            continue
        if code:
            fee_rows.append((x["time"], code, -f(x["balance"])))
    late_fee = defaultdict(float)
    unalloc = 0.0
    late_codes = {o["raw"] for o in late}
    for fts_str, fcode, famt in fee_rows:
        if fcode not in late_codes:
            continue  # fee already reflected in a statement row's clear_amount
        fts = dt.datetime.fromisoformat(fts_str.replace("Z", "+00:00")).timestamp()
        ft_et = dt.datetime.fromtimestamp(fts, ET)
        # fees are posted pre-market the next session (05:30-06:40 ET); they belong to the previous session
        fsess = _prev_us_session(ft_et.date()) if ft_et.time() < dt.time(9, 30) else ft_et.date()
        cands = [o for o in late if o["raw"] == fcode and o["session"] == fsess]
        if not cands:
            # statement-covered fee (already in clear_amount) -> ignore; flag only if a late order is nearby
            if any(o["raw"] == fcode and 0 <= (fts - o["ts"]) / 86400 <= 12 for o in late):
                unalloc += famt
            continue
        tot = sum(abs(o["amt"]) for o in cands) or 1.0
        for o in cands:
            late_fee[o["oid"]] += famt * abs(o["amt"]) / tot
    if unalloc > 1e-6:
        notes.append(f"{year}: {unalloc:.2f} of fee rows could not be matched to an execution order (ignored)")
    for o in late:
        date = o["date"]
        is_opt = o["is_opt"]
        raw = o["raw"]
        code = raw if is_opt else norm_lb_code(raw, o["mkt"])
        market_cn = "香港" if o["mkt"] == "HK" else "美国"
        ccy = "HKD" if o["mkt"] == "HK" else "USD"
        typ = "买入" if o["side"] == "BUY" else "卖出"
        sign = 1 if typ == "买入" else -1
        gross = round(o["amt"], 2)
        fee = late_fee.get(o["oid"], 0.0)
        option_id = None
        if is_opt:
            m = OPT_CODE_RE.match(raw)
            option_id = f"{m.group(2)[2:]} {int(m.group(4)) / 1000:g} {'Call' if m.group(3) == 'C' else 'Put'}" if m else raw
        out.append(dict(_ts=o["ts"], rec=rec(date, "长桥", market_cn, "期权" if is_opt else "证券", code, "", typ, ccy,
                                               qty=sign * o["qty"], price=o["price"], gross=-sign * gross,
                                               fee=-fee, remark="executions（无对账单月份）", source_id=o["oid"],
                                               option_id=option_id)))

    # --- Stock Card Reward (送股) from equity_holding_changes ---
    for m in sorted(p.name for p in (ldir / "statements" / "monthly").glob("*") if p.is_dir()):
        if not m.startswith(str(year)):
            continue
        fpath = ldir / "statements" / "monthly" / m / "equity_holding_changes.csv"
        if not fpath.exists():
            continue
        for r in csv.DictReader(open(fpath)):
            if r.get("type") != "Stock Card Reward":
                continue
            qty = f(r["quantity"])
            if qty == 0:
                continue
            code_raw = r["code"].strip()
            mkt = "HK" if code_raw.isdigit() else "US"
            code = norm_lb_code(code_raw, mkt)
            date = r["date"].replace(".", "-")
            ts = dt.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=HKT).timestamp()
            # zero-cost acquisition; recorded as 买入(gross=0) so the FIFO engine carries the lot
            out.append(dict(_ts=ts, rec=rec(date, "长桥", "香港" if mkt == "HK" else "美国", "证券", code,
                                              r.get("name", ""), "买入", "HKD" if mkt == "HK" else "USD",
                                              qty=qty, price=0.0, gross=0.0, fee=0.0, tax=0.0,
                                              remark="Stock Card Reward（零成本）", source_id=f"reward-{date}-{code}")))

    # --- IPO allotments (equity_holding_changes "IPO Allotted" + cash flow allotted amount / handling fee) ---
    allotted = {}
    for x in cf:
        if not x["time"].startswith(str(year)):
            continue
        if x["flow_name"] == "IPO Allotted Amount(Dr)":
            desc = (x.get("description") or "")
            m = re.search(r"IPO\s+(\d{4,5})\.HK Allotted Amount \(([\d.]+) Shares @HKD ([\d,.]+)\)", desc)
            if m:
                allotted[m.group(1)] = dict(amount=-f(x["balance"]), shares=f(m.group(2)), consideration=f(m.group(3)))
        elif x["flow_name"] == "IPO Handling Fee":
            desc = (x.get("description") or "")
            m = re.search(r"IPO\s+(\d{4,5})\.HK", desc)
            if m:
                allotted.setdefault(m.group(1), {}).setdefault("handling", 0.0)
                allotted[m.group(1)]["handling"] = allotted[m.group(1)].get("handling", 0.0) + (-f(x["balance"]))
    for m in sorted(p.name for p in (ldir / "statements" / "monthly").glob("*") if p.is_dir()):
        if not m.startswith(str(year)):
            continue
        fpath = ldir / "statements" / "monthly" / m / "equity_holding_changes.csv"
        if not fpath.exists():
            continue
        for r in csv.DictReader(open(fpath)):
            if r.get("type") != "IPO Allotted":
                continue
            code_raw = r["code"].strip()
            info = allotted.get(code_raw)
            if not info or "amount" not in info:
                notes.append(f"IPO Allotted {code_raw} without matching cash-flow amount")
                continue
            qty = f(r["quantity"])
            consideration = info["consideration"]
            total_cost = info["amount"] + info.get("handling", 0.0)
            date = r["date"].replace(".", "-")
            ts = dt.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=HKT).timestamp()
            out.append(dict(_ts=ts, rec=rec(date, "长桥", "香港", "证券", norm_hk(code_raw), r.get("name", ""), "买入", "HKD",
                                              qty=qty, price=consideration / qty, gross=-consideration,
                                              fee=-(total_cost - consideration), remark="IPO中签",
                                              source_id=f"ipo-{code_raw}")))

    # --- cash items: dividends, withholding, interest/ADR fees ---
    for x in cf:
        if not x["time"].startswith(str(year)):
            continue
        nm = x["flow_name"]
        desc = (x.get("description") or "").replace("\n", " ").strip()
        amt = f(x["balance"])
        ccy = x["currency"]
        date = x["time"][:10]
        ts = dt.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=HKT).timestamp()
        market = "香港" if ccy == "HKD" else "美国"
        if nm == "Cash Dividend":
            m = re.search(r"([A-Z]{1,6})\.US\b", desc) or re.search(r"#(\d{4,5})\.HK", desc)
            if m:
                code = norm_lb_code(m.group(1), "US") if m.group(0).endswith(".US") else norm_hk(m.group(1))
            elif "WB(" in desc:
                code = "WB"
            else:
                code = ""
            remark = "股息替代款" if "Payment in Lieu" in desc else "现金分红"
            out.append(dict(_ts=ts, rec=rec(date, "长桥", market, "证券", code, desc[:60], "股息", ccy,
                                              gross=amt, remark=remark, source_id=f"lb-div-{date}-{code}")))
        elif "Withholding" in desc and "Dividend" in desc:
            m = re.search(r"([A-Z]{1,6})\.US\b", desc)
            code = m.group(1) if m else ""
            out.append(dict(_ts=ts, rec=rec(date, "长桥", "美国", "证券", code, desc[:60], "股息", ccy,
                                              gross=0.0, tax=amt, remark="分红预扣税", source_id=f"lb-wht-{date}-{code}")))
        elif nm == "ADR Fee":
            m = re.search(r"ADR Fee\s+([A-Z]{1,6})\b", desc)
            code = m.group(1) if m else ""
            out.append(dict(_ts=ts, rec=rec(date, "长桥", "美国", "证券", code, desc[:60], "利息", ccy,
                                              gross=amt, remark="ADR费", source_id=f"lb-adr-{date}")))
        elif nm in ("Debit Interest", "IPO Financing Interest"):
            out.append(dict(_ts=ts, rec=rec(date, "长桥", market, "证券", "", desc[:60], "利息", ccy,
                                              gross=amt, remark="融资利息", source_id=f"lb-int-{date}-{nm}")))
        elif nm == "Short Selling Interest":
            code = (x.get("symbol") or "").split(".")[0]
            out.append(dict(_ts=ts, rec=rec(date, "长桥", market, "证券", code, desc[:60], "利息", ccy,
                                              gross=amt, remark="融券利息", source_id=f"lb-sint-{date}-{code}")))
        elif nm == "Credit Corporate Action Funds" and "Reversal" in desc and "Withholding" in desc:
            m = re.search(r"Reversal\s+([A-Z0-9.]{1,10})\s+Withholding", desc)
            code = m.group(1) if m else ""
            out.append(dict(_ts=ts, rec=rec(date, "长桥", "美国", "证券", code, desc[:60], "股息", ccy,
                                              gross=0.0, tax=amt, remark="预扣税退还", source_id=f"lb-whtrev-{date}-{code}")))
        # Promotion credits (coupons), Scrip/Handling fees are intentionally not mapped,
        # matching the skill's Longbridge parser.

    # --- money-market funds (category 基金; included by compute.py as 财产转让所得; --exclude-funds to drop) ---
    fund_rows = []
    for m in sorted(p.name for p in (ldir / "statements" / "monthly").glob("*") if p.is_dir()):
        if not m.startswith(str(year)):
            continue
        fpath = ldir / "statements" / "monthly" / m / "fund_trades.csv"
        if fpath.exists():
            for r in csv.DictReader(open(fpath)):
                od = r.get("order_date", "")
                if od.startswith(f"{year}."):
                    fund_rows.append(r)
    for ddir in sorted(p for p in (ldir / "statements" / "daily").glob("*") if p.is_dir()):
        if not ddir.name.startswith(f"{year}12"):
            continue
        fpath = ddir / "fund_trades.csv"
        if fpath.exists():
            for r in csv.DictReader(open(fpath)):
                od = r.get("order_date", "")
                if od.startswith(f"{year}.") and od >= f"{year}.11.28":
                    fund_rows.append(r)
    seen_f = set()
    for r in fund_rows:
        key = (r.get("contract_no"), r.get("code"), r.get("direction"), r.get("order_date"))
        if key in seen_f:
            continue
        seen_f.add(key)
        code = r["code"].strip()
        ccy = "HKD" if code == "HK0000478872" else "USD"
        market_cn = "香港" if ccy == "HKD" else "美国"
        date = r["order_date"].replace(".", "-")
        amt = f(r["trade_amount"])
        qty = f(r["trade_quantity"])
        ts = dt.datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=HKT).timestamp()
        if r["direction"] == "1":
            out.append(dict(_ts=ts, rec=rec(date, "长桥", market_cn, "基金", code, r.get("name", ""), "买入", ccy,
                                              qty=qty, price=f(r.get("price")), gross=-abs(amt), fee=0.0,
                                              remark="货币基金申购", source_id=r.get("contract_no", ""))))
        elif r["direction"] == "2":
            out.append(dict(_ts=ts, rec=rec(date, "长桥", market_cn, "基金", code, r.get("name", ""), "卖出", ccy,
                                              qty=-qty, price=f(r.get("price")), gross=abs(amt), fee=0.0,
                                              remark="货币基金赎回", source_id=r.get("contract_no", ""))))

    # --- close options that were exercised / expired (net option position != 0 and expiry within the year) ---
    opt_net = defaultdict(float)
    for x in out:
        r = x["rec"]
        if r["category"] == "期权":
            opt_net[r["code"]] += r["quantity"]
    for code, net in opt_net.items():
        if abs(net) <= 1e-9:
            continue
        m = OPT_CODE_RE.match(code)
        if not m:
            notes.append(f"option {code} with net {net:g} could not be parsed for expiry")
            continue
        und, ymd, cp, strike_raw = m.group(1), m.group(2), m.group(3), m.group(4)
        expiry = f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:6]}"
        if expiry[:4] != str(year):
            notes.append(f"option {code} net {net:g} expires {expiry} (next year) - left open")
            continue
        strike = int(strike_raw) / 1000.0
        desc = f"{ymd[2:]} {strike:g} {'Call' if cp == 'C' else 'Put'}"
        close_ts = dt.datetime.strptime(expiry, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=HKT).timestamp()
        ccy = "USD"
        # mark the stock leg of the exercise (100 shares per contract at the strike, within a few days of expiry)
        exp_d = dt.date.fromisoformat(expiry)
        leg = None
        for x in out:
            r = x["rec"]
            if r["category"] != "证券" or r["code"] != und:
                continue
            if r["type"] not in ("买入", "卖出"):
                continue
            if abs(abs(r["quantity"]) - 100 * abs(net)) > 1e-6:
                continue
            if abs(abs(r["price"]) - strike) > 0.005:
                continue
            dd = (dt.date.fromisoformat(r["date"]) - exp_d).days
            if -2 <= dd <= 5:
                leg = r
                break
        if leg is not None:
            leg["type"] = "行权买入" if leg["type"] == "买入" else "行权卖出"
            leg["remark"] = "期权行权"
        else:
            notes.append(f"option {code} net {net:g} closed at expiry {expiry} without a matching stock leg (expired worthless?)")
        close_qty = -net
        close_type = "卖出" if close_qty < 0 else "买入"
        out.append(dict(_ts=close_ts, rec=rec(expiry, "长桥", "美国", "期权", code, f"{und} {desc}", close_type, ccy,
                                               qty=close_qty, price=0.0, gross=0.0, fee=0.0,
                                               remark="期权行权/到期", source_id=f"close-{code}", option_id=desc)))

    out.sort(key=lambda x: (x["rec"]["date"], x["_ts"], x["rec"]["type"]))
    for i, x in enumerate(out):
        x["rec"]["seq"] = i
    return [x["rec"] for x in out], notes


# --------------------------------------------------------------------------- #
# Openings
# --------------------------------------------------------------------------- #
def openings(snap: Path, year: int):
    """期初结转 for `year` (position at the end of year-1)."""
    out = []
    ldir = snap / "longbridge"
    months = sorted(p.name for p in (ldir / "statements" / "monthly").glob("*") if p.is_dir())
    prev = [m for m in months if m < f"{year}01"]
    notes = []
    if prev:
        pm = prev[-1]
        hold = ldir / "statements" / "monthly" / pm / "equity_holdings.csv"
        trades = ldir / "statements" / "monthly" / pm / "stock_trades.csv"
        # fees paid on the buys of the prior December (only added when the whole lot was bought that month)
        fee_by_code = defaultdict(float)
        qty_by_code = defaultdict(float)
        if trades.exists():
            for r in csv.DictReader(open(trades)):
                if r["direction"].upper() == "BUY":
                    c = r["code"].strip()
                    fee_by_code[c] += abs(abs(f(r["clear_amount"])) - f(r["trade_amount"]))
                    qty_by_code[c] += f(r["trade_quantity"])
        if hold.exists():
            for r in csv.DictReader(open(hold)):
                if r.get("equity_type") != "ST":
                    continue
                qty = f(r["ledger_quantity"])
                if qty <= 0:
                    continue
                code_raw = r["code"].strip()
                mkt = "HK" if code_raw.isdigit() else "US"
                code = norm_lb_code(code_raw, mkt)
                ccy = "HKD" if mkt == "HK" else "USD"
                cost = qty * f(r["cost_price"])
                fee = 0.0
                if abs(qty_by_code.get(code_raw, 0) - qty) < 1e-6 and qty_by_code.get(code_raw, 0) > 0:
                    fee = fee_by_code.get(code_raw, 0.0)
                elif fee_by_code.get(code_raw, 0.0) > 0:
                    notes.append(f"{code}: 期初 lot 非当月全部买入，未加计 {pm} 买入费用（仅用对账单成本价）")
                cost += fee
                out.append(rec(f"{year}-01-01", "长桥", "香港" if mkt == "HK" else "美国", "证券", code,
                               r.get("name", ""), "期初结转", ccy, qty=qty, price=cost / qty, gross=-cost,
                               fee=0.0, tax=0.0, remark=f"{pm} 期末结转（含当月买入费用）" if fee else f"{pm} 期末结转",
                               source_id=f"open-{code}", seq=len(out)))
        # money-market fund opening (category 基金)
        if hold.exists():
            for r in csv.DictReader(open(hold)):
                if r.get("equity_type") != "MMF":
                    continue
                qty = f(r["ledger_quantity"])
                if qty <= 0:
                    continue
                code = r["code"].strip()
                ccy = r.get("currency") or ("HKD" if code == "HK0000478872" else "USD")
                cost = qty * f(r["cost_price"])
                out.append(rec(f"{year}-01-01", "长桥", "香港" if ccy == "HKD" else "美国", "基金", code,
                               r.get("name", ""), "期初结转", ccy, qty=qty, price=cost / qty, gross=-cost,
                               fee=0.0, tax=0.0, remark=f"{pm} 期末结转", source_id=f"open-{code}", seq=len(out)))
    # Futu: rebuild the prior-year end inventory from the full deal history (account opened 2025-08)
    fdir = snap / "futu"
    accounts = load(fdir / "accounts.json", []) or []
    acc = next((a["account_id"] for a in accounts if any(m in a.get("enable_market", []) for m in (1, 2))), None)
    if acc:
        adir = fdir / acc
        orders = (load(adir / "orders_US.json", []) or []) + (load(adir / "orders_HK.json", []) or [])
        otype = {o["order_id"]: o for o in orders}
        fees = load(adir / "order_fees.json", {}) or {}
        deals = (load(adir / "deals_US.json", []) or []) + (load(adir / "deals_HK.json", []) or [])
        by_order = defaultdict(list)
        for d in deals:
            by_order[d["order_id"]].append(d)
        book = defaultdict(lambda: [0.0, 0.0])  # symbol -> [qty, cost]
        meta = {}
        for oid, ds in by_order.items():
            o = otype.get(oid, {})
            is_opt = (o.get("security_type") or "").upper() == "OPTION"
            mult = 100.0 if is_opt else 1.0
            fee_total = f(fees.get(oid, {}).get("total_fee")) if isinstance(fees.get(oid), dict) else 0.0
            notional = sum(f(d["price"]) * f(d["qty"]) * mult for d in ds)
            for d in ds:
                ts = d["time"] / 1e6
                market = "US" if d["symbol"].startswith("US.") else "HK"
                date = dt.datetime.fromtimestamp(ts, ET if market == "US" else HKT).strftime("%Y-%m-%d")
                if int(date[:4]) >= year:
                    continue
                px, qty = f(d["price"]), f(d["qty"])
                n = px * qty * mult
                fee = fee_total * (n / notional) if notional else 0.0
                raw = d["symbol"].split(".", 1)[1]
                key = (market, raw, is_opt)
                meta[key] = (d.get("stock_name", ""), date)
                st = book[key]
                if d["side"].upper() == "BUY":
                    st[0] += qty
                    st[1] += n + fee
                else:
                    avg = st[1] / st[0] if st[0] else 0.0
                    st[1] -= avg * qty
                    st[0] -= qty
                    if abs(st[0]) < 1e-9:
                        st[0], st[1] = 0.0, 0.0
        for (market, raw, is_opt), (qty, cost) in book.items():
            if qty <= 1e-9:
                continue
            name, _ = meta[(market, raw, is_opt)]
            code = raw if market == "US" else norm_hk(raw)
            out.append(rec(f"{year}-01-01", "富途", "美国" if market == "US" else "香港",
                           "期权" if is_opt else "证券", code, name, "期初结转",
                           "USD" if market == "US" else "HKD", qty=qty, price=cost / qty, gross=-cost,
                           fee=0.0, tax=0.0, remark="上年末结转（按成交重建）",
                           source_id=f"open-futu-{code}", option_id=raw if is_opt else None, seq=len(out)))
    return out, notes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default=None)
    ap.add_argument("--year", type=int, default=dt.datetime.now(HKT).year)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    snap = Path(args.snapshot) if args.snapshot else sorted(Path("data").glob("20*"))[-1]
    year = args.year
    outdir = Path(args.out) if args.out else Path("work") / str(year)
    outdir.mkdir(parents=True, exist_ok=True)

    fu, fu_notes = futu_records(snap, year)
    lb, lb_notes = lb_records(snap, year)
    op, op_notes = openings(snap, year)

    (outdir / f"transactions_富途_{year}.json").write_text(json.dumps(fu, ensure_ascii=False, indent=1))
    (outdir / f"transactions_长桥_{year}.json").write_text(json.dumps(lb, ensure_ascii=False, indent=1))
    (outdir / f"transactions_{year}.json").write_text(json.dumps(fu + lb, ensure_ascii=False, indent=1))
    (outdir / f"openings_{year}.json").write_text(json.dumps(op, ensure_ascii=False, indent=1))
    notes = {"snapshot": str(snap), "year": year, "futu_records": len(fu), "longbridge_records": len(lb),
             "openings": len(op), "notes": fu_notes + lb_notes + op_notes}
    (outdir / "build_notes.json").write_text(json.dumps(notes, ensure_ascii=False, indent=1))
    print(f"wrote {len(fu)} futu + {len(lb)} longbridge records, {len(op)} opening records -> {outdir}")
    for n in notes["notes"]:
        print("  note:", n)


if __name__ == "__main__":
    main()
