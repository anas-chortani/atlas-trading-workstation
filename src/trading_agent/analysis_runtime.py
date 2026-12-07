"""Three-second catalyst-aware review, separate from data fetching/model fitting.

This loop inspects the newest available inputs even with no browser open. It
does not pretend to retrain a price-only model on news headlines, or consume a
market-data API credit every three seconds. Feed fetching has its own bounded,
publisher-aware scheduler; chart streaming remains independent of this loop.
"""
from copy import deepcopy
import threading
import time

from .core import SPECS
from .research_review import build_live_review


class AutomaticAnalysis:
    interval_seconds=3

    def __init__(self,workspace,clock=time.time):
        self.workspace=workspace
        self._clock=clock
        self._stop=threading.Event()
        self._cycle_lock=threading.Lock()
        self._state_lock=threading.Lock()
        self._thread=None
        self._revision=None
        self._state={"status":"not_started","checked_at":None,"next_check_at":None,
                     "interval_seconds":3,"catalyst_revision":None,"symbols":[],"live_reviews":{},
                     "last_error":"","training_note":"Every three seconds Atlas reviews current inputs and catalysts. Model fitting remains a separate, explicitly validated research operation."}

    def symbols(self):
        with self.workspace.lock:
            reports=self.workspace.research.review_reports()
            return sorted(set(self.workspace.data)|set(self.workspace.live.config["watchlist"])
                          |set(self.workspace.stocks.universe)|set(reports))

    def start(self):
        if self._thread is not None:return
        self.workspace.catalysts.start(self.symbols)
        self._thread=threading.Thread(target=self._run,name="atlas-catalyst-review",daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.workspace.catalysts.stop()
        if self._thread is not None:self._thread.join(timeout=2)

    def _run(self):
        while not self._stop.is_set():
            started=time.monotonic()
            try:self.review_once()
            except Exception:
                with self._state_lock:
                    self._state.update(status="error",last_error="The automatic review could not finish. The previous snapshot is retained; check its timestamp.")
            if self._stop.wait(max(.05,self.interval_seconds-(time.monotonic()-started))):break

    def review_once(self,now=None):
        if not self._cycle_lock.acquire(blocking=False):return False
        try:
            now=self._clock() if now is None else now
            with self.workspace.lock:
                reports=self.workspace.research.review_reports()
                symbols=sorted(set(self.workspace.data)|set(self.workspace.live.config["watchlist"])
                               |set(self.workspace.stocks.universe)|set(reports))
                data={s:list(bars) for s,bars in self.workspace.data.items()}
                stocks={s:list(bars) for s,bars in self.workspace.stocks.histories.items()}
                stock_metadata=deepcopy(self.workspace.stocks.metadata)
                context=self.workspace.live.context()
                timeframe=self.workspace.dataset_timeframe
                source=self.workspace.data_source
                halted=self.workspace.kill_switch
            reviews={}
            for symbol in symbols:
                stock=symbol not in SPECS
                bars=stocks.get(symbol,[]) if stock else data.get(symbol,[])
                pair_context=context.get(symbol) if not stock else None
                pair_source=("Stock daily history: "+str(stock_metadata.get(symbol,{}).get("source","unknown"))
                             if stock else source)
                reviews[symbol]=build_live_review(symbol,reports.get(symbol),bars,"D1" if stock else timeframe,
                    pair_source,self.workspace.catalysts.context(symbol,now=now),now,halted=halted,quote_context=pair_context)
            catalyst_state=self.workspace.catalysts.state(now=now)
            revision=catalyst_state.get("revision")
            with self._state_lock:
                self._state.update(status="paused" if halted else "running",checked_at=now,next_check_at=now+3,
                                   symbols=symbols,live_reviews=reviews,catalyst_revision=revision,last_error="")
            # Background scans apply the catalyst gate before any new setup is
            # captured, independently of the browser's state polling.
            with self.workspace.lock:self.workspace.opportunities()
            self.workspace.market_events.publish("research_review",{"checked_at":now,"interval_seconds":3,
                "symbols":symbols,"catalyst_revision":revision})
            if revision!=self._revision:
                self._revision=revision
                self.workspace.market_events.publish("catalysts",{"revision":revision,"checked_at":now})
            return True
        finally:self._cycle_lock.release()

    def state(self):
        with self._state_lock:return deepcopy(self._state)
