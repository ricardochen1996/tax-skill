#!/usr/bin/env python3
"""Pull a Futu (富途) account snapshot into a dated folder.

Data pulled for every securities account (HK/US/SG/... enabled markets):
  accounts.json, funds_<CCY>.json, positions.json
  deals_<MARKET>.json      - full fill history (fetched in <=85-day windows, the API rejects longer spans)
  orders_<MARKET>.json     - full order history
  order_fees.json          - per-order fee breakdown
  cash_logs.json           - full cash movement log (paginated, page_size 20)
  trading_days_<MARKET>.json - trading calendar for the next 30 days

Usage:
  python3 scripts/pull_futu.py [--out data/YYYY-MM-DD/futu] [--since 2024-01-01]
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

TZ = dt.timezone(dt.timedelta(hours=8))  # Asia/Shanghai
MARKET_NAMES = {
    1: "HK",
    2: "US",
    4: "HKCC",
    6: "SG",
    8: "AU",
    11: "MY",
    15: "JP",
    18: "KR",
}
SECURITIES_MARKETS = {"HK", "US", "HKCC", "SG", "AU", "MY", "JP", "KR"}


def find_futu() -> str:
    exe = os.environ.get("FUTU_CLI") or shutil.which("futu") or os.path.expanduser("~/.futu/bin/futu")
    if not Path(exe).exists():
        sys.exit(f"futu CLI not found (looked for {exe}). Install: curl -fsSL https://raw.githubusercontent.com/FutunnOpen/futu-cli/main/scripts/install.sh | sh")
    return exe


FUTU = find_futu()


def us(d: dt.datetime) -> int:
    return int(d.timestamp() * 1_000_000)


def run(args: list[str], check: bool = True, retries: int = 5):
    """Run futu CLI and parse stdout JSON (stderr is noisy from endpoint agents).

    The API answers HTTP 439/429 when calls come too fast, so back off and retry.
    """
    for attempt in range(retries + 1):
        p = subprocess.run([FUTU, *args, "--format", "json"], capture_output=True, text=True)
        if p.returncode == 0:
            out = p.stdout.strip()
            return json.loads(out) if out else None
        err = "\n".join(l for l in p.stderr.splitlines() if "SGInject" not in l)
        rate_limited = any(tok in err for tok in ("HTTP 439", "HTTP 429", "HTTP 503", "HTTP 502"))
        if rate_limited and attempt < retries:
            time.sleep(5 * (attempt + 1))
            continue
        if check:
            raise RuntimeError(f"futu {' '.join(args)} failed: {err[-600:]}")
        return {"_error": err[-600:]}
    return {"_error": "retries exhausted"}


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=f"data/{dt.datetime.now(TZ).strftime('%Y-%m-%d')}/futu")
    ap.add_argument("--since", default="2024-01-01", help="start date (Asia/Shanghai) for history scans")
    ap.add_argument("--page-size", type=int, default=50, help="deal page size; the API rejects >50")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(TZ)
    since = dt.datetime.strptime(args.since, "%Y-%m-%d").replace(tzinfo=TZ)
    manifest = {"pulled_at": now.isoformat(), "since": since.isoformat(), "accounts": []}

    accounts = run(["account", "list"])
    save(out / "accounts.json", accounts)

    for acc in accounts or []:
        markets = [MARKET_NAMES[m] for m in acc.get("enable_market", []) if MARKET_NAMES.get(m) in SECURITIES_MARKETS]
        if not markets:
            continue  # e.g. futures-only account
        aid = acc["account_id"]
        adir = out / aid
        adir.mkdir(parents=True, exist_ok=True)
        info = {"account_id": aid, "type": acc.get("acc_type"), "security_firm": acc.get("security_firm"), "markets": markets, "counts": {}}
        print(f"[futu] account {aid} ({acc.get('acc_type')}, {','.join(markets)})")

        for ccy in ("USD", "HKD"):
            save(adir / f"funds_{ccy}.json", run(["account", "funds", "--account", aid, "--currency", ccy]))
        save(adir / "positions.json", run(["position", "--account", aid]))

        # --- deals: the API rejects spans > ~90 days, so walk in 85-day windows ---
        for mkt in markets:
            deals, cur, calls = [], since, 0
            while cur < now:
                nxt = min(cur + dt.timedelta(days=85), now)
                page = run(["deal", "history", "--account", aid, "--market", mkt,
                            "--start", str(us(cur)), "--end", str(us(nxt)), "--page-size", str(args.page_size)], check=False)
                calls += 1
                if isinstance(page, dict) and "_error" in page:
                    raise RuntimeError(f"deal history {mkt} {cur.date()}: {page['_error']}")
                if page:
                    deals.extend(page)
                time.sleep(0.2)
                cur = nxt
            deals.sort(key=lambda d: d.get("time", 0))
            save(adir / f"deals_{mkt}.json", deals)
            info["counts"][f"deals_{mkt}"] = len(deals)
            print(f"  deals {mkt}: {len(deals)} fills ({calls} windows)")

            orders = run(["order", "history", "--account", aid, "--market", mkt,
                          "--start", str(us(since)), "--end", str(us(now))], check=False)
            if isinstance(orders, dict) and "_error" in orders:
                print(f"  orders {mkt}: ERROR {orders['_error'][:200]}")
                orders = []
            save(adir / f"orders_{mkt}.json", orders or [])
            info["counts"][f"orders_{mkt}"] = len(orders or [])
            print(f"  orders {mkt}: {len(orders or [])}")

        # --- order fees (one call per order; slow but small volume) ---
        fees: dict[str, dict] = {}
        fee_file = adir / "order_fees.json"
        if fee_file.exists():
            try:
                fees = json.loads(fee_file.read_text())
            except Exception:
                fees = {}
        order_ids = []
        for mkt in markets:
            order_ids += [o["order_id"] for o in (json.loads((adir / f"orders_{mkt}.json").read_text()) or [])]
        for oid in order_ids:
            if oid in fees and "total_fee" in fees[oid]:
                continue
            fees[oid] = run(["order", "fees", oid, "--account", aid], check=False)
            time.sleep(0.1)
        save(fee_file, fees)
        info["counts"]["order_fees"] = len(fees)
        print(f"  order fees: {len(fees)}")

        # --- cash logs: API rejects spans > ~1 year (HTTP 439), so walk in 360-day windows ---
        logs, pages, cur = [], 0, since
        while cur < now:
            nxt = min(cur + dt.timedelta(days=360), now)
            flag = ""
            while True:
                cmd = ["account", "cash-logs", "--account", aid, "--begin-time", str(us(cur)),
                       "--end-time", str(us(nxt)), "--page-size", "20"]
                if flag:
                    cmd += ["--page-flag", flag]
                page = run(cmd)
                pages += 1
                logs.extend((page or {}).get("cash_logs", []))
                if (page or {}).get("completed") or not (page or {}).get("page_flag") or pages > 500:
                    break
                flag = page["page_flag"]
            cur = nxt
        save(adir / "cash_logs.json", logs)
        info["counts"]["cash_logs"] = len(logs)
        print(f"  cash logs: {len(logs)} ({pages} pages)")

        # --- calendar for the coming 30 days ---
        for mkt in ("US", "HK"):
            cal = run(["trading-days", "--market", mkt, "--start", now.strftime("%Y-%m-%d"),
                       "--end", (now + dt.timedelta(days=30)).strftime("%Y-%m-%d")], check=False)
            save(adir / f"trading_days_{mkt}.json", cal)
        manifest["accounts"].append(info)

    save(out / "manifest.json", manifest)
    print(f"[futu] snapshot saved to {out}")


if __name__ == "__main__":
    main()
