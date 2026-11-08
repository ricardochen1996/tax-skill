#!/usr/bin/env python3
"""Cost-basis and China individual income tax engine.

Methods
-------
weighted : annual weighted-average cost (the method used by the original
           Excel template).  Suitable for long-only accounts.
fifo     : true lot-by-lot FIFO.  Handles long and short positions, options
           and partial closes.  Recommended for active accounts.

The engine works entirely in original currency and only converts to RMB for
the tax chain.  All money is Decimal internally.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict, deque
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

D = Decimal
EPS = D("0.0000001")
MARKETS = ("美国", "香港")
MARKET_CURRENCY = {"美国": "USD", "香港": "HKD"}


@dataclass
class Lot:
    date: str
    qty: Decimal
    unit_cost: Decimal


@dataclass
class ShortLot:
    date: str
    qty: Decimal
    unit_proceeds: Decimal


@dataclass
class InstrumentResult:
    market: str
    broker: str
    code: str
    name: str
    category: str
    instrument: str
    currency: str
    opening_qty: Decimal = D("0")
    opening_cost: Decimal = D("0")
    buy_qty: Decimal = D("0")
    buy_cost: Decimal = D("0")
    bonus_qty: Decimal = D("0")
    sell_qty: Decimal = D("0")
    sell_proceeds: Decimal = D("0")
    sell_fees: Decimal = D("0")
    realized_cost: Decimal = D("0")
    realized_pnl: Decimal = D("0")
    ending_qty: Decimal = D("0")
    ending_cost: Decimal = D("0")
    ending_short_qty: Decimal = D("0")
    ending_short_proceeds: Decimal = D("0")
    dividends: Decimal = D("0")
    withheld: Decimal = D("0")
    refund: Decimal = D("0")
    interest: Decimal = D("0")
    method_used: str = "weighted"
    notes: List[str] = field(default_factory=list)
    ending_lots: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        def f(value: Decimal, places: int = 2) -> float:
            return C.money(value) if places == 2 else C.qty4(value)

        return {
            "market": self.market,
            "broker": self.broker,
            "code": self.code,
            "name": self.name,
            "category": self.category,
            "instrument": self.instrument,
            "currency": self.currency,
            "opening_qty": f(self.opening_qty, 4),
            "opening_cost": f(self.opening_cost),
            "buy_qty": f(self.buy_qty, 4),
            "buy_cost": f(self.buy_cost),
            "bonus_qty": f(self.bonus_qty, 4),
            "sell_qty": f(self.sell_qty, 4),
            "sell_proceeds": f(self.sell_proceeds),
            "sell_fees": f(self.sell_fees),
            "realized_cost": f(self.realized_cost),
            "realized_pnl": f(self.realized_pnl),
            "ending_qty": f(self.ending_qty, 4),
            "ending_cost": f(self.ending_cost),
            "ending_short_qty": f(self.ending_short_qty, 4),
            "ending_short_proceeds": f(self.ending_short_proceeds),
            "dividends": f(self.dividends),
            "withheld": f(self.withheld),
            "refund": f(self.refund),
            "interest": f(self.interest),
            "method_used": self.method_used,
            "notes": self.notes,
            "ending_lots": [
                {
                    "date": lot.get("date", ""),
                    "quantity": C.qty4(lot.get("quantity", 0)),
                    "unit_cost": C.price4(lot.get("unit_cost", 0)),
                }
                for lot in self.ending_lots
            ],
        }


def _is_fund(record: Dict[str, Any]) -> bool:
    return record.get("category") == "基金"


def _trade_records(records: Iterable[Dict[str, Any]], include_funds: bool) -> List[Dict[str, Any]]:
    out = []
    for r in records:
        if r["type"] not in C.TRADE_TYPES:
            continue
        if _is_fund(r) and not include_funds:
            continue
        if r["type"] != "送股" and C.dec(r.get("quantity")) == 0:
            continue
        out.append(r)
    out.sort(key=lambda r: (r["date"], r["broker"], r["seq"]))
    return out


def _new_result(record: Dict[str, Any]) -> InstrumentResult:
    return InstrumentResult(
        market=record["market"],
        broker=record["broker"],
        code=record["code"],
        name=record["name"],
        category=record["category"],
        instrument=record["instrument"],
        currency=record["currency"],
    )


def _group_trades(records: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str, str], List[Dict[str, Any]]]:
    groups: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in records:
        key = (r["market"], r["broker"], r["instrument"])
        groups[key].append(r)
    return groups


def _opening_lots(record: Dict[str, Any]) -> List[Lot]:
    lots = record.get("lots")
    if isinstance(lots, list) and lots:
        out = []
        for lot in lots:
            qty = C.dec(lot.get("quantity", lot.get("qty", 0)))
            cost = C.dec(lot.get("cost", lot.get("gross", 0)))
            if qty > 0:
                out.append(Lot(str(lot.get("date") or record["date"]), qty, abs(cost) / qty))
        if out:
            return out
    qty = C.dec(record.get("quantity"))
    if qty <= 0:
        return []
    cost = abs(C.dec(record.get("gross")))
    return [Lot(record["date"], qty, cost / qty)]


def compute_fifo_instrument(
    records: List[Dict[str, Any]],
    include_buy_fees: bool,
) -> InstrumentResult:
    first = records[0]
    result = _new_result(first)
    result.method_used = "fifo"
    lots: Deque[Lot] = deque()
    shorts: Deque[ShortLot] = deque()
    realized = D("0")
    matched_cost = D("0")

    for r in records:
        tx_type = r["type"]
        qty = C.dec(r.get("quantity"))
        gross = C.dec(r.get("gross"))
        fee = abs(C.dec(r.get("fee")))

        if tx_type in ("期初结转", "买入", "行权买入", "送股"):
            if tx_type == "期初结转":
                new_lots = _opening_lots(r)
                for lot in new_lots:
                    lots.append(lot)
                result.opening_qty += sum((lot.qty for lot in new_lots), D("0"))
                result.opening_cost += sum((lot.qty * lot.unit_cost for lot in new_lots), D("0"))
                continue
            if tx_type == "送股":
                bonus = abs(qty)
                result.bonus_qty += bonus
                held = sum((lot.qty for lot in lots), D("0"))
                if held > 0:
                    factor = (held + bonus) / held
                    for lot in lots:
                        lot.qty *= factor
                        lot.unit_cost /= factor
                else:
                    result.notes.append("送股时无多头持仓，未分配成本")
                continue

            buy_qty = abs(qty)
            if buy_qty <= 0:
                continue
            buy_cost = abs(gross) + (fee if include_buy_fees else D("0"))
            result.buy_qty += buy_qty
            result.buy_cost += buy_cost
            unit_cost = buy_cost / buy_qty
            remaining = buy_qty
            while remaining > EPS and shorts:
                short = shorts[0]
                take = min(remaining, short.qty)
                realized += (short.unit_proceeds - unit_cost) * take
                remaining -= take
                short.qty -= take
                if short.qty <= EPS:
                    shorts.popleft()
            if remaining > EPS:
                lots.append(Lot(r["date"], remaining, unit_cost))

        elif tx_type in ("卖出", "行权卖出"):
            sell_qty = abs(qty)
            if sell_qty <= 0:
                continue
            proceeds = gross
            result.sell_qty += sell_qty
            result.sell_proceeds += proceeds
            result.sell_fees += fee
            unit_proceeds = (proceeds - fee) / sell_qty
            remaining = sell_qty
            while remaining > EPS and lots:
                lot = lots[0]
                take = min(remaining, lot.qty)
                realized += (unit_proceeds - lot.unit_cost) * take
                matched_cost += lot.unit_cost * take
                remaining -= take
                lot.qty -= take
                if lot.qty <= EPS:
                    lots.popleft()
            if remaining > EPS:
                shorts.append(ShortLot(r["date"], remaining, unit_proceeds))
                result.notes.append("卖出数量超过多头持仓，超出部分按卖空处理")

    result.realized_cost = matched_cost
    result.realized_pnl = realized
    result.ending_qty = sum((lot.qty for lot in lots), D("0"))
    result.ending_cost = sum((lot.qty * lot.unit_cost for lot in lots), D("0"))
    result.ending_short_qty = sum((s.qty for s in shorts), D("0"))
    result.ending_short_proceeds = sum((s.qty * s.unit_proceeds for s in shorts), D("0"))
    if result.ending_short_qty <= EPS and result.sell_qty > 0:
        # Report the cost of all closed positions (long matches + short covers),
        # which is more intuitive than the long-lot cost alone.
        result.realized_cost = result.sell_proceeds - result.sell_fees - result.realized_pnl
    result.ending_lots = [
        {"date": lot.date, "quantity": lot.qty, "unit_cost": lot.unit_cost}
        for lot in lots
        if lot.qty > EPS
    ]
    # Sanity: realized P&L should also equal proceeds - fees - matched cost
    # for the long portion plus short-cover results.  Keep the lot-based value.
    return result


def compute_weighted_instrument(
    records: List[Dict[str, Any]],
    include_buy_fees: bool,
) -> InstrumentResult:
    first = records[0]
    result = _new_result(first)
    result.method_used = "weighted"
    for r in records:
        tx_type = r["type"]
        qty = C.dec(r.get("quantity"))
        gross = C.dec(r.get("gross"))
        fee = abs(C.dec(r.get("fee")))
        if tx_type == "期初结转":
            for lot in _opening_lots(r):
                result.opening_qty += lot.qty
                result.opening_cost += lot.qty * lot.unit_cost
        elif tx_type in ("买入", "行权买入"):
            result.buy_qty += abs(qty)
            result.buy_cost += abs(gross) + (fee if include_buy_fees else D("0"))
        elif tx_type == "送股":
            result.bonus_qty += abs(qty)
        elif tx_type in ("卖出", "行权卖出"):
            result.sell_qty += abs(qty)
            result.sell_proceeds += gross
            result.sell_fees += fee
    total_qty = result.opening_qty + result.buy_qty + result.bonus_qty
    total_cost = result.opening_cost + result.buy_cost
    ending_qty = total_qty - result.sell_qty
    if total_qty > 0 and ending_qty > 0:
        result.ending_cost = ending_qty * total_cost / total_qty
    else:
        result.ending_cost = D("0")
    result.ending_qty = ending_qty
    result.realized_cost = total_cost - result.ending_cost
    result.realized_pnl = result.sell_proceeds - result.realized_cost - result.sell_fees
    if ending_qty > EPS:
        result.ending_lots = [{
            "date": f"{first['date'][:4]}-12-31",
            "quantity": ending_qty,
            "unit_cost": result.ending_cost / ending_qty,
        }]
    if ending_qty < -EPS:
        result.notes.append("期末为空头，加权平均法不适用，建议改用 FIFO")
    return result


def _detect_short_activity(records: Iterable[Dict[str, Any]]) -> bool:
    """Detect an overnight short, ignoring intraday sell-before-buy ordering.

    Statements often list a same-day sell before the covering buy.  Weighted
    average remains valid for those day trades; only a negative end-of-day
    position requires the FIFO/short engine.
    """
    days: Dict[str, List[Decimal]] = defaultdict(lambda: [D("0"), D("0")])
    for r in records:
        day = r["date"]
        if r["type"] in ("期初结转", "买入", "行权买入"):
            days[day][0] += abs(C.dec(r.get("quantity")))
        elif r["type"] in ("卖出", "行权卖出"):
            days[day][1] += abs(C.dec(r.get("quantity")))
        elif r["type"] == "送股":
            days[day][0] += abs(C.dec(r.get("quantity")))
    position = D("0")
    for day in sorted(days):
        position += days[day][0] - days[day][1]
        if position < -EPS:
            return True
    return position < -EPS


def market_tax(
    currency: str,
    rate: float,
    dividends: Decimal,
    interest: Decimal,
    pnl: Decimal,
    withheld: Decimal,
    refund: Decimal,
    tax_rate: float = 0.20,
    carry_in_rmb: Decimal = D("0"),
    floor_negative: bool = True,
) -> Dict[str, Any]:
    """Exact tax chain for one country/currency.

    This is the single source of truth used by both the historical filing
    engine and the year-end planner.  Inputs are in original currency except
    ``carry_in_rmb``.
    """
    rate_d = D(str(rate or 0))
    net_paid = max(D("0"), withheld - refund)
    div_rmb = dividends * rate_d
    int_rmb = interest * rate_d
    pnl_rmb = pnl * rate_d
    div_taxable = max(dividends, D("0")) if floor_negative else dividends
    int_taxable = max(interest, D("0")) if floor_negative else interest
    prop_taxable = max(pnl, D("0")) if floor_negative else pnl
    div_tax = div_taxable * rate_d * D(str(tax_rate))
    int_tax = int_taxable * rate_d * D(str(tax_rate))
    prop_tax = prop_taxable * rate_d * D(str(tax_rate))
    limit = div_tax + int_tax + prop_tax
    paid_rmb = net_paid * rate_d
    current_credit = min(limit, paid_rmb) if limit > 0 else D("0")
    remaining_limit = max(D("0"), limit - current_credit)
    carry_in_rmb = D(str(carry_in_rmb or 0))
    carry_used = min(carry_in_rmb, remaining_limit)
    total_credit = current_credit + carry_used
    owed = max(D("0"), limit - total_credit)
    carry_out_current = max(D("0"), paid_rmb - current_credit)
    carry_out_prior = max(D("0"), carry_in_rmb - carry_used)
    carry_out = carry_out_current + carry_out_prior
    loss_memo = abs(min(pnl, D("0"))) * rate_d
    return {
        "currency": currency,
        "rate": rate,
        "dividends": dividends,
        "interest": interest,
        "pnl": pnl,
        "withheld": withheld,
        "refund": refund,
        "net_paid": net_paid,
        "div_rmb": div_rmb,
        "int_rmb": int_rmb,
        "pnl_rmb": pnl_rmb,
        "div_taxable": div_taxable,
        "int_taxable": int_taxable,
        "prop_taxable": prop_taxable,
        "div_tax": div_tax,
        "int_tax": int_tax,
        "prop_tax": prop_tax,
        "limit": limit,
        "paid_rmb": paid_rmb,
        "current_credit": current_credit,
        "carry_in_rmb": carry_in_rmb,
        "carry_used": carry_used,
        "total_credit": total_credit,
        "owed": owed,
        "carry_out": carry_out,
        "loss_memo": loss_memo,
        "chain": {
            "①_dividends_rmb": C.money(div_rmb),
            "②_dividend_tax": C.money(div_tax),
            "③_interest_rmb": C.money(int_rmb),
            "④_interest_tax": C.money(int_tax),
            "⑤_realized_pnl_rmb": C.money(pnl_rmb),
            "⑥_property_taxable_rmb": C.money(prop_taxable * rate_d),
            "⑦_property_tax": C.money(prop_tax),
            "⑧_loss_memo_rmb": C.money(loss_memo),
            "⑨_credit_limit": C.money(limit),
            "⑩_paid_rmb": C.money(paid_rmb),
            "⑪_current_credit": C.money(current_credit),
            "⑫_owed": C.money(owed),
            "⑬_carry_out": C.money(carry_out),
        },
    }


def compute(
    records: List[Dict[str, Any]],
    year: str,
    method: str = "weighted",
    rates: Optional[Dict[str, float]] = None,
    include_buy_fees: bool = True,
    include_funds: bool = False,
    tax_rate: float = 0.20,
    carry_in: Optional[Dict[str, float]] = None,
    floor_negative: bool = True,
) -> Dict[str, Any]:
    """Compute instrument results, market tax chain and validation checks."""
    rates = {k: float(v) for k, v in (rates or {}).items()}
    carry_in = carry_in or {}
    records = C.filter_year(records, year)

    warnings: List[str] = C.validation_warnings(records)
    unknown_markets = sorted({r["market"] for r in records if r["market"] not in MARKETS})
    if unknown_markets:
        warnings.append(f"发现未配置的市场 {unknown_markets}，其税额未计入年度汇总")
    trade_records = _trade_records(records, include_funds=include_funds)
    groups = _group_trades(trade_records)

    instruments: List[InstrumentResult] = []
    for key, group in groups.items():
        if _detect_short_activity(group) and method != "fifo":
            result = compute_fifo_instrument(group, include_buy_fees)
            result.notes.append("检测到卖空/平仓活动，该标的自动改用 FIFO")
        elif method == "fifo":
            result = compute_fifo_instrument(group, include_buy_fees)
        else:
            result = compute_weighted_instrument(group, include_buy_fees)
        instruments.append(result)

    # Cash items are market-level (not instrument-level), but attribute
    # dividends/tax to matching stock instruments for the detail sheet.
    cash_by_code: Dict[Tuple[str, str, str], Dict[str, Decimal]] = defaultdict(
        lambda: {"dividends": D("0"), "withheld": D("0"), "refund": D("0"), "interest": D("0")}
    )
    market_cash: Dict[str, Dict[str, Decimal]] = {
        m: {"dividends": D("0"), "withheld": D("0"), "refund": D("0"), "interest": D("0")}
        for m in MARKETS
    }
    broker_cash: Dict[Tuple[str, str], Dict[str, Decimal]] = defaultdict(
        lambda: {"dividends": D("0"), "withheld": D("0"), "refund": D("0"), "interest": D("0")}
    )
    for r in records:
        if r["type"] not in C.CASH_TYPES:
            continue
        market = r["market"]
        if market not in market_cash:
            market_cash[market] = {
                "dividends": D("0"), "withheld": D("0"), "refund": D("0"), "interest": D("0")
            }
        gross = C.dec(r.get("gross"))
        tax = C.dec(r.get("tax"))
        broker_bucket = broker_cash[(market, r["broker"])]
        if r["type"] == "股息":
            market_cash[market]["dividends"] += gross
            broker_bucket["dividends"] += gross
            if tax < 0:
                market_cash[market]["withheld"] += abs(tax)
                broker_bucket["withheld"] += abs(tax)
            elif tax > 0:
                market_cash[market]["refund"] += tax
                broker_bucket["refund"] += tax
            if r["code"]:
                bucket = cash_by_code[(market, r["broker"], r["code"].upper())]
                bucket["dividends"] += gross
                if tax < 0:
                    bucket["withheld"] += abs(tax)
                elif tax > 0:
                    bucket["refund"] += tax
        elif r["type"] == "利息":
            market_cash[market]["interest"] += gross
            broker_bucket["interest"] += gross
            if r["code"]:
                cash_by_code[(market, r["broker"], r["code"].upper())]["interest"] += gross

    for inst in instruments:
        bucket = cash_by_code.get((inst.market, inst.broker, inst.code.upper()))
        if not bucket:
            continue
        # Only attribute to the stock line, not to options on the same code.
        if inst.category == "证券":
            inst.dividends = bucket["dividends"]
            inst.withheld = bucket["withheld"]
            inst.refund = bucket["refund"]
            inst.interest = bucket["interest"]

    # Market aggregation
    by_market: Dict[str, Dict[str, Any]] = {}
    for market in MARKETS:
        currency = MARKET_CURRENCY[market]
        rate = rates.get(currency)
        pnl = sum((i.realized_pnl for i in instruments if i.market == market), D("0"))
        dividends = market_cash.get(market, {}).get("dividends", D("0"))
        interest = market_cash.get(market, {}).get("interest", D("0"))
        withheld = market_cash.get(market, {}).get("withheld", D("0"))
        refund = market_cash.get(market, {}).get("refund", D("0"))
        if rate is None:
            warnings.append(f"{market}: 缺少 {currency} 年末汇率，人民币金额按 0 计算")
            rate = 0.0
        tax = market_tax(
            currency=currency,
            rate=rate,
            dividends=dividends,
            interest=interest,
            pnl=pnl,
            withheld=withheld,
            refund=refund,
            tax_rate=tax_rate,
            carry_in_rmb=D(str(carry_in.get(market, 0) or 0)),
            floor_negative=floor_negative,
        )
        div_rmb = tax["div_rmb"]
        int_rmb = tax["int_rmb"]
        pnl_rmb = tax["pnl_rmb"]
        div_tax = tax["div_tax"]
        int_tax = tax["int_tax"]
        prop_taxable = tax["prop_taxable"]
        prop_tax = tax["prop_tax"]
        limit = tax["limit"]
        paid_rmb = tax["paid_rmb"]
        current_credit = tax["current_credit"]
        carry_in_rmb = tax["carry_in_rmb"]
        carry_used = tax["carry_used"]
        total_credit = tax["total_credit"]
        owed = tax["owed"]
        carry_out = tax["carry_out"]
        net_paid = tax["net_paid"]

        if interest < 0 and not floor_negative:
            warnings.append(f"{market}: 利息净额为负，按负税额计入（legacy 模式，税法口径存疑）")
        elif interest < 0:
            warnings.append(f"{market}: 利息净额为负，利息应纳税额已按 0 计，负利息不抵减股息/财产转让所得")
        if dividends < 0:
            warnings.append(f"{market}: 股息净额为负，请检查分红冲回记录")
        if withheld - refund < 0:
            warnings.append(f"{market}: 退税超过当年预扣税，已按净已缴 0 计算")

        broker_rows: Dict[str, Dict[str, Any]] = {}
        broker_names = sorted({i.broker for i in instruments if i.market == market}
                              | {b for (m, b) in broker_cash if m == market})
        for broker in broker_names:
            bucket = broker_cash.get((market, broker), {})
            broker_pnl = sum(
                (i.realized_pnl for i in instruments
                 if i.market == market and i.broker == broker), D("0")
            )
            b_withheld = bucket.get("withheld", D("0"))
            b_refund = bucket.get("refund", D("0"))
            broker_rows[broker] = {
                "realized_pnl": C.money(broker_pnl),
                "dividends": C.money(bucket.get("dividends", D("0"))),
                "interest": C.money(bucket.get("interest", D("0"))),
                "withheld": C.money(b_withheld),
                "refund": C.money(b_refund),
                "net_paid": C.money(max(D("0"), b_withheld - b_refund)),
            }

        by_market[market] = {
            "market": market,
            "currency": currency,
            "rate": rate,
            "dividends": C.money(dividends),
            "interest": C.money(interest),
            "realized_pnl": C.money(pnl),
            "withheld": C.money(withheld),
            "refund": C.money(refund),
            "net_paid": C.money(net_paid),
            "dividends_rmb": C.money(div_rmb),
            "interest_rmb": C.money(int_rmb),
            "realized_pnl_rmb": C.money(pnl_rmb),
            "dividend_tax": C.money(div_tax),
            "interest_tax": C.money(int_tax),
            "property_taxable_rmb": tax["chain"]["⑥_property_taxable_rmb"],
            "property_tax": C.money(prop_tax),
            "credit_limit": C.money(limit),
            "paid_rmb": C.money(paid_rmb),
            "current_credit": C.money(current_credit),
            "carry_in_rmb": C.money(carry_in_rmb),
            "carry_used": C.money(carry_used),
            "total_credit": C.money(total_credit),
            "owed": C.money(owed),
            "carry_out": C.money(carry_out),
            "loss_memo_rmb": tax["chain"]["⑧_loss_memo_rmb"],
            "brokers": broker_rows,
            "chain": tax["chain"],
        }

    # Sum the rounded market amounts so the annual total always equals the
    # sum of the displayed country rows.
    total_owed = sum((D(str(by_market.get(m, {}).get("owed", 0))) for m in MARKETS), D("0"))
    total_carry = sum((D(str(by_market.get(m, {}).get("carry_out", 0))) for m in MARKETS), D("0"))

    # Additional checks
    seen = set()
    duplicates = 0
    for r in records:
        key = (
            r["date"], r["broker"], r["code"], r["type"],
            str(C.dec(r.get("quantity"))), str(C.dec(r.get("gross"))),
            str(C.dec(r.get("fee"))), str(r.get("source_id", "")),
        )
        if key in seen and r["type"] in C.TRADE_TYPES:
            duplicates += 1
        seen.add(key)
    if duplicates:
        warnings.append(f"发现 {duplicates} 条疑似重复交易（日期/代码/数量/金额相同），请核对")

    option_instruments = [i for i in instruments if i.category == "期权"]
    if option_instruments:
        warnings.append(
            f"期权按独立标的核算（{len(option_instruments)} 个），未与正股成本混算"
        )
    fund_records = [r for r in records if _is_fund(r)]
    if fund_records and not include_funds:
        warnings.append(f"已排除 {len(fund_records)} 条货币基金/余额通交易（现金管理，不作为证券买卖）")

    result = {
        "year": year,
        "method": method,
        "settings": {
            "include_buy_fees": include_buy_fees,
            "include_funds": include_funds,
            "tax_rate": tax_rate,
            "floor_negative": floor_negative,
            "carry_in": carry_in,
        },
        "rates": rates,
        "instruments": sorted(
            (i.as_dict() for i in instruments),
            key=lambda x: (x["market"], x["broker"], x["code"], x["category"]),
        ),
        "markets": by_market,
        "totals": {
            "owed": C.money(total_owed),
            "carry_out": C.money(total_carry),
            "owed_us": C.money(by_market.get("美国", {}).get("owed", 0)),
            "owed_hk": C.money(by_market.get("香港", {}).get("owed", 0)),
        },
        "warnings": warnings,
    }
    return result


def _parse_rates(text: str) -> Dict[str, float]:
    rates: Dict[str, float] = {}
    for part in text.split(","):
        if not part.strip():
            continue
        key, value = part.split("=", 1)
        rates[key.strip().upper()] = float(value)
    return rates


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compute overseas securities P&L and tax")
    parser.add_argument("--transactions", nargs="+", required=True,
                        help="one or more canonical transactions JSON files")
    parser.add_argument("--openings", help="optional opening carry-over JSON")
    parser.add_argument("--year", required=True)
    parser.add_argument("--method", choices=["weighted", "fifo"], default="weighted")
    parser.add_argument("--rates", default="USD=7.0288,HKD=0.90322",
                        help="year-end PBOC mid rates, e.g. USD=7.0288,HKD=0.90322")
    parser.add_argument("--tax-rate", type=float, default=0.20)
    parser.add_argument("--exclude-buy-fees", action="store_true",
                        help="match the legacy template: do not capitalise buy fees")
    parser.add_argument("--include-funds", action="store_true")
    parser.add_argument("--legacy-netting", action="store_true",
                        help="allow negative interest to reduce tax (old template behaviour)")
    parser.add_argument("--carry-in", default="", help="prior-year excess credit, e.g. 美国=123.45,香港=0")
    parser.add_argument("--out", help="write result JSON")
    args = parser.parse_args(argv)

    carry_in: Dict[str, float] = {}
    if args.carry_in:
        for part in args.carry_in.split(","):
            if not part.strip():
                continue
            key, value = part.split("=", 1)
            carry_in[key.strip()] = float(value)

    records = []
    for path in args.transactions:
        records.extend(C.load_transactions(path))
    if args.openings:
        records.extend(C.load_transactions(args.openings))
    result = compute(
        records,
        year=args.year,
        method=args.method,
        rates=_parse_rates(args.rates),
        include_buy_fees=not args.exclude_buy_fees,
        include_funds=args.include_funds,
        tax_rate=args.tax_rate,
        carry_in=carry_in,
        floor_negative=not args.legacy_netting,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
