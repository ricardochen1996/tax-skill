#!/usr/bin/env python3
"""Year-end tax planning for overseas securities (partial year).

This script answers: given January-November realized results and current open
positions with quotes, should I hold, buy more, or sell -- and what is the
2026 tax cost of each choice?

It reuses the exact tax chain from compute.market_tax, so the planning numbers
match the filing workbook.

Typical use:
  python3 scripts/plan.py \
    --summary work/2026/summary_ytd_2026.json \
    --positions work/2026/positions_2026-11-30.json \
    --as-of 2026-11-30 \
    --rates USD=7.00,HKD=0.91 \
    --cash-needed 0 \
    --out work/2026/tax_plan.json \
    --report work/2026/tax_plan.md \
    --xlsx work/2026/tax_plan.xlsx

This is a computational aid, not tax or investment advice.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import compute as compute_mod  # noqa: E402

D = Decimal
MARKETS = ("美国", "香港")
MARKET_CURRENCY = {"美国": "USD", "香港": "HKD"}
EPS = D("0.0000001")
ALLOW_FRACTIONAL = False


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
@dataclass
class Position:
    broker: str
    market: str
    category: str
    code: str
    name: str
    currency: str
    side: str
    quantity: Decimal
    cost_basis: Decimal
    current_price: Decimal
    multiplier: Decimal = D("1")
    option_id: str = ""
    lots: List[Dict[str, Decimal]] = field(default_factory=list)
    planned_buy_quantity: Decimal = D("0")
    planned_buy_price: Decimal = D("0")

    @property
    def market_value(self) -> Decimal:
        return self.current_price * self.quantity * self.multiplier

    @property
    def cost_value(self) -> Decimal:
        return self.cost_basis * self.quantity * self.multiplier

    @property
    def unrealized(self) -> Decimal:
        if self.side == "short":
            return (self.cost_basis - self.current_price) * self.quantity * self.multiplier
        return (self.current_price - self.cost_basis) * self.quantity * self.multiplier

    @property
    def label(self) -> str:
        extra = f" [{self.option_id}]" if self.option_id else ""
        return f"{self.code}{extra} ({self.broker}/{self.market})"


def _round_qty(position: Position, qty: Decimal, round_up: bool = False) -> Decimal:
    """Round an action to a tradable unit unless fractional shares are allowed.

    Loss harvesting rounds up: one extra share may be needed to bring the
    country's property P&L to zero, and the excess loss is wasted anyway.
    Gain realization rounds down to stay inside the tax-free room.
    """
    qty = max(D("0"), qty)
    if ALLOW_FRACTIONAL or position.category == "基金":
        return qty
    whole = D(int(qty))
    if round_up and qty > whole:
        whole += D("1")
    return whole


def load_positions(path: str | Path) -> Tuple[str, List[Position]]:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    as_of = str(data.get("as_of", ""))
    raw_positions = data.get("positions", data if isinstance(data, list) else [])
    positions: List[Position] = []
    for raw in raw_positions:
        market = C.normalize_text(raw.get("market")).strip()
        if market not in MARKETS:
            market = "香港" if str(raw.get("currency", "")).upper() == "HKD" else "美国"
        currency = C.normalize_text(raw.get("currency")).upper() or MARKET_CURRENCY[market]
        category = C.normalize_text(raw.get("category")).strip() or "证券"
        quantity = C.dec(raw.get("quantity"))
        if quantity == 0:
            continue
        multiplier = C.dec(raw.get("multiplier"))
        if multiplier == 0:
            multiplier = D("100") if category == "期权" else D("1")
        lots = []
        for lot in raw.get("lots", []) or []:
            lot_qty = C.dec(lot.get("quantity", lot.get("qty", 0)))
            lot_cost = C.dec(lot.get("cost", lot.get("cost_basis", 0)))
            if lot_qty > 0:
                lots.append({"quantity": lot_qty, "cost": lot_cost})
        positions.append(Position(
            broker=C.normalize_text(raw.get("broker")).strip(),
            market=market,
            category=category,
            code=C.normalize_text(raw.get("code")).strip().upper(),
            name=C.normalize_text(raw.get("name")).strip(),
            currency=currency,
            side=C.normalize_text(raw.get("side")).strip() or "long",
            quantity=abs(quantity),
            cost_basis=C.dec(raw.get("cost_basis", raw.get("cost", 0))),
            current_price=C.dec(raw.get("current_price", raw.get("price", 0))),
            multiplier=multiplier,
            option_id=C.normalize_text(raw.get("option_id")).strip(),
            lots=lots,
            planned_buy_quantity=C.dec(raw.get("planned_buy_quantity", 0)),
            planned_buy_price=C.dec(raw.get("planned_buy_price", 0)),
        ))
    return as_of, positions


def load_summary(path: str | Path) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# Country-level analysis
# ---------------------------------------------------------------------------
def base_tax_for_market(summary: Dict[str, Any], market: str,
                        rates: Dict[str, float],
                        carry_in_override: Optional[Dict[str, float]] = None,
                        floor_negative: Optional[bool] = None) -> Dict[str, Any]:
    data = summary.get("markets", {}).get(market, {})
    currency = data.get("currency") or MARKET_CURRENCY[market]
    rate = rates.get(currency, data.get("rate", 0))
    settings = summary.get("settings", {})
    floor = settings.get("floor_negative", True) if floor_negative is None else floor_negative
    carry = data.get("carry_in_rmb", 0) or 0
    if carry_in_override and market in carry_in_override:
        carry = carry_in_override[market]
    result = compute_mod.market_tax(
        currency=currency,
        rate=rate,
        dividends=C.dec(data.get("dividends")),
        interest=C.dec(data.get("interest")),
        pnl=C.dec(data.get("realized_pnl")),
        withheld=C.dec(data.get("withheld")),
        refund=C.dec(data.get("refund")),
        tax_rate=float(settings.get("tax_rate", 0.20)),
        carry_in_rmb=C.dec(carry),
        floor_negative=bool(floor),
    )
    result["market"] = market
    result["settings"] = settings
    return result


def country_analysis(base: Dict[str, Any]) -> Dict[str, Any]:
    """Derive the tax-free gain zone and loss-offset room."""
    rate = D(str(base["rate"] or 0))
    tax_rate = D(str((base.get("settings") or {}).get("tax_rate", 0.20)))
    per_unit = rate * tax_rate
    dividends = D(str(base["dividends"]))
    interest = D(str(base["interest"]))
    pnl = D(str(base["pnl"]))
    A = (max(dividends, D("0")) + max(interest, D("0"))) * per_unit  # RMB
    P = D(str(base["paid_rmb"])) + D(str(base["carry_in_rmb"]))      # RMB
    if per_unit > 0:
        g0 = max(D("0"), (P - A) / per_unit)
    else:
        g0 = D("0")
    tax_free_room = max(D("0"), g0 - max(pnl, D("0")))
    loss_offset_room = max(D("0"), pnl - g0)
    base_tax = max(D("0"), A - P)
    return {
        "rate": rate,
        "tax_rate": tax_rate,
        "per_unit": per_unit,
        "dividend_interest_tax_rmb": A,
        "paid_plus_carry_rmb": P,
        "tax_free_gain_room": tax_free_room,
        "loss_offset_room": loss_offset_room,
        "base_tax_rmb": base_tax,
        "marginal_gain_rate": per_unit if pnl >= g0 else D("0"),
        "marginal_loss_saving": per_unit if pnl > g0 else D("0"),
        "credit_excess_rmb": max(D("0"), P - A),
        "current_pnl": pnl,
        "current_owed_rmb": D(str(base["owed"])),
    }


# ---------------------------------------------------------------------------
# Position what-if
# ---------------------------------------------------------------------------
def realized_for_quantity(position: Position, sell_qty: Decimal,
                          fee_bps: float = 0.0,
                          method: str = "weighted") -> Decimal:
    """Realized P&L in original currency for selling/covering sell_qty."""
    sell_qty = abs(sell_qty)
    if sell_qty <= 0:
        return D("0")
    fee = position.market_value * D(str(fee_bps)) / D("10000") * (sell_qty / position.quantity)
    if method == "fifo" and position.lots:
        remaining = sell_qty
        realized = D("0")
        for lot in position.lots:
            take = min(remaining, lot["quantity"])
            if take <= 0:
                break
            if position.side == "short":
                realized += (lot["cost"] - position.current_price) * take * position.multiplier
            else:
                realized += (position.current_price - lot["cost"]) * take * position.multiplier
            remaining -= take
            if remaining <= EPS:
                break
        # If lots are insufficient, use the aggregate cost for the remainder.
        if remaining > EPS:
            if position.side == "short":
                realized += (position.cost_basis - position.current_price) * remaining * position.multiplier
            else:
                realized += (position.current_price - position.cost_basis) * remaining * position.multiplier
        return realized - fee
    if position.side == "short":
        return (position.cost_basis - position.current_price) * sell_qty * position.multiplier - fee
    return (position.current_price - position.cost_basis) * sell_qty * position.multiplier - fee


def tax_after_delta(base: Dict[str, Any], delta_pnl: Decimal,
                    floor_negative: Optional[bool] = None) -> Dict[str, Any]:
    settings = base.get("settings", {})
    return compute_mod.market_tax(
        currency=base["currency"],
        rate=base["rate"],
        dividends=D(str(base["dividends"])),
        interest=D(str(base["interest"])),
        pnl=D(str(base["pnl"])) + delta_pnl,
        withheld=D(str(base["withheld"])),
        refund=D(str(base["refund"])),
        tax_rate=float(settings.get("tax_rate", 0.20)),
        carry_in_rmb=D(str(base["carry_in_rmb"])),
        floor_negative=bool(settings.get("floor_negative", True)) if floor_negative is None else floor_negative,
    )


def position_analysis(
    position: Position,
    base: Dict[str, Any],
    analysis: Dict[str, Any],
    fee_bps: float,
    method: str,
) -> Dict[str, Any]:
    unrealized = position.unrealized
    sell_all = realized_for_quantity(position, position.quantity, fee_bps, method)
    tax_all = tax_after_delta(base, sell_all)["owed"] - D(str(base["owed"]))
    max_sell = position.quantity

    if unrealized < 0:
        capacity_pnl = min(abs(sell_all), analysis["loss_offset_room"])
        action = "harvest" if capacity_pnl > EPS else "hold"
    else:
        capacity_pnl = min(sell_all, analysis["tax_free_gain_room"])
        action = "sell_tax_free" if capacity_pnl > EPS else "hold"

    recommended_qty = D("0")
    if capacity_pnl > EPS:
        per_unit = abs(sell_all / position.quantity) if position.quantity else D("0")
        if per_unit > EPS:
            recommended_qty = _round_qty(
                position, min(position.quantity, capacity_pnl / per_unit),
                round_up=(unrealized < 0),
            )
        recommended_pnl = realized_for_quantity(position, recommended_qty, fee_bps, method)
        recommended_tax = tax_after_delta(base, recommended_pnl)["owed"] - D(str(base["owed"]))
    else:
        recommended_pnl = D("0")
        recommended_tax = D("0")

    return {
        "position": position,
        "unrealized": unrealized,
        "market_value": position.market_value,
        "cost_value": position.cost_value,
        "sell_all_pnl": sell_all,
        "tax_if_sold_all": tax_all,
        "after_tax_cash_all": (-position.market_value - tax_all if position.side == "short"
                               else position.market_value - tax_all),
        "recommended_action": action,
        "recommended_qty": recommended_qty,
        "recommended_pnl": recommended_pnl,
        "recommended_tax": recommended_tax,
        "tax_cost_ratio": (max(tax_all, D("0")) / position.market_value
                           if position.market_value > 0 else D("0")),
        "planned_buy_quantity": position.planned_buy_quantity,
        "planned_buy_price": position.planned_buy_price,
        "proforma_avg_cost": (
            (position.cost_value + position.planned_buy_quantity * position.planned_buy_price)
            / (position.quantity + position.planned_buy_quantity)
            if position.quantity + position.planned_buy_quantity > 0 else D("0")
        ),
        "buy_tax_effect_now": D("0"),
    }


# ---------------------------------------------------------------------------
# Scenarios and optimizer
# ---------------------------------------------------------------------------
def _apply_actions(
    positions: List[Position],
    actions: Dict[int, Decimal],
    base_by_market: Dict[str, Dict[str, Any]],
    fee_bps: float,
    method: str,
) -> Dict[str, Any]:
    deltas: Dict[str, Decimal] = {m: D("0") for m in MARKETS}
    cash: Dict[str, Decimal] = {m: D("0") for m in MARKETS}
    for idx, qty in actions.items():
        pos = positions[idx]
        if qty <= 0:
            continue
        delta = realized_for_quantity(pos, qty, fee_bps, method)
        deltas[pos.market] += delta
        if pos.side == "short":
            cash[pos.market] -= pos.current_price * qty * pos.multiplier
        else:
            cash[pos.market] += pos.current_price * qty * pos.multiplier
    markets = {}
    total_owed = D("0")
    for market in MARKETS:
        result = tax_after_delta(base_by_market[market], deltas[market])
        markets[market] = result
        total_owed += D(str(result["owed"]))
    return {
        "deltas": {m: C.money(v) for m, v in deltas.items()},
        "cash": {m: C.money(v) for m, v in cash.items()},
        "markets": markets,
        "owed": C.money(total_owed),
    }


def scenario_hold(base_by_market: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    total = sum((D(str(b["owed"])) for b in base_by_market.values()), D("0"))
    return {
        "name": "hold",
        "label": "持有到年底，不交易",
        "actions": {},
        "owed": C.money(total),
        "savings": 0.0,
        "cash": {"美国": 0.0, "香港": 0.0},
        "cash_raised": {"美国": 0.0, "香港": 0.0},
        "deltas": {"美国": 0.0, "香港": 0.0},
    }


def scenario_harvest(
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    analyses: Dict[str, Dict[str, Any]],
    fee_bps: float,
    method: str,
    max_sell_pct: float,
    excluded: Optional[set] = None,
) -> Dict[str, Any]:
    actions: Dict[int, Decimal] = {}
    remaining = {m: analyses[m]["loss_offset_room"] for m in MARKETS}
    excluded = excluded or set()
    for idx, pos in enumerate(positions):
        if pos.unrealized >= 0 or pos.code in excluded:
            continue
        room = remaining[pos.market]
        if room <= 0:
            continue
        sell_all_pnl = realized_for_quantity(pos, pos.quantity, fee_bps, method)
        if sell_all_pnl >= 0:
            continue
        per_unit = abs(sell_all_pnl / pos.quantity)
        qty = _round_qty(pos, min(pos.quantity * D(str(max_sell_pct)),
                                  room / per_unit if per_unit > 0 else D("0")),
                         round_up=True)
        if qty > EPS:
            actions[idx] = qty
            remaining[pos.market] = max(D("0"), room - abs(realized_for_quantity(pos, qty, fee_bps, method)))
    result = _apply_actions(positions, actions, base_by_market, fee_bps, method)
    result.update({"name": "harvest_losses", "label": "卖出亏损，抵消已有收益", "actions": actions})
    return result


def scenario_use_credits(
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    analyses: Dict[str, Dict[str, Any]],
    fee_bps: float,
    method: str,
    max_sell_pct: float,
    excluded: Optional[set] = None,
) -> Dict[str, Any]:
    actions: Dict[int, Decimal] = {}
    remaining = {m: analyses[m]["tax_free_gain_room"] for m in MARKETS}
    excluded = excluded or set()
    for idx, pos in enumerate(positions):
        if pos.unrealized <= 0 or pos.code in excluded:
            continue
        room = remaining[pos.market]
        if room <= 0:
            continue
        sell_all_pnl = realized_for_quantity(pos, pos.quantity, fee_bps, method)
        if sell_all_pnl <= 0:
            continue
        per_unit = sell_all_pnl / pos.quantity
        qty = _round_qty(pos, min(pos.quantity * D(str(max_sell_pct)),
                                  room / per_unit if per_unit > 0 else D("0")))
        if qty > EPS:
            actions[idx] = qty
            remaining[pos.market] = max(D("0"), room - realized_for_quantity(pos, qty, fee_bps, method))
    result = _apply_actions(positions, actions, base_by_market, fee_bps, method)
    result.update({"name": "use_credits", "label": "实现收益，使用超额境外抵免", "actions": actions})
    return result


def scenario_liquidate(
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    fee_bps: float,
    method: str,
) -> Dict[str, Any]:
    actions = {idx: pos.quantity for idx, pos in enumerate(positions)}
    result = _apply_actions(positions, actions, base_by_market, fee_bps, method)
    result.update({"name": "liquidate", "label": "全部卖出/平仓", "actions": actions})
    return result


def scenario_raise_cash(
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    analyses: Dict[str, Dict[str, Any]],
    cash_needed_rmb: float,
    rates: Dict[str, float],
    fee_bps: float,
    method: str,
    max_sell_pct: float,
    excluded: set,
) -> Dict[str, Any]:
    """Greedy cash raising: lowest tax cost per RMB of cash, with loss offsets first."""
    if cash_needed_rmb <= 0:
        return scenario_hold(base_by_market)
    candidates = []
    for idx, pos in enumerate(positions):
        if pos.code in excluded or pos.side == "short":
            continue
        max_qty = pos.quantity * D(str(max_sell_pct))
        if max_qty <= EPS:
            continue
        delta = realized_for_quantity(pos, max_qty, fee_bps, method)
        tax = tax_after_delta(base_by_market[pos.market], delta)["owed"] - D(str(base_by_market[pos.market]["owed"]))
        cash = pos.current_price * max_qty * pos.multiplier
        rate = D(str(rates.get(pos.currency, 1)))
        cash_rmb = cash * rate
        if cash_rmb <= 0:
            continue
        # Negative tax (a saving) is best; otherwise cost per cash.
        score = tax / cash_rmb
        candidates.append((score, idx, max_qty, cash_rmb, tax))
    candidates.sort(key=lambda x: x[0])
    remaining = D(str(cash_needed_rmb))
    actions: Dict[int, Decimal] = {}
    for score, idx, max_qty, cash_rmb, tax in candidates:
        if remaining <= EPS:
            break
        pos = positions[idx]
        # Use the full position if it fits, otherwise the exact fraction.
        if cash_rmb <= remaining:
            qty = max_qty
        else:
            qty = _round_qty(pos, max_qty * remaining / cash_rmb)
        if qty <= EPS:
            continue
        actions[idx] = qty
        remaining -= pos.current_price * qty * pos.multiplier * D(str(rates.get(pos.currency, 1)))
    result = _apply_actions(positions, actions, base_by_market, fee_bps, method)
    result.update({"name": "raise_cash", "label": f"筹集 ¥{cash_needed_rmb:,.0f} 现金（税负优先）",
                   "actions": actions})
    return result


def optimize(
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    analyses: Dict[str, Dict[str, Any]],
    scenarios: List[Dict[str, Any]],
    fee_bps: float,
    method: str,
    max_sell_pct: float,
    excluded: set,
    cash_needed_rmb: float = 0.0,
    rates: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Choose the best analytic scenario, then add cash-raising actions.

    The tax function has one kink (the tax-free gain zone) and one floor
    (property P&L at zero).  The optimum is therefore one of three analytic
    cases: hold, harvest losses, or realize gains up to the tax-free room.
    Combining "use credits" and "harvest losses" is usually wrong because
    gains that only fill the tax-free zone leave no room for losses.
    """
    candidates = [s for s in scenarios if s["name"] in ("hold", "harvest_losses", "use_credits")]
    # On a tie, prefer using tax-free credit room (free optionality to trim),
    # then hold (do not waste losses), then harvest.
    priority = {"use_credits": 0, "hold": 1, "harvest_losses": 2}
    best = min(
        candidates,
        key=lambda s: (round(float(s["owed"]), 2), priority.get(s["name"], 9)),
    ) if candidates else scenario_hold(base_by_market)
    actions: Dict[int, Decimal] = dict(best.get("actions", {}))
    best_cash = sum(
        float(C.dec(v)) * float((rates or {}).get(MARKET_CURRENCY.get(m, ""), 1))
        for m, v in best.get("cash", {}).items()
    )
    remaining_cash = max(0.0, float(cash_needed_rmb) - best_cash)
    if remaining_cash > 0:
        cash_plan = scenario_raise_cash(
            positions, base_by_market, analyses, remaining_cash, rates or {},
            fee_bps, method, max_sell_pct, excluded,
        )
        for idx, qty in cash_plan.get("actions", {}).items():
            actions[idx] = max(actions.get(idx, D("0")), qty)
    result = _apply_actions(positions, actions, base_by_market, fee_bps, method)
    result.update({"name": "optimized",
                   "label": "推荐组合（持有/收割亏损/使用抵免择优，并满足现金需求）",
                   "actions": actions})
    return result


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _fmt_money(value: Any, currency: str = "CNY") -> str:
    symbol = {"USD": "$", "HKD": "HK$", "CNY": "¥"}.get(currency, "")
    amount = C.money(value)
    if amount < 0:
        return f"-{symbol}{abs(amount):,.2f}"
    return f"{symbol}{amount:,.2f}"


def _fmt_qty(value: Any) -> str:
    return f"{float(C.dec(value)):,.4f}".rstrip("0").rstrip(".")


def build_report(
    summary: Dict[str, Any],
    positions: List[Position],
    base_by_market: Dict[str, Dict[str, Any]],
    analyses: Dict[str, Dict[str, Any]],
    pos_results: List[Dict[str, Any]],
    scenarios: List[Dict[str, Any]],
    as_of: str,
    cash_needed_rmb: float,
    warnings: List[str],
) -> str:
    year = summary.get("year", "")
    baseline = next((s for s in scenarios if s["name"] == "hold"), None)
    optimized = next((s for s in scenarios if s["name"] == "optimized"), None)
    lines: List[str] = []
    lines.append(f"# {year} 年税务筹划（截至 {as_of}）")
    lines.append("")
    lines.append("> 本报告是税务计算与情景分析，不构成税务意见或投资建议。")
    lines.append("> 所有卖出/买入建议都必须结合你的投资判断、流动性需求和风险承受能力。")
    lines.append("")

    if baseline and optimized:
        lines.append("## 结论")
        lines.append("")
        lines.append(f"- 持有到年底预计应补税：**¥{baseline['owed']:,.2f}**")
        lines.append(f"- 推荐组合预计应补税：**¥{optimized['owed']:,.2f}**")
        savings = float(baseline["owed"]) - float(optimized["owed"])
        lines.append(f"- 预计节省：**¥{savings:,.2f}**")
        lines.append(f"- 预计筹集现金：¥{optimized.get('cash_rmb', sum(optimized['cash'].values())):,.2f}")
        lines.append("")

    lines.append("## 税务现状")
    lines.append("")
    for market in MARKETS:
        base = base_by_market[market]
        analysis = analyses[market]
        currency = base["currency"]
        lines.append(f"### {market}（{currency}）")
        lines.append("")
        lines.append(f"- 已实现盈亏：{_fmt_money(base['pnl'], currency)}")
        lines.append(f"- 股息：{_fmt_money(base['dividends'], currency)}；利息：{_fmt_money(base['interest'], currency)}")
        lines.append(f"- 预扣税：{_fmt_money(base['withheld'], currency)}；退税：{_fmt_money(base['refund'], currency)}")
        lines.append(f"- 抵免限额：¥{C.money(base['limit']):,.2f}；已缴+结转：¥{C.money(analysis['paid_plus_carry_rmb']):,.2f}")
        lines.append(f"- 当前应补：¥{C.money(base['owed']):,.2f}")
        lines.append(f"- 免税收益空间：{_fmt_money(analysis['tax_free_gain_room'], currency)}")
        lines.append(f"- 可被亏损抵消的收益：{_fmt_money(analysis['loss_offset_room'], currency)}")
        lines.append("")

    lines.append("## 持仓与建议")
    lines.append("")
    lines.append("| 标的 | 市场 | 方向 | 数量 | 成本 | 现价 | 未实现盈亏 | 建议 | 建议数量 | 预计税影响 | 理由 |")
    lines.append("|---|---|---|---:|---:|---:|---:|---|---:|---:|---|")
    for item in pos_results:
        pos = item["position"]
        action_label = {
            "harvest": "平仓亏损" if pos.side == "short" else "收割亏损",
            "sell_tax_free": "免税平仓" if pos.side == "short" else "免税卖出",
            "hold": "持有",
        }.get(item["recommended_action"], item["recommended_action"])
        if item["recommended_action"] == "harvest":
            reason = "亏损可抵消已有收益；超过可抵消额度则浪费"
        elif item["recommended_action"] == "sell_tax_free":
            reason = "有超额境外抵免，收益可在免税空间内实现"
        else:
            reason = ("卖出会增加税额，持有递延" if item["unrealized"] > 0
                      else "亏损无可抵消收益，卖出会浪费")
        tax_value = C.money(item["recommended_tax"])
        tax_text = f"省 ¥{abs(tax_value):,.2f}" if tax_value < 0 else f"¥{tax_value:,.2f}"
        lines.append(
            f"| {pos.code}{(' ' + pos.option_id) if pos.option_id else ''} | {pos.market} | "
            f"{'空' if pos.side == 'short' else '多'} | {_fmt_qty(pos.quantity)} | "
            f"{_fmt_money(pos.cost_basis, pos.currency)} | {_fmt_money(pos.current_price, pos.currency)} | "
            f"{_fmt_money(item['unrealized'], pos.currency)} | {action_label} | "
            f"{_fmt_qty(item['recommended_qty'])} | {tax_text} | {reason} |"
        )
    lines.append("")

    lines.append("## 情景对比")
    lines.append("")
    lines.append("| 情景 | 应补税 | 节省 | 筹集现金 | 说明 |")
    lines.append("|---|---:|---:|---:|---|")
    for s in scenarios:
        lines.append(
            f"| {s['label']} | ¥{s['owed']:,.2f} | ¥{s.get('savings', 0):,.2f} | "
            f"¥{s.get('cash_rmb', sum(s.get('cash', {}).values())):,.2f} | {s.get('note', '')} |"
        )
    lines.append("")

    lines.append("## 关键规则")
    lines.append("")
    lines.append("- 财产转让亏损不能抵减股息/利息，也不能结转；只用于抵消同市场、同项目的当年收益。")
    lines.append("- 亏损超过当年收益的部分会被浪费；不要为了“省税”卖出超过可抵消额度的亏损。")
    lines.append("- 超额境外税额（已缴+结转 > 抵免限额）可以吸收新增收益；在 tax-free 空间内实现收益不增加税额。")
    lines.append("- 买入本身不产生当年税额；它改变未来成本基础。加权平均口径下，先买后卖可能递延当年收益，但只是递延，且需口径一致。")
    lines.append("- 卖出后立即买回、或仅为税务目的安排交易，可能触发一般反避税条款；不要依赖此类操作。")
    lines.append("- 年末汇率和 12 月价格是估计值；报告中的敏感性分析仅用于判断方向。")
    lines.append("")

    planned = [item for item in pos_results if item["planned_buy_quantity"] > EPS]
    if planned:
        lines.append("## 计划买入的税务影响")
        lines.append("")
        lines.append("| 标的 | 计划买入 | 买入价 | 当前均价 | 买入后均价 | 2026 税额影响 | 说明 |")
        lines.append("|---|---:|---:|---:|---:|---:|---|")
        for item in planned:
            p = item["position"]
            note = "买入本身不产生 2026 年税额；改变未来成本基础"
            if p.unrealized < 0:
                note = "浮亏仓位：先买后卖会抬高均价、缩小可确认亏损；若想收割亏损，应先卖后买（注意 GAAR/投资判断）"
            elif item["recommended_qty"] > EPS and p.planned_buy_price > p.cost_basis:
                note = "若先买后卖（加权平均），可递延当年收益；只是递延，不是永久节省"
            lines.append(
                f"| {p.code}{(' ' + p.option_id) if p.option_id else ''} | "
                f"{_fmt_qty(item['planned_buy_quantity'])} | {_fmt_money(item['planned_buy_price'], p.currency)} | "
                f"{_fmt_money(p.cost_basis, p.currency)} | {_fmt_money(item['proforma_avg_cost'], p.currency)} | "
                f"{_fmt_money(item['buy_tax_effect_now'], 'CNY')} | {note} |"
            )
        lines.append("")

    lines.append("## 关于买入")
    lines.append("")
    lines.append("- 买入本身不产生 2026 年税额；它增加持仓、改变未来成本基础。")
    lines.append("- 加权平均口径下，如果你计划在 12 月同时减仓，先买后卖可能降低当年已实现收益；")
    lines.append("  这只是把税递延到未来，不是永久节省。FIFO 下通常不影响已持有老 lot 的卖出成本。")
    lines.append("- 如果是浮亏仓位并想收割亏损：加权平均下先买后卖会抬高均价、缩小可确认亏损；")
    lines.append("  应先卖后买（但注意 GAAR/投资判断）。FIFO 下新 lot 在队尾，不影响老 lot 的亏损确认。")
    lines.append("- 如果只是为了省税而卖出后立即买回，可能触发一般反避税条款；不建议依赖此类操作。")
    lines.append("- 若你确实想加仓，请提供计划买入的数量/价格，我可以用完整交易流水重算买卖顺序的影响。")
    lines.append("")

    if warnings:
        lines.append("## 需要确认")
        lines.append("")
        for warning in warnings:
            lines.append(f"- {warning}")
        lines.append("")

    if cash_needed_rmb > 0:
        lines.append(f"现金需求：¥{cash_needed_rmb:,.0f}。已按“税负/现金”从低到高选择卖出顺序；"
                     "如果某些持仓不能卖，请在 positions 或参数中排除。")
        if optimized and optimized.get("cash_rmb", 0) > cash_needed_rmb * 1.05:
            lines.append(f"注意：推荐组合预计卖出 ¥{optimized['cash_rmb']:,.0f}，高于现金需求，"
                         "因为卖出亏损可抵税；如不想多卖，设置 --max-sell-pct 或排除该标的。")
        lines.append("")

    lines.append("## 下一步")
    lines.append("")
    lines.append("1. 确认持仓数量、成本、现价、汇率和 2025 年结转抵免。")
    lines.append("2. 确认是否需要在 12 月筹集现金、是否必须保留某些持仓、是否允许卖出后买回。")
    lines.append("3. 选定方案后，用券商实际成交价更新，重新跑一遍。")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _parse_market_amounts(text: str) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for part in (text or "").split(","):
        if not part.strip():
            continue
        key, value = part.split("=", 1)
        out[key.strip()] = float(value)
    return out


def _parse_rates(text: str) -> Dict[str, float]:
    rates: Dict[str, float] = {}
    for part in text.split(","):
        if not part.strip():
            continue
        key, value = part.split("=", 1)
        rates[key.strip().upper()] = float(value)
    return rates


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Year-end overseas securities tax planner")
    parser.add_argument("--summary", required=True, help="compute.py output for Jan-Nov YTD")
    parser.add_argument("--positions", required=True, help="current positions JSON")
    parser.add_argument("--as-of", default="", help="quote date, e.g. 2026-11-30")
    parser.add_argument("--rates", default="", help="year-end estimate, e.g. USD=7.00,HKD=0.91")
    parser.add_argument("--method", choices=["weighted", "fifo"], default="")
    parser.add_argument("--tax-rate", type=float, default=0.20)
    parser.add_argument("--carry-in", default="", help="override, e.g. 美国=0,香港=0 (RMB)")
    parser.add_argument("--expected-dividends", default="",
                        help="expected Dec dividends in original currency, e.g. 美国=100,香港=0")
    parser.add_argument("--expected-interest", default="",
                        help="expected Dec interest in original currency, e.g. 美国=10,香港=0")
    parser.add_argument("--expected-withholding", default="",
                        help="expected Dec withholding in original currency, e.g. 美国=30,香港=0")
    parser.add_argument("--expected-refund", default="",
                        help="expected Dec refund in original currency, e.g. 美国=0,香港=0")
    parser.add_argument("--cash-needed", type=float, default=0.0, help="RMB cash to raise")
    parser.add_argument("--max-sell-pct", type=float, default=1.0)
    parser.add_argument("--fee-bps", type=float, default=0.0, help="estimated sell/cover fee in bps")
    parser.add_argument("--allow-fractional", action="store_true",
                        help="allow fractional stock/ETF quantities (default: whole units)")
    parser.add_argument("--exclude", default="", help="comma-separated codes to exclude")
    parser.add_argument("--out", help="write plan JSON")
    parser.add_argument("--report", help="write Markdown report")
    parser.add_argument("--xlsx", help="write Excel planning workbook")
    args = parser.parse_args(argv)
    global ALLOW_FRACTIONAL
    ALLOW_FRACTIONAL = args.allow_fractional

    summary = load_summary(args.summary)
    # Work on a copy: expected December cash items must not mutate the
    # historical YTD summary on disk.
    summary = json.loads(json.dumps(summary))
    expected = {
        "dividends": _parse_market_amounts(args.expected_dividends),
        "interest": _parse_market_amounts(args.expected_interest),
        "withholding": _parse_market_amounts(args.expected_withholding),
        "refund": _parse_market_amounts(args.expected_refund),
    }
    for market in MARKETS:
        data = summary.setdefault("markets", {}).setdefault(market, {})
        data["dividends"] = float(data.get("dividends", 0) or 0) + expected["dividends"].get(market, 0)
        data["interest"] = float(data.get("interest", 0) or 0) + expected["interest"].get(market, 0)
        data["withheld"] = float(data.get("withheld", 0) or 0) + expected["withholding"].get(market, 0)
        data["refund"] = float(data.get("refund", 0) or 0) + expected["refund"].get(market, 0)
    as_of, positions = load_positions(args.positions)
    as_of = args.as_of or as_of
    rates = dict(summary.get("rates", {}))
    if args.rates:
        rates.update(_parse_rates(args.rates))
    method = args.method or summary.get("method", "weighted")
    summary.setdefault("settings", {})["tax_rate"] = args.tax_rate

    carry_in: Dict[str, float] = {}
    if args.carry_in:
        for part in args.carry_in.split(","):
            if not part.strip():
                continue
            key, value = part.split("=", 1)
            carry_in[key.strip()] = float(value)

    base_by_market = {
        market: base_tax_for_market(summary, market, rates, carry_in or None)
        for market in MARKETS
    }
    analyses = {market: country_analysis(base_by_market[market]) for market in MARKETS}

    excluded = {s.strip().upper() for s in args.exclude.split(",") if s.strip()}
    pos_results = [
        position_analysis(pos, base_by_market[pos.market], analyses[pos.market],
                          args.fee_bps, method)
        for pos in positions
        if pos.market in MARKETS
    ]

    scenarios = [scenario_hold(base_by_market)]
    scenarios.append(scenario_harvest(positions, base_by_market, analyses,
                                      args.fee_bps, method, args.max_sell_pct, excluded))
    scenarios.append(scenario_use_credits(positions, base_by_market, analyses,
                                          args.fee_bps, method, args.max_sell_pct, excluded))
    if args.cash_needed > 0:
        scenarios.append(scenario_raise_cash(
            positions, base_by_market, analyses, args.cash_needed, rates,
            args.fee_bps, method, args.max_sell_pct, excluded))
    scenarios.append(scenario_liquidate(positions, base_by_market, args.fee_bps, method))
    optimized = optimize(positions, base_by_market, analyses, scenarios,
                         args.fee_bps, method, args.max_sell_pct, excluded,
                         args.cash_needed, rates)
    scenarios.append(optimized)

    # Align the per-position recommendation with the portfolio-level optimized
    # actions, so two loss positions cannot both claim the full loss room.
    pos_index = {id(p): i for i, p in enumerate(positions)}
    for item in pos_results:
        pos = item["position"]
        idx = pos_index.get(id(pos))
        qty = _round_qty(pos, optimized.get("actions", {}).get(idx, D("0"))) if idx is not None else D("0")
        item["recommended_qty"] = qty
        if qty <= EPS:
            item["recommended_action"] = "hold"
            item["recommended_pnl"] = D("0")
            item["recommended_tax"] = D("0")
        else:
            item["recommended_action"] = "harvest" if pos.unrealized < 0 else "sell_tax_free"
            item["recommended_pnl"] = realized_for_quantity(pos, qty, args.fee_bps, method)
            item["recommended_tax"] = (
                tax_after_delta(base_by_market[pos.market], item["recommended_pnl"])["owed"]
                - D(str(base_by_market[pos.market]["owed"]))
            )
    baseline_owed = float(scenarios[0]["owed"])
    for s in scenarios:
        s["savings"] = round(baseline_owed - float(s["owed"]), 2)
        s["cash_rmb"] = round(sum(
            float(C.dec(v)) * float(rates.get(MARKET_CURRENCY.get(m, ""), 1))
            for m, v in s.get("cash", {}).items()
        ), 2)

    warnings: List[str] = []
    # Reconcile positions against the YTD summary's ending positions/cost.
    summary_insts = {}
    for inst in summary.get("instruments", []):
        summary_insts[(inst.get("broker"), inst.get("instrument"))] = inst
        summary_insts.setdefault((inst.get("broker"), inst.get("code"), inst.get("category")), inst)
    for pos in positions:
        rec = {
            "code": pos.code, "name": pos.name, "category": pos.category,
            "option_id": pos.option_id, "quantity": pos.quantity,
            "price": pos.current_price, "gross": 0,
        }
        key = C.instrument_key(rec)
        inst = summary_insts.get((pos.broker, key)) or summary_insts.get(
            (pos.broker, pos.code, pos.category)
        )
        if not inst:
            warnings.append(f"{pos.broker} {pos.code}: 持仓未在 YTD summary 中找到，请确认月份/期初结转")
            continue
        end_qty = float(C.dec(inst.get("ending_qty", 0)))
        if abs(end_qty - float(pos.quantity)) > 0.01:
            warnings.append(
                f"{pos.broker} {pos.code}: 持仓 {pos.quantity:g} 与 YTD 期末 {end_qty:g} 不一致；"
                "请确认报价日期/漏单"
            )
        end_cost = float(C.dec(inst.get("ending_cost", 0)))
        if end_qty > 0:
            avg_cost = end_cost / end_qty
            if abs(avg_cost - float(pos.cost_basis)) > max(0.01, abs(avg_cost) * 0.01):
                warnings.append(
                    f"{pos.broker} {pos.code}: 成本 {pos.cost_basis:g} 与 YTD 期末均价 {avg_cost:.4f} 不一致；"
                    "请确认 cost_basis 为税务成本"
                )
    unsupported = [p for p in positions if p.market not in MARKETS]
    if unsupported:
        warnings.append(f"以下持仓市场未配置，已跳过：{', '.join(p.code for p in unsupported)}")
    missing_price = [p for p in positions if p.current_price <= 0]
    if missing_price:
        warnings.append(f"以下持仓缺少现价，请补充：{', '.join(p.code for p in missing_price)}")
    missing_cost = [p for p in positions if p.cost_basis <= 0]
    if missing_cost:
        warnings.append(f"以下持仓成本为 0/缺失，请确认：{', '.join(p.code for p in missing_cost)}")
    for market in MARKETS:
        if float(C.dec(base_by_market[market]["interest"])) < 0:
            warnings.append(
                f"{market}: 利息净额为负，已按 0 计；如融资利息应计入财产转让成本，请手工调整 summary"
            )
        if float(C.dec(base_by_market[market]["dividends"])) < 0:
            warnings.append(f"{market}: 股息净额为负，请检查分红冲回记录")
    if method != summary.get("method"):
        warnings.append(f"positions 的成本口径可能与 summary 不一致：summary={summary.get('method')}，plan={method}")
    if not rates.get("USD") or not rates.get("HKD"):
        warnings.append("汇率不完整；请提供 USD/CNY 与 HKD/CNY 的年末估计值")
    if any(p.category == "期权" for p in positions):
        warnings.append("期权按独立标的核算；行权/到期与正股交割需手工确认")
    if any(p.side == "short" for p in positions):
        warnings.append("空头按平仓买入核算；请确认借券成本和分红补偿")
    if any(p.lots for p in positions) and method == "fifo":
        warnings.append("FIFO 使用 positions 中的 lots；请确认 lot 顺序与成本")
    if args.cash_needed > 0 and not any(s["name"] == "raise_cash" for s in scenarios):
        warnings.append("现金需求未生成方案，请检查持仓/排除列表")

    plan = {
        "year": summary.get("year"),
        "as_of": as_of,
        "method": method,
        "rates": rates,
        "market_analysis": {
            market: {
                **{k: C.money(v) if isinstance(v, Decimal) else v for k, v in analyses[market].items()},
                "base": {
                    "dividends": base_by_market[market]["dividends"],
                    "interest": base_by_market[market]["interest"],
                    "realized_pnl": base_by_market[market]["pnl"],
                    "withheld": base_by_market[market]["withheld"],
                    "refund": base_by_market[market]["refund"],
                    "credit_limit": base_by_market[market]["chain"]["⑨_credit_limit"],
                    "paid_rmb": base_by_market[market]["chain"]["⑩_paid_rmb"],
                    "owed": base_by_market[market]["chain"]["⑫_owed"],
                },
            }
            for market in MARKETS
        },
        "positions": [
            {
                "broker": item["position"].broker,
                "market": item["position"].market,
                "category": item["position"].category,
                "code": item["position"].code,
                "option_id": item["position"].option_id,
                "side": item["position"].side,
                "quantity": C.qty4(item["position"].quantity),
                "cost_basis": C.price4(item["position"].cost_basis),
                "current_price": C.price4(item["position"].current_price),
                "market_value": C.money(item["market_value"]),
                "unrealized": C.money(item["unrealized"]),
                "tax_if_sold_all": C.money(item["tax_if_sold_all"]),
                "recommended_action": item["recommended_action"],
                "recommended_qty": C.qty4(item["recommended_qty"]),
                "recommended_pnl": C.money(item["recommended_pnl"]),
                "recommended_tax": C.money(item["recommended_tax"]),
                "planned_buy_quantity": C.qty4(item["planned_buy_quantity"]),
                "planned_buy_price": C.price4(item["planned_buy_price"]),
                "proforma_avg_cost": C.price4(item["proforma_avg_cost"]),
                "buy_tax_effect_now": C.money(item["buy_tax_effect_now"]),
            }
            for item in pos_results
        ],
        "scenarios": [
            {
                "name": s["name"],
                "label": s["label"],
                "owed": s["owed"],
                "savings": s.get("savings", 0),
                "cash": s.get("cash", {}),
                "cash_rmb": s.get("cash_rmb", 0),
                "deltas": s.get("deltas", {}),
                "actions": {
                    positions[idx].label: C.qty4(qty)
                    for idx, qty in s.get("actions", {}).items()
                },
            }
            for s in scenarios
        ],
        "expected_december": expected,
        "warnings": warnings,
    }

    text = json.dumps(_jsonable(plan), ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)

    if args.report:
        report = build_report(summary, positions, base_by_market, analyses, pos_results,
                              scenarios, as_of, args.cash_needed, warnings)
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(report + "\n", encoding="utf-8")
        print(f"wrote {args.report}")

    if args.xlsx:
        try:
            write_xlsx(args.xlsx, summary, positions, base_by_market, analyses,
                       pos_results, scenarios, as_of, warnings)
            print(f"wrote {args.xlsx}")
        except ImportError:
            print("WARN: openpyxl 未安装，跳过 xlsx", file=sys.stderr)

    return 0


def write_xlsx(path: str, summary: Dict[str, Any], positions: List[Position],
               base_by_market: Dict[str, Dict[str, Any]],
               analyses: Dict[str, Dict[str, Any]],
               pos_results: List[Dict[str, Any]],
               scenarios: List[Dict[str, Any]], as_of: str,
               warnings: List[str]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    font_name = "微软雅黑"
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill("solid", fgColor="1F4E79")
    total_fill = PatternFill("solid", fgColor="FFF2CC")
    section_fill = PatternFill("solid", fgColor="E2EFDA")
    green_fill = PatternFill("solid", fgColor="E2EFDA")
    orange_fill = PatternFill("solid", fgColor="FCE4D6")

    def cell(ws, r, c, v=None, bold=False, fill=None, fmt=None, align="center"):
        x = ws.cell(row=r, column=c)
        if v is not None:
            x.value = v
        x.font = Font(name=font_name, size=10, bold=bold,
                      color="FFFFFF" if fill is header_fill else "000000")
        x.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
        x.border = border
        if fill:
            x.fill = fill
        if fmt:
            x.number_format = fmt

    wb = Workbook()
    ws = wb.active
    ws.title = "税务筹划总览"
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:F1")
    cell(ws, 1, 1, f"{summary.get('year')} 年税务筹划（截至 {as_of}）", bold=True)
    ws["A1"].font = Font(name=font_name, size=14, bold=True)

    r = 3
    cell(ws, r, 1, "市场", bold=True, fill=header_fill)
    cell(ws, r, 2, "币种", bold=True, fill=header_fill)
    cell(ws, r, 3, "已实现盈亏", bold=True, fill=header_fill)
    cell(ws, r, 4, "抵免限额", bold=True, fill=header_fill)
    cell(ws, r, 5, "当前应补", bold=True, fill=header_fill)
    cell(ws, r, 6, "tax-free 收益空间", bold=True, fill=header_fill)
    r += 1
    for market in MARKETS:
        base = base_by_market[market]
        a = analyses[market]
        cell(ws, r, 1, market)
        cell(ws, r, 2, base["currency"])
        cell(ws, r, 3, C.money(base["pnl"]), fmt="#,##0.00")
        cell(ws, r, 4, C.money(base["limit"]), fmt="#,##0.00")
        cell(ws, r, 5, C.money(base["owed"]), fmt="#,##0.00")
        cell(ws, r, 6, C.money(a["tax_free_gain_room"]), fmt="#,##0.00")
        r += 1

    r += 1
    cell(ws, r, 1, "情景", bold=True, fill=header_fill)
    cell(ws, r, 2, "应补税", bold=True, fill=header_fill)
    cell(ws, r, 3, "节省", bold=True, fill=header_fill)
    cell(ws, r, 4, "筹集现金", bold=True, fill=header_fill)
    cell(ws, r, 5, "说明", bold=True, fill=header_fill)
    r += 1
    for s in scenarios:
        cell(ws, r, 1, s["label"])
        cell(ws, r, 2, s["owed"], fmt="#,##0.00")
        cell(ws, r, 3, s.get("savings", 0), fmt="#,##0.00")
        cell(ws, r, 4, s.get("cash_rmb", 0), fmt="#,##0.00")
        cell(ws, r, 5, "")
        r += 1

    ws2 = wb.create_sheet("持仓与动作")
    ws2.sheet_view.showGridLines = False
    headers = ["标的", "市场", "方向", "数量", "成本", "现价", "未实现盈亏",
               "建议", "建议数量", "预计税影响"]
    for c, h in enumerate(headers, 1):
        cell(ws2, 1, c, h, bold=True, fill=header_fill)
    for i, item in enumerate(pos_results, 2):
        p = item["position"]
        cell(ws2, i, 1, f"{p.code}{(' ' + p.option_id) if p.option_id else ''}")
        cell(ws2, i, 2, p.market)
        cell(ws2, i, 3, "空" if p.side == "short" else "多")
        cell(ws2, i, 4, C.qty4(p.quantity), fmt="#,##0.####")
        cell(ws2, i, 5, C.money(p.cost_basis), fmt="#,##0.0000")
        cell(ws2, i, 6, C.money(p.current_price), fmt="#,##0.0000")
        cell(ws2, i, 7, C.money(item["unrealized"]), fmt="#,##0.00")
        cell(ws2, i, 8, item["recommended_action"])
        cell(ws2, i, 9, C.qty4(item["recommended_qty"]), fmt="#,##0.####")
        cell(ws2, i, 10, C.money(item["recommended_tax"]), fmt="#,##0.00")

    ws3 = wb.create_sheet("假设与风险")
    ws3.sheet_view.showGridLines = False
    lines = [
        "本表是税务计算与情景分析，不构成税务意见或投资建议。",
        "财产转让亏损不能抵减股息/利息，也不能结转；超过可抵消额度的亏损会被浪费。",
        "超额境外税额（已缴+结转 > 抵免限额）可以吸收新增收益；tax-free 空间内实现收益不增加税额。",
        "买入本身不产生当年税额；加权平均口径下先买后卖可能递延当年收益，但只是递延。",
        "卖出后立即买回、或仅为税务目的安排交易，可能触发一般反避税条款。",
        "年末汇率和 12 月价格是估计值；请用实际成交价重跑。",
    ]
    for i, line in enumerate(lines, 1):
        ws3.merge_cells(start_row=i, start_column=1, end_row=i, end_column=6)
        cell(ws3, i, 1, line, align="left")
    for warning in warnings:
        i += 1
        ws3.merge_cells(start_row=i, start_column=1, end_row=i, end_column=6)
        cell(ws3, i, 1, f"• {warning}", align="left")

    for sheet in wb.worksheets:
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
    wb.save(path)


if __name__ == "__main__":
    raise SystemExit(main())
