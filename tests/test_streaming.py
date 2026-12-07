"""Offline fixed-origin WebSocket, free-symbol and timestamp boundaries."""
import base64
import hashlib
import json
from pathlib import Path
import struct
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from trading_agent.live_data import ProviderError
from trading_agent.streaming import (TwelveDataStream, _WebSocket, FREE_STREAM_SYMBOLS,
                                     MAX_MESSAGE_BYTES, STREAM_HOST)

KEY = "offline-fixture-key-not-real"
NOW = 1793966400


def frame(payload, opcode=1, final=True):
    data = payload.encode() if isinstance(payload, str) else payload
    first = (128 if final else 0) | opcode
    size = len(data)
    header = bytes((first, size)) if size < 126 else bytes((first, 126)) + struct.pack("!H", size) if size <= 65535 else bytes((first, 127)) + struct.pack("!Q", size)
    return header + data


class Socket:
    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.sent = []
        self.closed = False

    def recv(self, count):
        if not self.chunks:
            raise TimeoutError()
        result = self.chunks.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, value):
        pass

    def shutdown(self, *args):
        pass

    def close(self):
        self.closed = True


def bare_socket(chunks=()):
    result = _WebSocket.__new__(_WebSocket)
    result._socket = Socket(chunks)
    result._buffer = bytearray()
    result._fragment = bytearray()
    result._fragmenting = False
    result._send_lock = threading.Lock()
    return result


class ProtocolTests(unittest.TestCase):
    def test_header_injection_is_rejected_before_network(self):
        with patch("trading_agent.streaming.socket.create_connection") as connect:
            for key in ("fixture\r\nHeader: injected", "demo", "has spaces"):
                with self.assertRaises(ValueError):
                    _WebSocket(key)
            connect.assert_not_called()

    def test_handshake_uses_fixed_tls_host_header_key_and_accept_validation(self):
        nonce = base64.b64encode(b"a" * 16).decode()
        accept = base64.b64encode(hashlib.sha1((nonce + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        response = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                    "Connection: keep-alive, Upgrade\r\nSec-WebSocket-Accept: " + accept + "\r\n\r\n").encode()
        connection = Socket([response + frame('{"event":"heartbeat"}')])
        class Context:
            def wrap_socket(self, sock, server_hostname):
                self.hostname = server_hostname
                return sock
        context = Context()
        with patch("trading_agent.streaming.socket.create_connection", return_value=connection) as connect, patch("trading_agent.streaming.ssl.create_default_context", return_value=context), patch("trading_agent.streaming.os.urandom", return_value=b"a" * 16):
            client = _WebSocket(KEY)
        connect.assert_called_once_with((STREAM_HOST, 443), timeout=10)
        self.assertEqual(context.hostname, STREAM_HOST)
        request = connection.sent[0].decode()
        self.assertIn("X-TD-APIKEY: " + KEY, request)
        self.assertNotIn(KEY, request.split("\r\n")[0])
        self.assertNotIn("apikey=", request)
        self.assertEqual(client.recv(), '{"event":"heartbeat"}')
        client.close()
        self.assertTrue(connection.closed)

    def test_partial_frames_survive_timeout(self):
        data = frame("partial retained")
        client = bare_socket([data[:3], TimeoutError(), data[3:]])
        with self.assertRaises(TimeoutError):
            client.recv()
        self.assertEqual(client.recv(), "partial retained")

    def test_fragmented_text_and_ping_are_supported(self):
        client = bare_socket([frame("first ", final=False) + frame(b"ping", opcode=9) + frame("second", opcode=0)])
        self.assertEqual(client.recv(), "first second")
        self.assertEqual(client._socket.sent[0][0], 0x8a)
        self.assertTrue(client._socket.sent[0][1] & 128)

    def test_outgoing_messages_are_masked(self):
        client = bare_socket()
        client.send_json({"action": "heartbeat"})
        data = client._socket.sent[0]
        self.assertEqual(data[0], 0x81)
        self.assertTrue(data[1] & 0x80)
        mask, payload = data[2:6], data[6:]
        unmasked = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self.assertEqual(json.loads(unmasked), {"action": "heartbeat"})

    def test_invalid_frame_types_masks_and_oversized_lengths_fail(self):
        for bad in (b"\x81\x80", b"\x82\x00", b"\x09\x00", frame("orphan", opcode=0), b"\x81\x7f" + struct.pack("!Q", MAX_MESSAGE_BYTES + 1)):
            with self.subTest(bad=bad[:10]):
                with self.assertRaises(ProviderError):
                    bare_socket([bad]).recv()

    def test_bad_handshake_is_closed_and_does_not_echo_provider_body(self):
        connection = Socket([("HTTP/1.1 403 Denied\r\nX-secret: " + KEY + "\r\n\r\n").encode()])
        class Context:
            def wrap_socket(self, sock, server_hostname):
                return sock
        with patch("trading_agent.streaming.socket.create_connection", return_value=connection), patch("trading_agent.streaming.ssl.create_default_context", return_value=Context()):
            with self.assertRaises(ProviderError) as error:
                _WebSocket(KEY)
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(error.exception.code, "authentication")
        self.assertTrue(connection.closed)


class StreamTests(unittest.TestCase):
    def make(self):
        quotes = []
        return TwelveDataStream(KEY, quotes.append, clock=lambda: NOW), quotes

    def test_price_keeps_provider_time_and_only_published_free_symbol(self):
        client, quotes = self.make()
        client._consume(json.dumps({"event": "price", "symbol": "EUR/USD", "timestamp": NOW - 1, "price": 1.12}))
        self.assertEqual(FREE_STREAM_SYMBOLS, ("EURUSD", "XAUUSD", "BTCUSD"))
        self.assertEqual(quotes[0]["timestamp"], NOW - 1)
        self.assertEqual(quotes[0]["received_at"], NOW)
        self.assertEqual(quotes[0]["timestamp_kind"], "provider_tick")
        self.assertIsNone(quotes[0]["bid"])
        self.assertNotIn("volume", quotes[0])
        self.assertNotIn(KEY, json.dumps(client.snapshot()))

    def test_invalid_prices_future_time_wrong_symbol_and_crossed_quotes_fail(self):
        for changes in ({"price": "nan"}, {"price": True}, {"timestamp": NOW + 6}, {"timestamp": None},
                        {"symbol": "GBP/USD"}, {"bid": 1.2, "ask": 1.1}):
            client, quotes = self.make()
            payload = {"event": "price", "symbol": "EUR/USD", "timestamp": NOW, "price": 1.12, **changes}
            with self.subTest(changes=changes):
                with self.assertRaises(ProviderError):
                    client._consume(json.dumps(payload))
                self.assertEqual(quotes, [])

    def test_old_tick_cannot_replace_new_tick_and_stale_time_is_not_rewritten(self):
        client, quotes = self.make()
        for timestamp in (NOW - 60, NOW - 65, NOW - 60):
            client._consume(json.dumps({"event": "price", "symbol": "EUR/USD", "timestamp": timestamp, "price": 1.12}))
        self.assertEqual(len(quotes), 2)
        self.assertEqual(quotes[0]["timestamp"], NOW - 60)
        self.assertEqual(client.snapshot()["last_tick_at"], NOW - 60)

    def test_subscription_rejection_sanitizes_text_and_is_terminal(self):
        client, quotes = self.make()
        for payload in ({"event": "subscribe-status", "status": "error", "message": KEY},
                        {"event": "error", "message": KEY},
                        {"event": "subscribe-status", "status": "ok", "fails": [{"message": KEY}]},
                        {"event": "subscribe-status", "status": "ok", "success": [{"symbol": "GBP/USD"}]}):
            with self.assertRaises(ProviderError) as error:
                client._consume(json.dumps(payload))
            self.assertEqual(error.exception.code, "entitlement")
            self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(quotes, [])

    def test_thread_subscribes_only_eurusd_delivers_tick_and_stops(self):
        streaming = threading.Event()
        class Connection:
            def __init__(self):
                self.sent = []
                self.closed = threading.Event()
                self.messages = [json.dumps({"event": "subscribe-status", "status": "ok", "success": [{"symbol": "EUR/USD"}]}),
                                 json.dumps({"event": "price", "symbol": "EUR/USD", "timestamp": NOW, "price": 1.12})]
            def send_json(self, payload):
                self.sent.append(payload)
            def recv(self, timeout=1):
                if self.messages:
                    return self.messages.pop(0)
                self.closed.wait(.01)
                raise TimeoutError()
            def close(self):
                self.closed.set()
        connection = Connection()
        quotes = []
        client = TwelveDataStream(KEY, quotes.append, on_status=lambda state: streaming.set() if state["status"] == "streaming" else None,
                                  clock=lambda: NOW, connector=lambda key: connection)
        self.assertEqual(connection.sent, [])
        client.start()
        client.start()
        self.assertTrue(streaming.wait(2))
        client.stop()
        self.assertEqual(connection.sent, [{"action": "subscribe", "params": {"symbols": "EUR/USD"}}])
        self.assertEqual(len(quotes), 1)
        self.assertFalse(client._thread.is_alive())
        self.assertTrue(connection.closed.is_set())
        self.assertEqual(client.snapshot()["status"], "stopped")

    def test_silent_connection_reconnects_even_if_heartbeat_send_succeeds(self):
        counter = [0.0]
        retrying = threading.Event()
        states = []
        class SilentConnection:
            def __init__(self):
                self.sent = []
                self.closed = False
            def send_json(self, payload):
                self.sent.append(payload)
            def recv(self, timeout=1):
                counter[0] += 15
                raise TimeoutError()
            def close(self):
                self.closed = True
        connection = SilentConnection()
        def status(state):
            states.append(state)
            if state["status"] == "retrying":
                retrying.set()
        client = TwelveDataStream(KEY, lambda quote: None, on_status=status, clock=lambda: NOW,
                                  connector=lambda key: connection, monotonic=lambda: counter[0])
        client.start()
        self.assertTrue(retrying.wait(2))
        client.stop()
        self.assertTrue(connection.closed)
        self.assertTrue(any(item == {"action": "heartbeat"} for item in connection.sent))
        self.assertTrue(any("stopped responding" in item["last_error"] for item in states))
        self.assertFalse(client._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
