"""User-reported decisions/results, separate from hypothetical price observations.

Nothing here connects to an account, executes an order, calculates broker P&L or
changes Atlas's frozen opportunity levels/outcomes. Untouched opportunities have
a virtual UNDECIDED review so every saved opportunity can be reviewed later.
"""
from __future__ import annotations

from copy import deepcopy
import csv
from datetime import datetime, timezone
import io
import json
import math
import time


DECISIONS = {'UNDECIDED', 'TAKEN', 'SKIPPED'}
OUTCOMES = {'OPEN', 'WIN', 'LOSS', 'BREAKEVEN'}
PRICE_FIELDS = ('entry_price', 'exit_price', 'stop_loss', 'take_profit')
NUMBER_FIELDS = PRICE_FIELDS + ('size', 'fees', 'pnl')
TIME_FIELDS = ('opened_at', 'closed_at')
TEXT_LIMITS = {'notes': 6000, 'reason': 1200, 'size_unit': 64, 'account_currency': 12}
DETAIL_FIELDS = NUMBER_FIELDS + TIME_FIELDS + tuple(TEXT_LIMITS)
NOTE = ('Personal trade results and amounts are entered by you, not verified broker fills or P&L. '
        'Atlas automatic target/stop observations remain separate and unchanged.')


def _identifier(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError('Select an existing opportunity before editing its trade journal.')
    return value


def _number(value, field):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(field+' must be a finite number or left empty.')
    if abs(value) > 1e15:
        raise ValueError(field+' exceeds the supported amount.')
    if field == 'fees':
        if value < 0:
            raise ValueError('Fees cannot be negative.')
    elif field != 'pnl' and value <= 0:
        raise ValueError(field+' must be greater than zero.')
    return value


def _timestamp(value, field):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError()
            value = parsed.timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            raise ValueError(field+' needs a timezone-aware ISO timestamp or Unix seconds.') from None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value < 253402300800:
        raise ValueError(field+' needs a positive finite Unix-second timestamp.')
    return value


def _default(identifier):
    return {'opportunity_id': identifier, 'decision': 'UNDECIDED', 'outcome': 'OPEN',
            **{field: None for field in NUMBER_FIELDS + TIME_FIELDS},
            **{field: '' for field in TEXT_LIMITS}, 'created_at': None, 'updated_at': None}


def _public(record):
    result = deepcopy(record)
    result['effective_outcome'] = result['outcome'] if result['decision'] == 'TAKEN' else None
    result['reported_by'] = 'user'
    result['note'] = NOTE
    return result


def _pagination(limit, offset):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Journal page size must be an integer from 1 to 1,000.')
    if type(offset) is not int or not 0 <= offset <= 10_000_000:
        raise ValueError('Journal offset must be a nonnegative integer up to 10,000,000.')


class TradeJournal:
    def __init__(self, store):
        self.store = store
        self._summary_cache = None
        with store.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS opportunity_trade_reviews (
                opportunity_id TEXT PRIMARY KEY, created_at REAL NOT NULL,
                updated_at REAL NOT NULL, payload TEXT NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS opportunity_trade_reviews_updated ON opportunity_trade_reviews(updated_at DESC)')

    def get(self, opportunity_id):
        identifier = _identifier(opportunity_id)
        with self.store.connect() as db:
            row = db.execute('''SELECT r.payload FROM opportunity_observations o
                LEFT JOIN opportunity_trade_reviews r ON r.opportunity_id=o.id WHERE o.id=?''', (identifier,)).fetchone()
        if row is None:
            raise ValueError('This saved opportunity was not found.')
        return _public(json.loads(row[0]) if row[0] is not None else _default(identifier))

    def update(self, payload):
        allowed = {'opportunity_id', 'decision', 'outcome', *DETAIL_FIELDS}
        if not isinstance(payload, dict) or set(payload)-allowed:
            raise ValueError('Use an opportunity ID, your decision/result and trade details only.')
        identifier = _identifier(payload.get('opportunity_id'))
        if len(payload) == 1:
            raise ValueError('Choose a decision or enter a trade detail before saving.')
        changes = {}
        for field, choices in (('decision', DECISIONS), ('outcome', OUTCOMES)):
            if field in payload:
                value = payload[field]
                if not isinstance(value, str) or value not in choices:
                    raise ValueError('Choose a supported '+field.lower()+'.')
                changes[field] = value
        for field in NUMBER_FIELDS:
            if field in payload:
                changes[field] = _number(payload[field], field)
        for field in TIME_FIELDS:
            if field in payload:
                changes[field] = _timestamp(payload[field], field)
        for field, maximum in TEXT_LIMITS.items():
            if field in payload:
                value = '' if payload[field] is None else payload[field]
                if not isinstance(value, str) or len(value) > maximum or '\x00' in value:
                    raise ValueError(field+' must be text of at most '+str(maximum)+' characters.')
                value = value.strip()
                if field == 'account_currency':
                    value = value.upper()
                    if value and (not value.isascii() or not value.isalpha()):
                        raise ValueError('Account currency should contain letters, for example USD, EUR or TND.')
                changes[field] = value
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM opportunity_observations WHERE id=?', (identifier,)).fetchone() is None:
                raise ValueError('This saved opportunity was not found.')
            existing = db.execute('SELECT payload FROM opportunity_trade_reviews WHERE opportunity_id=?', (identifier,)).fetchone()
            record = json.loads(existing[0]) if existing else _default(identifier)
            record.update(changes)
            if 'outcome' in changes and changes['outcome'] != 'OPEN' and record['decision'] != 'TAKEN':
                raise ValueError('Mark the opportunity Taken before recording a win, loss or breakeven.')
            if record['opened_at'] is not None and record['closed_at'] is not None and record['closed_at'] < record['opened_at']:
                raise ValueError('Close time cannot be before open time.')
            now = time.time()
            if record['created_at'] is None:
                record['created_at'] = now
            record['updated_at'] = now
            encoded = json.dumps(record, allow_nan=False)
            db.execute('''INSERT INTO opportunity_trade_reviews(opportunity_id,created_at,updated_at,payload)
                VALUES(?,?,?,?) ON CONFLICT(opportunity_id) DO UPDATE SET updated_at=excluded.updated_at,payload=excluded.payload''',
                       (identifier, record['created_at'], now, encoded))
        self._summary_cache = None
        return _public(record)

    def attach_reviews(self, records):
        if not isinstance(records, (list, tuple)) or len(records) > 1000 or any(not isinstance(row, dict) for row in records):
            raise ValueError('Attach reviews to at most 1,000 saved opportunity objects.')
        identifiers = [_identifier(row.get('id')) for row in records]
        reviews = {}
        with self.store.connect() as db:
            db.execute('BEGIN')
            for start in range(0, len(identifiers), 400):
                chunk = identifiers[start:start+400]
                placeholders = ','.join('?' for _ in chunk)
                for identifier, payload in db.execute('SELECT opportunity_id,payload FROM opportunity_trade_reviews WHERE opportunity_id IN ('+placeholders+')', chunk):
                    reviews[identifier] = json.loads(payload)
        return [{**deepcopy(row), 'personal_trade': _public(reviews.get(identifier) or _default(identifier))}
                for row, identifier in zip(records, identifiers)]

    def _summary(self, db, total):
        revision = (total, *db.execute('SELECT COUNT(*),COALESCE(MAX(updated_at),0) FROM opportunity_trade_reviews').fetchone())
        cached = self._summary_cache
        if cached is not None and revision == cached[0]:
            return deepcopy(cached[1])
        summary = {'total': total, 'undecided': total, 'taken': 0, 'skipped': 0,
                   'open': 0, 'win': 0, 'loss': 0, 'breakeven': 0, 'reviewed': 0}
        for (payload,) in db.execute('''SELECT r.payload FROM opportunity_trade_reviews r
            INNER JOIN opportunity_observations o ON o.id=r.opportunity_id'''):
            review = json.loads(payload)
            summary['reviewed'] += 1
            decision = review['decision']
            if decision in ('TAKEN', 'SKIPPED'):
                summary['undecided'] -= 1
                summary[decision.lower()] += 1
            if decision == 'TAKEN':
                summary[review['outcome'].lower()] += 1
        summary['closed'] = summary['win']+summary['loss']+summary['breakeven']
        summary['unrecorded'] = total-summary['reviewed']
        summary['note'] = 'Your reported results only. Skipped/undecided opportunities do not count as personal wins or losses.'
        self._summary_cache = (revision, deepcopy(summary))
        return summary

    def snapshot(self, limit=250, offset=0):
        _pagination(limit, offset)
        with self.store.connect() as db:
            db.execute('BEGIN')
            total = db.execute('SELECT COUNT(*) FROM opportunity_observations').fetchone()[0]
            summary = self._summary(db, total)
            rows = db.execute('''SELECT o.payload,r.payload FROM opportunity_observations o
                LEFT JOIN opportunity_trade_reviews r ON r.opportunity_id=o.id
                ORDER BY o.created_at DESC,o.rowid DESC LIMIT ? OFFSET ?''', (limit, offset)).fetchall()
        records = []
        for original, personal in rows:
            opportunity = json.loads(original)
            review = json.loads(personal) if personal is not None else _default(opportunity['id'])
            records.append({**opportunity, 'personal_trade': _public(review)})
        return {'opportunities': records, 'summary': summary, 'total': total, 'limit': limit,
                'offset': offset, 'has_more': offset+len(records) < total, 'note': NOTE}

    def export_csv(self):
        fields = ['opportunity_id','symbol','timeframe','side','strategy','opportunity_created_at',
                  'atlas_observation','atlas_entry','atlas_stop_loss','atlas_take_profit',
                  'decision','outcome','saved_outcome',*DETAIL_FIELDS,'review_created_at','review_updated_at','reporting_note']
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        with self.store.connect() as db:
            for original, personal in db.execute('''SELECT o.payload,r.payload FROM opportunity_observations o
                LEFT JOIN opportunity_trade_reviews r ON r.opportunity_id=o.id ORDER BY o.created_at,o.id'''):
                opportunity = json.loads(original)
                review = json.loads(personal) if personal is not None else _default(opportunity['id'])
                row = {'opportunity_id': opportunity['id'], **{field: opportunity.get(field) for field in ('symbol','timeframe','side','strategy')},
                       'opportunity_created_at': opportunity.get('created_at'), 'atlas_observation': opportunity.get('status'),
                       'atlas_entry': opportunity.get('entry'), 'atlas_stop_loss': opportunity.get('stop_loss'),
                       'atlas_take_profit': opportunity.get('take_profit'), 'decision': review['decision'],
                       'outcome': review['outcome'] if review['decision']=='TAKEN' else '', 'saved_outcome': review['outcome'],
                       **{field: review.get(field) for field in DETAIL_FIELDS}, 'review_created_at': review['created_at'],
                       'review_updated_at': review['updated_at'], 'reporting_note': NOTE}
                # Spreadsheet programs must not execute user notes as formulas.
                for field, value in row.items():
                    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')):
                        row[field] = "'"+value
                writer.writerow(row)
        return output.getvalue()
