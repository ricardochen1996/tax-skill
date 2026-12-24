#!/usr/bin/env python3
"""Self-test for the overseas-securities-tax engine and parser.

Run:
  python3 scripts/selftest.py

The test uses synthetic data only (no personal information).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402
import compute as compute_mod  # noqa: E402
import plan as plan_mod  # noqa: E402
import parse_longbridge  # noqa: E402


def _txn(**kwargs):
    base = {
        "date": "", "broker": "测试", "market": "美国", "category": "证券",
        "code": "", "name": "", "type": "买入", "currency": "USD",
        "quantity": 0, "price": 0, "gross": 0, "fee": 0, "tax": 0, "remark": "",
    }
    base.update(kwargs)
    return C.normalize_record(base, broker="测试")


def test_engine():
    records = [
        _txn(date="2025-01-01", type="期初结转", code="AAPL", name="苹果",
             quantity=10, price=50, gross=-500),
        _txn(date="2025-01-02", type="买入", code="AAPL", name="苹果",
             quantity=10, price=100, gross=-1000, fee=-1),
        _txn(date="2025-01-10", type="卖出", code="AAPL", name="苹果",
             quantity=-4, price=120, gross=480, fee=-1),
        _txn(date="2025-01-15", type="股息", code="AAPL", name="苹果",
             gross=5, tax=0),
        _txn(date="2025-01-15", type="股息", code="AAPL", name="苹果",
             gross=0, tax=-0.5, remark="分红预扣税"),
        _txn(date="2025-02-01", type="买入", category="期权", code="AAPL250101C100",
             name="AAPL Call", quantity=1, price=2, gross=-200, fee=-1),
        _txn(date="2025-02-02", type="卖出", category="期权", code="AAPL250101C100",
             name="AAPL Call", quantity=-1, price=3, gross=300, fee=-1),
        _txn(date="2025-03-01", type="卖出", code="XYZ", name="XYZ",
             quantity=-5, price=50, gross=250, fee=-1),
        _txn(date="2025-03-05", type="买入", code="XYZ", name="XYZ",
             quantity=5, price=40, gross=-200, fee=-1),
    ]
    fifo = compute_mod.compute(records, "2025", method="fifo",
                               rates={"USD": 7, "HKD": 1}, include_buy_fees=True)
    us_f = fifo["markets"]["美国"]
    # AAPL: sell 4 of the 10-share opening lot @50 -> 479 - 200 = 279
    # option: (300-1) - (200+1) = 98 ; XYZ short: 249 - 201 = 48  => 425
    assert fifo["method"] == "fifo"
    assert abs(us_f["realized_pnl"] - 425.0) < 0.01, us_f["realized_pnl"]
    assert abs(us_f["dividends"] - 5.0) < 0.01
    assert abs(us_f["withheld"] - 0.5) < 0.01
    assert abs(us_f["credit_limit"] - 602.0) < 0.01, us_f["credit_limit"]
    assert abs(us_f["owed"] - 598.5) < 0.01, us_f["owed"]
    assert all(i["method_used"] == "fifo" for i in fifo["instruments"])
    # Option must be a separate instrument, not merged into AAPL stock.
    aapl = [i for i in fifo["instruments"] if i["code"] in ("AAPL", "AAPL250101C100")]
    assert len(aapl) == 2, [(i["code"], i["category"], i["instrument"]) for i in aapl]
    assert {i["category"] for i in aapl} == {"证券", "期权"}
    # The old weighted-average method is removed: asking for it must fail.
    try:
        compute_mod.compute(records, "2025", method="weighted", rates={"USD": 7, "HKD": 1})
    except ValueError:
        pass
    else:
        raise AssertionError("weighted-average method should have been removed")


def test_funds_included_by_default():
    """货币基金/基金份额默认计入，按基金份额买卖归入财产转让所得；--exclude-funds 可排除。"""
    records = [
        _txn(date="2025-01-03", type="买入", category="基金", code="HK0000584737",
             name="某货币基金", quantity=100, price=1.0, gross=-100),
        _txn(date="2025-06-03", type="卖出", category="基金", code="HK0000584737",
             name="某货币基金", quantity=-100, price=1.1, gross=110),
    ]
    s = compute_mod.compute(records, "2025", method="fifo", rates={"USD": 7.0, "HKD": 0.91},
                            include_buy_fees=True)
    us = s["markets"]["美国"]
    assert s["settings"]["include_funds"] is True
    assert abs(us["realized_pnl"] - 10.0) < 0.01, us["realized_pnl"]
    assert abs(us["property_tax"] - 14.0) < 0.01, us["property_tax"]  # 10 * 7 * 20%
    s2 = compute_mod.compute(records, "2025", method="fifo", rates={"USD": 7.0, "HKD": 0.91},
                             include_buy_fees=True, include_funds=False)
    assert abs(s2["markets"]["美国"]["realized_pnl"]) < 0.01
    assert any("已排除" in w for w in s2["warnings"])


def test_parser():
    text = """2025.01.02 2025.01.03 OS1 买入 苹果 10.00 100.00 1,000.00 -1,001.00
下单时间 成交时间 数量 平均价格
10:00:00 EST 10:00:01 EST 10.00 100.00
佣金 1.00
2025.01.05 现金分红 AAPL.US Cash Dividend: 0.5 USD per Share , 5.00
2025.01.05 公司行动其他费用 AAPL.US Cash Dividend: 0.5 USD per Share -0.50
2025.04.28 期权行权 \x01 \x01ABC\x01260116\x01200\x01Put 1.00
"""
    records, warnings = parse_longbridge.parse_statement(
        text, "202501", "长桥", ticker_map={"苹果": "AAPL"}
    )
    types = sorted(r["type"] for r in records)
    assert types == ["买入", "买入", "股息", "股息"], types
    trade = [r for r in records if r["type"] == "买入"][0]
    assert trade["code"] == "AAPL"
    assert abs(trade["gross"] + 1000) < 0.01
    assert abs(trade["fee"] + 1) < 0.01, trade["fee"]
    dividends = [r for r in records if r["type"] == "股息"]
    assert any(abs(r["gross"] - 5) < 0.01 for r in dividends)
    assert any(abs(r["tax"] + 0.5) < 0.01 for r in dividends)
    option = [r for r in records if r["category"] == "期权"][0]
    assert option["code"] == "ABC"
    assert option["option_id"] == "260116 200 Put"
    assert option["quantity"] == 1
    assert not warnings, warnings


def test_category_inference():
    # Legacy Longbridge option: stock code reused, 100x multiplier.
    option = C.normalize_record({
        "date": "2025-01-01", "code": "XYZ", "name": "XYZ",
        "type": "买入", "quantity": 1, "price": 0.19, "gross": -19,
    })
    assert option["category"] == "期权", option["category"]
    stock = C.normalize_record({
        "date": "2025-01-01", "code": "XYZ", "name": "某科技",
        "type": "买入", "quantity": 100, "price": 4.0, "gross": -400,
    })
    assert stock["category"] == "证券", stock["category"]


def _summary_for_plan(pnl=0.0, dividends=0.0, interest=0.0,
                      withheld=0.0, refund=0.0, rate=7.0) -> dict:
    return {
        "year": "2026",
        "method": "fifo",
        "settings": {"tax_rate": 0.20, "floor_negative": True},
        "rates": {"USD": rate, "HKD": 0.91},
        "markets": {
            "美国": {
                "currency": "USD", "rate": rate, "dividends": dividends,
                "interest": interest, "realized_pnl": pnl, "withheld": withheld,
                "refund": refund, "net_paid": max(0.0, withheld - refund),
                "carry_in_rmb": 0.0,
            },
            "香港": {
                "currency": "HKD", "rate": 0.91, "dividends": 0.0,
                "interest": 0.0, "realized_pnl": 0.0, "withheld": 0.0,
                "refund": 0.0, "net_paid": 0.0, "carry_in_rmb": 0.0,
            },
        },
    }


def _position(**kwargs):
    base = {
        "broker": "测试", "market": "美国", "category": "证券", "code": "T",
        "name": "T", "currency": "USD", "side": "long", "quantity": 100,
        "cost_basis": 10, "current_price": 10,
    }
    base.update(kwargs)
    return plan_mod.Position(
        broker=base["broker"], market=base["market"], category=base["category"],
        code=base["code"], name=base["name"], currency=base["currency"],
        side=base["side"], quantity=C.dec(base["quantity"]),
        cost_basis=C.dec(base["cost_basis"]), current_price=C.dec(base["current_price"]),
        multiplier=C.dec(base.get("multiplier", 1)),
        option_id=base.get("option_id", ""),
        lots=base.get("lots", []),
    )


def test_plan_tax_chain():
    # 1,000 dividends, 300 withheld, 7.0 FX => limit 1,400, paid 2,100,
    # so 500 USD of gains are tax-free and 700 RMB of credit carries out.
    base = compute_mod.market_tax(
        "USD", 7.0, C.D("1000"), C.D("0"), C.D("0"), C.D("300"), C.D("0"),
        tax_rate=0.20,
    )
    assert abs(float(base["limit"]) - 1400) < 0.01
    assert abs(float(base["paid_rmb"]) - 2100) < 0.01
    assert abs(float(base["owed"])) < 0.01
    assert abs(float(base["carry_out"]) - 700) < 0.01
    at_500 = compute_mod.market_tax(
        "USD", 7.0, C.D("1000"), C.D("0"), C.D("500"), C.D("300"), C.D("0"),
        tax_rate=0.20,
    )
    assert abs(float(at_500["owed"])) < 0.01
    at_1000 = compute_mod.market_tax(
        "USD", 7.0, C.D("1000"), C.D("0"), C.D("1000"), C.D("300"), C.D("0"),
        tax_rate=0.20,
    )
    assert abs(float(at_1000["owed"]) - 700) < 0.01


def test_plan_credit_room():
    summary = _summary_for_plan(pnl=0, dividends=1000, withheld=300, rate=7.0)
    base = plan_mod.base_tax_for_market(summary, "美国", {"USD": 7.0, "HKD": 0.91})
    analysis = plan_mod.country_analysis(base)
    assert abs(float(analysis["tax_free_gain_room"]) - 500) < 0.01
    assert abs(float(analysis["loss_offset_room"])) < 0.01
    pos = _position(code="AAA", quantity=100, cost_basis=10, current_price=15)
    item = plan_mod.position_analysis(pos, base, analysis, 0, "fifo")
    assert item["recommended_action"] == "sell_tax_free"
    assert abs(float(item["recommended_qty"]) - 100) < 0.01
    assert abs(float(item["recommended_tax"])) < 0.01


def test_plan_loss_room_cap():
    summary = _summary_for_plan(pnl=4000.0, rate=7.0)
    base = plan_mod.base_tax_for_market(summary, "美国", {"USD": 7.0, "HKD": 0.91})
    analysis = plan_mod.country_analysis(base)
    positions = [
        _position(code="L1", quantity=1000, cost_basis=10, current_price=7),
        _position(code="L2", quantity=1000, cost_basis=10, current_price=7),
    ]
    result = plan_mod.scenario_harvest(
        positions, {"美国": base, "香港": plan_mod.base_tax_for_market(
            summary, "香港", {"USD": 7.0, "HKD": 0.91})},
        {"美国": analysis, "香港": plan_mod.country_analysis(
            plan_mod.base_tax_for_market(summary, "香港", {"USD": 7.0, "HKD": 0.91}))},
        0, "fifo", 1.0,
    )
    # First loss consumes 3,000 of the 4,000 room; the second sells only
    # enough (339 -> rounded up to 340) to finish the offset.
    assert result["actions"][0] == C.D("1000")
    assert result["actions"][1] == C.D("334")


def test_plan_fifo_and_short():
    fifo = _position(code="F", quantity=200, cost_basis=15, current_price=25,
                     lots=[{"quantity": C.D("100"), "cost": C.D("10")},
                           {"quantity": C.D("100"), "cost": C.D("20")}])
    realized = plan_mod.realized_for_quantity(fifo, C.D("200"), 0, "fifo")
    assert abs(float(realized) - 2000) < 0.01
    short = _position(code="S", side="short", quantity=100,
                      cost_basis=50, current_price=40)
    assert abs(float(short.unrealized) - 1000) < 0.01
    assert abs(float(plan_mod.realized_for_quantity(short, C.D("100"), 0, "fifo")) - 1000) < 0.01


if __name__ == "__main__":
    test_engine()
    test_funds_included_by_default()
    test_parser()
    test_category_inference()
    test_plan_tax_chain()
    test_plan_credit_room()
    test_plan_loss_room_cap()
    test_plan_fifo_and_short()
    print("selftest OK")
