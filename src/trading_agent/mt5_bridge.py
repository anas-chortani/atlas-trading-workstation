"""Read-only bridge from a running MetaTrader 5 terminal to Atlas.

What it does:
  * broker candles with the broker's own per-bar spread (Atlas candles or the EMA50 CSV format),
  * a real bid/ask spread profile per server hour from tick history,
  * closed positions rebuilt from the deal history, optionally written into the Atlas
    trade journal against matching saved opportunities.

What it never does: send, modify or close orders, or store a password. It only
attaches to a terminal that is already running and logged in. The only MT5 calls are
initialize, shutdown, last_error, account_info, symbol_info, symbol_info_tick,
copy_rates_from_pos, copy_ticks_range and history_deals_get.

The official ``MetaTrader5`` package is optional and Windows-only. Install it yourself
(``pip install MetaTrader5``); Atlas keeps working without it.

    python -m trading_agent.mt5_bridge --terminal "C:/Program Files/MetaTrader 5/terminal64.exe" candles XAUUSD --out bars.csv
    python -m trading_agent.mt5_bridge --terminal ... spread-profile XAUUSD --days 30 --out spread.csv
    python -m trading_agent.mt5_bridge --terminal ... trades --days 30 [--import-journal data/workspace.sqlite3]

Always pass --terminal. Without it, MT5 attaches to whichever terminal it finds first,
which can be a live account.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .core import Candle

TIMEFRAMES = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30",
              "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1"}
DEAL_BUY, DEAL_SELL = 0, 1
ENTRY_IN, ENTRY_OUT, ENTRY_INOUT, ENTRY_OUT_BY = 0, 1, 2, 3
DAY = 86400
SPREAD_FIELDS = ["server_hour", "ticks", "mean_usd", "median_usd", "p95_usd", "max_usd"]


class BridgeError(RuntimeError):
    pass


def _load_module():
    try:
        import MetaTrader5  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on the user's machine
        raise BridgeError("The MetaTrader5 package is not installed. Run: pip install MetaTrader5 "
                          "(Windows, with an MT5 terminal installed).") from exc
    return MetaTrader5


def _field(row, name):
    """Read a field from a numpy record, a namedtuple or a dict."""
    if isinstance(row, dict):
        return row[name]
    try:
        return row[name]
    except (TypeError, KeyError, IndexError, ValueError):
        return getattr(row, name)


def _norm(symbol):
    return re.sub(r"[^A-Z0-9]", "", str(symbol).upper())


def same_instrument(atlas_symbol, broker_symbol):
    """XAU/USD == XAUUSD == XAUUSDm == XAUUSD.r (broker suffixes)."""
    a, b = _norm(atlas_symbol), _norm(broker_symbol)
    return bool(a) and (a == b or b.startswith(a) and len(b) - len(a) <= 3)


class MT5Bridge:
    def __init__(self, terminal_path=None, module=None, allow_default_terminal=False):
        if terminal_path is None and not allow_default_terminal:
            raise BridgeError("Pass the terminal64.exe path of the terminal to read. Without it MT5 attaches "
                              "to the first terminal it finds, which may be a live account.")
        self.mt5 = module or _load_module()
        self.terminal_path = str(terminal_path) if terminal_path else None
        self._open = False

    def __enter__(self):
        ok = self.mt5.initialize(path=self.terminal_path) if self.terminal_path else self.mt5.initialize()
        if not ok:
            raise BridgeError(f"MT5 initialize failed: {self.mt5.last_error()}. Start the terminal and log in first.")
        self._open = True
        return self

    def __exit__(self, *exc):
        if self._open:
            self.mt5.shutdown()
            self._open = False

    # ----- account -------------------------------------------------------------------------
    def account(self):
        info = self.mt5.account_info()
        if info is None:
            raise BridgeError(f"No account information: {self.mt5.last_error()}")
        return {"login": _field(info, "login"), "server": _field(info, "server"),
                "currency": _field(info, "currency"), "trade_mode": _field(info, "trade_mode")}

    def _point(self, symbol):
        info = self.mt5.symbol_info(symbol)
        if info is None:
            raise BridgeError(f"Symbol {symbol} is not available on this terminal: {self.mt5.last_error()}")
        return float(_field(info, "point"))

    def server_offset_hours(self, symbol, now=None):
        """Server clock minus UTC in whole hours, from a fresh tick; None when the market is quiet."""
        tick = self.mt5.symbol_info_tick(symbol)
        now = time.time() if now is None else now
        if tick is None:
            return None
        lag = _field(tick, "time") - now
        hours = round(lag / 3600)
        return hours if abs(lag - hours * 3600) < 600 else None

    # ----- candles -------------------------------------------------------------------------
    def rates(self, symbol, timeframe="M15", count=1000, closed_only=True):
        """Bid OHLC rows with the broker's per-bar spread in price units. Times are server time."""
        if timeframe not in TIMEFRAMES:
            raise BridgeError(f"Unsupported timeframe {timeframe}; use one of {', '.join(TIMEFRAMES)}.")
        if not 1 <= int(count) <= 100_000:
            raise BridgeError("count must be between 1 and 100000.")
        point = self._point(symbol)
        start = 1 if closed_only else 0
        raw = self.mt5.copy_rates_from_pos(symbol, getattr(self.mt5, TIMEFRAMES[timeframe]), start, int(count))
        if raw is None:
            raise BridgeError(f"copy_rates_from_pos failed: {self.mt5.last_error()}")
        rows = [{"time": int(_field(r, "time")), "open": float(_field(r, "open")), "high": float(_field(r, "high")),
                 "low": float(_field(r, "low")), "close": float(_field(r, "close")),
                 "spread": round(float(_field(r, "spread")) * point, 10),
                 "tick_volume": float(_field(r, "tick_volume"))} for r in raw]
        rows.sort(key=lambda r: r["time"])
        return rows

    # ----- spread profile ------------------------------------------------------------------
    def spread_profile(self, symbol, days=30, end=None):
        end = int(end if end is not None else time.time())
        start = end - int(days) * DAY
        buckets = {h: [] for h in range(24)}
        flag = getattr(self.mt5, "COPY_TICKS_INFO", 1)
        for day in range(start, end, DAY):
            ticks = self.mt5.copy_ticks_range(symbol, datetime.fromtimestamp(day, timezone.utc),
                                              datetime.fromtimestamp(min(day + DAY, end), timezone.utc), flag)
            for t in ticks if ticks is not None else []:
                bid, ask = float(_field(t, "bid")), float(_field(t, "ask"))
                if bid > 0 and ask > 0:
                    hour = datetime.fromtimestamp(int(_field(t, "time")), timezone.utc).hour
                    buckets[hour].append(ask - bid)
        return summarize_spreads(buckets)

    # ----- closed trades -------------------------------------------------------------------
    def closed_trades(self, days=30, symbol=None, magic=None, end=None):
        end = int(end if end is not None else time.time()) + DAY  # server clock can run ahead of UTC
        deals = self.mt5.history_deals_get(datetime.fromtimestamp(end - int(days) * DAY - DAY, timezone.utc),
                                           datetime.fromtimestamp(end, timezone.utc))
        if deals is None:
            raise BridgeError(f"history_deals_get failed: {self.mt5.last_error()}")
        return round_trips(deals, symbol=symbol, magic=magic)


def summarize_spreads(buckets):
    profile = []
    for hour in range(24):
        values = sorted(buckets.get(hour, []))
        if not values:
            profile.append({"server_hour": hour, "ticks": 0, "mean_usd": None, "median_usd": None,
                            "p95_usd": None, "max_usd": None})
            continue
        pick = lambda q: values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))]
        profile.append({"server_hour": hour, "ticks": len(values), "mean_usd": round(sum(values) / len(values), 3),
                        "median_usd": round(pick(.5), 2), "p95_usd": round(pick(.95), 2),
                        "max_usd": round(values[-1], 2)})
    return profile


def round_trips(deals, symbol=None, magic=None):
    """Group deals by position id into closed positions (fully closed only)."""
    positions = {}
    for d in deals:
        entry = int(_field(d, "entry"))
        kind = int(_field(d, "type"))
        if kind not in (DEAL_BUY, DEAL_SELL):
            continue  # balance, credit, commission rows
        if symbol and not same_instrument(symbol, _field(d, "symbol")):
            continue
        if magic is not None and int(_field(d, "magic")) != int(magic):
            continue
        p = positions.setdefault(int(_field(d, "position_id")), {"in": [], "out": []})
        if entry in (ENTRY_IN, ENTRY_INOUT):
            p["in"].append(d)
        if entry in (ENTRY_OUT, ENTRY_OUT_BY, ENTRY_INOUT):
            p["out"].append(d)
    trades = []
    for position_id, p in positions.items():
        if not p["in"] or not p["out"]:
            continue
        opened = min(p["in"], key=lambda d: _field(d, "time"))
        volume_in = sum(float(_field(d, "volume")) for d in p["in"])
        volume_out = sum(float(_field(d, "volume")) for d in p["out"])
        if volume_out + 1e-9 < volume_in:
            continue  # still partly open
        weighted = lambda rows: sum(float(_field(d, "price")) * float(_field(d, "volume")) for d in rows) / sum(
            float(_field(d, "volume")) for d in rows)
        everything = p["in"] + p["out"]
        fees = sum(-float(_field(d, "commission")) - float(_dict_get(d, "fee")) for d in everything)
        swap = sum(float(_field(d, "swap")) for d in everything)
        gross = sum(float(_field(d, "profit")) for d in everything)
        trades.append({
            "position_id": position_id, "symbol": _field(opened, "symbol"),
            "side": "BUY" if int(_field(opened, "type")) == DEAL_BUY else "SELL",
            "volume": round(volume_in, 2), "magic": int(_field(opened, "magic")),
            "opened_at": int(_field(opened, "time")), "closed_at": max(int(_field(d, "time")) for d in p["out"]),
            "entry_price": weighted(p["in"]), "exit_price": weighted(p["out"]),
            "gross_profit": round(gross, 2), "swap": round(swap, 2), "fees": round(max(0.0, fees), 2),
            "net_profit": round(gross + swap - max(0.0, fees), 2), "comment": str(_field(opened, "comment")),
        })
    trades.sort(key=lambda t: t["opened_at"])
    return trades


def _dict_get(row, name):
    try:
        return _field(row, name)
    except (AttributeError, KeyError):
        return 0.0


# ----- conversions ---------------------------------------------------------------------------
def to_atlas_candles(rows, pip_size, offset_hours=0):
    """Atlas candles in UTC; spread converted from price units to pips."""
    shift = int(offset_hours or 0) * 3600
    return [Candle(r["time"] - shift, r["open"], r["high"], r["low"], r["close"],
                   round(r["spread"] / pip_size, 4) if pip_size else 1.0, r.get("tick_volume"), "tick")
            for r in rows]


def write_bars_csv(rows, path):
    """The EMA50 backtester format: time_server,open,high,low,close,spread_usd."""
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator=chr(10))
        writer.writerow(["time_server", "open", "high", "low", "close", "spread_usd"])
        for r in rows:
            writer.writerow([datetime.fromtimestamp(r["time"], timezone.utc).strftime("%Y.%m.%d %H:%M"),
                             r["open"], r["high"], r["low"], r["close"], round(r["spread"], 2)])


def write_spread_csv(profile, path):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SPREAD_FIELDS, extrasaction="ignore", lineterminator=chr(10))
        writer.writeheader()
        writer.writerows({k: ("" if v is None else v) for k, v in row.items()} for row in profile)


def load_spread_floor(path, column="p95_usd"):
    """{server_hour: spread USD} from a SpreadProfile.mq5 or spread-profile CSV, for the backtester."""
    floor = {}
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row.get(column) not in (None, ""):
                floor[int(row["server_hour"])] = float(row[column])
    return floor


# ----- journal import ------------------------------------------------------------------------
def journal_payloads(trades, opportunities, offset_hours=0, window_seconds=4 * 3600, login=None):
    """Pair each saved Atlas opportunity with the first unused broker position of the same
    instrument and side opened within ``window_seconds`` after it. Returns TradeJournal.update payloads."""
    shift = int(offset_hours or 0) * 3600
    used, payloads = set(), []
    for opp in sorted(opportunities, key=lambda o: o.get("created_at") or 0):
        created = opp.get("created_at")
        if not created:
            continue
        for t in trades:
            opened_utc = t["opened_at"] - shift
            if (t["position_id"] in used or t["side"] != str(opp.get("side", "")).upper()
                    or not same_instrument(opp.get("symbol", ""), t["symbol"])
                    or not created <= opened_utc <= created + window_seconds):
                continue
            used.add(t["position_id"])
            net = t["net_profit"]
            payloads.append({
                "opportunity_id": opp["id"], "decision": "TAKEN",
                "outcome": "WIN" if net > 0 else "LOSS" if net < 0 else "BREAKEVEN",
                "entry_price": t["entry_price"], "exit_price": t["exit_price"], "size": t["volume"],
                "size_unit": "lots", "fees": t["fees"], "pnl": net,
                "opened_at": opened_utc, "closed_at": t["closed_at"] - shift,
                "notes": f"Imported read-only from MT5 position #{t['position_id']}"
                         + (f" (account {login})" if login else "") + ".",
            })
            break
    return payloads


def import_into_journal(store_path, payloads):
    from .storage import Store
    from .trade_journal import TradeJournal
    journal = TradeJournal(Store(Path(store_path)))
    return [journal.update(p) for p in payloads]


def saved_opportunities(store_path):
    from .storage import Store
    with Store(Path(store_path)).connect() as db:
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM opportunity_observations")]


# ----- CLI ------------------------------------------------------------------------------------
def main(argv=None, module=None):
    parser = argparse.ArgumentParser(description="Read-only MetaTrader 5 bridge for Atlas (never trades).")
    parser.add_argument("--terminal", help="path of terminal64.exe to attach to (recommended)")
    parser.add_argument("--any-terminal", action="store_true", help="let MT5 pick a running terminal")
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("candles", help="export closed candles with the broker spread")
    c.add_argument("symbol")
    c.add_argument("--timeframe", default="M15", choices=sorted(TIMEFRAMES))
    c.add_argument("--count", type=int, default=1000)
    c.add_argument("--out", required=True)
    s = sub.add_parser("spread-profile", help="real bid/ask spread per server hour")
    s.add_argument("symbol")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--out", required=True)
    t = sub.add_parser("trades", help="closed positions from the deal history")
    t.add_argument("--days", type=int, default=30)
    t.add_argument("--symbol")
    t.add_argument("--magic", type=int)
    t.add_argument("--server-offset", type=int, help="server clock minus UTC in hours (auto when omitted)")
    t.add_argument("--import-journal", metavar="SQLITE", help="write matches into this Atlas workspace database")
    args = parser.parse_args(argv)
    with MT5Bridge(args.terminal, module=module, allow_default_terminal=args.any_terminal) as bridge:
        account = bridge.account()
        print(f"Attached read-only to {account['server']} login {account['login']}", file=sys.stderr)
        if args.command == "candles":
            rows = bridge.rates(args.symbol, args.timeframe, args.count)
            write_bars_csv(rows, args.out)
            result = {"bars": len(rows), "out": args.out}
        elif args.command == "spread-profile":
            profile = bridge.spread_profile(args.symbol, args.days)
            write_spread_csv(profile, args.out)
            result = {"ticks": sum(r["ticks"] for r in profile), "out": args.out}
        else:
            trades = bridge.closed_trades(args.days, args.symbol, args.magic)
            offset = args.server_offset
            if offset is None:
                offset = bridge.server_offset_hours(args.symbol or (trades[-1]["symbol"] if trades else "XAUUSD"))
            result = {"closed_positions": len(trades), "server_offset_hours": offset, "trades": trades}
            if args.import_journal:
                if offset is None:
                    raise BridgeError("Market is quiet, so the server clock offset is unknown: pass --server-offset.")
                payloads = journal_payloads(trades, saved_opportunities(args.import_journal), offset,
                                            login=account["login"])
                import_into_journal(args.import_journal, payloads)
                result["journal_updates"] = len(payloads)
    print(json.dumps(result, indent=2, default=str))
    return result


if __name__ == "__main__":
    try:
        main()
    except BridgeError as exc:
        sys.exit(f"mt5_bridge: {exc}")
