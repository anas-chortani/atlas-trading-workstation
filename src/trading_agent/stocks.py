"""Free-budget, daily US-equity momentum research, independent of FX trades.

Primary references checked 2026-11-07:
https://twelvedata.com/docs/market-data/time-series
https://twelvedata.com/pricing
https://support.twelvedata.com/en/articles/9935903-us-equities-market-data

The Basic feed is not a consolidated real-time tape. This screener deliberately
uses prior completed daily sessions, explicit provider trade volume and split-
adjusted PRICE returns, not total returns or an executable buy recommendation.
Every outbound request shares Atlas's existing persisted provider allowance.
"""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import csv
from datetime import datetime, timezone
import io
import json
import math
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, HTTPRedirectHandler, build_opener

from .core import Candle, calculate_features, validate_candles
from .live_data import ProviderError, RateLimitError, validate_api_key


DEFAULT_STOCKS = ["AAPL", "MSFT", "NVDA", "AMD", "TSLA", "SPY"]
MAX_UNIVERSE = 6
STOCK_CACHE_SECONDS = 900
MAX_RESPONSE_BYTES = 2_000_000
STOCK_ORIGIN = "https://api.twelvedata.com"
BENCHMARK = "SPY"
NOTE = ("Daily watchlist momentum research, not a whole-market or real-time stock scanner. "
        "Ranks are transparent checklists, not winning probabilities or trade orders. "
        "Split-adjusted price returns exclude dividends. The provider determines coverage and data revisions.")


def normalize_stock_symbol(value):
    if not isinstance(value, str):
        raise ValueError("Enter a US stock ticker, for example AAPL or BRK.B.")
    symbol = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", symbol):
        raise ValueError("Use a US ticker of 1-5 letters, with an optional share-class suffix.")
    return symbol


def _finite(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _number(value, *, volume=False):
    if isinstance(value, bool):
        raise ValueError("Invalid stock number.")
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Invalid stock number.") from None
    upper = 1e15 if volume else 1e9
    if not math.isfinite(result) or not (0 <= result <= upper if volume else 0 < result <= upper):
        raise ValueError("Stock values must be finite and within supported bounds.")
    return result


def _session_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A daily session date is required.")
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        date = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is None or date.utcoffset() is None or date.utcoffset().total_seconds() != 0:
            raise ValueError("Use a session date or explicit UTC-midnight timestamp.")
        if date.hour or date.minute or date.second or date.microsecond:
            raise ValueError("Daily session timestamps must use UTC-midnight labels.")
    if date.weekday() >= 5:
        raise ValueError("US equity session dates cannot be Saturday or Sunday.")
    timestamp = int(date.timestamp())
    if timestamp <= 0:
        raise ValueError("Daily session date is unsupported.")
    return timestamp


def _published_session(timestamp, now):
    # Daily API datetimes are EXCHANGE session-date labels; the documented
    # timezone parameter is ignored at daily resolution. Use UTC midnight only
    # as a stable date key, never as the actual US session open. The conservative
    # next-day 06:00 UTC cutoff is beyond midnight ET in both standard and DST
    # time, excludes forming/current-day sessions and tolerates EOD publication.
    return timestamp + 86400 + 6 * 3600 <= now


def _validate_stock_bars(bars, minimum=61):
    validate_candles(bars, minimum=minimum)
    for bar in bars:
        if bar.timestamp % 86400 or datetime.fromtimestamp(bar.timestamp, timezone.utc).weekday() >= 5:
            raise ValueError("Use daily US weekday session-date candles.")
        if max(bar.open, bar.high, bar.low, bar.close) > 1e9:
            raise ValueError("Stock prices exceed the supported bounds.")
        if bar.volume is not None and (bar.volume_kind != "trade" or bar.volume > 1e15):
            raise ValueError("Stock volume must identify measured traded shares.")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class StockDataClient:
    """Fixed-origin authenticated daily request; key stays out of URLs/errors."""
    def __init__(self, api_key, transport=None, clock=time.time):
        self._key = validate_api_key(api_key)
        self._transport = transport or build_opener(_NoRedirect()).open
        self._clock = clock

    @staticmethod
    def _error(code, retry_after=None):
        try:code = int(code)
        except (TypeError, ValueError):code = 0
        if code == 429:
            raise RateLimitError("The provider's free stock-data allowance is exhausted. Wait before refreshing.", retry_after=retry_after or 60)
        if code == 401:
            raise ProviderError("The stock provider did not accept the saved key. Check it in Settings.", code="authentication")
        if code == 403:
            raise ProviderError("The provider did not enable this US stock history for the account. Atlas will not purchase access.", code="entitlement")
        if code == 404:
            raise ProviderError("The provider could not find this US stock ticker.", code="unsupported_symbol")
        raise ProviderError("The stock provider could not serve this daily-history request.", code="unavailable")

    def fetch_history(self, symbol, count=300):
        symbol = normalize_stock_symbol(symbol)
        if isinstance(count, bool) or not isinstance(count, int) or not 61 <= count <= 1000:
            raise ValueError("Request 61-1,000 daily stock candles.")
        params = {"symbol": symbol, "interval": "1day", "outputsize": min(count+2, 1002),
                  "order": "asc", "format": "JSON", "adjust": "splits", "prepost": "false"}
        request = Request(STOCK_ORIGIN+"/time_series?"+urlencode(params),
                          headers={"Accept": "application/json", "Authorization": "apikey "+self._key,
                                   "User-Agent": "AtlasResearch/0.4"})
        try:
            with closing(self._transport(request, timeout=10)) as response:
                raw = response.read(MAX_RESPONSE_BYTES+1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise ProviderError("The stock history response was too large.", code="invalid_data")
                if getattr(response, "status", 200) != 200:self._error(response.status)
        except HTTPError as exc:
            code = exc.code
            delay = exc.headers.get("Retry-After", "") if exc.headers else ""
            exc.close()
            self._error(code, min(86400, int(delay)) if delay.isdigit() else None)
        except (URLError, OSError, TimeoutError):
            raise ProviderError("The stock data provider could not be reached. Saved prices were not refreshed.", code="network") from None
        try:payload = json.loads(raw)
        except (ValueError, UnicodeError, TypeError):
            raise ProviderError("The stock provider returned unreadable data.", code="invalid_data") from None
        if not isinstance(payload, dict):
            raise ProviderError("The stock provider returned an invalid response.", code="invalid_data")
        if payload.get("status") == "error" or payload.get("code") in (400,401,403,404,429,500,503):
            self._error(payload.get("code"))
        meta, values = payload.get("meta"), payload.get("values")
        if not isinstance(meta, dict) or meta.get("symbol") != symbol or meta.get("interval") != "1day":
            raise ProviderError("The stock history instrument or interval did not match the request.", code="invalid_data")
        if (meta.get("currency") != "USD" or meta.get("exchange_timezone") != "America/New_York"
                or meta.get("type") not in ("Common Stock", "ETF", "American Depositary Receipt", "REIT", "Preferred Stock")):
            raise ProviderError("Only USD-denominated US-listed stock and ETF histories are supported here.", code="unsupported_symbol")
        if not isinstance(values, list) or not values or len(values) > 1100:
            raise ProviderError("The stock provider did not return usable daily candles.", code="invalid_data")
        now = float(self._clock())
        previous, bars, discarded = None, [], 0
        for row in values:
            if not isinstance(row, dict):
                raise ProviderError("The stock provider returned a malformed candle.", code="invalid_data")
            try:
                timestamp = _session_timestamp(row["datetime"])
                if previous is not None and timestamp <= previous:raise ValueError("Daily dates are not chronological.")
                previous = timestamp
                volume = _number(row["volume"], volume=True) if row.get("volume") not in (None, "") else None
                bar = Candle(timestamp, *(_number(row[key]) for key in ("open","high","low","close")),
                             0.0, volume, "trade" if volume is not None else None)
            except (ValueError, KeyError, TypeError, OverflowError):
                raise ProviderError("The provider returned invalid or nonchronological daily stock candles.", code="invalid_data") from None
            if not _published_session(timestamp, now):
                discarded += 1
                continue
            bars.append(bar)
        try:_validate_stock_bars(bars)
        except ValueError:
            raise ProviderError("At least 61 completed daily stock candles are required.", code="insufficient_data") from None
        bars = bars[-count:]
        return {"candles": bars, "meta": {"symbol": symbol, "provider": "Twelve Data", "interval": "1day",
                "exchange": str(meta.get("exchange", "US exchange"))[:60], "currency": "USD",
                "exchange_timezone": "America/New_York", "adjustment": "splits", "source": "provider",
                "latest_session": datetime.fromtimestamp(bars[-1].timestamp, timezone.utc).date().isoformat(),
                "received_at": int(now), "discarded_incomplete_bars": discarded,
                "volume_kind": "trade" if any(bar.volume is not None for bar in bars) else "unavailable",
                "volume_coverage": "Provider-reported daily traded shares where available; not a live consolidated tape.",
                "timestamp_basis": "UTC-midnight label of the exchange session date, not actual session open.",
                "completion_policy": "Exclude current session; retain dates only after 06:00 UTC on the next calendar day."}}


def momentum_row(symbol, bars, benchmark=None, *, metadata=None, now=None, feed_error=""):
    """Causal, deterministic rank from completed sessions. No execution signal."""
    _validate_stock_bars(bars)
    now = time.time() if now is None else now
    bars=[bar for bar in bars if _published_session(bar.timestamp,now)]
    _validate_stock_bars(bars)
    if benchmark:benchmark=[bar for bar in benchmark if _published_session(bar.timestamp,now)]
    metadata = metadata or {}
    last = bars[-1]
    features = calculate_features(bars)
    f = features[-1]
    closes = [bar.close for bar in bars]
    roc = lambda count: 100*(last.close/closes[-count-1]-1) if len(closes) > count else None
    roc5, roc20, roc60 = (roc(count) for count in (5,20,60))
    rs20 = None
    if benchmark:
        prices = {bar.timestamp: bar.close for bar in benchmark}
        if bars[-21].timestamp in prices and last.timestamp in prices and benchmark[-1].timestamp == last.timestamp:
            benchmark_return = prices[last.timestamp]/prices[bars[-21].timestamp]-1
            rs20 = roc20-100*benchmark_return
    prior = bars[-21:-1]
    volume_ready = len(prior)==20 and all(bar.volume is not None and bar.volume_kind=="trade" for bar in prior)
    dollar_volume = sum(bar.close*bar.volume/20 for bar in prior) if volume_ready else None
    relative_volume = f["relative_volume20"] if last.volume_kind=="trade" else None
    atr_pct = 100*f["atr14"]/last.close if f["atr14"] is not None else None
    resistance20 = max(bar.high for bar in prior)
    breakout = last.close > resistance20
    high52 = max(bar.high for bar in bars[-252:]) if len(bars)>=252 else None
    distance = 100*(last.close/high52-1) if high52 else None
    full_trend = all(f.get(key) is not None for key in ("ema50","ema100","ema200"))
    aligned = bool(full_trend and last.close>f["ema50"]>f["ema100"]>f["ema200"])
    def bounded(value, cap):return max(0., min(cap, value))
    components = {"trend": 25. if aligned else 10. if f["ema50"] is not None and last.close>f["ema50"] else 0.,
                  "roc20": bounded((roc20 or 0)*2,20), "roc60": bounded((roc60 or 0),15),
                  "relative_strength": bounded((rs20 or 0)*1.5,15),
                  "relative_volume": 10. if relative_volume is not None and relative_volume>=1.2 else 5. if relative_volume is not None and relative_volume>=1 else 0.,
                  "breakout": 10. if breakout else 0., "near_52w_high": 5. if distance is not None and distance>=-5 else 0.}
    score = round(sum(components.values()), 2)
    blockers, reasons = [], []
    if feed_error:blockers.append("Stock data needs attention: "+str(feed_error)[:200])
    if metadata.get("source") == "imported":blockers.append("Imported history is research data, not a current stock opportunity.")
    if metadata.get("adjustment") != "splits":blockers.append("Split adjustment is unknown; corporate actions can distort momentum.")
    if now-last.timestamp > 8*86400:blockers.append("The latest daily session is too old for a current watchlist rank.")
    if not full_trend:blockers.append("EMA200 is warming up; at least 200 daily sessions are needed.")
    if not volume_ready or relative_volume is None:blockers.append("Comparable measured share volume is unavailable.")
    if dollar_volume is not None and dollar_volume<10_000_000:blockers.append("Average daily dollar volume is below the $10M research liquidity filter.")
    if last.close<5:blockers.append("Price is below the $5 research liquidity filter.")
    if atr_pct is not None and atr_pct>8:blockers.append("Daily ATR exceeds 8% of price; volatility is above this screener's limit.")
    if rs20 is None and symbol!=BENCHMARK:blockers.append("SPY dates are missing or misaligned; relative strength cannot be verified.")
    if aligned:reasons.append("Price and EMA50/100/200 align upward.")
    if roc20 is not None and roc20>0:reasons.append(f"20-session price momentum is +{roc20:.2f}%.")
    if rs20 is not None and rs20>0:reasons.append(f"Outperformed SPY by {rs20:.2f} percentage points across the same dates.")
    if relative_volume is not None:reasons.append(f"Latest share volume is {relative_volume:.2f}× the previous 20-session mean.")
    if breakout:reasons.append("Daily close exceeded the previous 20-session high.")
    eligible = score>=65 and aligned and (roc20 or 0)>0 and (rs20 or 0)>0 and not blockers
    row = {"symbol":symbol,"price":last.close,"timestamp":last.timestamp,
           "as_of":datetime.fromtimestamp(last.timestamp,timezone.utc).date().isoformat(),
           "roc5_pct":roc5,"roc20_pct":roc20,"roc60_pct":roc60,"relative_strength20_pct":rs20,
           "relative_volume20":relative_volume,"volume":last.volume,"volume_kind":last.volume_kind,
           "ema20":f["ema20"],"ema50":f["ema50"],"ema100":f["ema100"],"ema200":f["ema200"],
           "macd":f["macd"],"macd_signal":f["macd_signal"],"macd_hist":f["macd_hist"],
           "atr_pct":atr_pct,"avg_dollar_volume20":dollar_volume,"breakout20":breakout,
           "distance_52w_high_pct":distance,"momentum_score":score,"score_components":components,
           "status":"WATCH" if eligible else "WAIT","reasons":reasons,"blockers":blockers,
           "adjustment":metadata.get("adjustment","unknown"),"source":metadata.get("source","unknown"),
           "note":"Research watchlist rank only; no buy/sell order or guaranteed performance."}
    # A final numerical boundary guarantees JSON serialization and never turns
    # numerical overflow into a seemingly high-confidence rank.
    for key,value in list(row.items()):
        if isinstance(value,float) and not math.isfinite(value):
            row[key]=None
            row["status"]="WAIT"
            if "Numerical inputs exceeded supported analysis bounds." not in row["blockers"]:
                row["blockers"].append("Numerical inputs exceeded supported analysis bounds.")
    return row


class StockScreener:
    """Persisted small-universe scanner sharing LiveWorkspace's request lock."""
    def __init__(self, workspace, client_factory=None, clock=time.time):
        self.workspace = workspace
        self.store = workspace.store
        self._clock = clock
        self._client_factory = client_factory or (lambda key:StockDataClient(key,clock=clock))
        saved = self.store.get("stock_screener",{})
        self.universe = saved.get("universe",list(DEFAULT_STOCKS))
        self.histories = {symbol:[Candle(**bar) for bar in bars] for symbol,bars in saved.get("histories",{}).items()}
        self.metadata = saved.get("meta",{})
        self.updated_at = saved.get("updated_at")
        self.last_attempt_at = saved.get("last_attempt_at")
        self.error = saved.get("error","")
        self._retry_after = saved.get("retry_after",0)

    def _save(self):
        self.store.put("stock_screener",{"universe":self.universe,
            "histories":{symbol:[bar.to_dict() for bar in bars] for symbol,bars in self.histories.items()},
            "meta":self.metadata,"updated_at":self.updated_at,"last_attempt_at":self.last_attempt_at,
            "error":self.error,"retry_after":self._retry_after})

    @staticmethod
    def _universe(payload, default):
        if not isinstance(payload,dict) or set(payload)-{"symbols"}:
            raise ValueError("Stock scan accepts only a symbols list.")
        values = payload.get("symbols",default)
        if not isinstance(values,list) or not 1<=len(values)<=MAX_UNIVERSE:
            raise ValueError("Choose up to five US stocks plus the SPY benchmark per free-budget scan.")
        symbols = [normalize_stock_symbol(value) for value in values]
        if len(set(symbols))!=len(symbols):raise ValueError("Choose different stock tickers.")
        if BENCHMARK not in symbols:symbols.append(BENCHMARK)
        if len(symbols)>MAX_UNIVERSE:
            raise ValueError("This free-budget scan supports five stocks plus SPY.")
        return symbols

    def scan(self,payload=None):
        symbols = self._universe({} if payload is None else payload,self.universe)
        if self.workspace.kill_switch:raise ValueError("Market monitoring is paused. Resume Atlas before requesting stock data.")
        now = float(self._clock())
        if now<self._retry_after:raise ValueError("Stock requests are cooling down. Try after the provider's retry window.")
        if not self.workspace.live._network_lock.acquire(blocking=False):
            raise ValueError("Another market refresh is running. Wait before scanning stocks.")
        try:
            key = self.workspace.live._key()
            if not key:raise ProviderError("Connect a free Twelve Data key in Settings before scanning US stocks.",code="needs_key")
            client = self._client_factory(key)
            staged_data,staged_meta={},{}
            self.last_attempt_at=int(now)
            needed=sum(not (self.metadata.get(symbol,{}).get("source")=="provider" and symbol in self.histories
                           and 0<=now-self.metadata.get(symbol,{}).get("received_at",0)<STOCK_CACHE_SECONDS) for symbol in symbols)
            allowance=self.workspace.live.budget.snapshot()
            if needed>allowance["remaining_day"]:
                raise RateLimitError("The remaining daily provider allowance cannot cover this stock batch. Choose fewer tickers or wait for UTC midnight.",
                                     retry_after=max(1,allowance["next_day_at"]-int(now)),code="daily_budget")
            if needed>allowance["remaining_minute"]:
                raise RateLimitError("The shared provider allowance cannot cover this stock batch yet. Wait for the next minute to avoid wasting partial requests.",
                                     retry_after=max(1,allowance["next_minute_at"]-int(now)),code="minute_budget")
            for symbol in symbols:
                meta=self.metadata.get(symbol,{})
                cached=(meta.get("source")=="provider" and symbol in self.histories
                        and 0<=now-meta.get("received_at",0)<STOCK_CACHE_SECONDS)
                if cached:
                    staged_data[symbol]=self.histories[symbol]
                    staged_meta[symbol]=meta
                    continue
                self.workspace.live._reserve()
                item=client.fetch_history(symbol)
                _validate_stock_bars(item["candles"])
                staged_data[symbol]=item["candles"]
                staged_meta[symbol]=item["meta"]
            with self.workspace.lock:
                self.universe=symbols
                self.histories=staged_data
                self.metadata=staged_meta
                # updated_at describes the newest actual provider receipt, not
                # this button click; fully cached scans do not fake freshness.
                self.updated_at=max(meta.get("received_at",0) for meta in staged_meta.values())
                self.error=""
                self._retry_after=0
                self._save()
                self.store.event("stock_scan",f"Reviewed {len(symbols)} daily US stock/ETF histories using the shared free budget.",
                                 detail={"universe":symbols,"benchmark":BENCHMARK,"timeframe":"D1"})
            return self.state()
        except (ProviderError,RateLimitError,OSError,TimeoutError) as exc:
            message=str(exc) if isinstance(exc,(ProviderError,RateLimitError)) else "The stock-data provider could not be reached."
            with self.workspace.lock:
                self.error=message
                self._retry_after=0 if getattr(exc,"code","")=="needs_key" else now+max(60,min(86400,getattr(exc,"retry_after",60)))
                self._save()
                self.store.event("stock_error",message)
            raise ValueError(message) from None
        except Exception:
            # Neither a malformed provider fixture nor a storage/validation
            # exception may echo credential-bearing URLs or leave cached rows
            # looking like a successful fresh scan.
            message="The latest stock history could not be validated. Saved research was retained."
            with self.workspace.lock:
                self.error=message
                self._retry_after=now+60
                self._save()
                self.store.event("stock_error",message)
            raise ValueError(message) from None
        finally:
            self.workspace.live._network_lock.release()

    def import_csv(self,payload):
        if not isinstance(payload,dict) or set(payload)-{"symbol","csv","adjustment"}:
            raise ValueError("Stock import accepts symbol, csv and adjustment only.")
        symbol=normalize_stock_symbol(payload.get("symbol"))
        text=payload.get("csv")
        adjustment=payload.get("adjustment","unknown")
        if adjustment not in ("split","splits","unknown"):
            raise ValueError("Declare adjustment as split or unknown; imported claims are not provider-verified.")
        if not isinstance(text,str) or not 1<=len(text)<=1_500_000:
            raise ValueError("Stock CSV must be text under 1.5 MB.")
        reader=csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        columns=reader.fieldnames or []
        date_field="date" if "date" in columns else "timestamp"
        if not {date_field,"open","high","low","close"}.issubset(columns) or len(columns)!=len(set(columns)):
            raise ValueError("Stock CSV needs date (or timestamp),open,high,low,close and optional volume.")
        bars=[]
        now=float(self._clock())
        for index,row in enumerate(reader,2):
            if index>3001:raise ValueError("Stock CSV supports at most 3,000 daily sessions.")
            try:
                timestamp=_session_timestamp(row[date_field])
                if not _published_session(timestamp,now):raise ValueError("Current or unfinished daily sessions are not accepted.")
                if bars and timestamp<=bars[-1].timestamp:raise ValueError("Dates must be chronological without duplicates.")
                volume=_number(row["volume"],volume=True) if row.get("volume") not in (None,"") else None
                if row.get("volume_kind") not in (None,"","trade"):raise ValueError("Stock volume must count traded shares.")
                bars.append(Candle(timestamp,*(_number(row[key]) for key in ("open","high","low","close")),
                                   0.,volume,"trade" if volume is not None else None))
            except (ValueError,TypeError,KeyError,OverflowError) as exc:
                raise ValueError(f"Stock CSV row {index}: {exc}") from None
        _validate_stock_bars(bars)
        with self.workspace.live._network_lock:
            with self.workspace.lock:
                self.histories[symbol]=bars
                self.metadata[symbol]={"symbol":symbol,"source":"imported","provider":"User CSV",
                    "adjustment":"splits" if adjustment in ("split","splits") else "unknown",
                    "currency":"USD","interval":"1day","received_at":None,
                    "imported_at":int(now),"latest_session":datetime.fromtimestamp(bars[-1].timestamp,timezone.utc).date().isoformat(),
                    "volume_kind":"trade" if any(bar.volume is not None for bar in bars) else "unavailable",
                    "note":"User-declared US-session dates and adjustment are not independently verified."}
                if symbol not in self.universe:
                    self.universe=([s for s in self.universe if s!=BENCHMARK]+[symbol])[-5:]+[BENCHMARK]
                self.error=""
                self._save()
                self.store.event("stock_import",f"Imported {len(bars)} daily research sessions; not current stock entry guidance.",symbol)
        return self.state()

    def state(self):
        now=float(self._clock())
        benchmark=self.histories.get(BENCHMARK)
        has_provider=any(meta.get("source")=="provider" for meta in self.metadata.values())
        connected=bool(self.workspace.live._key()) if has_provider else False
        effective_error=self.error or ("Market-data access is disconnected; saved stock research is historical." if has_provider and not connected else "")
        if self.workspace.kill_switch:effective_error=effective_error or "Analysis is paused in Atlas."
        rows=[]
        for symbol in self.universe:
            bars=self.histories.get(symbol)
            if not bars:continue
            rows.append(momentum_row(symbol,bars,benchmark,metadata=self.metadata.get(symbol,{}),now=now,feed_error=effective_error))
        rows.sort(key=lambda row:(row["symbol"]==BENCHMARK,-(row.get("momentum_score") or 0),row["symbol"]))
        for rank,row in enumerate(rows,1):row["rank"]=rank
        source=("Imported daily research" if rows and all(self.metadata[row["symbol"]].get("source")=="imported" for row in rows)
                else "Twelve Data completed daily sessions" if rows else "Not connected")
        status="error" if self.error else "ready" if rows and connected else "needs_key" if has_provider and not connected else "imported" if rows else "needs_key"
        if rows and has_provider and not connected:source="Saved daily stock history"
        return {"status":status,"error":effective_error,"source":source,"updated_at":self.updated_at,
                "last_attempt_at":self.last_attempt_at,"retry_after":self._retry_after,
                "as_of":max((row["as_of"] for row in rows),default=None),"universe":list(self.universe),
                "benchmark":BENCHMARK,"timeframe":"D1","free_only":True,"max_symbols":MAX_UNIVERSE,
                "rows":rows,"histories":{symbol:[bar.to_dict() for bar in bars[-300:]] for symbol,bars in self.histories.items() if symbol in self.universe},
                "meta":deepcopy(self.metadata),"note":NOTE,
                "score_note":"0-100: trend25 + ROC20≤20 + ROC60≤15 + relative-strength≤15 + volume≤10 + breakout10 + near-52w-high5.",
                "session_note":"Completed daily session-date labels, not a live intraday tape. No live market-open flag is inferred from weekday alone."}
