#!/usr/bin/env python3
"""Parse Longbridge (长桥) monthly statements into canonical transactions.

Input can be:
  * a JSON mapping month -> extracted text (the format used in the source
    material, e.g. changqiao_full_text.json),
  * a directory of .txt files, or
  * a directory of monthly PDFs (text is extracted with pdftotext or pypdf).

The parser understands the statement's trade section, fund section, cash
activities, dividends/withholding, interest and IPO allotments.  It is
deliberately conservative: cash transfers, currency conversions, fund
sweeps (余额通) and IPO application/refund movements are not emitted as
taxable trades.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

D = C.D


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------
def extract_pdf_text(path: str | Path) -> str:
    """Extract text from a PDF using the first available tool."""
    path = Path(path)
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            check=True, capture_output=True, text=True,
        )
        if proc.stdout.strip():
            return proc.stdout
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    try:
        from pypdf import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        return "\n---PAGE---\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        pass
    raise RuntimeError(
        f"无法提取 PDF 文本: {path}\n"
        "请安装 poppler (pdftotext) 或 pypdf:\n"
        "  brew install poppler    # macOS\n"
        "  pip install pypdf\n"
        "也可以先用其他工具转成 .txt 再传给 --text-dir。"
    )


def load_texts(source: str | Path, broker: str = "长桥") -> Dict[str, str]:
    """Return {YYYYMM: text} from a JSON mapping, a text dir or a PDF dir."""
    source = Path(source)
    if source.is_file() and source.suffix.lower() == ".json":
        with open(source, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        texts: Dict[str, str] = {}
        for key, text in data.items():
            month = _month_from_key(str(key))
            if month and isinstance(text, str):
                texts[month] = text
        return texts
    if source.is_dir():
        files = [p for p in source.iterdir() if p.is_file()]
        pdfs = [p for p in files if p.suffix.lower() == ".pdf"]
        texts_files = [p for p in files if p.suffix.lower() in (".txt", ".text")]
        # Prefer decrypted copies and never parse both copies of a month.
        chosen: Dict[str, Path] = {}
        for p in sorted(pdfs):
            month = _month_from_name(p.name)
            if not month:
                continue
            if month in chosen and "decrypted" in chosen[month].name.lower() and "decrypted" not in p.name.lower():
                continue
            if month not in chosen or "decrypted" in p.name.lower():
                chosen[month] = p
        out: Dict[str, str] = {}
        for month, p in chosen.items():
            out[month] = extract_pdf_text(p)
        for p in sorted(texts_files):
            month = _month_from_name(p.name)
            if month and month not in out:
                out[month] = p.read_text(encoding="utf-8", errors="replace")
        return out
    if source.is_file() and source.suffix.lower() in (".txt", ".text"):
        month = _month_from_name(source.name)
        return {month: source.read_text(encoding="utf-8", errors="replace")} if month else {}
    raise ValueError(f"不支持的输入: {source}")


def _month_from_key(key: str) -> Optional[str]:
    m = re.search(r"(20\d{2})[-_]?(0[1-9]|1[0-2])", key)
    return f"{m.group(1)}{m.group(2)}" if m else None


def _month_from_name(name: str) -> Optional[str]:
    m = re.search(r"(20\d{2})[-_]?(0[1-9]|1[0-2])", name)
    return f"{m.group(1)}{m.group(2)}" if m else None


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------
TRADE_RE = re.compile(
    r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+"
    r"(?P<settle>\d{4}\.\d{2}\.\d{2})\s+"
    r"(?P<order>\S+)\s+"
    r"(?P<action>买入|卖出|沽空卖出|平仓买入|行权买入|行权卖出)\s+"
    r"(?P<rest>.+)$"
)
CASH_RE = re.compile(
    r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+(?P<desc>.+?)\s+"
    r"(?P<amount>-?[\d,]+(?:\.\d+)?)$"
)
PAGE_HEADER_RE = re.compile(
    r"(综合账户月结单|Page\s+\d+\s+of\s+\d+|^---PAGE---$|^第\s*\d+\s*页|"
    r"证券及期货事务监察委员会|^地址[:：]|^电邮[:：]|^电话[:：]|^传真[:：])"
)
FEE_LABEL_RE = re.compile(
    r"^(佣金|平台费|交收费|证券交易委员会费|交易活动收费|其他交易费用|"
    r"印花税|交易征费|交易费|会财局交易征费|期权清算费|期权监管费|"
    r"期权交易所费用|经手费|证管费|过户费|证券组合费|交易系统使用费|"
    r"结算费|财务汇报局交易征费|交易所费用|清算费|监管费)\s*(.*)$"
)
OPTION_DESC_RE = re.compile(
    r"^(\d{6})\s+(\d+(?:\.\d+)?)\s+(Call|Put)$", re.IGNORECASE
)
OPTION_INLINE_RE = re.compile(r"\b(\d{6})\s+(\d+(?:\.\d+)?)\s+(Call|Put)\b", re.IGNORECASE)

TRADE_START_RE = re.compile(
    r"^\d{4}\.\d{2}\.\d{2}\s+\d{4}\.\d{2}\.\d{2}\s+\S+\s+"
    r"(?:买入|卖出|沽空卖出|平仓买入|行权买入|行权卖出)\s+"
)
TAIL4_RE = re.compile(
    r"(?P<name>.*?)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+"
    r"(?P<price>[\d,]+(?:\.\d+)?)\s+(?P<amount>-?[\d,]+(?:\.\d+)?)\s+"
    r"(?P<net>-?[\d,]+(?:\.\d+)?)$"
)
TAIL3_RE = re.compile(
    r"(?P<name>.*?)\s+(?P<qty>[\d,]+(?:\.\d+)?)\s+"
    r"(?P<price>[\d,]+(?:\.\d+)?)\s+(?P<amount>-?[\d,]+(?:\.\d+)?)$"
)
AMOUNT_END_RE = re.compile(r"-?[\d,]+\.\d+$")


def _has_trade_tail(text: str) -> bool:
    return bool(TAIL4_RE.search(text) or TAIL3_RE.search(text))


def _repair_cash_amount(text: str) -> str:
    """Repair pypdf splitting a cash amount like ``Held:50 1 2.00``."""
    if "Held:" in text:
        text = re.sub(r"(Held:\d+)\s+(\d)\s+(\d+\.\d+)$", r"\1 \2\3", text)
    return text


def _join_logical_lines(lines: List[str]) -> List[str]:
    """Join physical lines that belong to one trade or cash record.

    pdftotext keeps a trade on one line; pypdf often breaks the name and the
    numeric tail onto separate lines.  The rest of the parser works on
    logical lines, so both layouts produce the same records.
    """
    out: List[str] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if TRADE_START_RE.match(s) and not _has_trade_tail(s):
            parts = [s]
            j = i + 1
            while j < len(lines) and len(parts) < 6:
                nxt = lines[j].strip()
                if (not nxt or TRADE_START_RE.match(nxt) or _is_fee_line(nxt)
                        or nxt.startswith("下单时间") or _is_page_noise(nxt)):
                    break
                parts.append(nxt)
                j += 1
                if _has_trade_tail(" ".join(parts)):
                    break
            out.append(" ".join(parts))
            i = j
            continue
        # A dated cash line whose amount was pushed to a following line.
        s = _repair_cash_amount(s)
        if (re.match(r"^\d{4}\.\d{2}\.\d{2}\s+\S", s)
                and not TRADE_START_RE.match(s)
                and not AMOUNT_END_RE.search(s)):
            parts = [s]
            j = i + 1
            while j < len(lines) and len(parts) < 4:
                nxt = lines[j].strip()
                if (not nxt or re.match(r"^\d{4}\.\d{2}\.\d{2}", nxt)
                        or _is_fee_line(nxt) or _is_page_noise(nxt)
                        or _looks_like_section(nxt)):
                    break
                parts.append(nxt)
                j += 1
                if AMOUNT_END_RE.search(" ".join(parts)):
                    break
            out.append(" ".join(parts))
            i = j
            continue
        out.append(s)
        i += 1
    return out


def _tokens(text: str) -> List[str]:
    return re.findall(r"-?[\d,]+(?:\.\d+)?", text)


def _parse_trade_line(line: str) -> Optional[Dict[str, Any]]:
    m = TRADE_RE.match(line)
    if not m:
        return None
    rest = m.group("rest").strip()
    # Try 4 trailing numbers (stock/option), then 3 (fund).
    tail4 = TAIL4_RE.match(rest)
    tail3 = TAIL3_RE.match(rest)
    use = tail4 or tail3
    if not use:
        return None
    return {
        "date": C.iso_date(m.group("date")),
        "settle": C.iso_date(m.group("settle")),
        "order": m.group("order"),
        "action": m.group("action"),
        "name": use.group("name").strip(" -"),
        "quantity_raw": C.dec(use.group("qty")),
        "price": C.dec(use.group("price")),
        "amount": C.dec(use.group("amount")),
        "net": C.dec(use.group("net")) if "net" in use.groupdict() else None,
        "has_net": bool(tail4),
    }


def _is_page_noise(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if PAGE_HEADER_RE.search(s):
        return True
    if re.fullmatch(r"\d{4}\.\d{2}", s):
        return True
    if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", s):
        return True
    if re.match(r"^\d+\.\s", s):
        return True
    if re.fullmatch(r"[-—=]{3,}", s):
        return True
    return False


def _looks_like_section(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    headers = (
        "投资组合", "交易活动", "基金交易详情", "现金活动", "公司行动",
        "IPO认购详情", "备注", "账户信息", "风险披露", "重要提示",
    )
    return any(s.startswith(h) for h in headers)


def _is_fee_line(line: str) -> bool:
    return bool(FEE_LABEL_RE.match(line.strip()))


def _sum_fee_line(line: str) -> C.Decimal:
    m = FEE_LABEL_RE.match(line.strip())
    if not m:
        return C.D("0")
    values = _tokens(m.group(2))
    return sum((abs(C.dec(v)) for v in values), C.D("0"))


def _collect_name_and_fees(
    lines: List[str], start: int
) -> Tuple[List[str], List[C.Decimal], int]:
    """After a trade line: consume name continuations/option descriptor, then fees."""
    extra_names: List[str] = []
    fees: List[C.Decimal] = []
    i = start
    # Name continuation / option descriptor (max 3 lines before 下单时间)
    while i < len(lines) and len(extra_names) < 3:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("下单时间"):
            i += 1
            # The next line is the execution detail (times and quantity).
            if i < len(lines) and re.search(r"\d{1,2}:\d{2}:\d{2}", lines[i]):
                i += 1
            break
        if _is_fee_line(s):
            break
        if OPTION_DESC_RE.match(s):
            extra_names.append(s)
            i += 1
            continue
        if any(k in s for k in ("基金", "Accumulation", "Acc")) and not _is_page_noise(s):
            extra_names.append(s)
            i += 1
            continue
        if not re.search(r"\d", s) and not _is_page_noise(s) and not _looks_like_section(s):
            extra_names.append(s)
            i += 1
            continue
        break

    # Fees: continue until a new date/section; skip page decorations.
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if TRADE_RE.match(s) or CASH_RE.match(s):
            break
        if _looks_like_section(s):
            break
        if _is_fee_line(s):
            fees.append(_sum_fee_line(s))
            i += 1
            continue
        if re.search(r"\d{1,2}:\d{2}:\d{2}", s):
            i += 1
            continue
        if _is_page_noise(s):
            i += 1
            continue
        # A line that is neither a fee nor decoration ends this trade block.
        break
    return extra_names, fees, i


def _normalize_code(raw: str) -> str:
    code = C.normalize_text(raw).upper().strip().strip(",.")
    if code.endswith(".US"):
        return code[:-3]
    if code.endswith(".HK"):
        digits = code[:-3]
        if digits.isdigit():
            return f"{int(digits):05d}.HK"
        return code
    return code


def _extract_code_from_text(text: str) -> str:
    m = re.search(r"([A-Z][A-Z0-9.]{0,9})\.(US|HK)", text)
    if m:
        return _normalize_code(f"{m.group(1)}.{m.group(2)}")
    m = re.search(r"Reversal\s+([A-Z0-9.]{1,10})\s+Withholding", text, re.I)
    if m:
        return _normalize_code(m.group(1))
    m = re.search(r"\b([A-Z]{1,5})\s+US\b", text)
    if m:
        return _normalize_code(m.group(1))
    return ""


def _category_for(name: str, code: str, unit: C.Decimal, price: C.Decimal) -> str:
    text = f"{name} {code}"
    if "基金" in text or "Accumulation" in text or code.startswith("HK0000"):
        return "基金"
    if OPTION_INLINE_RE.search(name) or OPTION_DESC_RE.match(name.strip()):
        return "期权"
    if re.search(r"\b(Call|Put)\b", name, re.I):
        return "期权"
    if price > 0 and unit > 0:
        if abs(unit - price) > max(C.D("0.02"), price * C.D("0.05")) and abs(
            unit - price * 100
        ) <= max(C.D("0.05"), price * C.D("5")):
            return "期权"
    return "证券"


def _standard_record(
    trade: Dict[str, Any],
    extra_names: List[str],
    fees: List[C.Decimal],
    month: str,
    broker: str,
    seq: int,
    fee_source: str = "net",
) -> Dict[str, Any]:
    action = trade["action"]
    type_map = {
        "买入": "买入",
        "卖出": "卖出",
        "沽空卖出": "卖出",
        "平仓买入": "买入",
        "行权买入": "行权买入",
        "行权卖出": "行权卖出",
    }
    tx_type = type_map[action]
    name = trade["name"]
    option_desc = ""
    for extra in extra_names:
        name = f"{name} {extra}".strip()
        if OPTION_DESC_RE.match(extra.strip()):
            option_desc = extra.strip()
    if not option_desc:
        inline = OPTION_INLINE_RE.search(name)
        if inline:
            option_desc = f"{inline.group(1)} {inline.group(2)} {inline.group(3)}"
    quantity = abs(trade["quantity_raw"])
    if tx_type in ("卖出", "行权卖出"):
        quantity = -quantity
    amount = trade["amount"]
    if tx_type in ("买入", "行权买入"):
        gross = -abs(amount)
    else:
        gross = abs(amount)
    unit = abs(amount) / abs(trade["quantity_raw"]) if trade["quantity_raw"] else C.D("0")
    category = _category_for(name, "", unit, trade["price"])
    code = ""
    # Code is usually not printed on the trade line; derive from names when
    # possible (e.g. "JKL.US" in a dividend, or an option descriptor).
    if OPTION_DESC_RE.match(option_desc):
        category = "期权"
    fee_total = sum(fees, C.D("0"))
    net = trade.get("net")
    if fee_source == "net" and net is not None and net != 0 and amount != 0:
        # The statement's net cash column is the actual cash paid/received
        # and already includes every fee.  It is the most reliable basis.
        fee_total = abs(abs(net) - abs(amount))
    record = {
        "date": trade["date"],
        "broker": broker,
        "market": "",
        "category": category,
        "code": code,
        "name": name,
        "type": tx_type,
        "currency": "",
        "quantity": float(quantity),
        "price": float(trade["price"]),
        "gross": float(gross),
        "fee": float(-fee_total),
        "tax": 0.0,
        "remark": "",
        "source_id": trade["order"],
        "option_id": option_desc,
        "seq": seq,
    }
    if action in ("沽空卖出", "平仓买入"):
        record["effect"] = "开仓" if action == "沽空卖出" else "平仓"
    # Currency/market from the security suffix when the name carries it.
    suffix = re.search(r"\.(US|HK)\b", name, re.I)
    if suffix:
        record["currency"] = "HKD" if suffix.group(1).upper() == "HK" else "USD"
    if "HKD" in name or "HKD Acc" in name:
        record["currency"] = "HKD"
    if "USD" in name or "USD Acc" in name:
        record["currency"] = "USD"
    if not record["currency"]:
        record["currency"] = "HKD" if "HKD" in name else "USD"
    record["market"] = "香港" if record["currency"] == "HKD" else "美国"
    return record


def _cash_record(
    date: str, desc: str, amount: C.Decimal, broker: str, seq: int
) -> Optional[Dict[str, Any]]:
    text = desc.strip()
    code = _extract_code_from_text(text)
    currency = "HKD" if code.endswith(".HK") or "HKD" in text else "USD"
    market = "香港" if currency == "HKD" else "美国"
    base = {
        "date": date,
        "broker": broker,
        "market": market,
        "category": "证券",
        "code": code,
        "name": code or text[:30],
        "currency": currency,
        "quantity": 0.0,
        "price": 0.0,
        "gross": 0.0,
        "fee": 0.0,
        "tax": 0.0,
        "remark": text[:80],
        "seq": seq,
    }

    # Dividend withholding / refund first (they also contain "Cash Dividend").
    if ("Withholding" in text or "Dividend Fee" in text or "预扣税" in text) and amount < 0:
        base.update({"type": "股息", "tax": float(amount), "remark": "分红预扣税"})
        return base
    if ("公司行动其他费用" in text or "公司行動其他費用" in text) and (
        "Cash Dividend" in text or "Dividend" in text
    ) and amount < 0:
        base.update({"type": "股息", "tax": float(amount), "remark": "分红预扣税"})
        return base
    if "Reversal" in text and "Withholding" in text and amount > 0:
        base.update({"type": "股息", "tax": float(amount), "remark": "预扣税退还"})
        return base

    if ("现金分红" in text or "現金分紅" in text or "Cash Dividend" in text
            or "红利" in text or "紅利" in text) and amount > 0:
        base.update({"type": "股息", "gross": float(amount), "remark": "现金分红"})
        return base

    # Interest and interest-like charges.
    interest_markers = (
        "融资利息", "融資利息", "融券利息", "贷款利息", "貸款利息",
        "新股融资利息", "新股融資利息", "利息/interest", "利息",
    )
    if any(marker in text for marker in interest_markers):
        base.update({"type": "利息", "gross": float(amount), "remark": text[:80]})
        return base
    if "ADR收费" in text or "ADR收費" in text or "ADR Fee" in text:
        base.update({"type": "利息", "gross": float(amount), "remark": "ADR费"})
        return base
    if "证券组合费" in text or "證券組合費" in text:
        base.update({"type": "利息", "gross": float(amount), "remark": "证券组合费"})
        return base
    return None


OPTION_CLOSE_RE = re.compile(
    r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+"
    r"(?:期权行权|期权到期|期权失效|期權行權)\s+"
    r"(?P<prefix>.+?)\s+"
    r"(?P<desc>\d{6}\s+\d+(?:\.\d+)?\s+(?:Call|Put))\s+"
    r"(?P<qty>-?[\d,]+(?:\.\d+)?)$",
    re.IGNORECASE,
)


def _parse_option_closes(
    lines: List[str], broker: str, seq_start: int
) -> List[Dict[str, Any]]:
    """Close option lots on exercise/expiry at zero value.

    The stock leg of an exercise is already in the trade section.  Closing the
    option at zero realises the premium as a loss (long) or gain (short), which
    is equivalent to treating the option as a separate capital asset.
    """
    out: List[Dict[str, Any]] = []
    for line in lines:
        m = OPTION_CLOSE_RE.match(line.strip())
        if not m:
            continue
        prefix = m.group("prefix").strip()
        tokens = prefix.split()
        code = tokens[-1] if tokens else ""
        if not re.fullmatch(r"[A-Z][A-Z0-9.]{0,14}", code.upper()):
            m2 = re.match(r"([A-Z]+)", code.upper())
            code = m2.group(1) if m2 else code
        code = _normalize_code(code)
        desc = re.sub(r"\s+", " ", m.group("desc").strip())
        qty = C.dec(m.group("qty"))
        if qty == 0:
            continue
        market = "香港" if code.endswith(".HK") else "美国"
        out.append({
            "date": C.iso_date(m.group("date")),
            "broker": broker,
            "market": market,
            "category": "期权",
            "code": code,
            "name": f"{code} {desc}".strip(),
            "type": "卖出" if qty < 0 else "买入",
            "currency": "HKD" if market == "香港" else "USD",
            "quantity": float(qty),
            "price": 0.0,
            "gross": 0.0,
            "fee": 0.0,
            "tax": 0.0,
            "remark": "期权行权/到期",
            "option_id": desc,
            "seq": seq_start + len(out),
        })
    return out



def _parse_ipo(
    lines: List[str], broker: str, seq_start: int
) -> List[Dict[str, Any]]:
    """Synthesise IPO allotment purchases from cash-activity lines."""
    events: Dict[str, Dict[str, Any]] = {}
    for line in lines:
        s = line.strip()
        if "中签新股入账" in s or "中簽新股入賬" in s:
            m = re.match(
                r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+(?:中签新股入账|中簽新股入賬)\s+"
                r"(?P<name>.+?)\s+IPO\s+(?P<code>[\w.]+)\s+.*?\((?P<qty>[\d,]+)\s*股\)\s+"
                r"(?P<qty2>[\d,]+(?:\.\d+)?)$",
                s,
            )
            if m:
                code = _normalize_code(m.group("code"))
                event = events.setdefault(code, {})
                event.update({
                    "date": C.iso_date(m.group("date")),
                    "name": m.group("name").strip(),
                    "code": code,
                    "qty": C.dec(m.group("qty2") or m.group("qty")),
                })
        elif "新股中签款扣除" in s or "新股中簽款扣除" in s:
            m = re.match(
                r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+(?:新股中签款扣除|新股中簽款扣除)\s+IPO\s+"
                r"(?P<code>[\w.]+)\s+.*?\((?P<qty>[\d,]+)\s*股\s*@\s*(?P<cur>HKD|USD)\s*"
                r"(?P<price>[\d,.]+)\)\s+(?P<amount>-?[\d,]+(?:\.\d+)?)$",
                s,
            )
            if m:
                code = _normalize_code(m.group("code"))
                event = events.setdefault(code, {})
                event.update({
                    "date": C.iso_date(m.group("date")),
                    "code": code,
                    # The @ figure is the total consideration for the
                    # allotment, not a per-share price.
                    "consideration": C.dec(m.group("price")),
                    "amount": abs(C.dec(m.group("amount"))),
                    "currency": m.group("cur").upper(),
                })
        elif "新股认购手续费" in s or "新股認購手續費" in s:
            m = re.match(
                r"^(?P<date>\d{4}\.\d{2}\.\d{2})\s+(?:新股认购手续费|新股認購手續費)\s+IPO\s+"
                r"(?P<code>[\w.]+)\s+.*?\s+(?P<fee>-?[\d,]+(?:\.\d+)?)$",
                s,
            )
            if m:
                code = _normalize_code(m.group("code"))
                event = events.setdefault(code, {})
                event["fee"] = abs(C.dec(m.group("fee")))

    out = []
    for code, event in events.items():
        qty = C.dec(event.get("qty"))
        consideration = C.dec(event.get("consideration"))
        if qty <= 0 or consideration <= 0:
            continue
        px = consideration / qty
        currency = event.get("currency") or ("HKD" if code.endswith(".HK") else "USD")
        gross = consideration
        amount = C.dec(event.get("amount"))
        fee = C.dec(event.get("fee"))
        total_cost = (amount if amount > 0 else gross) + fee
        record = {
            "date": event.get("date", ""),
            "broker": broker,
            "market": "香港" if currency == "HKD" else "美国",
            "category": "证券",
            "code": code,
            "name": event.get("name", code),
            "type": "买入",
            "currency": currency,
            "quantity": float(qty),
            "price": float(px),
            "gross": float(-gross),
            "fee": float(-(total_cost - gross)),
            "tax": 0.0,
            "remark": "IPO中签",
            "seq": seq_start + len(out),
        }
        out.append(record)
    return out


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------
def parse_statement(
    text: str,
    month: str,
    broker: str = "长桥",
    ticker_map: Optional[Dict[str, str]] = None,
    fee_source: str = "net",
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Parse one monthly statement.  Returns (records, warnings)."""
    text = C.normalize_text(text)
    lines = _join_logical_lines([ln.rstrip() for ln in text.splitlines()])
    records: List[Dict[str, Any]] = []
    warnings: List[str] = []
    consumed: set[int] = set()
    seq = 0
    ticker_map = ticker_map or {}

    # Month prefix for records that have no year in the date (not used here,
    # but kept for statements that print only MM.DD).
    year, month_no = month[:4], month[4:6]

    for idx, line in enumerate(lines):
        s = line.strip()
        if not s or idx in consumed:
            continue
        trade = _parse_trade_line(s)
        if not trade:
            continue
        extra_names, fees, end = _collect_name_and_fees(lines, idx + 1)
        for j in range(idx + 1, end):
            consumed.add(j)
        record = _standard_record(
            trade, extra_names, fees, month, broker, seq, fee_source=fee_source
        )
        seq += 1

        # Cross-check net cash against amount + fees.
        amount = abs(trade["amount"])
        net = trade["net"]
        fee_total = sum(fees, C.D("0"))
        if fee_source == "detail" and net is not None and net != 0:
            expected = -amount - fee_total if record["type"] in ("买入", "行权买入") else amount - fee_total
            if abs(expected - net) > C.D("0.05"):
                warnings.append(
                    f"{record['date']} {record['name']}: 费用明细与净现金流差异 "
                    f"expected={expected} actual={net} (detail fees={fee_total})"
                )

        # The trade line does not carry the security code.  For funds we can
        # use a synthetic code; for stocks the statement's name is the only
        # identifier.  When a name contains a .US/.HK suffix, extract it.
        suffix = re.search(r"([A-Z0-9]{1,10})\.(US|HK)\b", record["name"], re.I)
        if suffix:
            record["code"] = _normalize_code(f"{suffix.group(1)}.{suffix.group(2)}")
        elif record["category"] == "基金":
            record["code"] = record["name"].split()[0] if record["name"] else "FUND"
            record["category"] = "基金"
        else:
            record["code"] = _guess_ticker(record["name"], lines, idx, ticker_map)
        # A resolved .HK code wins over the name-based currency guess.
        if record["code"].upper().endswith(".HK"):
            record["market"] = "香港"
            record["currency"] = "HKD"
        elif re.fullmatch(r"[A-Z][A-Z0-9.]{0,14}", record["code"].upper()):
            record["market"] = "美国"
            record["currency"] = "USD"
        if (not record["code"] or record["code"] == record["name"]
                or (record["code"].upper() in ("ETF", "ADR", "IPO")
                    and record["category"] != "基金")):
            warnings.append(
                f"{record['date']} {record['name']}: 未能识别证券代码，"
                "请在 ticker-map 中补充映射"
            )
        records.append(record)

    # Cash activities and IPO events
    for idx, line in enumerate(lines):
        if idx in consumed:
            continue
        s = line.strip()
        if not s or TRADE_RE.match(s):
            continue
        m = CASH_RE.match(s)
        if not m:
            continue
        date = C.iso_date(m.group("date"))
        desc = m.group("desc").strip()
        amount = C.dec(m.group("amount"))
        record = _cash_record(date, desc, amount, broker, seq)
        if record:
            seq += 1
            records.append(record)

    ipo_records = _parse_ipo(lines, broker, seq)
    records.extend(ipo_records)
    option_closes = _parse_option_closes(lines, broker, seq + len(ipo_records))
    records.extend(option_closes)

    # Deduplicate by source id / natural key.
    seen = set()
    unique: List[Dict[str, Any]] = []
    for r in records:
        key = (
            r.get("date"), r.get("code"), r.get("type"),
            r.get("source_id", ""), round(float(r.get("quantity", 0)), 6),
            round(float(r.get("gross", 0)), 2),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(r)

    unique.sort(key=lambda r: (r["date"], r.get("seq", 0)))
    return unique, warnings


def _guess_ticker(
    name: str, lines: List[str], idx: int, ticker_map: Optional[Dict[str, str]] = None
) -> str:
    """Resolve a statement name to a ticker using the user's map.

    Longbridge prints the security name, not the ticker, on trade lines.
    The map is therefore the reliable path; without it we keep the name and
    warn.  Options resolve to the underlying ticker plus a descriptor.
    """
    text = name.strip()
    ticker_map = ticker_map or {}
    m = OPTION_INLINE_RE.search(text)
    if m:
        return text.split()[0]
    for key in (text, text.split()[0] if text else ""):
        if key and key in ticker_map:
            return _normalize_code(ticker_map[key])
    # Try a substring match (e.g. "某 2 倍做多 ETF ETF - T-Rex").
    for key, value in sorted(ticker_map.items(), key=lambda kv: -len(kv[0])):
        if key and key in text:
            return _normalize_code(value)
    ascii_tokens = re.findall(r"[A-Z][A-Z0-9.]{1,9}", text)
    if ascii_tokens:
        return _normalize_code(ascii_tokens[0])
    return text


def parse_texts(
    texts: Dict[str, str], broker: str = "长桥",
    ticker_map: Optional[Dict[str, str]] = None,
    fee_source: str = "net",
) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    all_records: List[Dict[str, Any]] = []
    warnings: List[str] = []
    months = sorted(texts)
    for month in months:
        records, month_warnings = parse_statement(
            texts[month], month, broker, ticker_map=ticker_map, fee_source=fee_source
        )
        all_records.extend(records)
        warnings.extend(f"{month}: {w}" for w in month_warnings)
    return all_records, warnings, months


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Parse Longbridge monthly statements")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--text-json", help="JSON mapping month -> text")
    group.add_argument("--text-dir", help="directory of .txt files")
    group.add_argument("--pdf-dir", help="directory of monthly PDFs")
    parser.add_argument("--broker", default="长桥")
    parser.add_argument("--ticker-map", help="JSON mapping statement name -> ticker")
    parser.add_argument("--fee-source", choices=["net", "detail"], default="net",
                        help="net = actual net-cash difference; detail = sum of fee lines")
    parser.add_argument("--out", required=True, help="canonical transactions JSON")
    parser.add_argument("--year", help="only keep records for this year")
    args = parser.parse_args(argv)

    ticker_map: Dict[str, str] = {}
    if args.ticker_map:
        with open(args.ticker_map, "r", encoding="utf-8") as fh:
            ticker_map = {C.normalize_text(k): v for k, v in json.load(fh).items()}

    source = args.text_json or args.text_dir or args.pdf_dir
    texts = load_texts(source, broker=args.broker)
    records, warnings, months = parse_texts(
        texts, broker=args.broker, ticker_map=ticker_map, fee_source=args.fee_source
    )
    if args.year:
        records = [r for r in records if r["date"].startswith(args.year)]

    # Normalize through the shared schema (this also infers category/market).
    normalized = [C.normalize_record(r, broker=args.broker, seq=i) for i, r in enumerate(records)]
    C.records_to_json(normalized, args.out)

    print(f"months parsed: {len(months)} ({months[0]}..{months[-1]})" if months else "months parsed: 0")
    print(f"records: {len(normalized)}")
    print(f"wrote {args.out}")
    if len(months) < 12:
        expected = len(months)
        print(f"NOTE: 只解析到 {expected} 个月结单；请确认是否开户不足一年或缺少文件。")
    for warning in warnings[:30]:
        print(f"WARN: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
