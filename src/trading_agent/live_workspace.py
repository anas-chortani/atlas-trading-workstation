"""Independent market data, request budgets and observable trade-plan tracking.

The controller never imports a broker package and never sends trading orders.
Network refreshes run outside the workspace lock; provider results are committed
as a coherent snapshot. No API secret is returned through application state.
"""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import threading
import time
import uuid

from .core import SPECS, scan
from .live_data import TwelveDataClient, RequestBudget, SecretStore, ProviderError, RateLimitError
from .core import Candle
from .timeframes import TIMEFRAMES, timeframe_seconds
from .streaming import TwelveDataStream, FREE_STREAM_SYMBOLS

PROVIDER_NAME = "Twelve Data"
QUOTE_INTERVAL = 180
HISTORY_INTERVAL = 900
DEFAULT_WATCHLIST = ["EURUSD", "GBPUSD", "USDJPY"]
STREAM_QUOTE_MAX_AGE = 90  # Some free Forex events use minute-granular provider timestamps.
STREAM_RECEIPT_MAX_AGE = 10


class LiveWorkspace:
    def __init__(self, workspace):
        self.workspace = workspace
        self.store = workspace.store
        self.secrets = SecretStore(self.store.path.parent)
        self.budget = RequestBudget(self.store.get("provider_budget"))
        self.config = {"watchlist": list(DEFAULT_WATCHLIST), "refresh_enabled": True,
                       **self.store.get("provider_config", {})}
        self.quotes = self.store.get("provider_quotes", {})
        self.metadata = self.store.get("provider_metadata", {})
        self.plans = self.store.get("tracked_plans", [])
        self.last_error = ""
        self.active_symbol = self.config["watchlist"][0]
        self._network_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_error_at = 0
        self._retry_after = 0
        self._generation = 0
        self.history_cache = {tf:{s:[Candle(**bar) for bar in bars] for s,bars in pairs.items()}
                              for tf,pairs in self.store.get("provider_histories",{}).items()}
        self.metadata_cache = self.store.get("provider_timeframe_metadata",{})
        if workspace.data_source=="INDEPENDENT FOREX FEED":
            self.history_cache[workspace.dataset_timeframe]=deepcopy(workspace.data)
            self.metadata_cache[workspace.dataset_timeframe]=deepcopy(self.metadata)
        self._stream = None
        self._stream_generation = None
        self._forming = {}
        self._last_quote_save = 0
        self._last_tracking_at = 0
        self._last_background_error = 0

    def _history_interval(self):
        return max(900,timeframe_seconds(self.workspace.dataset_timeframe))

    def _save_histories(self):
        self.store.put("provider_histories",{tf:{s:[bar.to_dict() for bar in bars] for s,bars in pairs.items()}
                                              for tf,pairs in self.history_cache.items()})
        self.store.put("provider_timeframe_metadata",self.metadata_cache)

    def _ensure_stream(self):
        enabled=(self._thread is not None and not self._stop.is_set() and self._key()
                 and self.config["refresh_enabled"] and not self.workspace.kill_switch
                 and self.workspace.preferences["stream_enabled"] and any(s in FREE_STREAM_SYMBOLS for s in self.config["watchlist"])
                 and self.workspace.data_source=="INDEPENDENT FOREX FEED")
        if self._stream is not None and (not enabled or self._stream_generation!=self._generation):
            old=self._stream
            self._stream=None
            self._forming={}
            old.stop()
        if enabled and self._stream is None:
            generation=self._generation
            self._stream_generation=generation
            symbols=tuple(s for s in self.config["watchlist"] if s in FREE_STREAM_SYMBOLS)
            options={"symbols":symbols} if symbols!=("EURUSD",) else {}
            self._stream=TwelveDataStream(self._key(),lambda quote:self._receive_tick(quote,generation),
                                         lambda state:self._stream_status(state,generation),**options)
            self._stream.start()

    def _stream_status(self,state,generation):
        if state["status"] in ("connecting","retrying","error","stopped"):
            with self.workspace.lock:
                if generation==self._generation:self._forming={}
        if generation==self._generation:
            self.workspace.market_events.publish("status",{"stream":state,"generation":generation})

    def _publish_quote(self,quote):
        if self.workspace.data_source!="INDEPENDENT FOREX FEED":return
        self.workspace.market_events.publish("quote",{
            "quote":dict(quote),"timeframe":self.workspace.dataset_timeframe,"generation":self._generation,
            "data_source":self.workspace.data_source,
            "forming_candles":{s:{k:v for k,v in bar.items() if k!="complete_from_open"}
                               for s,bar in self._forming.get(self.workspace.dataset_timeframe,{}).items()},
            "server_time_ms":int(time.time()*1000)})

    def _receive_tick(self,quote,generation):
        with self.workspace.lock:
            if (generation!=self._generation or not self.config["refresh_enabled"] or self.workspace.kill_switch
                    or not self.workspace.preferences["stream_enabled"] or self.workspace.data_source!="INDEPENDENT FOREX FEED"):
                return
            symbol=quote.get("symbol")
            if symbol not in FREE_STREAM_SYMBOLS or symbol not in self.config["watchlist"]:return
            now=time.time()
            timestamp,price=quote["timestamp"],quote["price"]
            if not 0<=now-timestamp<=STREAM_QUOTE_MAX_AGE:return
            previous=self.quotes.get(symbol,{})
            if timestamp<previous.get("timestamp",0):return
            self.quotes[symbol]=dict(quote)
            completed=False
            # Preserve original timeframe streams for unresolved observations,
            # even after the visible chart has moved to a different interval.
            frames=set(self.history_cache)|{self.workspace.dataset_timeframe}
            for tf in frames:
                seconds=timeframe_seconds(tf)
                opening=int(timestamp)//seconds*seconds
                pair=self._forming.setdefault(tf,{})
                current=pair.get(symbol)
                if current is not None and opening>current["timestamp"]:
                    # On connect/reconnect the first partial bucket is dropped.
                    # Empty buckets are never filled with invented candles.
                    if current.pop("complete_from_open",False):
                        bar=Candle(current["timestamp"],current["open"],current["high"],current["low"],current["close"],
                                   SPECS[symbol]["spread_pips"],current["volume"],"quote_updates")
                        rows=self.history_cache.setdefault(tf,{}).setdefault(symbol,[])
                        if not rows or rows[-1].timestamp<bar.timestamp:
                            rows.append(bar)
                            self.history_cache[tf][symbol]=rows[-1000:]
                            self.metadata_cache.setdefault(tf,{})[symbol]={"received_at":int(now),"last_bar_close":bar.timestamp+seconds,
                                "timeframe":tf,"provider":"Twelve Data stream","price_basis":"observed provider price updates",
                                "volume_kind":"quote_updates","spread_is_modelled":True}
                            completed=True
                    pair[symbol]={"timestamp":opening,"open":price,"high":price,"low":price,"close":price,
                                  "volume":1,"volume_kind":"quote_updates","complete_from_open":opening==current["timestamp"]+seconds}
                elif current is None:
                    pair[symbol]={"timestamp":opening,"open":price,"high":price,"low":price,"close":price,
                                  "volume":1,"volume_kind":"quote_updates","complete_from_open":False}
                elif opening==current["timestamp"]:
                    current["high"]=max(current["high"],price)
                    current["low"]=min(current["low"],price)
                    current["close"]=price
                    current["volume"]+=1
            if completed:
                tf=self.workspace.dataset_timeframe
                self.workspace.data.update(self.history_cache.get(tf,{}))
                self.metadata=deepcopy(self.metadata_cache.get(tf,{}))
                self.workspace.scans=scan(self.workspace.data,specs=self.workspace.specs,timeframe=tf)
                self._save_histories()
                self.workspace._save_dataset()
                self.store.put("provider_metadata",self.metadata)
            if now-self._last_quote_save>=10:
                self.store.put("provider_quotes",self.quotes)
                self._last_quote_save=now
            self._publish_quote(quote)

    def update_observations(self):
        histories={tf:dict(pairs) for tf,pairs in self.history_cache.items()}
        if self.workspace.data_source=="INDEPENDENT FOREX FEED":
            histories[self.workspace.dataset_timeframe]=self.workspace.data
        resolved=self.workspace.observations.update(histories,self.quotes)
        if resolved:self.workspace.market_events.publish('opportunity_update',{'opportunity_ids':resolved})

    def _key(self):
        try:
            return os.environ.get("TWELVE_DATA_API_KEY", "").strip() or self.secrets.load() or ""
        except ProviderError:
            self.last_error="Your saved market-data key could not be unlocked. Enter it again in Settings."
            return ""

    def _reserve(self):
        self.budget.reserve()
        self.store.put("provider_budget", self.budget.snapshot())

    def status(self):
        configured = bool(self._key())
        if not configured:status = "needs_key"
        elif self.workspace.kill_switch:status = "paused"
        elif self.last_error:status = "error"
        else:status = "connected" if self.metadata else "ready"
        return {"name": PROVIDER_NAME, "configured": configured, "status": status,
                "last_error": self.last_error,
                "refresh_enabled": self.config["refresh_enabled"], "watchlist": self.config["watchlist"],
                "active_symbol": self.active_symbol,
                "quote_interval_seconds": self.workspace.preferences["quote_interval_seconds"], "history_interval_seconds": self._history_interval(),
                "budget": self.budget.snapshot(),
                "setup_url": "https://twelvedata.com/register", "pricing_url": "https://twelvedata.com/pricing",
                "refresh_note": f"Published free EUR/USD, XAU/USD and BTC/USD trial streams push actual provider messages directly to the chart when enabled. Other pairs are sampled every {self.workspace.preferences['quote_interval_seconds']} seconds, sharing the 780/day safety budget with stock scans and ML history. Candle requests refresh no faster than {self._history_interval()//60} minutes. Exact millisecond market latency is not guaranteed; no synthetic ticks or paid subscriptions are used.",
                "free_only":True, "free_stream_symbols":list(FREE_STREAM_SYMBOLS),
                "push_transport":"server_sent_events","generation":self._generation,
                "timing":{"source_clock":"provider timestamp, original precision preserved","delivery":"push on each received price event",
                          "guaranteed_latency_ms":None,"local_receipt_precision_ms":1},
                "stream":self._stream.snapshot() if self._stream else {"status":"stopped","symbols":list(FREE_STREAM_SYMBOLS),"last_tick_at":None,"last_error":""},
                "forming_candles":{s:{k:v for k,v in bar.items() if k!="complete_from_open"} for s,bar in self._forming.get(self.workspace.dataset_timeframe,{}).items()},
                "volume_note":"Spot Forex history has no consolidated traded volume. Stream activity counts received price updates only.",
                "key_storage": "Windows user-protected local storage" if os.name=="nt" else "Session memory only",
                "last_refreshed_at": max((m.get("received_at",0) for m in self.metadata.values()),default=None)}

    def context(self):
        now = time.time()
        configured = bool(self._key())
        calendar = self.workspace.calendar_state()
        blocked_currencies = set(calendar.get("blocked_currencies", []))
        result = {}
        for symbol, bars in self.workspace.data.items():
            source = "live" if self.workspace.data_source=="INDEPENDENT FOREX FEED" else "sample" if self.workspace.data_source=="SYNTHETIC DEMO" else "imported"
            blockers = []
            if not configured:blockers.append("Connect your market-data account to look for current opportunities.")
            if source!="live":blockers.append("This chart is practice or historical data, not a current market recommendation.")
            if self.last_error:blockers.append("The latest data refresh failed. Wait for a successful refresh.")
            spec = self.workspace.specs[symbol]
            if blocked_currencies & {spec["base"],spec["quote"]}:
                blockers.append("A manually entered high-impact event is inside its blackout window.")
            quote = self.quotes.get(symbol) if source=="live" else None
            stream_silent=bool(quote and quote.get("timestamp_kind")=="provider_tick"
                               and not 0<=now-quote.get("received_at",0)<=STREAM_RECEIPT_MAX_AGE)
            if stream_silent:blockers.append("No recent stream update has arrived. Wait for the feed to reconnect.")
            result[symbol] = {"source":source,"quote":quote,"last_fetch":self.metadata.get(symbol,{}).get("received_at"),
                              "blockers":blockers,"halted":self.workspace.kill_switch,
                              "timeframe":self.workspace.dataset_timeframe,
                              "indicator_filters":deepcopy(self.workspace.preferences["indicator_filters"]),
                              "max_quote_age_seconds":STREAM_QUOTE_MAX_AGE if quote and quote.get("timestamp_kind")=="provider_tick" else 360,
                              "max_stream_receipt_age_seconds":STREAM_RECEIPT_MAX_AGE,"feed_error":stream_silent,
                              "market_open":quote.get("market_open") if quote else None}
        return result

    def configure(self, payload):
        watchlist = payload.get("watchlist", self.config["watchlist"])
        if not isinstance(watchlist,list) or not 1<=len(watchlist)<=4 or len(set(watchlist))!=len(watchlist) or any(s not in SPECS for s in watchlist):
            raise ValueError("Choose one to three different supported Forex pairs.")
        refresh = payload.get("refresh_enabled", True)
        if not isinstance(refresh,bool):raise ValueError("Automatic refresh must be on or off.")
        key = payload.get("api_key", "")
        if not isinstance(key,str):raise ValueError("Paste your provider API key in the secure field.")
        with self._network_lock:
            if key.strip():self.secrets.save(key.strip())
            if not self._key():raise ValueError("Paste a Twelve Data API key to connect. You can create a free provider account from Settings.")
            with self.workspace.lock:
                self._generation += 1
                self.config = {"watchlist":watchlist,"refresh_enabled":refresh}
                self.active_symbol = watchlist[0]
                self.last_error = "Validating market-data access. Wait for the first successful refresh."
                self._retry_after = 0
                self.store.put("provider_config",self.config)
        self.refresh(all_quotes=True, force_history=True)

    def disconnect(self):
        # Serialize with network commits so an in-flight refresh cannot reconnect.
        with self._network_lock:
            with self.workspace.lock:
                if os.environ.get("TWELVE_DATA_API_KEY"):
                    os.environ.pop("TWELVE_DATA_API_KEY",None)
                self.secrets.clear()
                self._generation += 1
                self.last_error = ""
                self.quotes = {}
                self.metadata = {}
                self.store.put("provider_quotes",{})
                self.store.put("provider_metadata",{})
                if self.workspace.data_source=="INDEPENDENT FOREX FEED":
                    self.workspace.data_source = "SAVED MARKET HISTORY"
                    self.workspace.source_detail = "Saved provider history. Reconnect to receive current market updates."
                    self.workspace._save_dataset()
                self.store.event("provider","Market-data account disconnected. Saved chart history retained.")
                self.workspace.market_events.publish("reset",{"reason":"provider_disconnected","generation":self._generation})
        self._ensure_stream()

    def set_active(self, symbol):
        with self.workspace.lock:
            if symbol not in self.config["watchlist"] and symbol not in self.workspace.data:
                raise ValueError("Choose a pair on your watchlist.")
            self.active_symbol = symbol

    def refresh(self, *, all_quotes=False, force_history=False, background=False):
        if not self._network_lock.acquire(blocking=False):
            raise ValueError("A market refresh is already running. Please wait a moment.")
        try:
            if background and not self.config["refresh_enabled"]:return
            key = self._key()
            if not key:raise ValueError("Connect a market-data account in Settings first.")
            if self.workspace.kill_switch:raise ValueError("Market monitoring is paused. Resume it before refreshing.")
            if time.time()<self._retry_after:
                raise ValueError("The provider is cooling down after a failed request. Try again shortly.")
            client = TwelveDataClient(key)
            now = time.time()
            watchlist = list(self.config["watchlist"])
            new_data = {}
            new_meta = {}
            new_quotes = {}
            extra_histories = []
            # Request-budget checks persist before each outbound request.
            for symbol in watchlist:
                meta = self.metadata.get(symbol,{})
                history_due = force_history or self.workspace.data_source!="INDEPENDENT FOREX FEED" or now-meta.get("received_at",0)>=self._history_interval()
                # Repeated clicks never bypass the short cache or spend a second
                # set of history credits inside the same completed-candle period.
                if history_due and (force_history or self.workspace.data_source!="INDEPENDENT FOREX FEED" or now-meta.get("received_at",0)>=60):
                    self._reserve()
                    item = client.fetch_history(symbol) if self.workspace.dataset_timeframe=="M15" else client.fetch_history(symbol,timeframe=self.workspace.dataset_timeframe)
                    new_data[symbol] = item["candles"]
                    new_meta[symbol] = item["meta"]
            # Continue verifying saved opportunities on their ORIGINAL chart
            # interval after the user changes timeframe or watchlist. One
            # additional request at a time shares the same persisted free cap.
            for tf,symbol in sorted(self.workspace.observations.pending()):
                if tf==self.workspace.dataset_timeframe and symbol in watchlist:continue
                old_meta=self.metadata_cache.get(tf,{}).get(symbol,{})
                if now-old_meta.get("received_at",0)<max(900,timeframe_seconds(tf)):continue
                self._reserve()
                item=client.fetch_history(symbol) if tf=="M15" else client.fetch_history(symbol,timeframe=tf)
                extra_histories.append((tf,symbol,item))
                break
            quote_symbols = watchlist if all_quotes else [self.active_symbol] if self.active_symbol in watchlist else [watchlist[0]]
            for symbol in quote_symbols:
                if now-self.quotes.get(symbol,{}).get("received_at",0)<30:continue
                self._reserve()
                new_quotes[symbol] = client.fetch_quote(symbol)
            with self.workspace.lock:
                if self.workspace.data_source=="INDEPENDENT FOREX FEED":
                    merged = {s:bars for s,bars in self.workspace.data.items() if s in watchlist}
                else:merged = {}
                for symbol,bars in new_data.items():
                    # Keep a just-completed streamed candle if REST lags it.
                    current=merged.get(symbol,[])
                    latest=bars[-1].timestamp if bars else 0
                    merged[symbol]=bars+[bar for bar in current if bar.timestamp>latest]
                if not merged:raise ProviderError("No usable current history was received. Check your provider key and plan.")
                self.workspace.data = merged
                tf=self.workspace.dataset_timeframe
                self.workspace.specs = dict(SPECS)
                self.workspace.account = None
                self.workspace.data_source = "INDEPENDENT FOREX FEED"
                self.workspace.source_detail = "Twelve Data aggregate Forex prices, sampled by API. Not a broker execution quote; spreads are model assumptions."
                self.metadata.update(new_meta)
                self.metadata = {s:v for s,v in self.metadata.items() if s in watchlist}
                for symbol,quote in new_quotes.items():
                    previous=self.quotes.get(symbol,{})
                    newer=quote["timestamp"]>previous.get("timestamp",0)
                    recent_tick=(previous.get("timestamp_kind")=="provider_tick"
                                 and 0<=time.time()-previous.get("received_at",0)<=STREAM_RECEIPT_MAX_AGE)
                    # An interval-sampled REST quote must not rewind a newer
                    # stream price sharing the same coarse provider timestamp.
                    if newer or quote["timestamp"]==previous.get("timestamp",0) and not recent_tick:
                        self.quotes[symbol]=quote
                self.quotes = {s:v for s,v in self.quotes.items() if s in watchlist}
                self.history_cache[tf]=deepcopy(merged)
                self.metadata_cache[tf]=deepcopy(self.metadata)
                for old_tf,symbol,item in extra_histories:
                    self.history_cache.setdefault(old_tf,{})[symbol]=item["candles"]
                    self.metadata_cache.setdefault(old_tf,{})[symbol]=item["meta"]
                self._save_histories()
                self.workspace.scans = scan(self.workspace.data,specs=self.workspace.specs,timeframe=tf)
                self.last_error = ""
                self.store.put("provider_metadata",self.metadata)
                self.store.put("provider_quotes",self.quotes)
                self.workspace._save_dataset()
                self._update_plans()
                self.workspace.opportunities()
                self.update_observations()
                self.workspace._evaluate_alerts()
                for quote in new_quotes.values():self._publish_quote(self.quotes.get(quote["symbol"],quote))
                self.store.event("market_refresh",f"Updated {len(new_data)} histories and {len(new_quotes)} quotes from {PROVIDER_NAME}.")
        except (ProviderError,RateLimitError,OSError,TimeoutError) as exc:
            self.last_error = str(exc) if isinstance(exc,(ProviderError,RateLimitError)) else "The market-data provider could not be reached. Check your connection and try again."
            delay = getattr(exc,"retry_after",60)
            self._retry_after = time.time()+max(60,min(float(delay),86400))
            if time.time()-self._last_error_at>=60:
                self.store.event("provider_error",self.last_error)
                self._last_error_at=time.time()
            raise ValueError(self.last_error) from None
        except ValueError:
            raise
        except Exception:
            self.last_error="Atlas could not complete the latest market refresh. Wait for a successful update before relying on a setup."
            self._retry_after=time.time()+60
            raise ValueError(self.last_error) from None
        finally:
            self._network_lock.release()

    def pause_for_history(self):
        """Serialize source changes with active requests before loading old data."""
        with self._network_lock:
            with self.workspace.lock:
                self.config["refresh_enabled"]=False
                self._generation+=1
                self.store.put("provider_config",self.config)

    @contextmanager
    def history_change(self):
        """Hold both boundaries until the historical source has been committed."""
        with self._network_lock:
            with self.workspace.lock:
                self.config["refresh_enabled"]=False
                self._generation+=1
                self.store.put("provider_config",self.config)
                yield
                self.workspace.market_events.publish("reset",{"reason":"history_source_changed","generation":self._generation})

    def start(self):
        if self._thread is not None:return
        self._thread=threading.Thread(target=self._monitor,name="atlas-market-data",daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._stream:self._stream.stop()
        if self._thread:self._thread.join(timeout=2)

    def _monitor(self):
        while not self._stop.wait(1):
            try:
                self._ensure_stream()
                with self.workspace.lock:
                    self._update_plans()
                    self.workspace.opportunities()
                    self.update_observations()
                if not self._key() or not self.config["refresh_enabled"] or self.workspace.kill_switch:continue
                if time.time()<self._retry_after:continue
                histories_due = any(time.time()-self.metadata.get(s,{}).get("received_at",0)>=self._history_interval() for s in self.config["watchlist"])
                quote_due = any(time.time()-self.quotes.get(s,{}).get("received_at",0)>=self.workspace.preferences["quote_interval_seconds"] for s in self.config["watchlist"])
                outcomes_due=any((tf!=self.workspace.dataset_timeframe or s not in self.config["watchlist"]) and time.time()-self.metadata_cache.get(tf,{}).get(s,{}).get("received_at",0)>=max(900,timeframe_seconds(tf)) for tf,s in self.workspace.observations.pending())
                if histories_due or quote_due or outcomes_due:self.refresh(all_quotes=True,background=True)
            except Exception:
                # A failed fetch cannot silently convert old data into a live
                # recommendation. context() and freshness gates suppress it.
                self._retry_after=max(self._retry_after,time.time()+60)

    def track(self, symbol, opportunity):
        if opportunity.get("action") not in ("BUY","SELL"):
            raise ValueError("There is no valid current entry to track. Wait for Atlas to confirm a fresh setup.")
        if any(p["symbol"]==symbol and p["status"]=="WATCHING" for p in self.plans):
            raise ValueError("You are already tracking this pair. Review that plan first.")
        now=int(time.time())
        holding=opportunity.get("holding_time") or {}
        plan={"id":uuid.uuid4().hex,"symbol":symbol,"side":opportunity["action"],
              "entry":opportunity["entry"]["price"],"stop_loss":opportunity["stop_loss"],
              "take_profit":opportunity["take_profit"],"created_at":now,"status":"WATCHING",
              "review_at":now+int(holding.get("max_minutes",240))*60,
              "holding_time":holding,"strategy":opportunity.get("strategy_label"),
              "timeframe":self.workspace.dataset_timeframe,
              "note":"Observed analysis plan only. No trade was placed; sampled quotes may miss intrabar touches."}
        self.plans.insert(0,plan)
        self.plans=self.plans[:100]
        self.store.put("tracked_plans",self.plans)
        self.store.event("plan","Started observing a hypothetical plan; no trade placed.",symbol,{"id":plan["id"]})
        return plan

    def close_plan(self, identifier):
        with self.workspace.lock:
            for plan in self.plans:
                if plan["id"]==identifier:
                    plan["status"]="CLOSED"
                    plan["closed_at"]=int(time.time())
                    self.store.put("tracked_plans",self.plans)
                    self.store.event("plan","Stopped observing a plan; no broker action.",plan["symbol"])
                    return
        raise ValueError("That saved plan could not be found.")

    def _update_plans(self):
        changed=False
        now=time.time()
        for plan in self.plans:
            if plan["status"]!="WATCHING":continue
            if now>=plan["review_at"]:
                plan["status"]="EXPIRED"
                plan["observed_at"]=int(now)
                changed=True
                continue
            quote=self.quotes.get(plan["symbol"])
            if not quote or not 0<=now-quote["timestamp"]<=360:continue
            if quote["timestamp"]<plan["created_at"]:continue
            price=quote["price"]
            side=1 if plan["side"]=="BUY" else -1
            if (price-plan["stop_loss"])*side<=0:plan["status"]="STOP_REACHED"
            elif (price-plan["take_profit"])*side>=0:plan["status"]="TARGET_REACHED"
            else:continue
            plan["observed_at"]=quote["timestamp"]
            changed=True
        if changed:self.store.put("tracked_plans",self.plans)
