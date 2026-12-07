"""SQLite journal, additive migrations and append-only research evidence."""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
import time
import uuid


SCHEMA_VERSION = 3
JOB_STATES = {"queued", "running", "completed", "failed", "interrupted"}
JOB_TRANSITIONS = {"queued": {"queued", "running", "failed", "interrupted"},
                   "running": {"running", "completed", "failed", "interrupted"},
                   "completed": {"completed"}, "failed": {"failed"}, "interrupted": {"interrupted"}}


def _json(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Research persistence requires finite JSON-compatible values.") from exc


def _identifier(value):
    if not isinstance(value, str) or len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("Use a valid research identifier.")
    return value


def _fingerprint(value):
    if not isinstance(value, str) or not value or len(value) > 128 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise ValueError("Use a nonempty printable dataset fingerprint of at most 128 characters.")
    return value


def _limit(value):
    if type(value) is not int or not 1 <= value <= 1000:
        raise ValueError("Research list limit must be an integer from 1 to 1,000.")
    return value


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            # Explicit transaction keeps table creation and the version change
            # together. Existing data and future version numbers are preserved.
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            statements = [
                """CREATE TABLE IF NOT EXISTS journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL, kind TEXT NOT NULL,
                    symbol TEXT, message TEXT NOT NULL, detail TEXT NOT NULL)""",
                "CREATE TABLE IF NOT EXISTS workspace (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
                """CREATE TABLE IF NOT EXISTS research_datasets (
                    fingerprint TEXT PRIMARY KEY, created_at REAL NOT NULL, payload TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS research_runs (
                    id TEXT PRIMARY KEY, created_at REAL NOT NULL, dataset_fingerprint TEXT NOT NULL,
                    record TEXT NOT NULL, report TEXT NOT NULL)""",
                "CREATE INDEX IF NOT EXISTS research_runs_created ON research_runs(created_at DESC)",
                """CREATE TABLE IF NOT EXISTS research_jobs (
                    id TEXT PRIMARY KEY, created_at REAL NOT NULL, updated_at REAL NOT NULL,
                    status TEXT NOT NULL, payload TEXT NOT NULL, error TEXT, run_id TEXT)""",
                "CREATE INDEX IF NOT EXISTS research_jobs_created ON research_jobs(created_at DESC)",
                """CREATE TABLE IF NOT EXISTS opportunity_trade_reviews (
                    opportunity_id TEXT PRIMARY KEY, created_at REAL NOT NULL,
                    updated_at REAL NOT NULL, payload TEXT NOT NULL)""",
                "CREATE INDEX IF NOT EXISTS opportunity_trade_reviews_updated ON opportunity_trade_reviews(updated_at DESC)",
                """CREATE TABLE IF NOT EXISTS opportunity_notification_reads (
                    notification_id INTEGER PRIMARY KEY, read_at REAL NOT NULL)""",
            ]
            for statement in statements:
                db.execute(statement)
            if version < SCHEMA_VERSION:
                db.execute("PRAGMA user_version=3")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM workspace WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        encoded = json.dumps(value, allow_nan=False)
        with self.connect() as db:
            db.execute("INSERT INTO workspace(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, encoded))

    def event(self, kind, message, symbol=None, detail=None):
        with self.connect() as db:
            cursor = db.execute("INSERT INTO journal(timestamp,kind,symbol,message,detail) VALUES(?,?,?,?,?)", (
                datetime.now(timezone.utc).isoformat(), kind, symbol, str(message),
                json.dumps(detail or {}, allow_nan=False)))
            return cursor.lastrowid

    def events(self, limit=150):
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("SELECT * FROM journal ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def record_research_run(self, record, report, dataset):
        """Append a new run and an immutable content-addressed dataset.

        Returns a new UUID4 hex string, including on cache hits. Caller objects
        are unchanged. Stored record/report copies receive that new run_id.
        Run-specific times/cache flags belong in record, never in dataset.
        """
        if any(not isinstance(value, dict) for value in (record, report, dataset)):
            raise ValueError("Research record, report and dataset must be JSON objects.")
        fingerprint = _fingerprint(dataset.get("fingerprint", record.get("dataset_fingerprint")))
        if record.get("dataset_fingerprint", fingerprint) != fingerprint:
            raise ValueError("The run and dataset fingerprints must match.")
        identifier, now = uuid.uuid4().hex, time.time()
        # JSON round trips detach nested mutable inputs and reject unsupported
        # or non-finite values before opening any write transaction.
        saved_dataset = json.loads(_json(dataset))
        saved_dataset["fingerprint"] = fingerprint
        saved_record, saved_report = json.loads(_json(record)), json.loads(_json(report))
        saved_record.update(run_id=identifier, dataset_fingerprint=fingerprint)
        saved_record.setdefault("recorded_at", now)
        saved_report["run_id"] = identifier
        encoded_dataset, encoded_record, encoded_report = (_json(value) for value in (saved_dataset, saved_record, saved_report))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT payload FROM research_datasets WHERE fingerprint=?", (fingerprint,)).fetchone()
            if existing is not None and _json(json.loads(existing[0])) != encoded_dataset:
                raise ValueError("An immutable dataset fingerprint already has different contents.")
            db.execute("INSERT OR IGNORE INTO research_datasets(fingerprint,created_at,payload) VALUES(?,?,?)",
                       (fingerprint, now, encoded_dataset))
            db.execute("INSERT INTO research_runs(id,created_at,dataset_fingerprint,record,report) VALUES(?,?,?,?,?)",
                       (identifier, now, fingerprint, encoded_record, encoded_report))
        return identifier

    @staticmethod
    def _run_row(row):
        if row is None:
            return None
        identifier, created_at, fingerprint, record, report = row
        return {"id": identifier, "run_id": identifier, "created_at": created_at,
                "dataset_fingerprint": fingerprint, "record": json.loads(record), "report": json.loads(report)}

    def research_run(self, identifier):
        with self.connect() as db:
            row = db.execute("SELECT id,created_at,dataset_fingerprint,record,report FROM research_runs WHERE id=?",
                             (_identifier(identifier),)).fetchone()
        return self._run_row(row)

    def research_runs(self, limit=30):
        with self.connect() as db:
            rows = db.execute("SELECT id,created_at,dataset_fingerprint,record,report FROM research_runs ORDER BY created_at DESC,rowid DESC LIMIT ?",
                              (_limit(limit),)).fetchall()
        return [self._run_row(row) for row in rows]

    def research_dataset(self, fingerprint):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM research_datasets WHERE fingerprint=?", (_fingerprint(fingerprint),)).fetchone()
        return json.loads(row[0]) if row else None

    def create_research_job(self, identifier, payload, now):
        identifier = _identifier(identifier)
        if not isinstance(payload, dict):
            raise ValueError("Research job payload must be a JSON object.")
        if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now) or now <= 0:
            raise ValueError("Research job time must be finite and positive.")
        encoded = _json(payload)
        with self.connect() as db:
            db.execute("INSERT INTO research_jobs(id,created_at,updated_at,status,payload,error,run_id) VALUES(?,?,?,'queued',?,NULL,NULL)",
                       (identifier, now, now, encoded))

    def update_research_job(self, identifier, status, run_id=None, error=None):
        identifier = _identifier(identifier)
        if not isinstance(status, str) or status not in JOB_STATES:
            raise ValueError("Use a supported research job state.")
        if error is not None and (not isinstance(error, str) or len(error) > 4000):
            raise ValueError("Research error must be text of at most 4,000 characters.")
        if run_id is not None:
            run_id = _identifier(run_id)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,run_id,error FROM research_jobs WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError("Research job was not found.")
            if status not in JOB_TRANSITIONS.get(row[0], set()):
                raise ValueError("A terminal research job cannot be restarted or relabelled.")
            if run_id is not None and db.execute("SELECT 1 FROM research_runs WHERE id=?", (run_id,)).fetchone() is None:
                raise ValueError("Research job run_id must reference an existing run.")
            if row[0] in {"completed", "failed", "interrupted"}:
                if run_id not in (None, row[1]) or error not in (None, row[2]):
                    raise ValueError("A terminal research job result cannot be replaced.")
                return
            db.execute("UPDATE research_jobs SET updated_at=?,status=?,run_id=?,error=? WHERE id=?",
                       (time.time(), status, run_id, error, identifier))

    @staticmethod
    def _job_row(row):
        if row is None:
            return None
        identifier, created, updated, status, payload, error, run_id = row
        return {"id": identifier, "created_at": created, "updated_at": updated, "status": status,
                "payload": json.loads(payload), "error": error, "run_id": run_id}

    def research_job(self, identifier):
        with self.connect() as db:
            row = db.execute("SELECT id,created_at,updated_at,status,payload,error,run_id FROM research_jobs WHERE id=?",
                             (_identifier(identifier),)).fetchone()
        return self._job_row(row)

    def research_jobs(self, limit=30):
        with self.connect() as db:
            rows = db.execute("SELECT id,created_at,updated_at,status,payload,error,run_id FROM research_jobs ORDER BY created_at DESC,rowid DESC LIMIT ?",
                              (_limit(limit),)).fetchall()
        return [self._job_row(row) for row in rows]
