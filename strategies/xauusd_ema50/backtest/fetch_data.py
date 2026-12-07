"""Download the most recent completed XAU/USD M15 candles from Twelve Data into a CSV.

Uses the API key already saved by Atlas (Windows DPAPI, data/provider-key.bin) or the
TWELVE_DATA_API_KEY environment variable. The key is never printed or written out.

    python strategies/xauusd_ema50/backtest/fetch_data.py --bars 1000
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from trading_agent.live_data import SecretStore, TwelveDataClient  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bars", type=int, default=1000)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "data" / "xauusd_m15_twelvedata.csv"))
    args = parser.parse_args(argv)
    key = os.environ.get("TWELVE_DATA_API_KEY") or SecretStore(ROOT / "data").load()
    if not key:
        raise SystemExit("No Twelve Data key: connect one in Atlas or set TWELVE_DATA_API_KEY.")
    candles = TwelveDataClient(key).fetch_history("XAUUSD", count=min(5000, max(201, int(args.bars * 1.5))), timeframe="M15")["candles"]
    now = time.time()
    def trading_hours(ts):
        # Spot gold is closed from Friday ~21:00 UTC to Sunday ~22:00 UTC. Some feeds fill
        # that gap with flat quotes; they are not tradable prices and are dropped.
        t = time.gmtime(ts)
        return not (t.tm_wday == 5 or (t.tm_wday == 6 and t.tm_hour < 22) or (t.tm_wday == 4 and t.tm_hour >= 21))
    completed = [c for c in candles if c.timestamp + 900 <= now and trading_hours(c.timestamp)][-args.bars:]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator=chr(10))
        writer.writerow(["time_utc", "open", "high", "low", "close"])
        for c in completed:
            writer.writerow([time.strftime("%Y-%m-%d %H:%M", time.gmtime(c.timestamp)), c.open, c.high, c.low, c.close])
    print(f"Saved {len(completed)} completed XAU/USD M15 candles to {out}")


if __name__ == "__main__":
    main()
