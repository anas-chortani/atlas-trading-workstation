"""Persistent forward observations of every emitted setup, never broker fills.

Levels are frozen when the opportunity is first eligible. Completed post-entry
OHLC verifies barrier touches; both-barrier candles and missing observations are
kept uncertain instead of choosing an optimistic order. Sampled quotes alone
are provisional evidence because they can miss an earlier stop/target touch.
"""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
import time
import uuid


TERMINAL = {"SUCCESS", "FAILURE", "AMBIGUOUS", "EXPIRED"}
NOTE = "Hypothetical provider-price observation; no trade was executed and no profit is verified."


def _number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


class OpportunityJournal:
    def __init__(self, store):
        self.store = store
        self._analytics_cache = None
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS opportunity_observations (
                    id TEXT PRIMARY KEY, created_at INTEGER NOT NULL,
                    status TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS opportunity_status ON opportunity_observations(status);
                CREATE TABLE IF NOT EXISTS opportunity_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS opportunity_notification_reads (
                    notification_id INTEGER PRIMARY KEY, read_at REAL NOT NULL
                );
            """)
            # Stable per-workspace identity lets browser delivery cursors
            # recover safely after switching/restoring a different database.
            db.execute("INSERT OR IGNORE INTO workspace(key,value) VALUES('notification_stream_id',?)",
                       (json.dumps(uuid.uuid4().hex),))
            self.notification_stream_id=json.loads(db.execute(
                "SELECT value FROM workspace WHERE key='notification_stream_id'").fetchone()[0])

    @staticmethod
    def _event(db, record, kind, timestamp):
        text = (f"{record['symbol']} {record['timeframe']}: {record['side']} opportunity. "
                f"Entry {record['entry']:g}, SL {record['stop_loss']:g}, TP {record['take_profit']:g}.") if kind == "opportunity" else (
                    f"{record['symbol']} {record['timeframe']}: {record['status'].lower()}. {record['outcome_note']}")
        event = {"kind": kind, "opportunity_id": record["id"], "symbol": record["symbol"],
                 "timeframe": record["timeframe"], "side": record["side"], "status": record["status"],
                 "message": text, "created_at": int(timestamp)}
        db.execute("INSERT INTO opportunity_notifications(created_at,payload) VALUES(?,?)",
                   (int(timestamp), json.dumps(event, allow_nan=False)))

    def capture(self, analysis, context, now=None):
        now = time.time() if now is None else now
        added = []
        with self.store.connect() as db:
            for symbol, item in analysis.get("opportunities", {}).items():
                pair = context.get(symbol, {})
                quote = pair.get("quote") or {}
                if item.get("action") not in ("BUY", "SELL") or item.get("hypothetical", True) or pair.get("source") != "live":
                    continue
                if item.get("blockers") or pair.get("blockers") or pair.get("halted") or pair.get("feed_error") or pair.get("market_open") is False:
                    continue
                expiry=item.get("expires_at")
                if expiry is not None and (not _number(expiry) or now>=expiry):continue
                price, timestamp = quote.get("price"), quote.get("timestamp")
                max_age=pair.get("max_quote_age_seconds",360)
                if not _number(max_age) or not 1<=max_age<=3600:max_age=360
                if not _number(price) or price <= 0 or not _number(timestamp) or not 0 <= now-timestamp <= max_age:
                    continue
                low, high = (item.get("entry") or {}).get("low"), (item.get("entry") or {}).get("high")
                stop, target = item.get("stop_loss"), item.get("take_profit")
                if not all(_number(x) and x > 0 for x in (low, high, stop, target)) or not low <= price <= high:
                    continue
                side = item["action"]
                if not (stop < price < target if side == "BUY" else target < price < stop):
                    continue
                tf = item.get("timeframe") or pair.get("timeframe") or analysis.get("timeframe") or "M15"
                from .timeframes import timeframe_seconds
                try:seconds = timeframe_seconds(tf)
                except ValueError:continue
                signal = item.get("last_bar_close")
                if not _number(signal) or signal!=int(signal) or signal>now or signal<=0:
                    continue
                key = f"atlas-observation-v1:{symbol}:{tf}:{signal}:{item.get('strategy')}:{side}"
                identifier = hashlib.sha256(key.encode()).hexdigest()[:28]
                hold = deepcopy(item.get("holding_time") or {})
                horizon = max(seconds, int(hold.get("max_minutes") or 240) * 60)
                record = {"id": identifier, "symbol": symbol, "timeframe": tf, "side": side,
                          "strategy": item.get("strategy_label") or item.get("strategy"),
                          "signal_at": int(signal), "created_at": int(now), "issued_at": float(now),
                          "entry": price, "entry_zone": deepcopy(item["entry"]), "stop_loss": stop,
                          "take_profit": target, "quality_score": item.get("quality_score"),
                          "holding_time": hold, "review_at": int(now + horizon), "status": "OPEN",
                          "last_bar_close": int(now // seconds) * seconds, "last_quote_timestamp": timestamp,
                          "quote_touch": None, "coverage_gap": False, "note": NOTE,
                          "outcome_note": "Waiting for completed-candle verification of SL or TP.",
                          "source": "Twelve Data aggregate Forex", "indicator_analysis": deepcopy(item.get("indicator_analysis")),
                          "regime_at_issue": deepcopy(item.get('regime_context'))}
                if item.get("cot"):
                    record["cot_at_issue"] = {key: value for key, value in item["cot"].items() if key != "history"}
                cursor = db.execute("INSERT OR IGNORE INTO opportunity_observations(id,created_at,status,payload) VALUES(?,?,?,?)",
                                    (identifier, int(now), "OPEN", json.dumps(record, allow_nan=False)))
                if cursor.rowcount:
                    self._event(db, record, "opportunity", now)
                    added.append(identifier)
        return added

    @staticmethod
    def _touch(record, low, high):
        if record["side"] == "BUY":
            return low <= record["stop_loss"], high >= record["take_profit"]
        return high >= record["stop_loss"], low <= record["take_profit"]

    def update(self, histories, quotes, now=None):
        """``histories`` maps timeframe -> symbol -> completed or forming bars.

        Only bars whose entire interval is complete are considered. The first
        partial bar needs a post-issuance quote to prove its single touch happened
        after issuance. No hindsight entry at the earlier signal close is used.
        """
        from .timeframes import timeframe_seconds
        now = time.time() if now is None else now
        resolved = []
        with self.store.connect() as db:
            rows = db.execute("SELECT payload FROM opportunity_observations WHERE status='OPEN'").fetchall()
            for row in rows:
                record = json.loads(row[0])
                before = json.dumps(record, sort_keys=True)
                seconds = timeframe_seconds(record["timeframe"])
                quote = quotes.get(record["symbol"]) or {}
                qt, qp = quote.get("timestamp"), quote.get("price")
                if (_number(qt) and _number(qp) and qp > 0 and record["issued_at"] <= qt <= min(now+5, record["review_at"])
                        and -5 <= now-qt <= 360 and qt > record.get("last_quote_timestamp", 0)):
                    stop, target = self._touch(record, qp, qp)
                    if (stop or target) and record.get("quote_touch") is None:
                        record["quote_touch"] = {"kind": "FAILURE" if stop else "SUCCESS", "timestamp": qt,
                                                 "price": qp}
                        record["outcome_note"] = "A sampled quote reached a level; completed candles must verify that the other level was not reached first."
                    record["last_quote_timestamp"] = qt
                bars = (histories.get(record["timeframe"], {}) or {}).get(record["symbol"], [])
                for bar in bars:
                    close_at = bar.timestamp + seconds
                    if close_at > now or close_at <= record["last_bar_close"] or bar.timestamp >= record["review_at"]:
                        continue
                    if close_at <= record["issued_at"]:
                        continue
                    if bar.timestamp > record["last_bar_close"]:
                        record["coverage_gap"] = True
                    # A candle extending beyond the deadline cannot establish
                    # whether its extreme occurred inside the review window.
                    if close_at > record["review_at"]:
                        break
                    stop, target = self._touch(record, bar.low, bar.high)
                    record["last_bar_close"] = close_at
                    if not (stop or target):
                        continue
                    touch = record.get("quote_touch") or {}
                    first_partial = bar.timestamp < record["issued_at"]
                    proven_after = (touch.get("kind") == ("FAILURE" if stop else "SUCCESS")
                                    and record["issued_at"] <= touch.get("timestamp", 0) < close_at)
                    if stop and target:
                        status, note = "AMBIGUOUS", "Both SL and TP were inside the same candle; their order is unknown."
                    elif record["coverage_gap"]:
                        status, note = "AMBIGUOUS", "History has a gap before this touch; the first level reached cannot be verified."
                    elif first_partial and not proven_after:
                        status, note = "AMBIGUOUS", "The entry candle touched a level, but OHLC cannot show whether it happened before or after the opportunity was issued."
                    else:
                        status = "FAILURE" if stop else "SUCCESS"
                        note = "SL reached before any observed TP in complete, consecutive candles." if stop else "TP reached before any observed SL in complete, consecutive candles."
                    record.update(status=status, resolved_at=int(close_at), outcome_note=note)
                    break
                if record["status"] == "OPEN" and now >= record["review_at"]:
                    record.update(status="EXPIRED", resolved_at=record["review_at"],
                                  outcome_note="The review window ended without a verified first SL/TP touch. Missing or partial data remains unresolved.")
                if json.dumps(record, sort_keys=True) != before:
                    db.execute("UPDATE opportunity_observations SET status=?,payload=? WHERE id=?",
                               (record["status"], json.dumps(record, allow_nan=False), record["id"]))
                    if record["status"] in TERMINAL:
                        self._event(db, record, "outcome", now)
                        resolved.append(record["id"])
        return resolved

    @staticmethod
    def _notification_integer(value, name, *, zero=False):
        if type(value) is not int or value < (0 if zero else 1) or value > 9_223_372_036_854_775_807:
            raise ValueError(f'{name} must be a {"nonnegative" if zero else "positive"} integer notification ID.')
        return value

    @staticmethod
    def _notification_summary(db):
        total,read,last=db.execute('''SELECT COUNT(n.id), COUNT(r.notification_id), COALESCE(MAX(n.id),0)
            FROM opportunity_notifications n LEFT JOIN opportunity_notification_reads r ON r.notification_id=n.id''').fetchone()
        return {'total':total,'unread':total-read,'last_id':last}

    def notification_summary(self):
        """Cheap durable inbox counts; delivery is separate from reading."""
        with self.store.connect() as db:
            result=self._notification_summary(db)
        return {**result,'stream_id':self.notification_stream_id}

    def notifications(self, after_id=0, limit=100, *, unread_only=False):
        """Page every saved notification in ascending ID order, without gaps.

        A browser remembers its delivery cursor independently of explicit read
        acknowledgements. Reloading, falling behind 200 events, or closing the
        browser must not delete opportunities from the inbox. This endpoint
        performs no scan, network request, capture or automatic acknowledgement.
        """
        after_id=self._notification_integer(after_id,'after_id',zero=True)
        if type(limit) is not int or not 1<=limit<=200:
            raise ValueError('Notification page limit must be an integer from 1 to 200.')
        if not isinstance(unread_only,bool):
            raise ValueError('unread_only must be on or off.')
        with self.store.connect() as db:
            db.execute('BEGIN')
            summary=self._notification_summary(db)
            cursor_reset=after_id>summary['last_id']
            effective_after=0 if cursor_reset else after_id
            unread_clause=' AND r.notification_id IS NULL' if unread_only else ''
            rows=db.execute('''SELECT n.id,n.payload,r.read_at
                FROM opportunity_notifications n LEFT JOIN opportunity_notification_reads r ON r.notification_id=n.id
                WHERE n.id>?'''+unread_clause+' ORDER BY n.id ASC LIMIT ?',
                (effective_after,limit+1)).fetchall()
        items=[{**json.loads(payload),'id':identifier,'read':read_at is not None,'read_at':read_at}
               for identifier,payload,read_at in rows[:limit]]
        return {'items':items,'next_after_id':items[-1]['id'] if items else effective_after,
                'has_more':len(rows)>limit,'cursor_reset':cursor_reset,
                'stream_id':self.notification_stream_id,'summary':summary,
                'note':'Saved opportunity and observation notifications. Read status is shared in this local workspace; browser delivery cursors remain separate.'}

    def mark_notifications_read(self, payload, *, now=None):
        """Explicit, idempotent inbox read acknowledgement; never delivery state."""
        if not isinstance(payload,dict) or set(payload) not in ({'ids'},{'through_id'}):
            raise ValueError('Choose notification ids or a through_id, with no extra fields.')
        current=time.time() if now is None else now
        if not _number(current) or current<=0:
            raise ValueError('Read time must be a finite positive Unix timestamp.')
        if 'ids' in payload:
            ids=payload['ids']
            if not isinstance(ids,list) or not 1<=len(ids)<=200:
                raise ValueError('Choose 1 to 200 notification IDs.')
            ids=sorted({self._notification_integer(value,'ids') for value in ids})
        else:
            through=self._notification_integer(payload['through_id'],'through_id',zero=True)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if 'ids' in payload:
                placeholders=','.join('?' for _ in ids)
                existing={row[0] for row in db.execute('SELECT id FROM opportunity_notifications WHERE id IN ('+placeholders+')',ids)}
                if existing!=set(ids):
                    raise ValueError('One or more notification IDs were not found.')
                marked=0
                for identifier in ids:
                    marked+=db.execute('INSERT OR IGNORE INTO opportunity_notification_reads(notification_id,read_at) VALUES(?,?)',
                                       (identifier,current)).rowcount
            else:
                marked=db.execute('''INSERT OR IGNORE INTO opportunity_notification_reads(notification_id,read_at)
                    SELECT id,? FROM opportunity_notifications WHERE id<=?''',(current,through)).rowcount
            summary=self._notification_summary(db)
        return {'marked_read':marked,'stream_id':self.notification_stream_id,'summary':summary}

    def notification_inbox(self, before_id=None, limit=50):
        """Newest-first inbox page; read acknowledgement remains explicit."""
        if before_id is not None:self._notification_integer(before_id,'before_id')
        if type(limit) is not int or not 1<=limit<=200:
            raise ValueError('Notification page limit must be an integer from 1 to 200.')
        with self.store.connect() as db:
            db.execute('BEGIN')
            summary=self._notification_summary(db)
            where=' WHERE n.id<?' if before_id is not None else ''
            parameters=(before_id,limit+1) if before_id is not None else (limit+1,)
            rows=db.execute('''SELECT n.id,n.payload,r.read_at FROM opportunity_notifications n
                LEFT JOIN opportunity_notification_reads r ON r.notification_id=n.id'''+where+
                ' ORDER BY n.id DESC LIMIT ?',parameters).fetchall()
        items=[{**json.loads(payload),'id':identifier,'read':read_at is not None,'read_at':read_at}
               for identifier,payload,read_at in rows[:limit]]
        return {'items':items,'next_before_id':items[-1]['id'] if items else None,'has_more':len(rows)>limit,
                'stream_id':self.notification_stream_id,'summary':summary,
                'note':'Saved notifications, newest first. Browser/Atlas must remain running for desktop delivery; older alerts remain available here.'}

    def analytics(self):
        """All saved observations, cached independently of the legacy summary."""
        from .analytics import opportunity_statistics
        with self.store.connect() as db:
            # One read transaction binds the revision and row snapshot. New or
            # terminal observations always append an outcome notification.
            db.execute('BEGIN')
            revision = (db.execute('SELECT COUNT(*) FROM opportunity_observations').fetchone()[0],
                        db.execute('SELECT COALESCE(MAX(id),0) FROM opportunity_notifications').fetchone()[0])
            if self._analytics_cache is not None and self._analytics_cache[0] == revision:
                return deepcopy(self._analytics_cache[1])
            records = [json.loads(row[0]) for row in db.execute('SELECT payload FROM opportunity_observations ORDER BY created_at,id')]
        result = opportunity_statistics(records)
        self._analytics_cache = (revision, deepcopy(result))
        return result

    def snapshot(self, limit=250):
        with self.store.connect() as db:
            groups = dict(db.execute("SELECT status,COUNT(*) FROM opportunity_observations GROUP BY status").fetchall())
            rows = db.execute("SELECT payload FROM opportunity_observations ORDER BY created_at DESC,rowid DESC LIMIT ?", (limit,)).fetchall()
            events = db.execute("SELECT id,payload FROM opportunity_notifications ORDER BY id DESC LIMIT 200").fetchall()
        success, failure = groups.get("SUCCESS", 0), groups.get("FAILURE", 0)
        return {"opportunities": [json.loads(row[0]) for row in rows],
                "events": [{**json.loads(payload), "id": identifier} for identifier, payload in events],
                "summary": {"total": sum(groups.values()), "success": success, "failure": failure,
                            "unresolved": groups.get("OPEN", 0), "expired": groups.get("EXPIRED", 0),
                            "ambiguous": groups.get("AMBIGUOUS", 0), "decisive": success+failure,
                            "success_rate": round(100*success/(success+failure), 2) if success+failure else None},
                "note": NOTE + " Success rate excludes ambiguous, expired and open cases; it is not a profitability or future-accuracy estimate.",
                "visible_limit": limit}

    def pending(self):
        with self.store.connect() as db:
            rows=db.execute("SELECT payload FROM opportunity_observations WHERE status='OPEN'").fetchall()
        return list({(record["timeframe"],record["symbol"]) for record in (json.loads(row[0]) for row in rows)})

    def export_csv(self):
        fields = ["id", "symbol", "timeframe", "side", "strategy", "created_at", "entry", "stop_loss",
                  "take_profit", "review_at", "status", "resolved_at", "outcome_note", "note"]
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        with self.store.connect() as db:
            for row in db.execute("SELECT payload FROM opportunity_observations ORDER BY created_at,id"):
                writer.writerow(json.loads(row[0]))
        return stream.getvalue()
