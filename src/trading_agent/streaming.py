"""Free-tier EUR/USD price streaming, using only Python's standard library.

Primary references checked 2026-11-06:
https://twelvedata.com/docs/websocket/websocket-getting-started
https://twelvedata.com/exchanges/physical_currency
https://support.twelvedata.com/en/articles/5335783-trial

Basic allows one connection and trial symbols. EUR/USD is the published Forex
trial symbol. Atlas deliberately subscribes ONLY to that symbol: this adapter
does not enable paid subscriptions or claim that all Forex streaming is free.
No network connection starts on construction/import. A provider account/key is
still required. Tick prices are aggregate observations, not broker executions.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import socket
import ssl
import struct
import threading
import time

from .live_data import ProviderError, _positive, _timestamp, validate_api_key

FREE_STREAM_SYMBOLS = ("EURUSD", "XAUUSD", "BTCUSD")
STREAM_HOST = "ws.twelvedata.com"
STREAM_PATH = "/v1/quotes/price"
MAX_MESSAGE_BYTES = 262144


class _WebSocket:
    """Bounded RFC6455 text client for the one fixed, TLS-verified origin.

    Credentials travel in the documented X-TD-APIKEY header, never a URL. There
    are no redirects or configurable hosts. Partial frames survive read timeouts.
    """
    def __init__(self, key):
        key = validate_api_key(key)
        self._socket = None
        self._buffer = bytearray()
        self._fragment = bytearray()
        self._fragmenting = False
        self._send_lock = threading.Lock()
        raw_socket = socket.create_connection((STREAM_HOST, 443), timeout=10)
        try:
            self._socket = ssl.create_default_context().wrap_socket(raw_socket, server_hostname=STREAM_HOST)
            nonce = base64.b64encode(os.urandom(16)).decode("ascii")
            request = (f"GET {STREAM_PATH} HTTP/1.1\r\nHost: {STREAM_HOST}\r\n"
                       "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {nonce}\r\nSec-WebSocket-Version: 13\r\n"
                       f"X-TD-APIKEY: {key}\r\nUser-Agent: AtlasForex/0.3\r\n\r\n")
            self._socket.sendall(request.encode("ascii"))
            header = bytearray()
            while b"\r\n\r\n" not in header:
                chunk = self._socket.recv(4096)
                if not chunk or len(header) + len(chunk) > 16384:
                    raise ProviderError("The stream handshake was not usable.", code="stream_protocol")
                header.extend(chunk)
            raw_header, remainder = bytes(header).split(b"\r\n\r\n", 1)
            lines = raw_header.decode("iso-8859-1").split("\r\n")
            parts = lines[0].split(" ", 2)
            status = parts[1] if len(parts) > 1 else ""
            if status in ("401", "403"):
                raise ProviderError("The provider did not authorize the free EUR/USD stream. Check your key and Basic trial access.", code="authentication")
            if status == "429":
                raise ProviderError("The provider's stream connection allowance is currently in use. Close other stream sessions and retry.", code="stream_limit")
            headers = {}
            for line in lines[1:]:
                name, separator, value = line.partition(":")
                if separator:
                    headers[name.strip().lower()] = value.strip()
            expected = base64.b64encode(hashlib.sha1((nonce + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
            if (status != "101" or headers.get("sec-websocket-accept") != expected
                    or headers.get("upgrade", "").lower() != "websocket"
                    or "upgrade" not in {token.strip() for token in headers.get("connection", "").lower().split(",")}
                    or headers.get("sec-websocket-extensions") or headers.get("sec-websocket-protocol")):
                # No provider headers/body are copied to logs or user state.
                raise ProviderError("The provider could not establish a verified price stream.", code="stream_protocol")
            self._buffer.extend(remainder)
        except Exception:
            self.close()
            raw_socket.close()
            raise

    def _send_frame(self, opcode, data=b""):
        if len(data) > MAX_MESSAGE_BYTES:
            raise ProviderError("The stream message was too large.", code="stream_protocol")
        mask = os.urandom(4)
        length = len(data)
        header = bytes([0x80 | opcode, 0x80 | length]) if length < 126 else bytes([0x80 | opcode, 0x80 | 126]) + struct.pack("!H", length) if length <= 65535 else bytes([0x80 | opcode, 0x80 | 127]) + struct.pack("!Q", length)
        masked = bytes(value ^ mask[index % 4] for index, value in enumerate(data))
        with self._send_lock:
            if self._socket is None:
                raise OSError("Stream closed")
            self._socket.sendall(header + mask + masked)

    def send_json(self, payload):
        self._send_frame(1, json.dumps(payload, separators=(",", ":")).encode("utf-8"))

    def _frame(self):
        data = self._buffer
        if len(data) < 2:
            return None
        first, second = data[:2]
        final, opcode = bool(first & 0x80), first & 15
        if first & 0x70 or second & 0x80 or opcode not in (0, 1, 8, 9, 10):
            raise ProviderError("The stream sent an unsupported frame.", code="stream_protocol")
        length, offset = second & 127, 2
        if length == 126:
            if len(data) < 4:
                return None
            length, offset = struct.unpack("!H", data[2:4])[0], 4
        elif length == 127:
            if len(data) < 10:
                return None
            length, offset = struct.unpack("!Q", data[2:10])[0], 10
        if length > MAX_MESSAGE_BYTES or opcode >= 8 and (length > 125 or not final):
            raise ProviderError("The stream frame exceeded its bounds.", code="stream_protocol")
        if len(data) < offset + length:
            return None
        payload = bytes(data[offset:offset + length])
        del data[:offset + length]
        return final, opcode, payload

    def recv(self, timeout=1):
        deadline = time.monotonic() + timeout
        while True:
            frame = self._frame()
            if frame is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                connection = self._socket
                if connection is None:
                    raise OSError("Stream closed")
                connection.settimeout(remaining)
                chunk = connection.recv(65536)
                if not chunk:
                    raise OSError("Stream closed")
                self._buffer.extend(chunk)
                continue
            final, opcode, payload = frame
            if opcode == 8:
                raise OSError("Provider closed stream")
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 1:
                if self._fragmenting:
                    raise ProviderError("The stream sent overlapping messages.", code="stream_protocol")
                if final:
                    return payload.decode("utf-8", errors="strict")
                self._fragment = bytearray(payload)
                self._fragmenting = True
            elif opcode == 0:
                if not self._fragmenting:
                    raise ProviderError("The stream continuation had no message.", code="stream_protocol")
                self._fragment.extend(payload)
                if len(self._fragment) > MAX_MESSAGE_BYTES:
                    raise ProviderError("The stream message exceeded its bounds.", code="stream_protocol")
                if final:
                    result = bytes(self._fragment).decode("utf-8", errors="strict")
                    self._fragment.clear()
                    self._fragmenting = False
                    return result

    def close(self):
        connection, self._socket = self._socket, None
        if connection is not None:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()


class TwelveDataStream:
    """Threaded, free-symbol-only stream with bounded reconnects.

    ``connector(key)`` is injectable for offline tests; its object implements
    send_json(payload), recv(timeout=1), close(). Callbacks receive no key. A
    subscription rejection is terminal until the user explicitly restarts it.
    """
    def __init__(self, api_key, on_quote, on_status=None, *, clock=time.time, connector=None, monotonic=time.monotonic, symbols=None):
        self._key = validate_api_key(api_key)
        self.symbols=tuple(symbols if symbols is not None else ("EURUSD",))
        if (not self.symbols or len(self.symbols)>len(FREE_STREAM_SYMBOLS) or len(set(self.symbols))!=len(self.symbols)
                or any(symbol not in FREE_STREAM_SYMBOLS for symbol in self.symbols)):
            raise ValueError("Only the published EUR/USD, XAU/USD and BTC/USD trial streams are enabled.")
        self._last_tick_by_symbol={}
        self._on_quote = on_quote
        self._on_status = on_status
        self._clock = clock
        self._monotonic = monotonic
        self._connector = connector or _WebSocket
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._thread = None
        self._connection = None
        self._state = {"status": "stopped", "symbols": list(self.symbols),
                       "last_tick_at": None, "last_error": "", "received_ticks": 0,
                       "price_basis": "provider aggregate", "volume_kind": "unavailable", "unavailable_symbols":[]}

    def snapshot(self):
        with self._lock:
            return {**self._state, "symbols": list(self._state["symbols"]),
                    "unavailable_symbols":list(self._state["unavailable_symbols"])}

    def _status(self, status, error=""):
        with self._lock:
            self._state.update(status=status, last_error=error)
        if self._on_status is not None:
            try:
                self._on_status(self.snapshot())
            except Exception:
                pass

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="Atlas-Free-Market-Stream", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            connection = self._connection
            thread = self._thread
        if connection is not None:
            connection.close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._status("stopped")

    def _consume(self, message):
        try:
            payload = json.loads(message)
        except (TypeError, ValueError, UnicodeError):
            raise ProviderError("The stream returned an unreadable event.", code="stream_protocol") from None
        if not isinstance(payload, dict):
            raise ProviderError("The stream returned an unexpected event.", code="stream_protocol")
        event = payload.get("event", "")
        if event == "subscribe-status":
            success = payload.get("success", [])
            accepted={item.get("symbol", "").replace("/","") for item in success if isinstance(item,dict)} if isinstance(success,list) else set()
            accepted=accepted.intersection(self.symbols)
            if not accepted:
                raise ProviderError("The provider did not enable any requested free trial streams. REST updates remain available; no paid subscription was requested.", code="entitlement")
            with self._lock:
                self._state["symbols"]=sorted(accepted)
                self._state["unavailable_symbols"]=[s for s in self.symbols if s not in accepted]
            self._status("subscribed")
            return
        if event == "error" or event == "status" and (payload.get("status") == "error" or payload.get("code") in (401, 403, 429)):
            raise ProviderError("The provider rejected this stream session. Check your free trial access and existing connections.", code="entitlement")
        if event != "price":
            return
        symbol=payload.get("symbol")
        if not isinstance(symbol,str) or symbol.replace("/","") not in self.symbols:
            raise ProviderError("The stream returned an unsubscribed instrument.", code="stream_protocol")
        symbol=symbol.replace("/","")
        now = self._clock()
        raw_timestamp=payload.get("timestamp")
        if isinstance(raw_timestamp,bool):raise ProviderError("The stream returned an invalid timestamp.",code="invalid_data")
        try:raw_timestamp=float(raw_timestamp)
        except (ValueError,TypeError,OverflowError):raise ProviderError("The stream returned an invalid timestamp.",code="invalid_data") from None
        if not math.isfinite(raw_timestamp) or raw_timestamp<=0:raise ProviderError("The stream returned an invalid timestamp.",code="invalid_data")
        milliseconds=raw_timestamp>=1_000_000_000_000
        timestamp=raw_timestamp/1000 if milliseconds else raw_timestamp
        precision=1 if milliseconds or timestamp!=int(timestamp) else 1000
        timestamp=int(timestamp) if timestamp==int(timestamp) else timestamp
        if timestamp > now + 5:
            raise ProviderError("The stream timestamp is ahead of the local clock.", code="invalid_data")
        price = _positive(payload.get("price"), "stream price")
        bid = ask = None
        if payload.get("bid") is not None and payload.get("ask") is not None:
            bid, ask = _positive(payload["bid"], "stream bid"), _positive(payload["ask"], "stream ask")
            if bid > ask:
                raise ProviderError("The stream returned crossed bid/ask prices.", code="invalid_data")
        with self._lock:
            previous = self._last_tick_by_symbol.get(symbol)
        if previous is not None and timestamp < previous:
            return
        quote = {"symbol": symbol, "price": price, "timestamp": timestamp, "received_at": now,
                 "provider": "Twelve Data", "bid": bid, "ask": ask, "market_open": None,
                 "timestamp_kind": "provider_tick", "price_basis": "provider aggregate",
                 "provider_timestamp_ms":int(timestamp*1000),"received_at_ms":int(now*1000),
                 "timestamp_precision_ms":precision,
                 "timing_note":"Provider timestamp precision is reported separately from local millisecond receipt time. No exact end-to-end latency is guaranteed."}
        self._on_quote(quote)
        if self._stop.is_set():
            return
        with self._lock:
            self._state["last_tick_at"] = timestamp
            self._last_tick_by_symbol[symbol]=timestamp
            self._state["received_ticks"] += 1
        if self.snapshot()["status"] != "streaming":
            self._status("streaming")

    def _run(self):
        backoff = 5
        while not self._stop.is_set():
            connection = None
            try:
                self._status("connecting")
                connection = self._connector(self._key)
                with self._lock:
                    self._connection = connection
                if self._stop.is_set():
                    break
                connection.send_json({"action": "subscribe", "params": {"symbols": ",".join(s[:3]+"/"+s[3:] for s in self.symbols)}})
                heartbeat = self._monotonic()
                last_message = heartbeat
                while not self._stop.is_set():
                    elapsed = self._monotonic()
                    if elapsed - last_message >= 60:
                        raise ProviderError("The price stream stopped responding. Atlas will reconnect before treating another interval as continuously observed.", code="stream_liveness")
                    if elapsed - heartbeat >= 10:
                        connection.send_json({"action": "heartbeat"})
                        heartbeat = elapsed
                    try:
                        message = connection.recv(timeout=1)
                    except TimeoutError:
                        continue
                    last_message = self._monotonic()
                    self._consume(message)
                    if self.snapshot()["status"] == "streaming":
                        backoff = 5
            except ProviderError as exc:
                if not self._stop.is_set():
                    self._status("error" if exc.code in ("authentication", "entitlement", "stream_limit") else "retrying", str(exc))
                if exc.code in ("authentication", "entitlement", "stream_limit"):
                    break
            except Exception:
                if not self._stop.is_set():
                    self._status("retrying", "The free EUR/USD stream was interrupted. Atlas will reconnect; stale prices remain marked as stale.")
            finally:
                if connection is not None:
                    connection.close()
                with self._lock:
                    self._connection = None
            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(60, backoff * 2)
        if self._stop.is_set():
            self._status("stopped")
