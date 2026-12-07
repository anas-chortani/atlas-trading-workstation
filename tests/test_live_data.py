"""Offline provider, credential and account-budget boundaries; no paid requests."""
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.live_data import (TwelveDataClient, RequestBudget, SecretStore,
                                     ProviderError, RateLimitError, validate_api_key, MAX_RESPONSE_BYTES)

NOW = int(datetime(2026, 11, 5, 12, 7, tzinfo=timezone.utc).timestamp())
KEY = "offline-fixture-key-not-a-real-secret"


class Response(BytesIO):
    status = 200


class Transport:
    def __init__(self, payload=None, raw=None):
        self.raw = raw if raw is not None else json.dumps(payload).encode()
        self.requests = []
        self.response = None

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        self.response = Response(self.raw)
        return self.response


def history(length=202, interval_seconds=900, interval="15min"):
    current_open = NOW // interval_seconds * interval_seconds
    rows = []
    for i in range(length):
        timestamp = current_open - (length - 1 - i) * interval_seconds
        rows.append({"datetime": datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                     "open": "1.10000", "high": "1.10100", "low": "1.09900", "close": "1.10050"})
    return {"status": "ok", "meta": {"symbol": "EUR/USD", "interval": interval, "exchange_timezone": "America/New_York"}, "values": rows}


class ProviderTests(unittest.TestCase):
    def client(self, payload=None, raw=None):
        transport = Transport(payload, raw)
        return TwelveDataClient(KEY, transport=transport, clock=lambda: NOW), transport

    def test_history_is_utc_closed_and_aggregate_not_bid(self):
        client, transport = self.client(history())
        result = client.fetch_history("EURUSD", count=201)
        self.assertEqual(len(result["candles"]), 201)
        self.assertLessEqual(result["candles"][-1].timestamp + 900, NOW)
        self.assertEqual(result["meta"]["discarded_incomplete_bars"], 1)
        self.assertEqual(result["meta"]["price_basis"], "provider aggregate")
        self.assertTrue(result["meta"]["spread_is_modelled"])
        request, timeout = transport.requests[0]
        parsed = urlsplit(request.full_url)
        query = parse_qs(parsed.query)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.netloc, "api.twelvedata.com")
        self.assertEqual(parsed.path, "/time_series")
        self.assertEqual(query["timezone"], ["UTC"])
        self.assertEqual(query["order"], ["asc"])
        self.assertEqual(query["symbol"], ["EUR/USD"])
        self.assertEqual(query["outputsize"], ["202"])
        self.assertEqual(timeout, 10)
        self.assertTrue(transport.response.closed)
        self.assertNotIn(KEY, json.dumps(result["meta"]))

    def test_forming_bar_is_not_a_completed_signal_input(self):
        payload = history(201)
        client, _ = self.client(payload)
        with self.assertRaisesRegex(ProviderError, "201 completed"):
            client.fetch_history("EURUSD")

    def test_all_supported_timeframes_request_the_actual_interval(self):
        for timeframe, seconds, interval in (("M1", 60, "1min"), ("M5", 300, "5min"),
                ("M15", 900, "15min"), ("M30", 1800, "30min"), ("H1", 3600, "1h"),
                ("H4", 14400, "4h"), ("D1", 86400, "1day")):
            with self.subTest(timeframe=timeframe):
                client, transport = self.client(history(interval_seconds=seconds, interval=interval))
                result = client.fetch_history("EURUSD", timeframe=timeframe)
                self.assertEqual(len(result["candles"]), 201)
                self.assertLessEqual(result["candles"][-1].timestamp + seconds, NOW)
                self.assertEqual(result["meta"]["last_bar_close"], result["candles"][-1].timestamp + seconds)
                self.assertEqual(result["meta"]["timeframe"], timeframe)
                self.assertEqual(result["meta"]["volume_kind"], "unavailable")
                self.assertIsNone(result["candles"][-1].volume)
                self.assertEqual(parse_qs(urlsplit(transport.requests[0][0].full_url).query)["interval"], [interval])

    def test_unsupported_timeframe_is_rejected_without_request(self):
        client, transport = self.client(history())
        for timeframe in ("S1", "M3", None, True, 60):
            with self.subTest(timeframe=timeframe):
                with self.assertRaises(ValueError):
                    client.fetch_history("EURUSD", timeframe=timeframe)
        self.assertEqual(transport.requests, [])

    def test_duplicate_or_descending_history_is_rejected_not_repaired(self):
        for corrupt in ("duplicate", "reverse"):
            payload = history()
            if corrupt == "duplicate":
                payload["values"][10] = payload["values"][9].copy()
            else:
                payload["values"].reverse()
            with self.subTest(corrupt=corrupt):
                client, _ = self.client(payload)
                with self.assertRaisesRegex(ProviderError, "chronological"):
                    client.fetch_history("EURUSD")

    def test_bad_ohlc_and_nonfinite_values_are_rejected(self):
        for value in ("nan", "inf", "0", "-1", True, None):
            payload = history()
            payload["values"][5]["close"] = value
            with self.subTest(value=value):
                client, _ = self.client(payload)
                with self.assertRaises(ProviderError):
                    client.fetch_history("EURUSD")
        payload = history()
        payload["values"][3]["high"] = "1.0"
        with self.assertRaises(ProviderError):
            self.client(payload)[0].fetch_history("EURUSD")

    def test_missing_wrong_instrument_and_timeframe_are_rejected(self):
        for meta in ({}, {"symbol": "AAPL", "interval": "15min"},
                     {"symbol": "GBP/USD", "interval": "15min"}, {"symbol": "EUR/USD", "interval": "1h"}):
            payload = history()
            payload["meta"] = meta
            with self.subTest(meta=meta):
                with self.assertRaises(ProviderError):
                    self.client(payload)[0].fetch_history("EURUSD")

    def test_timestamp_offset_grid_and_missing_are_rejected(self):
        for stamp in (None, "not-a-date", "2026-11-04T11:01:00Z", "2026-11-04T11:00:00+02:00"):
            payload = history()
            payload["values"][4]["datetime"] = stamp
            with self.subTest(stamp=stamp):
                with self.assertRaises(ProviderError):
                    self.client(payload)[0].fetch_history("EURUSD")

    def test_unknown_symbol_and_bad_count_fail_before_network(self):
        client, transport = self.client(history())
        for symbol, count in (("not-a-symbol", 500), ("EURUSD", True), ("EURUSD", 200), ("EURUSD", 5001)):
            with self.subTest(symbol=symbol, count=count):
                with self.assertRaises(ValueError):
                    client.fetch_history(symbol, count)
        self.assertEqual(transport.requests, [])

    def test_quote_uses_last_minute_time_not_daily_open_or_received_time(self):
        payload = {"symbol": "EUR/USD", "close": "1.10456", "timestamp": NOW - 30000,
                   "last_quote_at": NOW - 67, "is_market_open": True}
        client, transport = self.client(payload)
        quote = client.fetch_quote("EUR/USD")
        self.assertEqual(quote["price"], 1.10456)
        self.assertEqual(quote["timestamp"], NOW - 67)
        self.assertEqual(quote["received_at"], NOW)
        self.assertEqual(quote["timestamp_kind"], "last_minute_candle")
        self.assertTrue(quote["market_open"])
        self.assertIsNone(quote["bid"])
        self.assertIsNone(quote["ask"])
        self.assertEqual(parse_qs(urlsplit(transport.requests[0][0].full_url).query)["interval"], ["1min"])

    def test_quote_fallback_preserves_stale_time_and_market_closed(self):
        client, _ = self.client({"symbol": "EUR/USD", "close": "1.1", "timestamp": NOW - 86400, "is_market_open": False})
        result = client.fetch_quote("EURUSD")
        self.assertEqual(result["timestamp"], NOW - 86400)
        self.assertEqual(result["timestamp_kind"], "interval_open")
        self.assertFalse(result["market_open"])

    def test_bad_quote_timestamps_or_numbers_cannot_be_replaced_with_now(self):
        for changes in ({"last_quote_at": NOW + 600}, {"last_quote_at": None, "timestamp": None},
                        {"close": "NaN"}, {"is_market_open": "true"}, {"symbol": "GBP/USD"}):
            payload = {"symbol": "EUR/USD", "close": "1.1", "last_quote_at": NOW - 60, "is_market_open": True}
            payload.update(changes)
            with self.subTest(changes=changes):
                with self.assertRaises(ProviderError):
                    self.client(payload)[0].fetch_quote("EURUSD")

    def test_error_bodies_are_sanitized_and_quotas_have_backoff(self):
        for code in (400, 401, 403, 404, 500):
            client, _ = self.client({"status": "error", "code": code, "message": "Secret: " + KEY})
            with self.subTest(code=code):
                with self.assertRaises(ProviderError) as error:
                    client.fetch_quote("EURUSD")
                self.assertNotIn(KEY, str(error.exception))
        client, _ = self.client({"status": "error", "code": 429, "message": "daily quota " + KEY})
        with self.assertRaises(RateLimitError) as error:
            client.fetch_quote("EURUSD")
        self.assertEqual(error.exception.retry_after, 900)
        self.assertNotIn(KEY, str(error.exception))

    def test_http_error_never_echoes_credential_url(self):
        def transport(request, timeout):
            raise HTTPError(request.full_url, 429, "Secret: " + KEY, {"Retry-After": "123"}, BytesIO(b'{"message":"quota"}'))
        client = TwelveDataClient(KEY, transport=transport, clock=lambda: NOW)
        with self.assertRaises(RateLimitError) as error:
            client.fetch_quote("EURUSD")
        self.assertEqual(error.exception.retry_after, 123)
        self.assertNotIn(KEY, str(error.exception))

    def test_network_errors_malformed_json_and_large_response_are_bounded(self):
        def transport(request, timeout):
            raise URLError(request.full_url)
        client = TwelveDataClient(KEY, transport=transport, clock=lambda: NOW)
        with self.assertRaises(ProviderError) as error:
            client.fetch_quote("EURUSD")
        self.assertNotIn(KEY, str(error.exception))
        for raw in (b"{not json", b"[]", b"x" * (MAX_RESPONSE_BYTES + 1)):
            with self.subTest(size=len(raw)):
                with self.assertRaises(ProviderError):
                    self.client(raw=raw)[0].fetch_quote("EURUSD")


class BudgetTests(unittest.TestCase):
    def test_minute_reservation_is_shared_and_persistable(self):
        clock = [NOW]
        state = {}
        budget = RequestBudget(state, clock=lambda: clock[0])
        budget.reserve(7)
        restored = RequestBudget(json.loads(json.dumps(state)), clock=lambda: clock[0])
        with self.assertRaises(RateLimitError) as error:
            restored.reserve()
        self.assertEqual(error.exception.code, "minute_budget")
        self.assertEqual(state["count"], 7)
        clock[0] = (NOW // 60 + 1) * 60
        restored.reserve()
        self.assertEqual(restored.snapshot()["count"], 8)
        self.assertEqual(restored.snapshot()["countminute"], 1)

    def test_daily_budget_cannot_be_bypassed_by_new_minute_or_restart(self):
        clock = [NOW]
        state = {"day": "2026-11-05", "count": 780, "minute": NOW // 60, "countminute": 0}
        budget = RequestBudget(state, clock=lambda: clock[0])
        with self.assertRaises(RateLimitError) as error:
            budget.reserve()
        self.assertEqual(error.exception.code, "daily_budget")
        clock[0] += 120
        with self.assertRaises(RateLimitError):
            RequestBudget(state, clock=lambda: clock[0]).reserve()
        clock[0] = (NOW // 86400 + 1) * 86400
        budget.reserve()
        self.assertEqual(budget.snapshot()["count"], 1)

    def test_invalid_reservations_or_counters_are_rejected(self):
        budget = RequestBudget(clock=lambda: NOW)
        for value in (True, -1, 0, 1.5, "1"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    budget.reserve(value)
        with self.assertRaises(ValueError):
            RequestBudget({"count": float("nan")}, clock=lambda: NOW)


class SecretTests(unittest.TestCase):
    def test_validation_never_accepts_whitespace_or_demo_as_personal_key(self):
        for invalid in (None, "", "demo", "contains spaces", "newline\nkey", "a" * 201, "é" * 10):
            with self.subTest(length=len(invalid) if isinstance(invalid, str) else None):
                with self.assertRaises(ValueError):
                    validate_api_key(invalid)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI only")
    def test_dpapi_roundtrip_is_encrypted_and_survives_new_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SecretStore(directory)
            self.assertTrue(store.save(KEY))
            self.assertEqual(store.storage_mode, "windows-dpapi")
            self.assertNotIn(KEY.encode(), store.path.read_bytes())
            self.assertEqual(SecretStore(directory).load(), KEY)
            store.clear()
            self.assertIsNone(store.load())
            self.assertFalse(store.path.exists())

    def test_non_windows_fallback_is_session_only_not_plaintext(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SecretStore(directory)
            with patch("trading_agent.live_data.os.name", "posix"):
                self.assertFalse(store.save(KEY))
                self.assertEqual(store.storage_mode, "session-only")
                self.assertEqual(store.load(), KEY)
            self.assertFalse(store.path.exists())
            store.clear()

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI only")
    def test_corrupt_saved_key_is_not_used_as_plaintext(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SecretStore(directory)
            store.path.write_bytes(KEY.encode())
            with self.assertRaises(ProviderError) as error:
                store.load()
            self.assertNotIn(KEY, str(error.exception))
            store.clear()


if __name__ == "__main__":
    unittest.main()
