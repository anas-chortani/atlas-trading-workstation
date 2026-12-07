"""Independent workstation-integration regressions on isolated data only."""
from copy import deepcopy
from dataclasses import replace
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.core import Candle, calculate_features, _calculate_features_cached
from trading_agent.events import MarketEvents
from trading_agent.server import LocalHTTPServer,make_handler
from trading_agent.service import Workspace


class SnapshotAndResearchIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='atlas-pro-integration-')
        self.addCleanup(directory.cleanup)
        environment=patch.dict(os.environ,{'TWELVE_DATA_API_KEY':''})
        environment.start();self.addCleanup(environment.stop)
        self.workspace=Workspace(directory.name)

    def test_core_six_entry_cache_is_content_keyed_and_never_mutable_by_consumer(self):
        rows=self.workspace.data['EURUSD'][:250]
        first=calculate_features(rows)
        original=deepcopy(first)
        first[-1]['ema50']=-999.
        first[0]['injected']='consumer-owned'
        first.pop()
        second=calculate_features(list(rows))
        self.assertEqual(second,original)
        self.assertEqual(_calculate_features_cached.cache_info().maxsize,6)
        # A volume-provenance change must not reuse old missing-volume output.
        measured=[replace(bar,volume=100.,volume_kind='trade') for bar in rows]
        changed=calculate_features(measured)
        self.assertEqual(changed[-1]['relative_volume20'],1.)
        self.assertIsNone(calculate_features(rows)[-1]['relative_volume20'])
        for index in range(8):
            shifted=[replace(bar,spread_pips=bar.spread_pips+index/100) for bar in rows]
            calculate_features(shifted)
        self.assertLessEqual(_calculate_features_cached.cache_info().currsize,6)

    def test_chart_feature_cache_returns_isolated_dicts_and_refreshes_changed_contents(self):
        first=self.workspace.chart_features()
        original=deepcopy(first)
        first['EURUSD'][-1]['cci20']=float('nan')
        first['EURUSD'][0]['timestamp']=-1
        self.assertEqual(self.workspace.chart_features(),original)
        rows=self.workspace.data['EURUSD']
        self.workspace.data['EURUSD']=[replace(bar,volume=100.,volume_kind='trade') for bar in rows]
        changed=self.workspace.chart_features()
        self.assertEqual(changed['EURUSD'][-1]['relative_volume20'],1.)
        self.assertEqual(changed['EURUSD'][-1]['timestamp'],rows[-1].timestamp)

    def test_invalid_research_payload_fails_before_free_budget_or_provider_access(self):
        with patch.object(self.workspace.live,'_key',return_value='offline-pro-fixture-key'), \
             patch.object(self.workspace.live,'_reserve') as reserve, \
             patch('trading_agent.service.TwelveDataClient') as client:
            for payload in ({'symbol':'EURUSD','horizon_bars':4.0,'refresh_history':True},
                            {'symbol':'EURUSD','horizon_bars':True,'refresh_history':True},
                            {'symbol':'EURUSD','refresh_history':'yes'},
                            {'symbol':'EURUSD','unexpected':1,'refresh_history':True},
                            {'symbol':'NOT_A_MARKET','refresh_history':True}):
                with self.subTest(payload=payload),self.assertRaises(ValueError):
                    self.workspace.run_research(payload)
            reserve.assert_not_called()
            client.assert_not_called()

    def test_dedicated_research_history_does_not_replace_chart_or_its_source(self):
        original_data=deepcopy(self.workspace.data)
        original_source=self.workspace.data_source
        original_tf=self.workspace.dataset_timeframe
        original_specs=deepcopy(self.workspace.specs)
        fixture=list(self.workspace.data['EURUSD'][:300])
        with patch.object(self.workspace.live,'_key',return_value='offline-pro-fixture-key'), \
             patch.object(self.workspace.live,'_reserve') as reserve, \
             patch('trading_agent.service.TwelveDataClient') as client:
            client.return_value.fetch_history.return_value={'candles':fixture,'meta':{'provider':'offline fixture'}}
            report=self.workspace.run_research({'symbol':'EURUSD','refresh_history':True,'horizon_bars':4})
            reserve.assert_called_once()
            client.return_value.fetch_history.assert_called_once_with('EURUSD',count=3000,timeframe=original_tf)
        self.assertEqual(self.workspace.data,original_data)
        self.assertEqual(self.workspace.data_source,original_source)
        self.assertEqual(self.workspace.dataset_timeframe,original_tf)
        self.assertEqual(self.workspace.specs,original_specs)
        self.assertEqual(report['timeframe'],original_tf)
        self.assertEqual(report['provenance']['completed_bars'],len(fixture))
        self.assertIn('completed history',report['provenance']['source'])
        event=self.workspace.market_events.since(0,0)['events'][-1]
        self.assertEqual(event['type'],'research')
        self.assertNotIn('offline-pro-fixture-key',json.dumps(report))

    def test_key_disconnected_after_status_check_does_not_consume_a_request(self):
        # Models a disconnect completing just before research obtains the shared
        # network lock. The validated client must exist before a credit is spent.
        with patch.object(self.workspace.live,'status',return_value={'configured':True}), \
             patch.object(self.workspace.live,'_key',return_value=''), \
             patch.object(self.workspace.live,'_reserve') as reserve:
            with self.assertRaises(ValueError):
                self.workspace.run_research({'symbol':'EURUSD','refresh_history':True})
            reserve.assert_not_called()


class EventDeliveryIntegrationTests(unittest.TestCase):
    def test_slow_subscriber_does_not_block_publish_and_buffer_is_bounded(self):
        hub=MarketEvents(capacity=4,clients=1)
        self.assertTrue(hub.acquire())  # A subscriber consumes no events at all.
        finished=threading.Event()
        def producer():
            for index in range(5000):hub.publish('quote',{'quote':{'price':index+1.}})
            finished.set()
        thread=threading.Thread(target=producer)
        thread.start();thread.join(3)
        self.assertTrue(finished.is_set(),'A non-consuming subscriber blocked publication.')
        batch=hub.since(1,0)
        self.assertTrue(batch['reset'])
        self.assertEqual(len(batch['events']),4)
        self.assertEqual(batch['sequence'],5000)
        batch['events'][-1]['quote']['price']=-1
        self.assertEqual(hub.since(4999,0)['events'][0]['quote']['price'],5000.)
        hub.release();hub.close()


class SSEReplayIntegrationTests(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory(prefix='atlas-pro-sse-')
        self.directory=directory
        self.workspace=Workspace(directory.name)
        self.server=LocalHTTPServer(('127.0.0.1',0),make_handler(self.workspace))
        self.server.daemon_threads=True
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.02},daemon=True)
        self.thread.start()
        self.connections=[]

    def tearDown(self):
        self.workspace.market_events.close()
        for connection in self.connections:connection.close()
        self.server.shutdown();self.server.server_close();self.thread.join(2)
        self.directory.cleanup()

    def stream(self,last_id=None):
        connection=HTTPConnection('127.0.0.1',self.server.server_port,timeout=3)
        self.connections.append(connection)
        headers={} if last_id is None else {'Last-Event-ID':str(last_id)}
        connection.request('GET','/api/stream',headers=headers)
        response=connection.getresponse()
        self.assertEqual(response.status,200)
        return response

    def event(self,response):
        record={}
        for _ in range(20):
            line=response.readline().decode().rstrip('\r\n')
            if not line:return record
            if line.startswith('data: '):record['data']=json.loads(line[6:])
            elif line.startswith('id: '):record['id']=int(line[4:])
            elif line.startswith('event: '):record['event']=line[7:]
        self.fail('SSE event exceeded its expected bounded line count.')

    def test_new_page_skips_old_ticks_and_delivers_only_new_source_events(self):
        hub=self.workspace.market_events
        for index in range(8):hub.publish('quote',{'quote':{'price':index+1.,'symbol':'EURUSD'}})
        response=self.stream()
        ready=self.event(response)
        self.assertEqual(ready['event'],'ready')
        self.assertEqual(ready['data']['sequence'],8)
        hub.publish('quote',{'quote':{'price':9.,'symbol':'EURUSD'}})
        event=self.event(response)
        self.assertEqual(event['id'],9)
        self.assertEqual(event['data']['quote']['price'],9.)
        self.assertEqual(event['data']['session'],ready['data']['session'])

    def test_reconnect_replays_only_missing_suffix_and_marks_gap_before_retained_events(self):
        hub=MarketEvents(capacity=3)
        self.workspace.market_events=hub
        for index in range(6):hub.publish('quote',{'quote':{'price':index+1.,'symbol':'EURUSD'}})
        response=self.stream(4)
        self.assertEqual(self.event(response)['event'],'ready')
        self.assertEqual(self.event(response)['id'],5)
        self.assertEqual(self.event(response)['id'],6)
        other=self.stream(1)
        self.assertEqual(self.event(other)['event'],'ready')
        reset=self.event(other)
        self.assertEqual(reset['event'],'reset')
        self.assertEqual(reset['data']['reason'],'event_gap')
        self.assertEqual(self.event(other)['id'],4)

    def test_previous_process_cursor_cannot_wait_for_unreachable_sequence(self):
        hub=self.workspace.market_events
        hub.publish('quote',{'quote':{'price':1.,'symbol':'EURUSD'}})
        response=self.stream(999999)
        ready=self.event(response)
        self.assertEqual(ready['data']['sequence'],1)
        hub.publish('quote',{'quote':{'price':2.,'symbol':'EURUSD'}})
        event=self.event(response)
        self.assertEqual(event['id'],2)
        self.assertEqual(event['data']['quote']['price'],2.)


if __name__=='__main__':unittest.main()
