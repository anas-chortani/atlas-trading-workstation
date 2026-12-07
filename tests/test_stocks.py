"""Stock research uses isolated stores and synthetic fixtures, never real keys."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import Candle
from trading_agent.live_data import ProviderError, RateLimitError, RequestBudget
from trading_agent.stocks import (StockDataClient, StockScreener, momentum_row,
    normalize_stock_symbol, _published_session, MAX_RESPONSE_BYTES)
from trading_agent.storage import Store

NOW=int(datetime(2026,11,7,12,tzinfo=timezone.utc).timestamp())
KEY="offline-stock-fixture-key"


def history(count=300, *, growth=.0035, volume=True, last_date=None):
    end=last_date or datetime(2026,11,6,tzinfo=timezone.utc)
    dates=[]
    while len(dates)<count:
        if end.weekday()<5:dates.append(int(end.timestamp()))
        end-=timedelta(days=1)
    dates.reverse()
    bars=[]
    for index,timestamp in enumerate(dates):
        close=30*(1+growth)**index
        if index==count-1:close*=1.03
        shares=(3_000_000 if index==count-1 else 1_000_000) if volume else None
        bars.append(Candle(timestamp,close*.998,close*1.003,close*.996,close,0.,shares,"trade" if shares is not None else None))
    return bars


def payload(bars=None, symbol="AAPL"):
    bars=history() if bars is None else bars
    return {"status":"ok","meta":{"symbol":symbol,"interval":"1day","currency":"USD",
        "exchange_timezone":"America/New_York","exchange":"NASDAQ","type":"ETF" if symbol=="SPY" else "Common Stock"},
        "values":[{"datetime":datetime.fromtimestamp(bar.timestamp,timezone.utc).strftime("%Y-%m-%d"),
                   "open":str(bar.open),"high":str(bar.high),"low":str(bar.low),"close":str(bar.close),
                   **({"volume":str(bar.volume)} if bar.volume is not None else {})} for bar in bars]}


class Response(BytesIO):
    status=200


class Transport:
    def __init__(self,value=None,raw=None):
        self.value=value
        self.raw=raw
        self.requests=[]
        self.response=None
    def __call__(self,request,timeout):
        self.requests.append((request,timeout))
        self.response=Response(self.raw if self.raw is not None else json.dumps(self.value).encode())
        return self.response


class ClientTests(unittest.TestCase):
    def test_secure_fixed_origin_daily_request_and_no_secret_in_returned_state(self):
        transport=Transport(payload())
        result=StockDataClient(KEY,transport=transport,clock=lambda:NOW).fetch_history("aapl")
        request,timeout=transport.requests[0]
        url=urlsplit(request.full_url)
        query=parse_qs(url.query)
        self.assertEqual((url.scheme,url.netloc,url.path),("https","api.twelvedata.com","/time_series"))
        self.assertNotIn(KEY,request.full_url)
        self.assertEqual(request.get_header("Authorization"),"apikey "+KEY)
        self.assertEqual(query["adjust"],["splits"])
        self.assertEqual(query["interval"],["1day"])
        self.assertEqual(query["prepost"],["false"])
        self.assertEqual(timeout,10)
        self.assertEqual(len(result["candles"]),300)
        self.assertEqual(result["candles"][-1].volume_kind,"trade")
        self.assertEqual(result["meta"]["latest_session"],"2026-11-06")
        self.assertNotIn(KEY,json.dumps(result["meta"]))
        self.assertTrue(transport.response.closed)

    def test_provider_daily_dates_are_session_labels_and_current_session_is_excluded(self):
        rows=history(last_date=datetime(2026,11,9,tzinfo=timezone.utc))
        result=StockDataClient(KEY,transport=Transport(payload(rows)),clock=lambda:NOW).fetch_history("AAPL")
        self.assertLessEqual(result["candles"][-1].timestamp+30*3600,NOW)
        self.assertEqual(result["meta"]["discarded_incomplete_bars"],1)
        self.assertIn("not actual session open",result["meta"]["timestamp_basis"])
        friday=int(datetime(2026,11,6,tzinfo=timezone.utc).timestamp())
        self.assertFalse(_published_session(friday,friday+29*3600))
        self.assertTrue(_published_session(friday,friday+30*3600))

    def test_duplicate_descending_weekend_bad_prices_and_wrong_instrument_are_rejected(self):
        for name in ("duplicate","descending","weekend","ohlc","nonfinite","symbol","interval","currency","timezone","asset"):
            data=payload()
            if name=="duplicate":data["values"][-1]=deepcopy(data["values"][-2])
            elif name=="descending":data["values"].reverse()
            elif name=="weekend":data["values"][-1]["datetime"]="2026-11-07"
            elif name=="ohlc":data["values"][-1]["high"]="1"
            elif name=="nonfinite":data["values"][-1]["volume"]="NaN"
            elif name=="symbol":data["meta"]["symbol"]="MSFT"
            elif name=="interval":data["meta"]["interval"]="1min"
            elif name=="currency":data["meta"]["currency"]="CAD"
            elif name=="timezone":data["meta"]["exchange_timezone"]="Europe/London"
            elif name=="asset":data["meta"]["type"]="Physical Currency"
            with self.subTest(name=name),self.assertRaises(ProviderError):
                StockDataClient(KEY,transport=Transport(data),clock=lambda:NOW).fetch_history("AAPL")

    def test_missing_volume_is_unavailable_not_invented(self):
        result=StockDataClient(KEY,transport=Transport(payload(history(volume=False))),clock=lambda:NOW).fetch_history("AAPL")
        self.assertTrue(all(bar.volume is None and bar.volume_kind is None for bar in result["candles"]))

    def test_invalid_symbol_count_or_key_is_rejected_before_network(self):
        transport=Transport(payload())
        client=StockDataClient(KEY,transport=transport)
        for value in ("AAPL?apikey=secret","../../SPY","AAPL,SPY",True,None,"TOOLONG","https://test"):
            with self.subTest(value=value),self.assertRaises(ValueError):client.fetch_history(value)
        for count in (True,1,1001,61.5):
            with self.assertRaises(ValueError):client.fetch_history("AAPL",count)
        with self.assertRaises(ValueError):StockDataClient(KEY+"\r\nHeader: secret",transport=transport)
        self.assertEqual(transport.requests,[])
        self.assertEqual(normalize_stock_symbol(" brk.b "),"BRK.B")

    def test_bounded_response_malformed_data_and_safe_provider_errors(self):
        for raw in (b"{" , b"[]", b"x"*(MAX_RESPONSE_BYTES+1)):
            with self.assertRaises(ProviderError):
                StockDataClient(KEY,transport=Transport(raw=raw)).fetch_history("AAPL")
        for code in (401,403,404,429,500):
            data={"status":"error","code":code,"message":KEY+" https://evil.test/key"}
            with self.subTest(code=code),self.assertRaises(ProviderError) as caught:
                StockDataClient(KEY,transport=Transport(data)).fetch_history("AAPL")
            self.assertNotIn(KEY,str(caught.exception))

    def test_http_errors_and_network_errors_cannot_echo_key_or_redirect_url(self):
        def failure(request,timeout):
            raise HTTPError("https://evil.test/?apikey="+KEY,302,"Redirect "+KEY,{},BytesIO(KEY.encode()))
        with self.assertRaises(ProviderError) as caught:StockDataClient(KEY,transport=failure).fetch_history("AAPL")
        self.assertNotIn(KEY,str(caught.exception))
        def offline(request,timeout):raise URLError(KEY)
        with self.assertRaises(ProviderError) as caught:StockDataClient(KEY,transport=offline).fetch_history("AAPL")
        self.assertNotIn(KEY,str(caught.exception))


class MetricTests(unittest.TestCase):
    def test_causal_returns_prior_volume_and_transparent_rank(self):
        bars,spy=history(),history(growth=.001)
        row=momentum_row("AAPL",bars,spy,metadata={"source":"provider","adjustment":"splits"},now=NOW)
        self.assertAlmostEqual(row["roc20_pct"],100*(bars[-1].close/bars[-21].close-1))
        self.assertAlmostEqual(row["relative_volume20"],3.)
        self.assertAlmostEqual(row["relative_strength20_pct"],row["roc20_pct"]-100*(spy[-1].close/spy[-21].close-1))
        self.assertEqual(row["momentum_score"],round(sum(row["score_components"].values()),2))
        self.assertEqual(row["status"],"WATCH")
        self.assertLessEqual(row["momentum_score"],100)
        self.assertTrue(row["breakout20"])
        self.assertGreater(row["avg_dollar_volume20"],10_000_000)
        json.dumps(row,allow_nan=False)

    def test_future_sessions_cannot_change_current_rank(self):
        bars,spy=history(),history(growth=.001)
        arguments={"metadata":{"source":"provider","adjustment":"splits"},"now":NOW}
        before=momentum_row("AAPL",bars,spy,**arguments)
        future=int(datetime(2026,11,9,tzinfo=timezone.utc).timestamp())
        extended=bars+[Candle(future,9999,10000,9998,9999,0.,1e12,"trade")]
        self.assertEqual(before,momentum_row("AAPL",extended,spy,**arguments))

    def test_benchmark_must_use_same_dates_not_similar_array_positions(self):
        bars,spy=history(),history(growth=.001)
        spy=[bar for bar in spy if bar.timestamp!=bars[-21].timestamp]
        row=momentum_row("AAPL",bars,spy,metadata={"source":"provider","adjustment":"splits"},now=NOW)
        self.assertIsNone(row["relative_strength20_pct"])
        self.assertEqual(row["status"],"WAIT")
        self.assertTrue(any("misaligned" in why for why in row["blockers"]))

    def test_missing_volume_stale_unknown_adjustment_import_and_failed_refresh_wait(self):
        cases=[(history(volume=False),{"source":"provider","adjustment":"splits"},NOW,""),
               (history(),{"source":"provider","adjustment":"unknown"},NOW,""),
               (history(),{"source":"imported","adjustment":"splits"},NOW,""),
               (history(),{"source":"provider","adjustment":"splits"},NOW+10*86400,""),
               (history(),{"source":"provider","adjustment":"splits"},NOW,"Failed fetch")]
        for bars,meta,now,error in cases:
            with self.subTest(meta=meta,now=now,error=error):
                row=momentum_row("AAPL",bars,history(growth=.001),metadata=meta,now=now,feed_error=error)
                self.assertEqual(row["status"],"WAIT")
                self.assertTrue(row["blockers"])

    def test_short_history_warms_up_long_ema_and_52week_stat(self):
        row=momentum_row("AAPL",history(70),history(70,growth=.001),metadata={"source":"provider","adjustment":"splits"},now=NOW)
        self.assertIsNone(row["ema200"])
        self.assertIsNone(row["distance_52w_high_pct"])
        self.assertEqual(row["status"],"WAIT")


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix="atlas-stocks-test-")
        self.addCleanup(directory.cleanup)
        self.now=[NOW]
        class Live:
            def __init__(inner):
                inner._network_lock=threading.Lock()
                inner.budget=RequestBudget(clock=lambda:self.now[0])
                inner.key=KEY
            def _key(inner):return inner.key
            def _reserve(inner):
                inner.budget.reserve()
                self.workspace.store.put("provider_budget",inner.budget.snapshot())
        class Workspace:pass
        self.workspace=Workspace()
        self.workspace.store=Store(Path(directory.name)/"workspace.sqlite3")
        self.workspace.lock=threading.RLock()
        self.workspace.kill_switch=False
        self.workspace.live=Live()
        self.calls=[]
        self.failure=[None]
        outer=self
        class FakeClient:
            def fetch_history(inner,symbol,count=300):
                outer.calls.append(symbol)
                if outer.failure[0]:raise outer.failure[0]
                bars=history(growth=.001 if symbol=="SPY" else .0035)
                return {"candles":bars,"meta":{"symbol":symbol,"source":"provider","provider":"Offline fixture",
                    "adjustment":"splits","received_at":outer.now[0],"currency":"USD","interval":"1day"}}
        self.factory=lambda key:FakeClient()
        self.scanner=StockScreener(self.workspace,self.factory,clock=lambda:self.now[0])

    def test_scan_shares_persisted_budget_caches_and_restarts_without_faking_receipt(self):
        state=self.scanner.scan({"symbols":["AAPL","NVDA"]})
        self.assertEqual(self.calls,["AAPL","NVDA","SPY"])
        self.assertEqual(self.workspace.store.get("provider_budget")["count"],3)
        self.assertEqual(state["benchmark"],"SPY")
        self.assertEqual(state["rows"][0]["symbol"],"AAPL")
        self.now[0]+=60
        cached=self.scanner.scan({"symbols":["AAPL","NVDA"]})
        self.assertEqual(len(self.calls),3)
        self.assertEqual(cached["updated_at"],state["updated_at"])
        restored=StockScreener(self.workspace,self.factory,clock=lambda:self.now[0])
        self.assertEqual(restored.state()["rows"],cached["rows"])
        self.assertNotIn(KEY,json.dumps(restored.state()))
        self.assertNotIn(KEY,json.dumps(self.workspace.store.events()))

    def test_no_key_pause_invalid_symbols_and_shared_lock_do_not_spend_credits(self):
        for payload in ({"symbols":["AAPL","MSFT","NVDA","TSLA","AMD","INTC"]},{"symbols":["AAPL","AAPL"]},
                        {"symbols":["AAPL/../SPY"]},{"symbols":"AAPL"},{"unknown":True}):
            with self.assertRaises(ValueError):self.scanner.scan(payload)
        self.workspace.kill_switch=True
        with self.assertRaises(ValueError):self.scanner.scan({"symbols":["AAPL"]})
        self.workspace.kill_switch=False
        self.workspace.live._network_lock.acquire()
        try:
            with self.assertRaises(ValueError):self.scanner.scan({"symbols":["AAPL"]})
        finally:self.workspace.live._network_lock.release()
        self.workspace.live.key=""
        with self.assertRaisesRegex(ValueError,"free Twelve Data key"):self.scanner.scan({"symbols":["AAPL"]})
        self.assertEqual(self.calls,[])
        self.assertEqual(self.workspace.live.budget.snapshot()["count"],0)

    def test_failure_preserves_previous_atomic_snapshot_and_does_not_claim_freshness(self):
        before=self.scanner.scan({"symbols":["AAPL"]})
        self.now[0]+=1000
        self.failure[0]=ProviderError("Offline fixture failure")
        with self.assertRaisesRegex(ValueError,"fixture failure"):self.scanner.scan({"symbols":["MSFT"]})
        after=self.scanner.state()
        self.assertEqual(after["updated_at"],before["updated_at"])
        self.assertEqual(after["histories"],before["histories"])
        self.assertEqual(after["universe"],before["universe"])
        self.assertEqual(after["status"],"error")
        self.assertTrue(all(row["status"]=="WAIT" for row in after["rows"]))
        self.assertEqual(self.workspace.live.budget.snapshot()["count"],3)
        count=len(self.calls)
        with self.assertRaisesRegex(ValueError,"cooling down"):self.scanner.scan({"symbols":["MSFT"]})
        self.assertEqual(len(self.calls),count)

    def test_exhausted_shared_quota_prevents_outbound_request(self):
        for _ in range(7):self.workspace.live._reserve()
        with self.assertRaisesRegex(ValueError,"provider allowance"):self.scanner.scan({"symbols":["AAPL"]})
        self.assertEqual(self.calls,[])
        self.assertEqual(self.workspace.live.budget.snapshot()["count"],7)

    def test_import_is_atomic_explicit_research_and_preserves_fx_data(self):
        bars=history()
        lines=["date,open,high,low,close,volume"]+[f"{datetime.fromtimestamp(bar.timestamp,timezone.utc).date()},{bar.open},{bar.high},{bar.low},{bar.close},{bar.volume}" for bar in bars]
        text="\n".join(lines)
        state=self.scanner.import_csv({"symbol":"AAPL","csv":text,"adjustment":"split"})
        self.assertEqual(state["status"],"imported")
        self.assertEqual(state["rows"][0]["status"],"WAIT")
        self.assertEqual(state["rows"][0]["volume_kind"],"trade")
        self.assertEqual(state["meta"]["AAPL"]["adjustment"],"splits")
        saved=deepcopy(state["histories"])
        for corrupt in (text.replace("2026-11-06","2026-11-09"),text+"\n"+lines[-1],text.replace("volume","volume,volume",1)):
            with self.assertRaises(ValueError):self.scanner.import_csv({"symbol":"AAPL","csv":corrupt})
            self.assertEqual(self.scanner.state()["histories"],saved)
        self.assertEqual(self.workspace.live.budget.snapshot()["count"],0)


if __name__=="__main__":unittest.main()
