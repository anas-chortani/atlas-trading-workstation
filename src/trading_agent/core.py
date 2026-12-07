"""Dependency-free market models and causal technical analysis.

Candle timestamps identify the opening of a completed bar. Quotes and fills use
bid-price candles plus the separately recorded spread; sample data is synthetic.
"""
from __future__ import annotations

import csv
import io
import math
import random
import statistics
from dataclasses import asdict, dataclass
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from typing import Mapping


@dataclass(frozen=True)
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    spread_pips: float = 1.0
    volume: float | None = None
    volume_kind: str | None = None

    def __post_init__(self):
        values = (self.open, self.high, self.low, self.close, self.spread_pips)
        if not all(not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x) for x in values):
            raise ValueError("Prices and spread must be finite numbers.")
        if min(self.open, self.high, self.low, self.close) <= 0:
            raise ValueError("Prices must be positive.")
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close) or self.low > self.high:
            raise ValueError("OHLC prices are inconsistent.")
        if self.spread_pips < 0:
            raise ValueError("Spread cannot be negative.")
        if not isinstance(self.timestamp, int) or isinstance(self.timestamp, bool) or self.timestamp <= 0:
            raise ValueError("Timestamp must be a positive UTC Unix-second integer.")
        if self.volume is not None and (isinstance(self.volume, bool) or not isinstance(self.volume, (int, float))
                                        or not math.isfinite(self.volume) or self.volume < 0):
            raise ValueError("Volume must be a finite nonnegative number or unavailable.")
        if self.volume_kind not in (None, "tick", "trade", "quote_updates", "provider"):
            raise ValueError("Volume provenance must identify tick, trade, quote_updates or provider data.")

    def to_dict(self):
        return asdict(self)


def _fx_spec(symbol: str, spread: float):
    pip = .01 if symbol.endswith("JPY") else .0001
    return {"base": symbol[:3], "quote": symbol[3:], "pip_size": pip,
            "tick_size": pip / 10, "contract_size": 100000.,
            "volume_min": .01, "volume_max": 100., "volume_step": .01,
            "spread_pips": spread}


SPECS = {symbol: _fx_spec(symbol, spread) for symbol, spread in (
    ("EURUSD", 1.0), ("GBPUSD", 1.4), ("USDJPY", 1.2), ("AUDUSD", 1.3),
    ("USDCAD", 1.5), ("USDCHF", 1.5), ("NZDUSD", 1.7), ("EURGBP", 1.5), ("EURJPY", 1.8))}
SPECS["XAUUSD"] = {"base":"XAU", "quote":"USD", "pip_size":.01, "tick_size":.01,
                   "contract_size":100., "volume_min":.01, "volume_max":100., "volume_step":.01,
                   "spread_pips":35., "display_digits":2, "asset_class":"metal",
                   "spec_note":"Indicative gold research units only; not a verified broker contract or executable spread."}
# Bitcoin: one "pip" is 1 USD, so spread_pips is an indicative USD spread.
# Crypto trades 24/7; there is no weekend closure to tolerate in its history.
SPECS["BTCUSD"] = {"base":"BTC", "quote":"USD", "pip_size":1., "tick_size":.01,
                   "contract_size":1., "volume_min":.01, "volume_max":100., "volume_step":.01,
                   "spread_pips":30., "display_digits":2, "asset_class":"crypto", "trades_24_7":True,
                   "spec_note":"Indicative BTC/USD research units: 1 pip = 1 USD per coin, 1 lot = 1 BTC. "
                               "Not a verified broker contract or executable spread; CFD brokers differ."}


def asset_class(symbol: str, supplied: Mapping | None = None) -> str:
    """Return 'fx', 'metal' or 'crypto' for a registered instrument."""
    spec = (supplied if supplied is not None else SPECS).get(symbol) or {}
    return str(spec.get("asset_class", "fx"))


def validate_spec(symbol: str, supplied: Mapping | None = None) -> dict:
    specs = supplied if supplied is not None else SPECS
    if symbol not in specs:
        raise ValueError(f"No instrument specification configured for {symbol}.")
    spec = dict(specs[symbol])
    for key in ("base", "quote"):
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise ValueError(f"{symbol}: missing {key} currency.")
    for key in ("pip_size", "tick_size", "contract_size", "volume_min", "volume_max", "volume_step"):
        value = spec.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{symbol}: invalid {key}.")
    if spec["volume_min"] > spec["volume_max"]:
        raise ValueError(f"{symbol}: minimum volume exceeds maximum.")
    return spec


def validate_candles(candles: list[Candle], *, minimum: int = 1) -> None:
    if len(candles) < minimum:
        raise ValueError(f"At least {minimum} candles are required.")
    for a, b in zip(candles, candles[1:]):
        if b.timestamp <= a.timestamp:
            raise ValueError("Candles must be strictly chronological without duplicates.")


def parse_csv(text: str, symbol: str, spread_pips: float | None = None, timeframe: str = "M15") -> list[Candle]:
    """Parse bid OHLC CSV with explicit ISO-8601 timezone offsets.

    Does not silently sort, deduplicate, infer a timezone or repair invalid rows.
    A timestamp is the opening of an already completed bar in ``timeframe``.
    """
    from .timeframes import normalize_timeframe, timeframe_seconds
    timeframe = normalize_timeframe(timeframe)
    bar_seconds = timeframe_seconds(timeframe)
    if not isinstance(text, str) or len(text) > 8_000_000:
        raise ValueError("CSV must be UTF-8 text under 8 MB.")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    required = {"timestamp", "open", "high", "low", "close"}
    if reader.fieldnames is None or not required.issubset(reader.fieldnames):
        raise ValueError("CSV requires timestamp,open,high,low,close columns.")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("CSV contains duplicate column names.")
    default_spread = SPECS.get(symbol, {}).get("spread_pips", 1.5) if spread_pips is None else spread_pips
    candles = []
    for line, row in enumerate(reader, 2):
        if line > 30001:
            raise ValueError("Import is limited to 30,000 candles per instrument.")
        try:
            raw_time = row["timestamp"].strip()
            date = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
            if date.tzinfo is None or date.utcoffset() is None:
                raise ValueError("timestamp needs an explicit UTC offset, e.g. 2026-08-03T00:00:00Z")
            if date.microsecond:
                raise ValueError("subsecond bar timestamps are unsupported")
            ts = int(date.timestamp())
            if ts % bar_seconds:
                raise ValueError(f"{timeframe} timestamps must align to their UTC interval boundary")
            if ts + bar_seconds > int(datetime.now(timezone.utc).timestamp()):
                raise ValueError("future or unfinished candles are not accepted")
            spread = row.get("spread_pips")
            volume = row.get("volume")
            volume_kind = row.get("volume_kind") or None
            candle = Candle(ts, *(float(row[k]) for k in ("open", "high", "low", "close")),
                            float(spread) if spread not in (None, "") else float(default_spread),
                            float(volume) if volume not in (None, "") else None, volume_kind)
            if candles and candle.timestamp <= candles[-1].timestamp:
                raise ValueError("rows must be chronological without duplicate timestamps")
            candles.append(candle)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            raise ValueError(f"CSV row {line}: {exc}") from exc
    validate_candles(candles)
    return candles


def ema(values: list[float], period: int) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if period <= 0:
        raise ValueError("EMA period must be positive.")
    if len(values) < period:
        return result
    value = sum(values[:period]) / period
    result[period - 1] = value
    alpha = 2 / (period + 1)
    for i in range(period, len(values)):
        value = alpha * values[i] + (1 - alpha) * value
        result[i] = value
    return result


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return result
    changes = [b - a for a, b in zip(values, values[1:])]
    gain = sum(max(x, 0) for x in changes[:period]) / period
    loss = sum(max(-x, 0) for x in changes[:period]) / period
    def score():
        return 50. if gain == loss == 0 else 100. if loss == 0 else 100 - 100 / (1 + gain / loss)
    result[period] = score()
    for i in range(period + 1, len(values)):
        delta = changes[i - 1]
        gain = (gain * (period - 1) + max(delta, 0)) / period
        loss = (loss * (period - 1) + max(-delta, 0)) / period
        result[i] = score()
    return result


def atr(candles: list[Candle], period: int = 14) -> list[float | None]:
    result: list[float | None] = [None] * len(candles)
    ranges = [max(c.high - c.low, abs(c.high - candles[i-1].close), abs(c.low - candles[i-1].close))
              if i else c.high - c.low for i, c in enumerate(candles)]
    if len(ranges) < period:
        return result
    value = sum(ranges[:period]) / period
    result[period - 1] = value
    for i in range(period, len(ranges)):
        value = (value * (period - 1) + ranges[i]) / period
        result[i] = value
    return result


def calculate_features(candles: list[Candle]) -> list[dict]:
    """Causal features cached by immutable candle contents, never by symbol.

    Fresh dictionary copies prevent a consumer from changing another chart's
    cached indicators. This avoids repeating history arithmetic on every tick.
    """
    validate_candles(candles)
    return [dict(row) for row in _calculate_features_cached(tuple(candles))]


@lru_cache(maxsize=6)
def _calculate_features_cached(candles):
    validate_candles(candles)
    closes = [c.close for c in candles]
    e9, e20, e50, e100, e200 = (ema(closes, p) for p in (9, 20, 50, 100, 200))
    e12, e26 = ema(closes, 12), ema(closes, 26)
    macd = [a - b if a is not None and b is not None else None for a, b in zip(e12, e26)]
    valid_macd = [x for x in macd if x is not None]
    macd_signal = [None] * min(25, len(candles)) + ema(valid_macd, 9)
    rsis, atrs = rsi(closes), atr(candles)
    result = []
    for i, candle in enumerate(candles):
        prior = candles[max(0, i - 20):i]
        comparable_volume = (len(prior) == 20 and candle.volume is not None and candle.volume_kind is not None
                             and all(bar.volume is not None and bar.volume_kind == candle.volume_kind for bar in prior))
        baseline = sum(bar.volume / 20 for bar in prior) if comparable_volume else None
        if baseline is not None and not math.isfinite(baseline):
            baseline = None
        relative_volume = candle.volume / baseline if baseline is not None and baseline > 0 else None
        if relative_volume is not None and not math.isfinite(relative_volume):
            relative_volume = None
        result.append({"ema9": e9[i], "ema20": e20[i], "ema50": e50[i], "ema100": e100[i],
                       "ema200": e200[i], "rsi14": rsis[i],
                       "atr14": atrs[i], "macd": macd[i], "macd_signal": macd_signal[i],
                       "macd_hist": macd[i] - macd_signal[i] if macd[i] is not None and macd_signal[i] is not None else None,
                       "volume": candle.volume, "volume_kind": candle.volume_kind,
                       "volume_ma20": baseline, "relative_volume20": relative_volume,
                       "support": min(c.low for c in candles[max(0, i - 19):i + 1]),
                       "resistance": max(c.high for c in candles[max(0, i - 19):i + 1])})
    from .indicators import extend_features
    return tuple(extend_features(candles,result))


def signal_at(candles: list[Candle], features: list[dict], index: int, timeframe: str = "M15") -> tuple[str, str]:
    if index < 200 or features[index]["atr14"] is None:
        return "WAIT", f"Warm-up: need 201 completed {timeframe} candles."
    current, previous = features[index], features[index - 1]
    cross_up = previous["ema9"] <= previous["ema20"] and current["ema9"] > current["ema20"]
    cross_down = previous["ema9"] >= previous["ema20"] and current["ema9"] < current["ema20"]
    if cross_up and candles[index].close > current["ema200"]:
        return "BUY", f"Closed-bar EMA9 crossed above EMA20 with price above {timeframe} EMA200."
    if cross_down and candles[index].close < current["ema200"]:
        return "SELL", f"Closed-bar EMA9 crossed below EMA20 with price below {timeframe} EMA200."
    if cross_up or cross_down:
        return "WAIT", f"EMA crossover conflicts with the {timeframe} EMA200 trend filter."
    return "WAIT", "No new closed-bar EMA9/20 crossover."


def scan(data: dict[str, list[Candle]], specs: dict | None = None, timeframe: str = "M15") -> dict:
    from .timeframes import normalize_timeframe, timeframe_seconds
    timeframe = normalize_timeframe(timeframe)
    bar_seconds = timeframe_seconds(timeframe)
    result = {}
    for symbol, candles in data.items():
        spec = validate_spec(symbol, specs)
        validate_candles(candles)
        features = calculate_features(candles)
        latest = features[-1]
        signal, reason = signal_at(candles, features, len(candles) - 1, timeframe)
        close = candles[-1].close
        trend = "WARMING_UP" if latest["ema200"] is None else "BULLISH" if close > latest["ema200"] else "BEARISH" if close < latest["ema200"] else "NEUTRAL"
        recent = []
        for i in range(max(200, len(candles) - 150), len(candles)):
            side, why = signal_at(candles, features, i, timeframe)
            if side != "WAIT":
                recent.append({"timestamp": candles[i].timestamp + bar_seconds, "side": side, "price": candles[i].close, "reason": why})
        result[symbol] = {"symbol": symbol, "timestamp": candles[-1].timestamp + bar_seconds, "price": close,
                          "bid": close, "ask": close + candles[-1].spread_pips * spec["pip_size"],
                          "spread_pips": candles[-1].spread_pips, "indicators": latest, "trend": trend,
                          "signal": signal, "reason": reason, "sample_count": len(candles),
                          "recent_signals": recent[-8:], "timeframe": timeframe, "closed_bar_only": True}
    return result


def sample_market_data(count: int = 900, timeframe: str = "M15") -> dict[str, list[Candle]]:
    from .timeframes import normalize_timeframe, timeframe_seconds
    timeframe = normalize_timeframe(timeframe)
    bar_seconds = timeframe_seconds(timeframe)
    if not isinstance(count, int) or not 201 <= count <= 30000:
        raise ValueError("Sample size must be between 201 and 30,000 candles.")
    start = datetime(2026, 8, 3, tzinfo=timezone.utc) if timeframe == "M15" else datetime(2026, 9, 1, tzinfo=timezone.utc)
    dates = []
    while len(dates) < count:
        if start.weekday() < 5:
            dates.append(int(start.timestamp()))
        start += timedelta(seconds=bar_seconds if timeframe == "M15" else -bar_seconds)
    if timeframe != "M15":
        dates.reverse()
    # Related USD motion plus independent pair noise, not real broker history.
    shared = random.Random(4207)
    usd = [shared.gauss(0, .00008) for _ in range(count)]
    result = {}
    for ordinal, (symbol, base, amplitude, drift) in enumerate((
        ("EURUSD", 1.085, .0011, .000002), ("GBPUSD", 1.275, .0015, -.000001), ("USDJPY", 146., .15, .0002))):
        rng = random.Random(914 + ordinal)
        spec = SPECS[symbol]
        previous = base
        rows = []
        for i, ts in enumerate(dates):
            scale = 130 if symbol.endswith("JPY") else 1
            wave = amplitude * (math.sin(i / 18) - math.sin((i - 1) / 18))
            direction = 1 if symbol.startswith("USD") else -1
            move = wave + drift + usd[i] * scale * direction + rng.gauss(0, .00011 * scale)
            close = max(previous + move, spec["pip_size"] * 10)
            wick = abs(rng.gauss(.00010 * scale, .00004 * scale))
            spread = spec["spread_pips"] * (1.8 if i % 96 in (0, 1, 95) else 1)
            rows.append(Candle(ts, previous, max(previous, close) + wick,
                               min(previous, close) - wick * rng.uniform(.7, 1.3), close, spread))
            previous = close
        result[symbol] = rows
    return result
