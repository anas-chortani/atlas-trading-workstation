"""The MT5 bridge is read-only and works with a fake MetaTrader5 module (no terminal needed)."""
from collections import namedtuple
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from trading_agent import mt5_bridge as mb
from trading_agent.outcomes import OpportunityJournal
from trading_agent.storage import Store
from trading_agent.trade_journal import TradeJournal

Deal = namedtuple('Deal', 'ticket time type entry magic position_id volume price commission swap profit fee symbol comment')
Info = namedtuple('Info', 'login server currency trade_mode')
Sym = namedtuple('Sym', 'point')
Tick = namedtuple('Tick', 'time bid ask')
SERVER = 2 * 3600
T0 = int(datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc).timestamp())


class FakeMT5:
    TIMEFRAME_M15 = 15
    COPY_TICKS_INFO = 2

    def __init__(self):
        self.calls = []
        self.deals = [
            Deal(1, T0 + SERVER + 60, 0, 0, 7, 11, 0.10, 4200.0, -0.5, 0, 0, 0, 'XAUUSDm', 'EMA50 BUY'),
            Deal(2, T0 + SERVER + 3600, 1, 1, 7, 11, 0.10, 4210.0, -0.5, -0.2, 100.0, 0, 'XAUUSDm', 'tp'),
            Deal(3, T0 + SERVER + 7200, 1, 0, 0, 12, 0.20, 4215.0, 0, 0, 0, 0, 'XAUUSDm', ''),
            Deal(4, T0 + SERVER + 8000, 0, 1, 0, 12, 0.20, 4220.0, 0, 0, -100.0, 0, 'XAUUSDm', 'sl'),
            Deal(5, T0 + SERVER + 9000, 0, 0, 0, 13, 0.30, 4221.0, 0, 0, 0, 0, 'XAUUSDm', 'still open'),
            Deal(6, T0, 2, 0, 0, 0, 0, 0, 0, 0, 1000.0, 0, '', 'deposit'),
        ]

    def __getattr__(self, name):  # any trading call would land here and fail the test
        raise AssertionError('bridge called forbidden MT5 function ' + name)

    def initialize(self, path=None):
        self.calls.append(('initialize', path)); return True

    def shutdown(self): self.calls.append(('shutdown',))
    def last_error(self): return (1, 'ok')
    def account_info(self): return Info(5058087473, 'MetaQuotes-Demo', 'USD', 0)
    def symbol_info(self, symbol): return Sym(0.01)
    def symbol_info_tick(self, symbol): return Tick(T0 + SERVER + 30, 4200.0, 4200.2)

    def copy_rates_from_pos(self, symbol, timeframe, start, count):
        self.calls.append(('rates', symbol, timeframe, start, count))
        return [{'time': T0 + 900 * k, 'open': 1.0 + k, 'high': 2.0 + k, 'low': 0.5 + k, 'close': 1.5 + k,
                 'tick_volume': 10, 'spread': 15 + k, 'real_volume': 0} for k in (2, 1, 0)]

    def copy_ticks_range(self, symbol, start, end, flags):
        base = int(start.timestamp())
        return [Tick(base + 3600 * 3 + s, 10.0, 10.0 + 0.1 * (1 + s % 5)) for s in range(100)]

    def history_deals_get(self, start, end): return list(self.deals)


class BridgeTests(unittest.TestCase):
    def test_source_never_trades(self):
        source = (Path(mb.__file__)).read_text(encoding='utf-8')
        code = source.split('"""', 2)[2]
        for forbidden in ('order_send', 'order_check', 'positions_get', 'login(', 'password'):
            self.assertNotIn(forbidden, code)
        used = set(re.findall(r'self\.mt5\.([a-z_]+)\(', code))
        self.assertLessEqual(used, {'initialize', 'shutdown', 'last_error', 'account_info', 'symbol_info',
                                    'symbol_info_tick', 'copy_rates_from_pos', 'copy_ticks_range', 'history_deals_get'})

    def test_requires_explicit_terminal(self):
        with self.assertRaises(mb.BridgeError):
            mb.MT5Bridge(None, module=FakeMT5())
        fake = FakeMT5()
        with mb.MT5Bridge('C:/MT5/terminal64.exe', module=fake):
            pass
        self.assertEqual(fake.calls, [('initialize', 'C:/MT5/terminal64.exe'), ('shutdown',)])

    def test_rates_are_closed_sorted_with_spread_in_price(self):
        fake = FakeMT5()
        with mb.MT5Bridge('x', module=fake) as bridge:
            rows = bridge.rates('XAUUSD', 'M15', 3)
        self.assertEqual(fake.calls[1], ('rates', 'XAUUSD', 15, 1, 3))
        self.assertEqual([r['time'] for r in rows], [T0, T0 + 900, T0 + 1800])
        self.assertAlmostEqual(rows[0]['spread'], 0.15)
        candles = mb.to_atlas_candles(rows, pip_size=0.01, offset_hours=2)
        self.assertEqual(candles[0].timestamp, T0 - 7200)
        self.assertAlmostEqual(candles[0].spread_pips, 15)
        with tempfile.TemporaryDirectory() as d:
            mb.write_bars_csv(rows, Path(d) / 'b.csv')
            text = (Path(d) / 'b.csv').read_text(encoding='utf-8')
        self.assertTrue(text.startswith('time_server,open,high,low,close,spread_usd\n2026.12.01 10:00,1.0,2.0,0.5,1.5,0.15'))

    def test_round_trips_skip_open_positions_and_balance_rows(self):
        trades = mb.round_trips(FakeMT5().deals)
        self.assertEqual([t['position_id'] for t in trades], [11, 12])
        win, loss = trades
        self.assertEqual((win['side'], win['volume'], win['entry_price'], win['exit_price']), ('BUY', 0.1, 4200.0, 4210.0))
        self.assertEqual((win['fees'], win['swap'], win['net_profit']), (1.0, -0.2, 98.8))
        self.assertEqual((loss['side'], loss['net_profit']), ('SELL', -100.0))
        self.assertEqual([t['position_id'] for t in mb.round_trips(FakeMT5().deals, magic=7)], [11])
        self.assertEqual(mb.round_trips(FakeMT5().deals, symbol='EURUSD'), [])

    def test_instrument_matching_handles_broker_suffixes(self):
        self.assertTrue(mb.same_instrument('XAU/USD', 'XAUUSDm'))
        self.assertTrue(mb.same_instrument('XAUUSD', 'XAUUSD.r'))
        self.assertFalse(mb.same_instrument('XAUUSD', 'XAUUSDTHB_LONGNAME'))
        self.assertFalse(mb.same_instrument('EURUSD', 'XAUUSD'))

    def test_server_offset_needs_a_fresh_tick(self):
        with mb.MT5Bridge('x', module=FakeMT5()) as bridge:
            self.assertEqual(bridge.server_offset_hours('XAUUSD', now=T0), 2)
            self.assertIsNone(bridge.server_offset_hours('XAUUSD', now=T0 - 5000))

    def test_spread_profile_and_floor_round_trip(self):
        with mb.MT5Bridge('x', module=FakeMT5()) as bridge:
            profile = bridge.spread_profile('XAUUSD', days=2, end=T0)
        hour = next(r for r in profile if r['ticks'])
        self.assertEqual(hour['ticks'], 200)
        self.assertAlmostEqual(hour['mean_usd'], 0.3)
        self.assertEqual((hour['median_usd'], hour['p95_usd'], hour['max_usd']), (0.3, 0.5, 0.5))
        with tempfile.TemporaryDirectory() as d:
            mb.write_spread_csv(profile, Path(d) / 's.csv')
            floor = mb.load_spread_floor(Path(d) / 's.csv')
        self.assertEqual(floor, {hour['server_hour']: 0.5})

    def test_journal_import_matches_opportunities_once(self):
        trades = mb.round_trips(FakeMT5().deals)
        opportunities = [
            {'id': 'gold-buy', 'symbol': 'XAUUSD', 'side': 'BUY', 'created_at': T0 - 600},
            {'id': 'gold-buy-dup', 'symbol': 'XAUUSD', 'side': 'BUY', 'created_at': T0 - 300},
            {'id': 'gold-sell', 'symbol': 'XAUUSD', 'side': 'SELL', 'created_at': T0 + 3600},
            {'id': 'too-late', 'symbol': 'XAUUSD', 'side': 'SELL', 'created_at': T0 + 9000},
            {'id': 'fx', 'symbol': 'EURUSD', 'side': 'BUY', 'created_at': T0 - 600},
        ]
        payloads = mb.journal_payloads(trades, opportunities, offset_hours=2, login=1)
        self.assertEqual([(p['opportunity_id'], p['outcome']) for p in payloads], [('gold-buy', 'WIN'), ('gold-sell', 'LOSS')])
        self.assertEqual(payloads[0]['opened_at'], T0 + 60)
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / 'w.sqlite3')
            OpportunityJournal(store)
            TradeJournal(store)
            with store.connect() as db:
                for o in opportunities:
                    db.execute('INSERT INTO opportunity_observations(id,created_at,status,payload) VALUES(?,?,?,?)',
                               (o['id'], o['created_at'], 'OPEN', json.dumps(o)))
            self.assertEqual(len(mb.saved_opportunities(Path(d) / 'w.sqlite3')), 5)
            mb.import_into_journal(Path(d) / 'w.sqlite3', payloads)
            record = TradeJournal(Store(Path(d) / 'w.sqlite3')).get('gold-buy')
        self.assertEqual((record['decision'], record['effective_outcome'], record['pnl']), ('TAKEN', 'WIN', 98.8))

    def test_cli_runs_against_the_fake(self):
        with tempfile.TemporaryDirectory() as d:
            out = str(Path(d) / 'bars.csv')
            result = mb.main(['--terminal', 'x', 'candles', 'XAUUSD', '--count', '3', '--out', out], module=FakeMT5())
            self.assertEqual(result['bars'], 3)
            result = mb.main(['--terminal', 'x', 'trades', '--symbol', 'XAUUSD', '--server-offset', '2'], module=FakeMT5())
        self.assertEqual(result['closed_positions'], 2)


if __name__ == '__main__':
    unittest.main()
