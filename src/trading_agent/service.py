"""Workspace operations shared by HTTP and tests; no broker execution methods."""
from dataclasses import asdict
from copy import deepcopy
from datetime import datetime, timezone
import math
from pathlib import Path
import threading
import time
import uuid

from . import assistant
from .core import Candle, SPECS, sample_market_data, parse_csv, scan
from .replay import replay
from .storage import Store
from .connectors import validate_calendar_event, event_status
from .live_workspace import LiveWorkspace
from .opportunities import analyze_opportunities
from .outcomes import OpportunityJournal
from .trade_journal import TradeJournal
from .timeframes import TIMEFRAMES, normalize_timeframe, timeframe_seconds
from .events import MarketEvents
from .research_ml import ResearchLab
from .research_jobs import ResearchJobs
from .stocks import StockScreener
from .live_data import TwelveDataClient, ProviderError
from .indicators import catalog as indicator_catalog, family_summary, supporting_catalog
from .copilot import LocalCopilot
from .cot import COT
from .catalysts import CatalystMonitor
from .analysis_runtime import AutomaticAnalysis

DEFAULT_SETTINGS = {
    "initial_balance": 10000.0, "risk_per_trade": .0025,
    "max_portfolio_risk": .01, "daily_loss_limit": .015,
    "max_positions": 3, "max_currency_gross_leverage": 5.0,
    "atr_multiplier": 1.5, "reward_risk": 2.0,
    "commission_per_lot": 7.0, "slippage_pips": .2,
    "swap_per_lot_per_day": 0.0,
    "max_spread_pips": 3.0,
}

CAPABILITIES = [
    ("scanner", "Chart Scanner", "working", "Selected-timeframe structure, EMA50/100, MACD, RSI, ATR and explicit volume/activity provenance."),
    ("news", "Catalyst Monitor", "working", "Official publication feeds and current ML risk reviews every three seconds; publisher cache policies and coverage limits remain visible."),
    ("entry", "Entry Timer", "working", "Causal crossover eligibility and next-bar simulated entry."),
    ("exit", "Exit Planner", "working", "ATR stop, risk-multiple target, conservative intrabar resolution."),
    ("replay", "Time Machine", "working", "Synchronized multi-pair portfolio replay with costs and drawdown."),
    ("risk", "Risk Manager", "working", "USD sizing, aggregate risk, currency concentrations and daily-loss lock."),
    ("budget", "Budget Manager", "working", "Simulated equity, realized/unrealized P&L and persistent results."),
    ("executor", "Trade execution", "unavailable", "Atlas provides analysis plans only. No broker connection or order submission."),
    ("alerts", "Opportunity Alerts", "working", "Automatic opportunity/result journal, browser alerts, free EUR/USD trial stream and budgeted watchlist checks."),
    ("earnings", "Earnings Analyst", "planned", "Not implemented; equities research phase."),
    ("disclosures", "Pelosi Tracker", "planned", "Not implemented; primary disclosure research phase."),
]


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Workspace:
    def __init__(self, directory):
        self.lock = threading.RLock()
        self.market_events=MarketEvents()
        self.store = Store(Path(directory) / "workspace.sqlite3")
        self.cot = COT(self.store)
        self.settings = {**DEFAULT_SETTINGS, **self.store.get("settings", {})}
        self.kill_switch = self.store.get("kill_switch", False)
        self.events = self.store.get("calendar", [])
        self.alerts = self.store.get("alerts", [])
        self.data_source = "SYNTHETIC DEMO"
        self.source_detail = "Seeded synthetic M15 bid candles. Not broker data or current market prices."
        self.account = None
        self.specs = dict(SPECS)
        self.data = {}
        self.scans = {}
        self._chart_feature_cache={}
        self._analytics_context_cache={}
        self.last_replay = self.store.get("last_replay")
        saved = self.store.get("dataset")
        self.dataset_timeframe = (saved or {}).get("timeframe", "M15")
        self.preferences = {"timeframe": self.dataset_timeframe, "quote_interval_seconds": 180,
                            "stream_enabled": True, "notifications_enabled": False, "sound_enabled": False,
                            "indicator_filters": {"ema50_100": True, "macd": True, "volume": False},
                            **self.store.get("preferences", {})}
        self.observations = OpportunityJournal(self.store)
        self.trade_journal = TradeJournal(self.store)
        if saved:
            self.data = {symbol: [Candle(**bar) for bar in bars] for symbol, bars in saved["data"].items()}
            self.data_source = saved["source"]
            self.source_detail = saved["detail"]
            self.specs = saved.get("specs", self.specs)
            if self.data_source=="MT5 DEMO":
                self.data_source="ARCHIVED HISTORY"
                self.source_detail="Saved historical candles from an earlier connection. Not current market data."
        else:
            self.data = sample_market_data()
            self._save_dataset()
            self.store.event("system", "Created local research workspace with synthetic sample data.")
        self.scans = scan(self.data, specs=self.specs, timeframe=self.dataset_timeframe)
        self.live=LiveWorkspace(self)
        self.stocks=StockScreener(self)
        self.research=ResearchLab(self.store)
        self.copilot=LocalCopilot(self.store)
        self.catalysts=CatalystMonitor(self.store)
        self.analysis_runtime=AutomaticAnalysis(self)
        self.research_jobs=ResearchJobs(self.store,self._run_research_job,self._snapshot_research)

    def _save_dataset(self):
        self.store.put("dataset", {"data": {s: [asdict(c) for c in bars] for s, bars in self.data.items()},
                                  "source": self.data_source, "detail": self.source_detail,
                                  "specs": self.specs, "account": self.account, "timeframe": self.dataset_timeframe})

    def _invalidate_replay(self):
        self.last_replay = None
        self.store.put("last_replay", None)

    def calendar_state(self):
        return event_status(self.events)

    def state(self):
        with self.lock:
            self.live._update_plans()
            context=self.live.context()
            opportunities=self.opportunities(context)
            self.live.update_observations()
            chart_features=self.chart_features()
            return {
                "app_name": "ATLAS · Forex Research Assistant", "mode": "RESEARCH",
                "data_source": self.data_source, "source_detail": self.source_detail,
                "symbols": [{"symbol": s, "bars": len(bars), "latest": bars[-1].timestamp if bars else None,
                             "scan": self.scans.get(s)} for s, bars in self.data.items()],
                "market_data": {s: [asdict(c) for c in bars[-500:]] for s, bars in self.data.items()},
                "scans": self.scans, "specs": self.specs,
                "portfolio": {"initial_balance": self.settings["initial_balance"],
                              "equity": self.settings["initial_balance"], "open_positions": 0,
                              "currency_exposure": {}, "kill_switch": self.kill_switch,
                              "note": "Research workspace; no broker positions are opened."},
                "last_replay": self.last_replay, "settings": self.settings,
                "journal": self.store.events(), "news": self.calendar_state(), "calendar_events": self.events,
                "alerts": self.alerts, "account": self.account,
                "capabilities": [{"id": i, "name": n, "status": s, "description": d} for i,n,s,d in CAPABILITIES],
                "assistant": assistant.configuration(self), "kill_switch": self.kill_switch,
                "updated_at": utc_now(), "execution_enabled": False,
                "supported_symbols": sorted(SPECS),
                "provider":self.live.status(),"market_context":context,
                "opportunity_analysis":opportunities,"plans":deepcopy(self.live.plans),
                "preferences":deepcopy(self.preferences), "timeframe":self.dataset_timeframe,
                "supported_timeframes":[{"id":key, **value} for key,value in TIMEFRAMES.items()],
                "tracking":self.tracking_state(),
                "trade_journal":self.trade_journal.snapshot(limit=50),
                "notifications":self.observations.notification_inbox(limit=50),
                "analytics":{"opportunities":self.observations.analytics()},
                "stocks":self.stocks.state(),"research":self.research_state(),
                "chart_features":chart_features,
                "chart_annotations":self.chart_annotations(features_ready=True),
                "indicator_catalog":indicator_catalog(),"indicator_summary":self.indicator_summary(chart_features),
                "supporting_indicator_catalog":supporting_catalog(),
                "copilot":self.copilot.status(),
                "catalysts":self.catalyst_state(),
                "analysis_review":{key:value for key,value in self.analysis_runtime.state().items() if key!="live_reviews"},
            }

    def tracking_state(self):
        result=self.observations.snapshot()
        result['opportunities']=self.trade_journal.attach_reviews(result['opportunities'])
        return result

    def saved_opportunity(self, identifier):
        # Resolve only known saved records; manual reviews cannot create a
        # market opportunity or change the original price-level observation.
        review=self.trade_journal.get(identifier)
        with self.store.connect() as db:
            row=db.execute('SELECT payload FROM opportunity_observations WHERE id=?',(identifier,)).fetchone()
        import json
        return {**json.loads(row[0]),'personal_trade':review}

    def update_trade_review(self,payload):
        with self.lock:
            review=self.trade_journal.update(payload)
            self.store.event('personal_trade','Updated a user-reported trade journal entry.',
                             detail={'opportunity_id':review['opportunity_id'],'decision':review['decision'],
                                     'outcome':review['effective_outcome']})
        self.market_events.publish('trade_review',{'opportunity_id':review['opportunity_id']})
        return review

    def catalyst_state(self):
        result=self.catalysts.state()
        result["by_symbol"]={symbol:self.catalysts.context(symbol) for symbol in self.analysis_runtime.symbols()}
        return result

    def research_state(self):
        result=self.research.state(timeframe=self.dataset_timeframe,compact=True)
        result['jobs']=self.research_jobs.state()
        runtime=self.analysis_runtime.state()
        reviews=runtime["live_reviews"]
        now=time.time()
        revision=self.catalysts.state()["revision"]
        result["live_reviews"]=reviews
        result["review_interval_seconds"]=3
        result["review_checked_at"]=runtime["checked_at"]
        for symbol,report in result.get("reports",{}).items():
            review=reviews.get(symbol)
            matches=(review and review.get("provenance",{}).get("report_fingerprint")==report.get("provenance",{}).get("fingerprint")
                     and review.get("timeframe")==report.get("timeframe"))
            stamp=review.get("checked_at") if review else None
            timely=isinstance(stamp,(int,float)) and not isinstance(stamp,bool) and math.isfinite(stamp) and 0<=now-stamp<=10
            current=matches and timely and runtime.get("status")!="error" and review.get("catalyst_revision")==revision
            if not current:
                reason="The automatic catalyst/model review is pending or overdue. Historical model metrics remain available."
                prediction=deepcopy(report.get("prediction") or {})
                prediction.update(direction="WITHHELD",probability_up=None,withheld_reason=reason)
                review={"symbol":symbol,"timeframe":report.get("timeframe"),"status":"review_required","checked_at":stamp,
                        "prediction":prediction,"catalyst_revision":revision,"reasons":[reason],"interval_seconds":3,
                        "training_note":runtime["training_note"]}
                reviews[symbol]=review
            report["catalyst_review"]={key:deepcopy(review.get(key)) for key in ("status","checked_at","reasons","catalyst_revision","training_note")}
            if review.get("prediction",{}).get("probability_up") is None:
                report["prediction"]=deepcopy(review["prediction"])
                if "validation_v2" in report:
                    report["validation_v2"]["prediction"]=deepcopy(review["prediction"])
        return result

    def analytics_context(self, symbol):
        from .analytics import multi_timeframe_confluence
        with self.lock:
            stock=symbol in self.stocks.histories
            histories=({"D1":{symbol:list(self.stocks.histories[symbol])}} if stock else
                       {tf:{symbol:list(pairs[symbol])} for tf,pairs in self.live.history_cache.items()
                        if symbol in pairs and self.data_source=='INDEPENDENT FOREX FEED'})
            if not stock and symbol in self.data:
                histories[self.dataset_timeframe]={symbol:list(self.data[symbol])}
            if not histories:raise ValueError('Select a loaded market for analytics context.')
            now=time.time()
            closed={tf:{symbol:[bar for bar in pairs[symbol] if bar.timestamp+timeframe_seconds(tf)<=now]}
                    for tf,pairs in histories.items()}
            key=(symbol, self.data_source if not stock else 'stock_history',
                 tuple((tf,tuple(pairs[symbol]), bool(pairs[symbol] and now-pairs[symbol][-1].timestamp-timeframe_seconds(tf)>2*timeframe_seconds(tf)))
                       for tf,pairs in sorted(closed.items())))
            cached=self._analytics_context_cache.get(key)
            if cached is None:
                cached=multi_timeframe_confluence(closed,symbol,now=now)
                self._analytics_context_cache[key]=cached
                if len(self._analytics_context_cache)>8:self._analytics_context_cache.pop(next(iter(self._analytics_context_cache)))
            result=deepcopy(cached)
            # Aggregated target-frame freshness can expire before its source
            # frame does. Recheck every call without recomputing indicators.
            for tf,frame in result['frames'].items():
                last=frame.get('last_bar_close')
                stale=last is None or now-last>2*timeframe_seconds(tf)
                frame['stale']=stale
                if frame['status'] in ('current','stale'):frame['status']='stale' if stale else 'current'
            usable={tf:f for tf,f in result['frames'].items() if f['status']=='current'}
            result['bullish']=[tf for tf,f in usable.items() if f['direction']=='BULLISH']
            result['bearish']=[tf for tf,f in usable.items() if f['direction']=='BEARISH']
            result['neutral']=[tf for tf,f in usable.items() if f['direction']=='NEUTRAL']
            result['usable_frames']=len(usable)
            result['conflict']=bool(result['bullish'] and result['bearish'])
            result['agreement']='CONFLICT' if result['conflict'] else 'BULLISH' if len(result['bullish'])>=2 else 'BEARISH' if len(result['bearish'])>=2 else 'INSUFFICIENT'
            result.update(source='Stock daily history' if stock else self.data_source, checked_at=now)
            return result

    def indicator_summary(self,features=None):
        features=self.chart_features() if features is None else features
        return {symbol:family_summary(rows[-1],rows[-1]['close'])
                for symbol,rows in features.items() if rows and self.data.get(symbol)}

    def chart_features(self):
        from .core import calculate_features
        from .indicator_extras import latest_swing_annotations
        from .pivot_points import pivot_features
        result={}
        now=time.time()
        seconds=timeframe_seconds(self.dataset_timeframe)
        for symbol,bars in self.data.items():
            completed=tuple(bar for bar in bars if bar.timestamp+seconds<=now)
            # Cached D1 is a source-labelled fallback, never a provider request
            # or a mixture of imported chart prices and live-provider history.
            daily=tuple(self.live.history_cache.get('D1',{}).get(symbol,[])) if self.data_source=='INDEPENDENT FOREX FEED' else ()
            daily=tuple(bar for bar in daily if bar.timestamp+86400<=now)
            key=(self.dataset_timeframe,self.data_source,completed,daily)
            cached=self._chart_feature_cache.get(symbol)
            if cached is None or cached[0]!=key:
                features=calculate_features(completed) if completed else []
                pivots=pivot_features(completed,self.dataset_timeframe,now=now,daily_candles=daily)
                rows=[{'timestamp':bar.timestamp,'closed_at':bar.timestamp+seconds,'close':bar.close,**feature,**pivot}
                      for bar,feature,pivot in zip(completed,features,pivots)]
                annotations=latest_swing_annotations(completed,features,bar_seconds=seconds)
                annotations['pivots']={'status':rows[-1]['pivot_status'] if rows else 'UNAVAILABLE',
                                       'context':deepcopy(rows[-1]['pivot_context']) if rows else None}
                annotations['ichimoku']={'displacement_bars':26,
                    'note':'Forward cloud positions are past-derived indicator values, not future candles or predicted prices. Chikou is visual only.'}
                annotations['source']=self.data_source
                annotations['timeframe']=self.dataset_timeframe
                cached=(key,rows,annotations)
                self._chart_feature_cache[symbol]=cached
            result[symbol]=deepcopy(cached[1][-500:])
        return result

    def chart_annotations(self,*,features_ready=False):
        if not features_ready:self.chart_features()
        return {symbol:deepcopy(self._chart_feature_cache[symbol][2]) for symbol in self.data
                if symbol in self._chart_feature_cache}

    def _snapshot_research(self,payload):
        if not isinstance(payload,dict) or set(payload)-{"symbol","horizon_bars","refresh_history"}:
            raise ValueError("Research accepts a symbol, a 4/8/12-bar horizon and optional history refresh.")
        symbol=payload.get("symbol",self.live.active_symbol)
        horizon=payload.get("horizon_bars",4)
        refresh=payload.get("refresh_history",False)
        if not isinstance(symbol,str) or isinstance(horizon,bool) or not isinstance(horizon,int) or horizon not in (4,8,12) or not isinstance(refresh,bool):
            raise ValueError("Choose a loaded symbol, a 4/8/12-bar horizon and an on/off history refresh.")
        with self.lock:
            if self.kill_switch:raise ValueError("Analysis is paused. Resume it before running model research.")
            stock=symbol in self.stocks.histories
            data={symbol:list(self.stocks.histories[symbol])} if stock else {symbol:list(self.data.get(symbol,[]))}
            timeframe="D1" if stock else self.dataset_timeframe
            source="Stock daily history: "+str(self.stocks.metadata.get(symbol,{}).get("source","unknown")) if stock else self.data_source
        if not stock and symbol not in SPECS:raise ValueError("Choose a supported loaded market for research.")
        if not data.get(symbol) and not refresh:raise ValueError('Load candle history for this market before running research.')
        snapshot_at=time.time()
        data={symbol:[bar for bar in data[symbol] if bar.timestamp+timeframe_seconds(timeframe)<=snapshot_at]}
        return {'symbol':symbol,'stock':stock,'data':data,'timeframe':timeframe,'source':source,
                'specs':deepcopy(self.specs),'snapshot_at':snapshot_at}

    def _run_research_job(self,payload,snapshot):
        return self.run_research(payload,_snapshot=snapshot)

    def run_research(self,payload,*,_snapshot=None):
        snapshot=self._snapshot_research(payload) if _snapshot is None else _snapshot
        symbol,stock,data,timeframe,source=(snapshot[name] for name in ('symbol','stock','data','timeframe','source'))
        refresh=payload.get('refresh_history',False)
        with self.lock:
            if self.kill_switch:raise ValueError('Analysis is paused. Resume it before running model research.')
        if refresh and not stock:
            if not self.live.status()["configured"]:raise ValueError("Connect a free data key first, or run on the loaded practice/history without a refresh.")
            if not self.live._network_lock.acquire(blocking=False):raise ValueError("A market request is already running. Try research again shortly.")
            try:
                client=TwelveDataClient(self.live._key())
                self.live._reserve()
                item=client.fetch_history(symbol,count=3000,timeframe=timeframe)
                data={symbol:item["candles"]}
                source="Twelve Data completed history for local model research"
            except ProviderError as exc:raise ValueError(str(exc)) from None
            finally:self.live._network_lock.release()
        if not data.get(symbol):raise ValueError("Load candle history for this market before running research.")
        # Expensive model fitting uses a stable snapshot outside the chart lock.
        report=self.research.run({**payload,"symbol":symbol},data,source=source,timeframe=timeframe,specs=snapshot['specs'])
        self.analysis_runtime.review_once()
        self.market_events.publish("research",{"symbol":symbol,"timeframe":timeframe,"status":report["status"]})
        return report

    def assistant_context(self):
        opportunities = self.opportunities()
        symbol = getattr(self, "assistant_symbol", self.live.active_symbol)
        cot = opportunities["opportunities"].get(symbol, {}).get("cot")
        return {**({"cot": {k: v for k, v in cot.items() if k != "history"}} if cot else {}),
                "data_source": self.data_source, "source_detail": self.source_detail,
                "timeframe":self.dataset_timeframe,"selected_symbol":getattr(self,"assistant_symbol",self.live.active_symbol),
                "scans": self.scans, "settings": self.settings,
                "replay_metrics": self.last_replay.get("metrics") if self.last_replay else None,
                "kill_switch": self.kill_switch, "execution_enabled": False,
                "opportunity_analysis":opportunities,"provider":self.live.status(),
                "indicator_summary":self.indicator_summary(),"research":self.research_state(),
                "catalysts":self.catalysts.context(getattr(self,"assistant_symbol",self.live.active_symbol)),
                "analysis_review":{key:value for key,value in self.analysis_runtime.state().items() if key!="live_reviews"},
                "stocks":{key:value for key,value in self.stocks.state().items() if key not in ("histories","meta")}}

    def opportunities(self, context=None):
        with self.lock:
            self.live._update_plans()
            result=analyze_opportunities(self.data,specs=self.specs,
                                         context=context if context is not None else self.live.context(),
                                         timeframe=self.dataset_timeframe)
            for symbol,item in result["opportunities"].items():
                if item.get('action') in ('BUY','SELL'):
                    from .analytics import regime_context
                    item['regime_context']=regime_context(self.data.get(symbol,[]),self.dataset_timeframe)
                catalyst=self.catalysts.context(symbol)
                item["catalysts"]={key:deepcopy(catalyst.get(key)) for key in ("status","event_risk","latest_published_at","checked_at","revision","coverage_note")}
                if catalyst.get("event_risk",{}).get("requires_review"):
                    item["blockers"].append("A recent relevant official catalyst needs review before a new entry. Check the publication and current volatility.")
                    item["action"]="WAIT"
                    item["headline"]="Wait — review the latest catalyst"
            for plan in self.live.plans:
                if plan["status"]!="WATCHING" or plan["symbol"] not in result["opportunities"]:continue
                if plan.get("timeframe","M15") != self.dataset_timeframe:continue
                item=result["opportunities"][plan["symbol"]]
                item["tracked_plan"]=deepcopy(plan)
                conflicting=item.get("action") in ("BUY","SELL") and item["action"]!=plan["side"]
                item["monitoring_action"]="HOLD" if not item.get("blockers") and not conflicting else "REVIEW"
            if self.cot.enabled:
                history = self.cot.snapshot()
                decision_time = time.time()
                for symbol, item in result["opportunities"].items():
                    cot = history.context(symbol, item.get("candidate_direction") or item["action"], decision_time)
                    item["cot"] = cot
                    if item["action"] in ("BUY", "SELL") and self.cot.blocks(cot, item.get("strategy")):
                        item["action"] = "WAIT"
                        item["headline"] = "Wait for COT confirmation"
                        item["blockers"].append(f"COT context blocked the entry ({cot['agreement']}, {cot['freshness']}).")
            actionable=[s for s in result.get("ranked",[]) if result["opportunities"][s]["action"] in ("BUY","SELL")]
            result["best_symbol"]=actionable[0] if actionable else None
            captured=self.observations.capture(result, context if context is not None else self.live.context())
            if captured:self.market_events.publish('opportunity',{'opportunity_ids':captured})
            return result

    def set_preferences(self, payload):
        if not isinstance(payload, dict):raise ValueError("Preferences must be an object.")
        allowed={"timeframe","quote_interval_seconds","stream_enabled","notifications_enabled","sound_enabled","indicator_filters"}
        if set(payload)-allowed:raise ValueError("Unknown chart or notification preference.")
        candidate=deepcopy(self.preferences)
        if "timeframe" in payload:candidate["timeframe"]=normalize_timeframe(payload["timeframe"])
        if "quote_interval_seconds" in payload:
            value=payload["quote_interval_seconds"]
            if isinstance(value,bool) or value not in (60,180,300,900):raise ValueError("Choose a sampled refresh of 60, 180, 300 or 900 seconds.")
            candidate["quote_interval_seconds"]=value
        for name in ("stream_enabled","notifications_enabled","sound_enabled"):
            if name in payload:
                if not isinstance(payload[name],bool):raise ValueError(name+" must be on or off.")
                candidate[name]=payload[name]
        if "indicator_filters" in payload:
            filters=payload["indicator_filters"]
            if not isinstance(filters,dict) or set(filters)-{"ema50_100","macd","volume"} or any(not isinstance(v,bool) for v in filters.values()):
                raise ValueError("Indicator filters must use on/off values for EMA50/100, MACD and volume.")
            candidate["indicator_filters"]={**candidate["indicator_filters"],**filters}
        # Serialize a timeframe switch with network commits and stream callbacks.
        changed=candidate["timeframe"]!=self.dataset_timeframe
        with self.live._network_lock:
            with self.lock:
                stream_changed=candidate["stream_enabled"]!=self.preferences["stream_enabled"]
                self.preferences=candidate
                self.store.put("preferences",candidate)
                if stream_changed:self.live._generation+=1
                if changed:
                    self.dataset_timeframe=candidate["timeframe"]
                    if self.data_source=="SYNTHETIC DEMO":
                        self.data=sample_market_data(timeframe=self.dataset_timeframe)
                        self.source_detail=f"Seeded synthetic {self.dataset_timeframe} candles; practice only."
                    elif self.data_source=="INDEPENDENT FOREX FEED":
                        self.data=deepcopy(self.live.history_cache.get(self.dataset_timeframe,{}))
                        self.live.metadata=deepcopy(self.live.metadata_cache.get(self.dataset_timeframe,{}))
                    else:
                        from .timeframes import aggregate_candles
                        old=self.store.get("dataset",{})
                        old_tf=old.get("timeframe","M15")
                        try:self.data={s:aggregate_candles(b,old_tf,self.dataset_timeframe) for s,b in self.data.items()}
                        except ValueError:self.data={}
                        self.data={s:b for s,b in self.data.items() if b}
                    self.scans=scan(self.data,specs=self.specs,timeframe=self.dataset_timeframe)
                    self._invalidate_replay()
                    self._save_dataset()
                    self.store.event("preferences",f"Chart timeframe changed to {self.dataset_timeframe}; existing observed opportunities retain their original levels and timeframe.")
        if changed and self.data_source=="INDEPENDENT FOREX FEED" and self.live._key():
            self.live.refresh(all_quotes=True,force_history=True)
        return deepcopy(self.preferences)

    def find_opportunities(self):
        if self.live.status()["configured"]:
            self.live.refresh(all_quotes=True)
        self.run_scan()
        result=self.opportunities()
        self.store.event("opportunities","Reviewed current setups; no orders were placed.",
                         detail={"best_symbol":result.get("best_symbol"),"source":self.data_source})
        return result

    def track_plan(self, symbol):
        with self.lock:
            analysis=self.opportunities()
            item=analysis["opportunities"].get(symbol)
            if item is None:raise ValueError("Choose a pair that is loaded on the chart.")
            return self.live.track(symbol,item)

    def run_scan(self):
        with self.lock:
            self.scans = scan(self.data, specs=self.specs, timeframe=self.dataset_timeframe)
            for symbol, result in self.scans.items():
                self.store.event("scan", f"{result.get('signal', 'WAIT')}: {result.get('reason','Scan completed')}", symbol,
                                 {"dataset": self.data_source, "analysis": result})
            self._evaluate_alerts()
            return self.scans

    def run_replay(self, settings, *, cot_test_start=None):
        with self.lock:
            if self.dataset_timeframe!="M15":raise ValueError("The retained legacy replay supports M15 only. Opportunity outcomes are tracked separately on every selected timeframe.")
            if self.kill_switch:
                raise ValueError("Research halt is active. Resume from the top bar before starting another replay.")
            if not isinstance(settings, dict):
                raise ValueError("Replay settings must be a JSON object.")
            aliases = {"aggregate_risk": "max_portfolio_risk", "rr": "reward_risk"}
            settings = {aliases.get(k,k): v for k,v in settings.items()}
            unknown = set(settings) - set(DEFAULT_SETTINGS)
            if unknown:
                raise ValueError("Unknown replay setting: " + ", ".join(sorted(unknown)))
            candidate = {**self.settings, **settings}
            for name, value in candidate.items():
                if isinstance(value, bool) or not isinstance(value, (float,int)) or not math.isfinite(value):
                    raise ValueError(f"{name} must be a finite number.")
            # Hard interface bounds prevent accidental percent/fraction confusion.
            if not .0001 <= candidate["risk_per_trade"] <= .02:
                raise ValueError("Risk per trade must be 0.01%-2% (fraction .0001-.02).")
            if not candidate["risk_per_trade"] <= candidate["max_portfolio_risk"] <= .05:
                raise ValueError("Aggregate risk must cover one trade and be no more than 5%.")
            if not 100 <= candidate["initial_balance"] <= 100_000_000:
                raise ValueError("Initial simulated balance must be between 100 and 100,000,000 USD.")
            windows = []
            for event in self.events:
                if event.get("impact") != "HIGH":
                    continue
                ts = event["scheduled_at"]
                timestamp = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() if isinstance(ts,str) else ts
                before = event.get("minutes_before", 30)
                after = event.get("minutes_after", 30)
                windows.append({"start": timestamp - before*60, "end": timestamp + after*60,
                                "currencies": event["currencies"], "title": event["title"]})
            # Build new results first; invalid input must not replace last good settings.
            config = {**candidate, "blackout_windows": windows}
            if cot_test_start is not None:
                if not self.cot.enabled:
                    raise ValueError("Enable COT before comparing replay policies.")
                if not isinstance(cot_test_start, str):
                    raise ValueError("Provide a timezone-aware ISO 8601 COT test start.")
                cutoff = datetime.fromisoformat(cot_test_start)
                if cutoff.tzinfo is None:
                    raise ValueError("Provide a timezone-aware ISO 8601 COT test start.")
                start = cutoff.timestamp()
                timestamps = [bar.timestamp for bars in self.data.values() for bar in bars]
                if not timestamps or not min(timestamps) < start < max(timestamps):
                    raise ValueError("The test start must fall inside the loaded history.")
                if self.data_source == "SYNTHETIC DEMO":
                    raise ValueError("Import historical market candles for the COT comparison.")
                history = self.cot.snapshot(historical=True)
                result = replay(self.data, config, specs=self.specs, entry_start=start,
                                cot_history=history, cot_block=self.cot.blocks)
                baseline = replay(self.data, config, specs=self.specs, entry_start=start,
                                  cot_history=history)
                coverage = {status: sum(s["cot"]["freshness"] == status for s in baseline["signals"])
                            for status in ("VALID", "STALE", "MISSING")}
                span = max(timestamps) + 900 - start
                for run in (baseline, result):
                    run["metrics"]["trades_per_30_calendar_days"] = round(run["metrics"]["trade_count"] * 2592000 / span, 4)
                result["cot_comparison"] = {"test_start": cutoff.isoformat(),
                                            "baseline": baseline["metrics"],
                                            "with_cot": result["metrics"].copy(),
                                            "candidate_coverage": coverage,
                                            "conflict_policy": self.cot.strategy_policies.get("ema_crossover", self.cot.policy),
                                            "unavailable_policy": self.cot.unavailable}
            else:
                result = replay(self.data, config, specs=self.specs)
            result["data_source"] = self.data_source
            result["ran_at"] = utc_now()
            metrics = result["metrics"]
            metrics.setdefault("initial_balance", candidate["initial_balance"])
            metrics.setdefault("final_equity", metrics.get("ending_equity", metrics.get("final_balance", candidate["initial_balance"])))
            metrics.setdefault("net_profit", metrics.get("net_pnl", metrics["final_equity"]-candidate["initial_balance"]))
            metrics.setdefault("total_trades", len(result.get("trades", [])))
            metrics.setdefault("win_rate", metrics.get("win_rate_pct", 0))
            for trade in result.get("trades", []):
                trade.setdefault("volume", trade.get("lots", 0))
            result.setdefault("equity_curve", result.get("equity", []))
            self.settings = candidate
            self.last_replay = result
            self.store.put("settings", candidate)
            self.store.put("last_replay", result)
            self.store.event("replay", f"Replay completed: {metrics['total_trades']} simulated trades; net ${metrics['net_profit']:,.2f}.",
                             detail={"metrics": metrics, "source": self.data_source})
            for rejection in result.get("rejections", [])[-80:]:
                self.store.event("risk", str(rejection.get("reason", "Entry rejected")), rejection.get("symbol"), rejection)
            for trade in result.get("trades", [])[-150:]:
                self.store.event("simulated_trade", f"{trade.get('side', '')} closed; P&L ${trade.get('pnl', 0):,.2f}", trade.get("symbol"), trade)
            return result

    def import_csv(self, payload):
        # Validate before pausing monitoring; an invalid import changes nothing.
        symbol = str(payload.get("symbol", "")).upper().replace("/", "").strip()
        if symbol not in SPECS:
            raise ValueError("Unsupported symbol. Choose a registered Forex pair.")
        text = payload.get("csv", "")
        if not isinstance(text,str) or len(text)>3_000_000:
            raise ValueError("CSV must be text no larger than 3 MB.")
        timeframe=normalize_timeframe(payload.get("timeframe","M15"))
        bars = parse_csv(text, symbol, payload.get("spread_pips"),timeframe=timeframe)
        if len(bars)>10000:
            raise ValueError("Use at most 10,000 candles per instrument in this local build.")
        with self.live.history_change():
            # Never silently combine synthetic, CSV and provider data.
            data = dict(self.data) if self.data_source=="CSV IMPORT" and self.dataset_timeframe==timeframe else {}
            data[symbol] = bars
            self.data = data
            self.dataset_timeframe=timeframe
            self.preferences["timeframe"]=timeframe
            self.store.put("preferences",self.preferences)
            self.data_source = "CSV IMPORT"
            self.source_detail = f"User-supplied {timeframe} OHLC; generic contract specs. Volume is used only with declared provenance."
            self.specs = dict(SPECS)
            self.account = None
            self.scans = scan(self.data, specs=self.specs,timeframe=timeframe)
            self._invalidate_replay()
            self._save_dataset()
            self.store.event("import", f"Imported {len(bars)} validated candles.", symbol)
            return bars

    def load_sample(self):
        with self.live.history_change():
            self.data = sample_market_data(timeframe=self.dataset_timeframe)
            self.specs = dict(SPECS)
            self.account = None
            self.data_source = "SYNTHETIC DEMO"
            self.source_detail = f"Seeded synthetic {self.dataset_timeframe} candles; practice only. Not current market prices."
            self.scans = scan(self.data, specs=self.specs,timeframe=self.dataset_timeframe)
            self._invalidate_replay()
            self._save_dataset()
            self.store.event("dataset", "Loaded the reproducible synthetic sample; prior imported data replaced.")


    def add_event(self, payload):
        self.add_events([payload])

    def add_events(self, payloads):
        with self.lock:
            normalized=[]
            for payload in payloads:
                if not isinstance(payload,dict):raise ValueError("Each calendar event must be an object.")
                candidate = dict(payload)
                if "currency" in candidate and "currencies" not in candidate:
                    candidate["currencies"] = [candidate.pop("currency")]
                normalized.append(validate_calendar_event(candidate))
            events=(self.events+normalized)[-250:]
            self.store.put("calendar", events)
            self.events=events
            self._invalidate_replay()
            for event in normalized:
                self.store.event("calendar", "Added manual calendar event: " + event["title"], detail=event)

    def add_alert(self, payload):
        with self.lock:
            symbol = str(payload.get("symbol", "")).upper().replace("/", "")
            price = payload.get("price")
            direction = payload.get("direction", "above")
            if symbol not in self.data or direction not in ("above","below"):
                raise ValueError("Select a loaded instrument and an above/below direction.")
            if isinstance(price,bool) or not isinstance(price,(float,int)) or not math.isfinite(price) or price<=0:
                raise ValueError("Alert price must be a positive finite number.")
            if len(self.alerts)>=100:
                raise ValueError("The workspace supports up to 100 local alerts.")
            self.alerts.append({"id": uuid.uuid4().hex, "symbol":symbol,"price":price,"direction":direction,
                                "triggered":False,"created_at":utc_now(),"triggered_at":None})
            self.store.put("alerts", self.alerts)
            self.store.event("alert_created", f"Alert: {symbol} {direction} {price}", symbol)

    def _evaluate_alerts(self):
        changed=False
        for alert in self.alerts:
            if alert["triggered"] or alert["symbol"] not in self.scans:
                continue
            observed = self.scans[alert["symbol"]]["price"]
            hit = observed>=alert["price"] if alert["direction"]=="above" else observed<=alert["price"]
            if hit:
                alert["triggered"]=True
                alert["triggered_at"]=utc_now()
                alert["source"]=self.data_source
                self.store.event("alert_triggered", f"Loaded-data level reached: {observed} {alert['direction']} {alert['price']}",alert["symbol"],alert)
                changed=True
        if changed:self.store.put("alerts",self.alerts)

    def halt(self, enabled):
        if not isinstance(enabled,bool):raise ValueError("enabled must be true or false.")
        with self.lock:
            self.store.put("kill_switch", enabled)
            self.kill_switch=enabled
            self.store.event("halt", "Research halt enabled." if enabled else "Research resumed.")

    def chat(self, message, symbol=None):
        if symbol is not None:
            if symbol in self.stocks.histories:self.assistant_symbol=symbol
            else:
                self.live.set_active(symbol)
                self.assistant_symbol=symbol
        result=assistant.answer(self,message)
        self.store.event("assistant", "Workspace tool used: "+result["tool"], detail={"provider":result["provider"]})
        return result
