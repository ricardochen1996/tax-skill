#!/usr/bin/env python3
"""Shared helpers for the overseas-securities-tax skill.

No third-party dependencies. Python 3.9+.
"""
from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

D = Decimal
TWOPL = D("0.01")
FOURPL = D("0.0001")

TRADE_TYPES = {"买入", "卖出", "行权买入", "行权卖出", "期初结转", "送股"}
CASH_TYPES = {"股息", "利息"}
ALL_TYPES = TRADE_TYPES | CASH_TYPES

# CJK radicals that NFKC does not fold (mostly U+2E80-U+2EFF).
_RADICALS = {
    "⻓": "长", "⻔": "门", "⻢": "马", "⻋": "车", "⻅": "见",
    "⻉": "贝", "⻛": "风", "⻜": "飞", "⻥": "鱼", "⻦": "鸟",
    "⻰": "龙", "⻨": "麦", "⻩": "黄", "⻬": "齐", "⻮": "齿",
    "⻳": "龟", "⻄": "西", "⻘": "青", "⻙": "韦",
}


def normalize_text(value: Any) -> str:
    """Normalize statement text: NFKC, odd spaces, full-width punctuation."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    for src, dst in _RADICALS.items():
        text = text.replace(src, dst)
    text = (
        text.replace(" ", " ")
        .replace("　", " ")
        .replace("−", "-")
        .replace("—", "-")
        .replace("–", "-")
    )
    # PDF extractors frequently insert control characters (\x01 etc.) where
    # the original had spaces.  Treat them as whitespace, then collapse runs.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    # pypdf sometimes inserts a space inside a number: "6 .16", "48 ,505.37".
    text = re.sub(r"(?<=\d)\s+(?=[.,]\d)", "", text)
    return text


def dec(value: Any, default: str = "0") -> Decimal:
    """Parse a number that may contain commas, spaces, currency marks or dashes."""
    if value is None:
        return D(default)
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return D(int(value))
    if isinstance(value, (int, float)):
        return D(str(value))
    text = normalize_text(value)
    text = (
        text.replace(",", "")
        .replace("，", "")
        .replace("HK$", "")
        .replace("US$", "")
        .replace("$", "")
        .replace("¥", "")
        .replace("￥", "")
        .strip()
    )
    if text in ("", "-", "--", "N/A", "n/a", "None", "null"):
        return D(default)
    text = re.sub(r"[^0-9eE+\-.]", "", text)
    try:
        return D(text)
    except Exception:
        return D(default)


def money(value: Any) -> float:
    return float(dec(value).quantize(TWOPL, rounding=ROUND_HALF_UP))


def price4(value: Any) -> float:
    return float(dec(value).quantize(FOURPL, rounding=ROUND_HALF_UP))


def qty4(value: Any) -> float:
    return float(dec(value).quantize(FOURPL, rounding=ROUND_HALF_UP))


def iso_date(value: Any) -> str:
    """Accept YYYY-MM-DD, YYYY.MM.DD, YYYYMMDD, YYYY/MM/DD."""
    text = normalize_text(value).strip()
    m = re.search(r"(\d{4})[./-]?(\d{2})[./-]?(\d{2})", text)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return text[:10]


def infer_market(record: Dict[str, Any]) -> str:
    market = normalize_text(record.get("market")).strip()
    if market in ("美国", "香港"):
        return market
    code = normalize_text(record.get("code")).upper()
    currency = normalize_text(record.get("currency")).upper()
    if code.endswith(".HK") or re.fullmatch(r"\d{4,5}\.HK", code):
        return "香港"
    if currency == "HKD":
        return "香港"
    return "美国"


def infer_currency(record: Dict[str, Any]) -> str:
    currency = normalize_text(record.get("currency")).upper().strip()
    if currency in ("USD", "HKD"):
        return currency
    market = infer_market(record)
    return "HKD" if market == "香港" else "USD"


_OPTION_CODE_RE = re.compile(
    r"^[A-Z0-9.]+\d{6}[CP]\d+(?:\.\d+)?$"  # e.g. XYZ250905P200
)
_OPTION_DESC_RE = re.compile(
    r"(?:\d{6}\s*\d+(?:\.\d+)?\s*(?:Call|Put))|(?:\b(?:Call|Put)\b)",
    re.IGNORECASE,
)


def infer_category(record: Dict[str, Any]) -> str:
    """Return 证券 / 期权 / 基金.

    Legacy JSON has no category field.  Options from Longbridge keep the
    underlying code (e.g. XYZ) but their gross/qty is price * 100, so the
    multiplier check below separates them from the underlying stock.
    """
    explicit = normalize_text(record.get("category")).strip()
    if explicit in ("证券", "期权", "基金"):
        return explicit

    code = normalize_text(record.get("code")).upper()
    name = normalize_text(record.get("name"))
    text = f"{code} {name}"

    if code.startswith("HK0000") or "基金" in text or "货币" in name:
        return "基金"
    if _OPTION_CODE_RE.fullmatch(code) or _OPTION_DESC_RE.search(name):
        return "期权"

    quantity = dec(record.get("quantity"))
    gross = dec(record.get("gross"))
    px = dec(record.get("price"))
    if quantity != 0 and gross != 0 and px > 0:
        unit = abs(gross) / abs(quantity)
        # Option contracts are usually quoted per share but billed with a
        # 100x multiplier.  Accept a 0.5% tolerance.
        if abs(unit - px) > max(D("0.02"), px * D("0.05")) and abs(
            unit - px * 100
        ) <= max(D("0.05"), px * D("5")):
            return "期权"
    return "证券"


def option_key(record: Dict[str, Any]) -> str:
    """Build a stable key that keeps different option contracts apart.

    Longbridge sometimes prints the full contract code (XYZ251114C200) and
    sometimes only the underlying (XYZ) plus a descriptor (251114 200 Call).
    Normalise both to ``UNDERLYING|OPT|descriptor`` so the opening trade and
    the exercise/expiry close land in the same instrument.
    """
    code = normalize_text(record.get("code")).upper() or "UNKNOWN"
    desc = normalize_text(record.get("option_id") or record.get("name")).strip()
    desc = re.sub(r"\s+", " ", desc)
    match = _OPTION_CODE_RE.fullmatch(code)
    if match:
        underlying = re.sub(r"\d{6}[CP].*$", "", code) or code
        if desc and desc.upper() != code:
            return f"{underlying}|OPT|{desc}"
        return f"{underlying}|OPT|{code}"
    if not desc or desc.upper() == code:
        return f"{code}|OPT"
    return f"{code}|OPT|{desc}"


def instrument_key(record: Dict[str, Any]) -> str:
    category = infer_category(record)
    code = normalize_text(record.get("code")).upper()
    if category == "期权":
        return option_key(record)
    if category == "基金":
        return f"{code or 'UNKNOWN'}|FUND"
    return code or normalize_text(record.get("name")) or "UNKNOWN"


def record_year(record: Dict[str, Any]) -> Optional[str]:
    date = iso_date(record.get("date"))
    return date[:4] if re.match(r"^\d{4}-\d{2}-\d{2}$", date) else None


def _normalize_type(raw_type: Any) -> Tuple[str, str]:
    """Map broker vocabulary to canonical type + optional position effect."""
    text = normalize_text(raw_type).strip()
    mapping = {
        "买⼊": ("买入", ""),
        "买入": ("买入", ""),
        "买入开仓": ("买入", "开仓"),
        "买入平仓": ("买入", "平仓"),
        "平仓买入": ("买入", "平仓"),
        "卖⼊": ("卖出", ""),
        "卖出": ("卖出", ""),
        "卖出开仓": ("卖出", "开仓"),
        "卖出平仓": ("卖出", "平仓"),
        "沽空卖出": ("卖出", "开仓"),
        "卖空": ("卖出", "开仓"),
        "行权买入": ("行权买入", ""),
        "行权卖出": ("行权卖出", ""),
        "期初结转": ("期初结转", ""),
        "送股": ("送股", ""),
        "股息": ("股息", ""),
        "分红": ("股息", ""),
        "红利": ("股息", ""),
        "利息": ("利息", ""),
    }
    if text in mapping:
        return mapping[text]
    # Tolerate line-break or spacing artifacts in statement text.
    compact = re.sub(r"\s+", "", text)
    if compact in mapping:
        return mapping[compact]
    if "期初" in compact:
        return "期初结转", ""
    if "行权" in compact and "买" in compact:
        return "行权买入", ""
    if "行权" in compact and "卖" in compact:
        return "行权卖出", ""
    if "买入" in compact:
        return "买入", "开仓" if "开仓" in compact else ("平仓" if "平仓" in compact else "")
    if "卖出" in compact or "沽空" in compact:
        return "卖出", "开仓" if ("开仓" in compact or "沽空" in compact) else ("平仓" if "平仓" in compact else "")
    if "股息" in compact or "分红" in compact or "红利" in compact:
        return "股息", ""
    if "利息" in compact:
        return "利息", ""
    return compact, ""


def normalize_record(raw: Dict[str, Any], broker: str = "", seq: int = 0) -> Dict[str, Any]:
    """Normalize one transaction to the canonical schema used by the engine."""
    record = dict(raw)
    record["date"] = iso_date(record.get("date"))
    record["broker"] = normalize_text(record.get("broker") or broker).strip()
    record["code"] = normalize_text(record.get("code")).strip()
    record["name"] = normalize_text(record.get("name")).strip()
    record["remark"] = normalize_text(record.get("remark")).strip()
    record["market"] = infer_market(record)
    record["currency"] = infer_currency(record)

    tx_type, effect = _normalize_type(record.get("type"))
    record["type"] = tx_type
    if effect:
        record["effect"] = effect

    record["quantity"] = dec(record.get("quantity"))
    record["price"] = dec(record.get("price"))
    record["gross"] = dec(record.get("gross"))
    record["fee"] = dec(record.get("fee"))
    record["tax"] = dec(record.get("tax"))
    record["category"] = infer_category(record)
    record["instrument"] = instrument_key(record)
    record["seq"] = int(record.get("seq", seq) or seq)
    return record


def load_transactions(path: str | Path) -> List[Dict[str, Any]]:
    """Load JSON in any of the shapes this skill has used.

    Accepted:
      * [ {transaction}, ... ]
      * {"transactions": [ ... ]}
      * {"2024_长桥": [ ... ], "2025_富途": [ ... ]}   (legacy)
      * {"2024": [ ... ], "2025": [ ... ]}
    """
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    records: List[Dict[str, Any]] = []

    def add_many(items: Iterable[Dict[str, Any]], broker: str = "") -> None:
        for i, item in enumerate(items):
            records.append(normalize_record(item, broker=broker, seq=len(records) + i))

    if isinstance(data, list):
        add_many(data)
    elif isinstance(data, dict) and isinstance(data.get("transactions"), list):
        add_many(data["transactions"])
    elif isinstance(data, dict):
        for key, items in data.items():
            if not isinstance(items, list):
                continue
            broker = ""
            if "_" in key:
                broker = key.split("_", 1)[1]
            add_many(items, broker=broker)
    else:
        raise ValueError(f"Unsupported transactions JSON shape: {type(data).__name__}")

    # Stable ordering: date, broker, source order.
    records.sort(key=lambda r: (r["date"], r["broker"], r["seq"]))
    return records


def filter_year(records: Iterable[Dict[str, Any]], year: str) -> List[Dict[str, Any]]:
    return [r for r in records if record_year(r) == year]


def records_to_json(records: Iterable[Dict[str, Any]], path: str | Path) -> None:
    out = []
    for r in records:
        item = dict(r)
        for key in ("quantity", "price", "gross", "fee", "tax"):
            item[key] = float(dec(item[key]))
        if isinstance(item.get("lots"), list):
            item["lots"] = [
                {
                    **lot,
                    "quantity": float(dec(lot.get("quantity", lot.get("qty", 0)))),
                    "cost": float(dec(lot.get("cost", lot.get("gross", 0)))),
                    "unit_cost": float(dec(lot.get("unit_cost", 0))),
                }
                for lot in item["lots"]
            ]
        out.append(item)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)


def validation_warnings(records: Iterable[Dict[str, Any]]) -> List[str]:
    warnings: List[str] = []
    for r in records:
        label = f"{r.get('date')} {r.get('broker')} {r.get('code')} {r.get('type')}"
        if r["type"] not in ALL_TYPES:
            warnings.append(f"{label}: 未知交易类型 {r['type']!r}")
        if r["type"] in ("买入", "行权买入", "期初结转") and dec(r["quantity"]) < 0:
            warnings.append(f"{label}: 买入/期初数量为负")
        if r["type"] in ("卖出", "行权卖出") and dec(r["quantity"]) > 0:
            warnings.append(f"{label}: 卖出数量为正")
        if dec(r["fee"]) > 0:
            warnings.append(f"{label}: 手续费为正，将按绝对值计入")
        if dec(r["tax"]) > 0 and r["type"] != "股息":
            warnings.append(f"{label}: 非股息记录出现正税额（退税？）")
        if r["market"] == "香港" and r["currency"] != "HKD":
            warnings.append(f"{label}: 香港市场但币种为 {r['currency']}")
        if r["market"] == "美国" and r["currency"] != "USD":
            warnings.append(f"{label}: 美国市场但币种为 {r['currency']}")
        if (r["type"] in TRADE_TYPES and r["category"] != "基金"
                and not r["code"] and dec(r.get("quantity")) != 0):
            warnings.append(f"{label}: 交易缺少证券代码")
    return warnings


def dsum(values: Iterable[Any]) -> Decimal:
    total = D("0")
    for value in values:
        total += dec(value)
    return total


def fmt_amount(value: Any, places: int = 2) -> str:
    quant = D("1").scaleb(-places)
    return f"{dec(value).quantize(quant, rounding=ROUND_HALF_UP):,}"
