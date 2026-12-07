"""Independent Forex data access and local credential protection.

Primary API references checked 2026-11-05:
https://twelvedata.com/docs/market-data/time-series
https://twelvedata.com/docs/market-data/quote
https://twelvedata.com/forex

The provider supplies aggregate Forex prices, not executable broker bid/ask.
REST polling is sampled data, not a tick stream. Provider credentials never
appear in returned state, error messages or logs. No requests occur on import.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .core import Candle, SPECS
from .timeframes import TIMEFRAMES, normalize_timeframe, timeframe_seconds

PROVIDER = "Twelve Data"
API_ORIGIN = "https://api.twelvedata.com"
MAX_RESPONSE_BYTES = 2_000_000
INTERVAL_SECONDS = 900


class ProviderError(RuntimeError):
    def __init__(self, message, *, code="provider_error"):
        super().__init__(message)
        self.code = code


class RateLimitError(ProviderError):
    def __init__(self, message, *, retry_after=60, code="rate_limit"):
        super().__init__(message, code=code)
        self.retry_after = max(1, int(math.ceil(retry_after)))


def validate_api_key(key):
    if not isinstance(key, str):
        raise ValueError("Enter the API key copied from your Twelve Data account.")
    key = key.strip()
    if not 8 <= len(key) <= 200 or not all(33 <= ord(c) <= 126 for c in key):
        raise ValueError("The API key must contain 8-200 printable characters without spaces.")
    return key


def _symbol(value):
    if not isinstance(value, str):
        raise ValueError("Choose a registered Forex pair.")
    canonical = value.upper().replace("/", "").strip()
    if canonical not in SPECS:
        raise ValueError("Choose a registered Forex pair.")
    return canonical


def _positive(value, field):
    if isinstance(value, bool):
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data") from None
    if not math.isfinite(number) or number <= 0:
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data")
    return number


def _matching_symbol(value, expected):
    try:
        actual = _symbol(value)
    except ValueError:
        raise ProviderError("The provider returned an unknown instrument.", code="invalid_data") from None
    if actual != expected:
        raise ProviderError("The provider returned data for a different instrument.", code="invalid_data")


def _timestamp(value, field):
    if isinstance(value, bool):
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data") from None
    if not math.isfinite(number) or number <= 0 or number != int(number):
        raise ProviderError(f"The provider returned an invalid {field}.", code="invalid_data")
    return int(number)


class TwelveDataClient:
    """Small, bounded REST adapter. ``transport`` follows ``urlopen``'s API.

    The injected transport receives a urllib Request and timeout=10 and returns
    a file-like HTTP response with read()/close(). It exists for offline tests.
    Request budgeting is intentionally external, so the service can persist one
    account-wide budget across history/quote requests and restarts.
    """
    def __init__(self, api_key, transport=None, clock=time.time):
        self._api_key = validate_api_key(api_key)
        self._transport = transport if transport is not None else urlopen
        self._clock = clock

    @staticmethod
    def _raise_api_error(code, *, message="", retry_after=None):
        # Inspect quota wording only to select backoff. Never echo provider text:
        # provider errors and URLs can contain credential-bearing query strings.
        try:
            code = int(code)
        except (ValueError, TypeError):
            code = 0
        if code == 429:
            delay = retry_after or (900 if "daily" in str(message).lower() else 60)
            raise RateLimitError("The data provider's request allowance is exhausted. Atlas will wait before retrying.", retry_after=delay)
        if code == 401:
            raise ProviderError("The provider did not accept this API key. Check the key in Live data settings.", code="authentication")
        if code == 403:
            raise ProviderError("This data is not enabled for the provider account. Check the key and Forex plan access.", code="entitlement")
        if code == 404:
            raise ProviderError("The provider could not find this Forex instrument.", code="unsupported_symbol")
        if code in (400, 422):
            raise ProviderError("The provider could not serve this request. Check Forex access and try again later.", code="request_rejected")
        raise ProviderError("The market-data provider is temporarily unavailable. No replacement live price was invented.", code="unavailable")

    def _request(self, endpoint, params):
        if endpoint not in ("time_series", "quote"):
            raise ValueError("Unsupported provider operation.")
        request = Request(API_ORIGIN + "/" + endpoint + "?" + urlencode({**params, "apikey": self._api_key}),
                          headers={"Accept": "application/json", "User-Agent": "AtlasForex/0.2"}, method="GET")
        try:
            with closing(self._transport(request, timeout=10)) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ProviderError("The provider response was too large to use safely.", code="invalid_data")
                status = getattr(response, "status", 200)
                if status != 200:
                    self._raise_api_error(status)
        except HTTPError as exc:
            retry_after = None
            try:
                header = exc.headers.get("Retry-After", "") if exc.headers else ""
                if header.isdigit():
                    retry_after = min(86400, int(header))
                raw_error = exc.read(4096)
                body = json.loads(raw_error)
                text = body.get("message", "") if isinstance(body, dict) else ""
            except (ValueError, OSError):
                text = ""
            finally:
                exc.close()
            self._raise_api_error(exc.code, message=text, retry_after=retry_after)
        except (URLError, OSError, TimeoutError):
            raise ProviderError("Atlas could not reach Twelve Data. Check your internet connection and try again.", code="network") from None
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError, TypeError):
            raise ProviderError("The provider returned an unreadable response.", code="invalid_data") from None
        if not isinstance(payload, dict):
            raise ProviderError("The provider returned an unexpected response.", code="invalid_data")
        if payload.get("status") == "error" or payload.get("code") in (400, 401, 403, 404, 422, 429, 500, 503):
            self._raise_api_error(payload.get("code"), message=payload.get("message", ""))
        return payload

    def fetch_history(self, symbol, count=500, timeframe="M15"):
        symbol = _symbol(symbol)
        timeframe = normalize_timeframe(timeframe)
        interval_seconds = timeframe_seconds(timeframe)
        interval = TIMEFRAMES[timeframe]["provider_interval"]
        if isinstance(count, bool) or not isinstance(count, int) or not 201 <= count <= 5000:
            raise ValueError("History requires 201-5,000 completed bars.")
        payload = self._request("time_series", {"symbol": symbol[:3] + "/" + symbol[3:],
            "interval": interval, "outputsize": min(count + 1, 5000), "timezone": "UTC", "order": "asc", "format": "JSON"})
        meta = payload.get("meta")
        if not isinstance(meta, dict):
            raise ProviderError("The provider did not identify the requested history.", code="invalid_data")
        _matching_symbol(meta.get("symbol", ""), symbol)
        if meta.get("interval") != interval:
            raise ProviderError("The provider returned an unexpected candle interval.", code="invalid_data")
        # The request explicitly uses UTC. The documented exchange_timezone
        # describes the venue, not the selected output timezone, so it is not
        # used to reinterpret UTC output datetimes.
        values = payload.get("values")
        if not isinstance(values, list) or not values:
            raise ProviderError("No historical candles are available for this instrument.", code="insufficient_data")
        if len(values) > 5100:
            raise ProviderError("The provider returned an unexpected history size.", code="invalid_data")
        now = int(self._clock())
        previous = None
        candles = []
        discarded = 0
        for row in values:
            if not isinstance(row, dict):
                raise ProviderError("The provider returned a malformed candle.", code="invalid_data")
            try:
                raw_time = row["datetime"]
                if not isinstance(raw_time, str):
                    raise ValueError()
                dt = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                elif dt.utcoffset().total_seconds() != 0:
                    raise ValueError()
                if dt.microsecond:
                    raise ValueError()
                timestamp = int(dt.timestamp())
            except (KeyError, ValueError, TypeError, OverflowError, OSError):
                raise ProviderError("The provider returned an invalid UTC candle timestamp.", code="invalid_data") from None
            if timestamp <= 0 or timestamp % interval_seconds:
                raise ProviderError(f"The provider returned a candle outside the {timeframe} time grid.", code="invalid_data")
            if previous is not None and timestamp <= previous:
                raise ProviderError("Provider candles were duplicated or out of chronological order.", code="invalid_data")
            previous = timestamp
            try:
                candle = Candle(timestamp, *(_positive(row[field], field) for field in ("open", "high", "low", "close")),
                                float(SPECS[symbol]["spread_pips"]))
            except KeyError:
                raise ProviderError("A provider candle is missing an OHLC value.", code="invalid_data") from None
            except ValueError:
                raise ProviderError("The provider returned inconsistent OHLC prices.", code="invalid_data") from None
            if timestamp + interval_seconds > now:
                discarded += 1
                continue
            candles.append(candle)
        if len(candles) < 201:
            raise ProviderError(f"At least 201 completed {timeframe} candles are required before Atlas can analyze this pair.", code="insufficient_data")
        candles = candles[-count:]
        return {"candles": candles, "meta": {"provider": PROVIDER, "symbol": symbol,
            "price_basis": "provider aggregate", "interval": interval, "timeframe": timeframe, "received_at": now,
            "last_bar_close": candles[-1].timestamp + interval_seconds, "source": "Twelve Data Forex REST",
            "discarded_incomplete_bars": discarded, "spread_is_modelled": True,
            "volume_kind": "unavailable", "volume_note": "This Forex OHLC feed does not supply traded or tick volume.",
            "note": "Aggregate provider OHLC; no executable broker bid/ask. Spread values are simulator assumptions."}}

    def fetch_quote(self, symbol):
        symbol = _symbol(symbol)
        payload = self._request("quote", {"symbol": symbol[:3] + "/" + symbol[3:], "interval": "1min", "timezone": "UTC", "format": "JSON"})
        _matching_symbol(payload.get("symbol", ""), symbol)
        price = _positive(payload.get("close"), "quote price")
        # A quote's timestamp is interval-open; last_quote_at is the last minute
        # candle. Neither is replaced with the time Atlas received the response.
        last_quote = payload.get("last_quote_at")
        timestamp = _timestamp(last_quote if last_quote is not None else payload.get("timestamp"), "quote timestamp")
        now = int(self._clock())
        if timestamp > now + 60:
            raise ProviderError("The provider quote timestamp is ahead of the local clock.", code="invalid_data")
        market_open = payload.get("is_market_open")
        if market_open is not None and not isinstance(market_open, bool):
            raise ProviderError("The provider returned an invalid market status.", code="invalid_data")
        return {"symbol": symbol, "price": price, "timestamp": timestamp, "received_at": now,
                "provider": PROVIDER, "bid": None, "ask": None,
                "timestamp_kind": "last_minute_candle" if last_quote is not None else "interval_open",
                "market_open": market_open, "price_basis": "provider aggregate"}


class RequestBudget:
    """Account-wide conservative guard, to be persisted after every reservation.

    A reservation remains consumed even if a request fails. State uses UTC day
    boundaries and fixed minute buckets, and contains no provider credential.
    """
    def __init__(self, state=None, clock=time.time, *, minute_limit=7, daily_limit=780):
        if type(minute_limit) is not int or type(daily_limit) is not int or minute_limit < 1 or daily_limit < 1:
            raise ValueError("Request limits must be positive integers.")
        if state is not None and not isinstance(state, dict):
            raise ValueError("Request budget state must be an object.")
        self._state = state if state is not None else {}
        self._clock = clock
        self.minute_limit = minute_limit
        self.daily_limit = daily_limit
        self._lock = threading.RLock()
        for field in ("count", "countminute"):
            value = self._state.get(field, 0)
            if type(value) is not int or value < 0:
                raise ValueError("Stored request counters are invalid.")
        self._rotate()

    @property
    def state(self):
        return self._state

    def _rotate(self):
        now = int(self._clock())
        day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        minute = now // 60
        if self._state.get("day") != day:
            self._state.update(day=day, count=0)
        if self._state.get("minute") != minute:
            self._state.update(minute=minute, countminute=0)
        return now

    def reserve(self, amount=1):
        if type(amount) is not int or amount < 1:
            raise ValueError("Reserve a positive integer number of credits.")
        with self._lock:
            now = self._rotate()
            if self._state["count"] + amount > self.daily_limit:
                tomorrow = (now // 86400 + 1) * 86400
                raise RateLimitError("Atlas has reached its daily provider budget. Live updates resume after UTC midnight.", retry_after=tomorrow - now, code="daily_budget")
            if self._state["countminute"] + amount > self.minute_limit:
                raise RateLimitError("Atlas is pacing requests to fit the provider allowance. Please wait for the next minute.", retry_after=(now // 60 + 1) * 60 - now, code="minute_budget")
            self._state["count"] += amount
            self._state["countminute"] += amount
            return self.snapshot()

    def snapshot(self):
        with self._lock:
            now = self._rotate()
            return {**self._state, "minute_limit": self.minute_limit, "daily_limit": self.daily_limit,
                    "remaining_day": max(0, self.daily_limit - self._state["count"]),
                    "remaining_minute": max(0, self.minute_limit - self._state["countminute"]),
                    "next_minute_at": (now // 60 + 1) * 60, "next_day_at": (now // 86400 + 1) * 86400}


class SecretStore:
    """User-bound Windows DPAPI storage, with a session-only non-Windows fallback."""
    _MAGIC = b"ATLAS_DPAPI_V1\n"

    def __init__(self, directory):
        self.path = Path(directory) / "provider-key.bin"
        self._memory_key = None

    @property
    def storage_mode(self):
        return "windows-dpapi" if os.name == "nt" else "session-only"

    @staticmethod
    def _crypt(raw, protect):
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        buffer = ctypes.create_string_buffer(raw)
        source = DATA_BLOB(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
        result = DATA_BLOB()
        if protect:
            function = crypt32.CryptProtectData
            function.argtypes = [ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                                 ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
            function.restype = wintypes.BOOL
            success = function(ctypes.byref(source), "Atlas provider API key", None, None, None, 1, ctypes.byref(result))
        else:
            function = crypt32.CryptUnprotectData
            function.argtypes = [ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(DATA_BLOB),
                                 ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB)]
            function.restype = wintypes.BOOL
            success = function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result))
        if not success:
            raise ProviderError("Windows could not protect or unlock the provider key for this user. Enter the key again.", code="credential_storage")
        try:
            return ctypes.string_at(result.pbData, result.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(result.pbData, ctypes.c_void_p))

    def save(self, key):
        key = validate_api_key(key)
        if os.name != "nt":
            self._memory_key = key
            return False
        encrypted = self._MAGIC + self._crypt(key.encode("ascii"), True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix="provider-key-", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except OSError:
            raise ProviderError("The provider key could not be saved on this computer.", code="credential_storage") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self._memory_key = key
        return True

    def load(self):
        if self._memory_key is not None:
            return self._memory_key
        if os.name != "nt" or not self.path.exists():
            return None
        try:
            payload = self.path.read_bytes()
            if not payload.startswith(self._MAGIC) or len(payload) > 10000:
                raise ValueError()
            key = self._crypt(payload[len(self._MAGIC):], False).decode("ascii")
            key = validate_api_key(key)
        except (OSError, ValueError, UnicodeError):
            raise ProviderError("The saved provider key could not be read. Enter your key again in Live data settings.", code="credential_storage") from None
        self._memory_key = key
        return key

    def clear(self):
        self._memory_key = None
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            raise ProviderError("The saved provider key could not be removed.", code="credential_storage") from None
