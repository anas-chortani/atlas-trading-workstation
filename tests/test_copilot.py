"""Offline local-model boundaries and grounded analysis discussion regressions."""
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.copilot import LocalCopilot, bounded_context, MAX_RESPONSE
from trading_agent.service import Workspace
from trading_agent.storage import Store
from trading_agent import assistant


MODELS={"models":[{"name":"qwen3:8b","size":5_000_000_000,"details":{"format":"gguf"}},
                  {"name":"qwen3:8b-cloud","size":5_000_000_000,"details":{"format":"gguf"}},
                  {"name":"remote-local-tag","size":5_000_000_000,"details":{"format":"gguf"},"remote_host":"https://cloud.example"},
                  {"name":"empty-model","size":0,"details":{"format":"gguf"}}]}


class Response(BytesIO):status=200


class Transport:
    def __init__(self):
        self.requests=[]
        self.commentary="Momentum agrees with the trend, but WAIT remains the current result."
        self.failure=None
        self.tags=deepcopy(MODELS)
        self.chat_override=None
    def __call__(self,request,timeout):
        self.requests.append((request,timeout))
        if self.failure:raise self.failure
        payload=self.tags if request.full_url.endswith("/api/tags") else self.chat_override or {
            "done":True,"message":{"role":"assistant","content":json.dumps({"commentary":self.commentary})}}
        return Response(json.dumps(payload).encode())


class LocalModelTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix="atlas-copilot-test-")
        self.addCleanup(directory.cleanup)
        self.store=Store(Path(directory.name)/"workspace.sqlite3")
        self.transport=Transport()
        self.copilot=LocalCopilot(self.store,self.transport,clock=lambda:1234567890)

    def test_state_and_startup_never_connect_or_read_paid_environment(self):
        with patch.dict(os.environ,{"OPENAI_API_KEY":"never-send","OLLAMA_HOST":"https://external.example/"}),patch("socket.create_connection",side_effect=AssertionError("No network")):
            self.assertEqual(self.copilot.status()["provider"],"local")
            self.assertTrue(self.copilot.status()["free_only"])
            self.assertFalse(self.copilot.status()["enabled"])
            self.assertEqual(assistant.configuration()["provider"],"local")
        self.assertEqual(self.transport.requests,[])

    def test_only_installed_local_tags_are_listed_and_configured(self):
        status=self.copilot.models()
        self.assertEqual(status["models"],["qwen3:8b"])
        self.copilot.configure({"enabled":True,"model":"qwen3:8b"})
        self.assertTrue(self.copilot.status()["configured"])
        self.assertEqual(self.copilot.status()["provider"],"ollama")
        restored=LocalCopilot(self.store,self.transport)
        self.assertEqual(restored.model,"qwen3:8b")
        self.assertTrue(restored.enabled)
        count=len(self.transport.requests)
        restored.status()
        self.assertEqual(len(self.transport.requests),count)

    def test_cloud_models_host_overrides_unknown_models_and_bad_flags_rejected(self):
        for payload in ({"enabled":True,"model":"qwen3:8b-cloud"},{"enabled":True,"model":"missing:latest"},
                        {"enabled":True,"model":"../../model"},{"enabled":True,"model":"https://external/model"},
                        {"enabled":True,"model":"remote-local-tag"},{"enabled":True,"host":"https://external"},
                        {"enabled":1,"model":"qwen3:8b"}):
            with self.subTest(payload=payload),self.assertRaises(ValueError):self.copilot.configure(payload)
        self.assertFalse(self.copilot.enabled)

    def test_local_chat_uses_bounded_no_secret_context_and_keeps_original_evidence(self):
        self.copilot.configure({"enabled":True,"model":"qwen3:8b"})
        evidence="EURUSD: WAIT. EMA50 1.10000; EMA100 1.09000."
        context={"data_source":"Saved history","provider":{"api_key":"never-send","account_id":"private-account","status":"connected"},
                 "opportunity_analysis":{"opportunities":{"EURUSD":{"action":"WAIT","reasons":["apikey=another-secret"]}}},
                 "market_data":{"EURUSD":["raw"]*10000},"stocks":{"histories":{"AAPL":["raw"]*10000}},
                 "OPENAI_API_KEY":"never-send"}
        result=self.copilot.explain("Explain the setup",evidence,context)
        self.assertIn(evidence,result)
        self.assertIn("Local AI discussion",result)
        request,timeout=self.transport.requests[-1]
        self.assertEqual(request.full_url,"http://127.0.0.1:11434/api/chat")
        self.assertEqual(timeout,45)
        body=json.loads(request.data)
        self.assertFalse(body["stream"])
        self.assertEqual(body["format"],"json")
        self.assertNotIn("tools",body)
        self.assertNotIn("never-send",request.data.decode())
        self.assertNotIn("another-secret",request.data.decode())
        self.assertNotIn("private-account",request.data.decode())
        self.assertNotIn('"histories"',body["messages"][-1]["content"])
        self.assertLess(len(request.data),64000)
        self.assertTrue(all(request.full_url.startswith("http://127.0.0.1:11434/api/") for request,_ in self.transport.requests))

    def test_hallucinated_numbers_certainty_execution_and_wait_override_are_rejected(self):
        self.copilot.configure({"enabled":True,"model":"qwen3:8b"})
        for text in ("Win probability is 99%.","Guaranteed profit.","I have placed the trade.","Buy now.","Sell immediately."):
            self.transport.commentary=text
            with self.subTest(text=text),self.assertRaises(ValueError):self.copilot.explain("Explain","EURUSD: WAIT. EMA50 1.10000.",{})
            self.assertIn("deterministic tool report",self.copilot.status()["last_error"])

    def test_model_cannot_be_retagged_remote_after_configuration(self):
        self.copilot.configure({"enabled":True,"model":"qwen3:8b"})
        self.transport.tags["models"][0]["remote_host"]="https://cloud.example"
        before=sum(request.full_url.endswith("/api/chat") for request,_ in self.transport.requests)
        with self.assertRaises(ValueError):self.copilot.explain("Explain","WAIT",{})
        after=sum(request.full_url.endswith("/api/chat") for request,_ in self.transport.requests)
        self.assertEqual(before,after)

    def test_tool_calls_incomplete_invalid_json_and_provider_text_do_not_escape(self):
        self.copilot.configure({"enabled":True,"model":"qwen3:8b"})
        cases=[{"done":False,"message":{"content":"private-response"}},
               {"done":True,"message":{"tool_calls":[{"name":"trade"}],"content":"{}"}},
               {"done":True,"message":{"content":"private-response"}},
               {"done":True,"message":{"content":json.dumps({"commentary":"WAIT","action":"BUY"})}}]
        for response in cases:
            self.transport.chat_override=response
            with self.subTest(response=response),self.assertRaises(ValueError) as caught:self.copilot.explain("Explain","WAIT",{})
            self.assertNotIn("private-response",str(caught.exception))

    def test_unavailable_ollama_returns_safe_error_and_disabling_does_not_fetch(self):
        self.transport.failure=URLError("private-response")
        with self.assertRaises(ValueError) as caught:self.copilot.models()
        self.assertNotIn("private-response",str(caught.exception))
        count=len(self.transport.requests)
        self.copilot.configure({"enabled":False})
        self.assertEqual(len(self.transport.requests),count)
        self.assertEqual(self.copilot.status()["status"],"disabled")

    def test_large_context_is_bounded_and_nonfinite_numbers_removed(self):
        context={"research":{"reports":{str(i):{"notes":["x"*10000]*30,"score":float("inf")} for i in range(100)}}}
        result=bounded_context(context)
        encoded=json.dumps(result,allow_nan=False)
        self.assertLess(len(encoded),19000)
        self.assertNotIn("Infinity",encoded)


class AssistantTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix="atlas-analysis-chat-")
        self.addCleanup(directory.cleanup)
        with patch.dict(os.environ,{"TWELVE_DATA_API_KEY":""}):self.workspace=Workspace(directory.name)

    def test_free_grounded_technical_discussion_contains_actual_trend_momentum_and_volatility(self):
        with patch("socket.create_connection",side_effect=AssertionError("No network")):
            result=self.workspace.chat("Analyse EURUSD and compare the bull and bear scenarios")
        self.assertEqual(result["provider"],"local")
        for term in ("WAIT","EMA50","EMA100","MACD histogram","RSI14","ATR14","Bull case","Bear case","practice"):
            self.assertIn(term.lower(),result["reply"].lower())
        self.assertNotIn("chance of winning: 80",result["reply"].lower())

    def test_xau_and_gold_alias_have_two_decimal_original_levels(self):
        self.workspace.data["XAUUSD"]=list(self.workspace.data["EURUSD"])
        item={"symbol":"XAUUSD","action":"WAIT","headline":"Wait","blockers":[],"reasons":[],
              "entry":{"low":2700.12,"high":2701.23},"stop_loss":2690.45,"take_profit":2720.67,
              "reward_risk":2.,"hypothetical":True,"timeframe":"M15"}
        with patch.object(self.workspace,"opportunities",return_value={"opportunities":{"XAUUSD":item},"best_symbol":None}):
            result=self.workspace.chat("Explain gold SL and TP")
        self.assertIn("2700.12 - 2701.23",result["reply"])
        self.assertIn("2690.45",result["reply"])
        self.assertNotIn("2690.45000",result["reply"])

    def test_stock_discussion_uses_daily_rows_and_not_live_order_claims(self):
        class Stocks:
            histories={"AAPL":[]}
            universe=["AAPL","SPY"]
            def state(inner):return {"as_of":"2026-11-06","rows":[{"symbol":"AAPL","status":"WATCH","momentum_score":80,
                "price":200,"roc5_pct":2,"roc20_pct":5,"roc60_pct":9,"relative_strength20_pct":3,
                "relative_volume20":1.5,"atr_pct":2,"avg_dollar_volume20":200_000_000,"reasons":["EMA alignment"],"blockers":[]}]}
        self.workspace.stocks=Stocks()
        result=self.workspace.chat("Compare stock momentum leaders")
        self.assertEqual(result["tool"],"stock_momentum")
        for term in ("AAPL","SPY","WATCH","not a live entry","split-adjusted","percentage points"):
            self.assertIn(term,result["reply"])

    def test_saved_ml_report_respects_withheld_and_names_validation_evidence(self):
        report={"timeframe":"M15","validation_status":"insufficient_data","regime":{"label":"TREND_UP","atr_percent":.3},
                "validation":{"independent_samples":30,"test_count":0},
                "prediction":{"direction":"WITHHELD","probability_up":None,"withheld_reason":"Need more independent samples."},
                "scenarios":[],"provenance":{"last_bar_close":int(time.time())}}
        class Lab:
            def state(inner,**kwargs):return {"reports":{"EURUSD":report}}
        self.workspace.research=Lab()
        result=self.workspace.chat("Explain the ML validation on EURUSD")
        self.assertEqual(result["tool"],"model_research")
        self.assertIn("WITHHELD",result["reply"])
        self.assertIn("30 independent",result["reply"])
        self.assertNotIn("50%",result["reply"])

    def test_stale_saved_model_probability_is_withheld_in_discussion(self):
        report={"timeframe":"M15","validation_status":"research_edge","regime":{},"validation":{},
                "prediction":{"probability_up":.9,"horizon_bars":4},
                "provenance":{"last_bar_close":int(time.time())-86400,"source":"provider"}}
        class Lab:
            def state(inner,**kwargs):return {"reports":{"EURUSD":report}}
        self.workspace.research=Lab()
        result=self.workspace.chat("Explain ML research EURUSD")
        self.assertIn("WITHHELD",result["reply"])
        self.assertNotIn("90.00%",result["reply"])

    def test_order_requests_never_call_optional_llm_and_unavailable_llm_falls_back(self):
        class Copilot:
            calls=0
            def status(inner):return {"configured":True,"provider":"ollama","free_only":True}
            def explain(inner,*args):inner.calls+=1;raise ValueError("No local model")
        self.workspace.copilot=Copilot()
        request=self.workspace.chat("place a buy trade order")
        self.assertEqual(request["tool"],"execution_boundary")
        self.assertEqual(self.workspace.copilot.calls,0)
        fallback=self.workspace.chat("Explain the EURUSD chart")
        self.assertEqual(fallback["provider"],"local-fallback")
        self.assertIn("deterministic Atlas tool report",fallback["reply"])
        self.assertIn("WAIT",fallback["reply"])


if __name__=="__main__":unittest.main()
