"""Synchronized, conservative M15 portfolio replay using generic FX contracts.

This is a deterministic OHLC research simulator, not a broker fill replica.
"""
from __future__ import annotations

import math
import statistics
from collections import defaultdict, deque
from copy import deepcopy
from datetime import datetime, timezone

from .core import Candle, SPECS, calculate_features, signal_at, validate_candles, validate_spec


DEFAULTS = {"initial_balance": 10000., "risk_per_trade": .0025, "max_portfolio_risk": .01,
            "daily_loss_limit": .015, "max_positions": 3, "max_currency_gross_leverage": 6.,
            "atr_multiplier": 1.8, "reward_risk": 2., "commission_per_lot": 7.,
            "slippage_pips": .2, "swap_per_lot_per_day": 0., "max_spread_pips": 3.,
            "kill_switch": False, "blackout_windows": [], "conversion_max_age": 1800}


def conversion_rate(currency, account_currency, quotes, timestamp, specs=None, *, liability=False, max_age=1800):
    """Executable conversion path. Positive proceeds use bid; liabilities ask."""
    if currency == account_currency:
        return 1.
    graph = defaultdict(list)
    specs = SPECS if specs is None else specs
    for symbol, (bid, ask, observed_at) in quotes.items():
        if symbol not in specs or timestamp < observed_at or timestamp - observed_at > max_age:
            continue
        spec = specs[symbol]
        if not all(math.isfinite(x) and x > 0 for x in (bid, ask)) or ask < bid:
            continue
        graph[spec["base"]].append((spec["quote"], ask if liability else bid))
        graph[spec["quote"]].append((spec["base"], 1 / bid if liability else 1 / ask))
    queue = deque([(currency, 1.)]); visited = {currency}
    while queue:
        current, rate = queue.popleft()
        for target, leg in sorted(graph[current]):
            if target in visited:
                continue
            if target == account_currency:
                return rate * leg
            visited.add(target); queue.append((target, rate * leg))
    raise ValueError(f"No fresh {currency}/{account_currency} conversion path.")


def _settings(settings):
    cfg = deepcopy(DEFAULTS)
    extras = dict(settings or {})
    extras.pop("instrument_specs", None)
    unknown = set(extras) - set(DEFAULTS)
    if unknown:
        raise ValueError("Unknown replay settings: " + ", ".join(sorted(unknown)))
    cfg.update(extras)
    for key in ("initial_balance", "max_currency_gross_leverage", "atr_multiplier", "reward_risk", "max_spread_pips", "conversion_max_age"):
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or not math.isfinite(cfg[key]) or cfg[key] <= 0:
            raise ValueError(f"{key} must be a positive finite number.")
    for key in ("risk_per_trade", "max_portfolio_risk", "daily_loss_limit"):
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or not 0 < cfg[key] <= .25:
            raise ValueError(f"{key} must be a fraction greater than zero and at most 0.25.")
    for key in ("commission_per_lot", "slippage_pips", "swap_per_lot_per_day"):
        if isinstance(cfg[key], bool) or not isinstance(cfg[key], (int, float)) or not math.isfinite(cfg[key]) or cfg[key] < 0:
            raise ValueError(f"{key} must be a nonnegative finite cost.")
    if type(cfg["max_positions"]) is not int or not 1 <= cfg["max_positions"] <= 20:
        raise ValueError("max_positions must be an integer between 1 and 20.")
    if type(cfg["kill_switch"]) is not bool:
        raise ValueError("kill_switch must be boolean.")
    if not isinstance(cfg["blackout_windows"], list):
        raise ValueError("blackout_windows must be a list.")
    for window in cfg["blackout_windows"]:
        if not isinstance(window, dict) or set(window) - {"start", "end", "currencies", "title", "id"}:
            raise ValueError("Invalid blackout window.")
        if not isinstance(window.get("start"), (int, float)) or not isinstance(window.get("end"), (int, float)) or not math.isfinite(window["start"]) or not math.isfinite(window["end"]) or window["start"] > window["end"]:
            raise ValueError("Blackout requires finite start <= end Unix timestamps.")
        if not isinstance(window.get("currencies", []), list) or not all(isinstance(x, str) for x in window.get("currencies", [])):
            raise ValueError("Blackout currencies must be a list of currency codes.")
    return cfg


def replay(data: dict[str, list[Candle]], settings=None, specs=None, *,
           entry_start=None, cot_history=None, cot_block=None) -> dict:
    cfg = _settings(settings)
    supplied_specs = specs or (settings or {}).get("instrument_specs")
    contract_specs = {s: validate_spec(s, supplied_specs) for s in data}
    if not data:
        raise ValueError("No market data to replay.")
    if sum(map(len, data.values())) > 150000:
        raise ValueError("Replay is limited to 150,000 candles across instruments.")
    for candles in data.values():
        validate_candles(candles, minimum=201)
        if any(c.timestamp % 900 for c in candles):
            raise ValueError("Replay requires UTC-aligned M15 candles.")
        if any((b.timestamp - a.timestamp) < 900 for a, b in zip(candles, candles[1:])):
            raise ValueError("Replay requires M15 candles, not finer bars.")
        if statistics.median(b.timestamp - a.timestamp for a, b in zip(candles, candles[1:])) != 900:
            raise ValueError("Replay requires predominantly M15 cadence; H1 or highly sparse bars are unsupported.")
    features = {s: calculate_features(c) for s, c in data.items()}
    events = defaultdict(dict)
    for symbol, candles in data.items():
        for i, candle in enumerate(candles):
            events[candle.timestamp][symbol] = (i, candle)
    quotes = {}; positions = {}; trades = []; equity_curve = []; signals = []; rejections = []
    balance = cfg["initial_balance"]; peak = balance; max_drawdown = 0.; daily_start = balance
    previous_equity = balance; day = None; daily_locked = False; costs = 0.; next_id = 1

    def convert(amount, currency, ts):
        return amount * conversion_rate(currency, "USD", quotes, ts, contract_specs,
                                        liability=amount < 0, max_age=cfg["conversion_max_age"])

    def pnl(position, price, ts):
        spec = contract_specs[position["symbol"]]
        return convert((price - position["entry"]) * position["sign"] * position["lots"] * spec["contract_size"], spec["quote"], ts)

    def mark_equity(ts):
        total = balance
        for pos in positions.values():
            bid, ask, stamp = quotes[pos["symbol"]]
            if ts - stamp > cfg["conversion_max_age"]:
                raise ValueError(f"Cannot value {pos['symbol']}: market quote is stale in asynchronous data.")
            total += pnl(pos, bid if pos["sign"] == 1 else ask, ts)
        return total

    def close_position(symbol, price, ts, reason):
        nonlocal balance, costs
        pos = positions[symbol]
        gross = pnl(pos, price, ts)
        exit_fee = cfg["commission_per_lot"] * pos["lots"] / 2
        balance += gross - exit_fee; costs += exit_fee
        net = gross - exit_fee - pos["entry_commission"] - pos["swap"]
        trades.append({"id": pos["id"], "symbol": symbol, "side": pos["side"],
                       "entry_time": pos["entry_time"], "exit_time": ts, "entry": pos["entry"],
                       "exit": price, "entry_price": pos["entry"], "exit_price": price,
                       "stop": pos["stop"], "target": pos["target"], "lots": pos["lots"],
                       "gross_pnl": round(gross, 4), "pnl": round(net, 4), "net_pnl": round(net, 4),
                       "commission": round(exit_fee + pos["entry_commission"], 4), "swap": round(pos["swap"], 4),
                       "planned_risk": pos["risk"], "return_r": round(net / pos["risk"], 4), "reason": reason})
        del positions[symbol]

    def reject(symbol, ts, reason):
        rejections.append({"symbol": symbol, "timestamp": ts, "reason": reason})

    for ts in sorted(events):
        bars = events[ts]
        new_day = datetime.fromtimestamp(ts, timezone.utc).date()
        if new_day != day:
            days = (new_day - day).days if day else 0
            daily_start = previous_equity; daily_locked = False; day = new_day
            for pos in positions.values():
                charge = days * cfg["swap_per_lot_per_day"] * pos["lots"]
                pos["swap"] += charge; balance -= charge; costs += charge
        for symbol, (i, bar) in bars.items():
            spread = bar.spread_pips * contract_specs[symbol]["pip_size"]
            quotes[symbol] = (bar.open, bar.open + spread, ts)

        # Only existing positions can be evaluated against an opening gap.
        for symbol in sorted(list(positions)):
            if symbol not in bars:
                continue
            pos = positions[symbol]; spec = contract_specs[symbol]
            bid, ask, _ = quotes[symbol]; executable = bid if pos["sign"] == 1 else ask
            slip = cfg["slippage_pips"] * spec["pip_size"]
            if (pos["sign"] == 1 and executable <= pos["stop"]) or (pos["sign"] == -1 and executable >= pos["stop"]):
                close_position(symbol, executable - pos["sign"] * slip, ts, "STOP_GAP")
            elif (pos["sign"] == 1 and executable >= pos["target"]) or (pos["sign"] == -1 and executable <= pos["target"]):
                close_position(symbol, pos["target"], ts, "TARGET_GAP_CONSERVATIVE")
        opening_equity = mark_equity(ts)
        if daily_start <= 0 or opening_equity <= daily_start * (1 - cfg["daily_loss_limit"]):
            daily_locked = True
        candidates = []
        for symbol, (i, bar) in bars.items():
            if i < 201 or (entry_start is not None and ts < entry_start):
                continue
            side, reason = signal_at(data[symbol], features[symbol], i - 1)
            if side == "WAIT":
                continue
            signal = {"symbol": symbol, "timestamp": ts, "setup_time": data[symbol][i - 1].timestamp + 900,
                      "side": side, "reason": reason, "status": "CANDIDATE"}
            signals.append(signal)
            if cot_history is not None:
                signal["cot"] = cot_history.context(symbol, side, ts, history=False)
                if cot_block is not None and cot_block(signal["cot"], "ema_crossover"):
                    signal["status"] = "BLOCKED"
                    signal["risk_reason"] = "COT confirmation policy."
                    reject(symbol, ts, signal["risk_reason"])
                    continue
            f = features[symbol][i-1]
            score = abs(f["ema9"] - f["ema20"]) / f["atr14"] if f["atr14"] else 0
            candidates.append((-score, symbol, i, bar, side, signal))
        # Stable ranking, one shared account and sequential capacity reservations.
        for _, symbol, i, bar, side, signal in sorted(candidates):
            spec = contract_specs[symbol]; f = features[symbol][i - 1]
            def blocked(why):
                signal["status"] = "BLOCKED"; signal["risk_reason"] = why; reject(symbol, ts, why)
            if cfg["kill_switch"]:
                blocked("Emergency stop: new entries disabled."); continue
            if ts - signal["setup_time"] > 900:
                blocked("Signal expired across a data/session gap."); continue
            if symbol in positions:
                blocked("A position already owns this instrument."); continue
            if len(positions) >= cfg["max_positions"]:
                blocked("Maximum concurrent positions."); continue
            if daily_locked:
                blocked("Daily equity loss limit is latched for this UTC day."); continue
            if bar.spread_pips > cfg["max_spread_pips"]:
                blocked("Spread exceeds configured limit."); continue
            windows = [w for w in cfg["blackout_windows"] if w["start"] <= ts <= w["end"]
                       and (not w.get("currencies") or set(w["currencies"]) & {spec["base"], spec["quote"]})]
            if windows:
                blocked("Currency event blackout: " + str(windows[0].get("title", "scheduled event"))); continue
            sign = 1 if side == "BUY" else -1
            spread = bar.spread_pips * spec["pip_size"]; slip = cfg["slippage_pips"] * spec["pip_size"]
            entry = (bar.open + spread if sign == 1 else bar.open) + sign * slip
            distance = f["atr14"] * cfg["atr_multiplier"]
            tick = spec["tick_size"]
            stop = (math.floor((entry - distance) / tick) if sign == 1 else math.ceil((entry + distance) / tick)) * tick
            target = (math.floor((entry + sign * distance * cfg["reward_risk"]) / tick) if sign == 1 else math.ceil((entry - distance * cfg["reward_risk"]) / tick)) * tick
            if stop <= 0 or target <= 0 or abs(entry - stop) < tick:
                blocked("Invalid protective stop/target."); continue
            try:
                equity = mark_equity(ts)
                if equity <= 0:
                    blocked("Nonpositive account equity."); continue
                one_lot_loss = abs(convert((stop - sign * slip - entry) * sign * spec["contract_size"], spec["quote"], ts)) + cfg["commission_per_lot"]
                budget = equity * cfg["risk_per_trade"]
                steps = math.floor(((budget / one_lot_loss) - spec["volume_min"]) / spec["volume_step"] + 1e-10)
                max_steps = math.floor((spec["volume_max"] - spec["volume_min"]) / spec["volume_step"] + 1e-10)
                lots = spec["volume_min"] + min(steps, max_steps) * spec["volume_step"]
                lots = round(lots, 8)
                risk = one_lot_loss * lots
                if lots < spec["volume_min"] or risk > budget + 1e-8:
                    blocked("Broker minimum volume exceeds per-trade risk budget."); continue
                reserved = sum(p["risk"] for p in positions.values())
                if reserved + risk > equity * cfg["max_portfolio_risk"]:
                    blocked("Shared portfolio stop-risk capacity exhausted."); continue
                exposure = defaultdict(float)
                for p in list(positions.values()) + [{"symbol": symbol, "sign": sign, "lots": lots, "entry": entry}]:
                    ps = contract_specs[p["symbol"]]; units = p["lots"] * ps["contract_size"]
                    for currency, amount in ((ps["base"], units), (ps["quote"], units * p["entry"])):
                        exposure[currency] += abs(convert(amount, currency, ts))
                if any(v / equity > cfg["max_currency_gross_leverage"] for v in exposure.values()):
                    blocked("Gross currency-factor exposure cap exceeded."); continue
            except ValueError as exc:
                blocked(str(exc)); continue
            entry_fee = cfg["commission_per_lot"] * lots / 2
            balance -= entry_fee; costs += entry_fee
            positions[symbol] = {"id": next_id, "symbol": symbol, "side": side, "sign": sign, "lots": lots,
                                 "entry": entry, "stop": stop, "target": target, "entry_time": ts,
                                 "entry_commission": entry_fee, "swap": 0., "risk": risk}
            next_id += 1; signal["status"] = "APPROVED"; signal["lots"] = lots; signal["planned_risk"] = round(risk, 4)

        # In an OHLC stop/target collision choose the stop. No favorable ordering assumption.
        for symbol in sorted(list(positions)):
            if symbol not in bars:
                continue
            pos = positions[symbol]; _, bar = bars[symbol]; spec = contract_specs[symbol]
            spread = bar.spread_pips * spec["pip_size"]; slip = cfg["slippage_pips"] * spec["pip_size"]
            low, high = (bar.low, bar.high) if pos["sign"] == 1 else (bar.low + spread, bar.high + spread)
            stop_hit = low <= pos["stop"] if pos["sign"] == 1 else high >= pos["stop"]
            target_hit = high >= pos["target"] if pos["sign"] == 1 else low <= pos["target"]
            if stop_hit:
                close_position(symbol, pos["stop"] - pos["sign"] * slip, ts + 900, "STOP_AMBIGUOUS" if target_hit else "STOP")
            elif target_hit:
                close_position(symbol, pos["target"], ts + 900, "TARGET")
        for symbol, (i, bar) in bars.items():
            spread = bar.spread_pips * contract_specs[symbol]["pip_size"]
            quotes[symbol] = (bar.close, bar.close + spread, ts + 900)
        # A shorter instrument history must not leave an unpriceable position
        # hanging while longer histories continue to replay.
        for symbol in sorted(list(positions)):
            if symbol not in bars or bars[symbol][0] != len(data[symbol]) - 1:
                continue
            pos = positions[symbol]; bid, ask, _ = quotes[symbol]
            slip = cfg["slippage_pips"] * contract_specs[symbol]["pip_size"]
            close_position(symbol, (bid if pos["sign"] == 1 else ask) - pos["sign"] * slip, ts + 900, "END_OF_DATA")
        current_equity = mark_equity(ts + 900)
        if current_equity <= daily_start * (1 - cfg["daily_loss_limit"]):
            daily_locked = True
        peak = max(peak, current_equity); dd = (peak - current_equity) / peak if peak > 0 else 0
        max_drawdown = max(max_drawdown, dd); previous_equity = current_equity
        equity_curve.append({"timestamp": ts + 900, "equity": round(current_equity, 4), "balance": round(balance, 4),
                             "drawdown_pct": round(dd * 100, 4), "open_positions": len(positions),
                             "reserved_risk": round(sum(p["risk"] for p in positions.values()), 4),
                             "daily_loss_locked": daily_locked})

    last_ts = max(events) + 900
    for symbol in sorted(list(positions)):
        pos = positions[symbol]; bid, ask, _ = quotes[symbol]; slip = cfg["slippage_pips"] * contract_specs[symbol]["pip_size"]
        close_position(symbol, (bid if pos["sign"] == 1 else ask) - pos["sign"] * slip, last_ts, "END_OF_DATA")
    if equity_curve:
        peak = max(peak, balance); dd = (peak - balance) / peak if peak else 0; max_drawdown = max(max_drawdown, dd)
        equity_curve[-1].update(equity=round(balance, 4), balance=round(balance, 4), open_positions=0, reserved_risk=0., drawdown_pct=round(dd*100, 4))
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]; losses = [t["pnl"] for t in trades if t["pnl"] < 0]
    by_reason = dict(sorted({r["reason"]: sum(x["reason"] == r["reason"] for x in rejections) for r in rejections}.items()))
    return {"metrics": {"initial_balance": cfg["initial_balance"], "final_balance": round(balance, 4),
                         "final_equity": round(balance, 4), "net_profit": round(balance-cfg["initial_balance"], 4),
                         "return_pct": round((balance / cfg["initial_balance"] - 1) * 100, 4),
                         "max_drawdown_pct": round(max_drawdown * 100, 4), "trade_count": len(trades),
                         "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else 0.,
                         "profit_factor": round(sum(wins) / -sum(losses), 4) if losses else None,
                         "expectancy": round(sum(t["pnl"] for t in trades) / len(trades), 4) if trades else 0.,
                         "total_costs": round(costs, 4), "signal_count": len(signals), "rejection_count": len(rejections),
                         "account_currency": "USD", "rejections_by_reason": by_reason},
            "trades": trades, "equity": equity_curve, "signals": signals, "rejections": rejections,
            "settings": cfg, "instrument_specs": contract_specs, "open_positions": [],
            "assumptions": ["Research simulation, not broker-execution or profitability evidence.",
                            "M15 bid OHLC, bar-level spreads, next-bar entry, EMA9/20 crossover and same-timeframe EMA200 trend.",
                            "Conservative stop-first intrabar collisions; stop gaps fill at adverse opening quote, not capped at planned risk.",
                            "USD account; fresh executable currency-conversion paths required. No historical margin/leverage model.",
                            "Default specs are generic Forex assumptions unless supplied explicitly; no broker-accurate guarantee.",
                            "Commission is USD per round-trip lot; swap is a simple UTC calendar-day cost, not broker rollover replication.",
                            "total_costs reports explicit commission/swap; spread and slippage are embedded in fill P&L. Intrabar conversions use opening quotes.",
                            "Daily loss blocks new entries at observed open/close boundaries; OHLC data cannot model tick-level circuit breaking."]}
