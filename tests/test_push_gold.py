"""Push transport and gold integration in isolated, offline workspaces."""
from copy import deepcopy
from datetime import datetime, timezone
from http.client import HTTPConnection
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs,urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from trading_agent.core import SPECS
from trading_agent.events import MarketEvents
from trading_agent.live_data import TwelveDataClient
from trading_agent.server import LocalHTTPServer,make_handler
from trading_agent.service import Workspace
from trading_agent.streaming import TwelveDataStream

NOW=1793974800
KEY="offline-gold-fixture-key"


class PushTests(unittest.TestCase):
    def test_ring_gap_bounded_clients_and_immutable_events(self):
        hub=MarketEvents(capacity=2,clients=1)
        value={"quote":{"price":1.}}
        hub.publish("quote",value)
        value["quote"]["price"]=9.
        self.assertEqual(hub.since(0,0)["events"][0]["quote"]["price"],1.)
        for _ in range(3):hub.publish("quote",{})
        batch=hub.since(1,0)
        self.assertTrue(batch["reset"])
        self.assertEqual(len(batch["events"]),2)
        self.assertTrue(hub.acquire())
        self.assertFalse(hub.acquire())
        hub.release()
        hub.close()
        self.assertTrue(hub.since(4,0)["closed"])

    def test_publish_wakes_a_waiting_subscriber(self):
        hub=MarketEvents()
        result=[]
        ready=threading.Event()
        def consumer():
            ready.set()
            result.append(hub.since(0,.5))
        thread=threading.Thread(target=consumer)
        thread.start();ready.wait(1)
        hub.publish("quote",{"quote":{"price":2.}})
        thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0]["events"][0]["quote"]["price"],2.)

    def test_http_stream_headers_quote_event_and_foreign_origin(self):
        with tempfile.TemporaryDirectory(prefix="atlas-push-") as directory:
            workspace=Workspace(directory)
            server=LocalHTTPServer(("127.0.0.1",0),make_handler(workspace))
            server.daemon_threads=True
            thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.02},daemon=True)
            thread.start()
            connection=HTTPConnection("127.0.0.1",server.server_port,timeout=3)
            try:
                connection.request("GET","/api/stream")
                response=connection.getresponse()
                self.assertEqual(response.status,200)
                self.assertIn("text/event-stream",response.getheader("Content-Type"))
                self.assertEqual(response.readline().decode().strip(),"event: ready")
                self.assertIn(workspace.market_events.session,response.readline().decode())
                self.assertEqual(response.readline(),b"\n")
                workspace.market_events.publish("quote",{"quote":{"symbol":"XAUUSD","price":2700.25},"timeframe":"M15"})
                self.assertTrue(response.readline().startswith(b"id: "))
                self.assertEqual(response.readline(),b"event: quote\n")
                data=json.loads(response.readline().decode()[6:])
                self.assertEqual(data["quote"]["price"],2700.25)
                foreign=HTTPConnection("127.0.0.1",server.server_port,timeout=3)
                try:
                    foreign.request("GET","/api/stream",headers={"Origin":"https://foreign.invalid"})
                    blocked=foreign.getresponse()
                    self.assertEqual(blocked.status,403)
                    blocked.read()
                finally:foreign.close()
            finally:
                connection.close();workspace.market_events.close()
                server.shutdown();server.server_close();thread.join(2)


class GoldTests(unittest.TestCase):
    def test_gold_spec_and_provider_history_are_explicit(self):
        self.assertEqual(SPECS["XAUUSD"]["tick_size"],.01)
        self.assertEqual(SPECS["XAUUSD"]["display_digits"],2)
        rows=[]
        opening=NOW//900*900
        for index in range(202):
            timestamp=opening-(201-index)*900
            rows.append({"datetime":datetime.fromtimestamp(timestamp,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                         "open":"2700.00","high":"2701.25","low":"2698.00","close":"2700.50"})
        payload={"meta":{"symbol":"XAU/USD","interval":"15min"},"values":rows}
        requests=[]
        def transport(request,timeout):
            requests.append(request)
            return BytesIO(json.dumps(payload).encode())
        result=TwelveDataClient(KEY,transport=transport,clock=lambda:NOW).fetch_history("XAUUSD",count=201)
        self.assertEqual(len(result["candles"]),201)
        self.assertTrue(result["meta"]["spread_is_modelled"])
        self.assertEqual(parse_qs(urlsplit(requests[0].full_url).query)["symbol"],["XAU/USD"])

    def test_gold_stream_millisecond_precision_and_independent_symbol_ordering(self):
        received=[]
        client=TwelveDataStream(KEY,received.append,clock=lambda:NOW+.75,symbols=("EURUSD","XAUUSD"))
        for symbol,timestamp,price in (("EUR/USD",NOW,1.1),("XAU/USD",(NOW-.125)*1000,2700.25),
                                       ("XAU/USD",(NOW-.25)*1000,2700.30)):
            client._consume(json.dumps({"event":"price","symbol":symbol,"timestamp":timestamp,"price":price}))
        self.assertEqual(len(received),2)
        quote=received[-1]
        self.assertEqual(quote["symbol"],"XAUUSD")
        self.assertEqual(quote["provider_timestamp_ms"],int((NOW-.125)*1000))
        self.assertEqual(quote["timestamp_precision_ms"],1)
        self.assertEqual(quote["received_at_ms"],int((NOW+.75)*1000))

    def test_partial_subscription_does_not_disable_accepted_free_symbol(self):
        client=TwelveDataStream(KEY,lambda q:None,symbols=("EURUSD","XAUUSD"))
        client._consume(json.dumps({"event":"subscribe-status","status":"ok","success":[{"symbol":"EUR/USD"}],
                                    "fails":[{"symbol":"XAU/USD","message":"Access unavailable"}]}))
        state=client.snapshot()
        self.assertEqual(state["status"],"subscribed")
        self.assertEqual(state["unavailable_symbols"],["XAUUSD"])
        with self.assertRaises(ValueError):TwelveDataStream(KEY,lambda q:None,symbols=("GBPUSD",))


if __name__=="__main__":unittest.main()
