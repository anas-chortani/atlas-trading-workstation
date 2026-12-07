"""Additive research persistence tests, using private temporary SQLite files."""
from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.storage import Store, SCHEMA_VERSION
from trading_agent.research_jobs import ResearchJobs


def inputs(fingerprint="f"*64):
    dataset = {"fingerprint": fingerprint, "candles": [{"timestamp": 900, "open": 1.1, "high": 1.2,
               "low": 1., "close": 1.15, "volume": None, "volume_kind": None}],
               "metadata": {"source": "Practice fixture", "timeframe": "M15"}}
    record = {"dataset_fingerprint": fingerprint, "seed": 1729, "parameters": {"l2": .05},
              "code_version": "fixture-code-hash", "cache_hit": False}
    report = {"symbol": "EURUSD", "prediction": {"probability_up": None}, "notes": ["Hypothetical fixture"]}
    return record, report, dataset


class ResearchStorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="atlas-research-storage-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)/"workspace.sqlite3"

    def store(self):
        return Store(self.path)

    def counts(self, store):
        with store.connect() as db:
            return tuple(db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                         for name in ("research_datasets", "research_runs", "research_jobs"))

    def test_migration_preserves_legacy_values_journal_observations_and_custom_tables(self):
        observation = json.dumps({"id": "legacy-observation", "status": "SUCCESS", "entry": 1.1, "note": "Unchanged"})
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE workspace(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE journal(id INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,
                    kind TEXT NOT NULL,symbol TEXT,message TEXT NOT NULL,detail TEXT NOT NULL);
                CREATE TABLE opportunity_observations(id TEXT PRIMARY KEY,created_at INTEGER NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL);
                CREATE TABLE custom_export_backup(id INTEGER,value TEXT);
                PRAGMA user_version=1;
            """)
            db.execute("INSERT INTO workspace VALUES('preferences',?)", (json.dumps({"timeframe": "H4", "theme": "dark"}),))
            db.execute("INSERT INTO journal(timestamp,kind,symbol,message,detail) VALUES('yesterday','legacy','EURUSD','Saved event','{}')")
            db.execute("INSERT INTO opportunity_observations VALUES('legacy-observation',1,'SUCCESS',?)", (observation,))
            db.execute("INSERT INTO custom_export_backup VALUES(17,'existing export')")
            old_schema = db.execute("PRAGMA table_info(opportunity_observations)").fetchall()
            db.commit()
        store = self.store()
        self.assertEqual(store.get("preferences"), {"timeframe": "H4", "theme": "dark"})
        self.assertEqual(store.events()[0]["message"], "Saved event")
        with store.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute("PRAGMA table_info(opportunity_observations)").fetchall(), old_schema)
            self.assertEqual(db.execute("SELECT payload FROM opportunity_observations").fetchone()[0], observation)
            self.assertEqual(db.execute("SELECT * FROM custom_export_backup").fetchone(), (17, "existing export"))
        self.assertEqual(self.counts(store), (0, 0, 0))

    def test_reopening_preserves_research_rows_and_never_resets_a_higher_schema_version(self):
        store = self.store()
        identifier = store.record_research_run(*inputs())
        with store.connect() as db:
            db.execute("PRAGMA user_version=9")
        reopened = self.store()
        self.assertIsNotNone(reopened.research_run(identifier))
        with reopened.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9)
        self.assertEqual(self.counts(reopened), (1, 1, 0))

    def test_deep_json_roundtrip_is_detached_and_run_identifiers_are_consistent(self):
        store = self.store()
        record, report, dataset = inputs()
        original = deepcopy((record, report, dataset))
        identifier = store.record_research_run(record, report, dataset)
        self.assertEqual((record, report, dataset), original)
        run = store.research_run(identifier)
        self.assertEqual(run["id"], identifier)
        self.assertEqual(run["record"]["run_id"], identifier)
        self.assertEqual(run["report"]["run_id"], identifier)
        self.assertEqual(run["record"]["seed"], 1729)
        self.assertEqual(store.research_dataset(dataset["fingerprint"]), dataset)
        report["notes"].append("caller mutation")
        dataset["candles"][0]["close"] = 999
        run["record"]["parameters"]["l2"] = 999
        self.assertEqual(store.research_run(identifier)["record"]["parameters"]["l2"], .05)
        self.assertEqual(store.research_dataset("f"*64)["candles"][0]["close"], 1.15)

    def test_cache_hits_append_distinct_run_records_without_duplicating_dataset(self):
        store = self.store()
        record, report, dataset = inputs()
        first = store.record_research_run(record, report, dataset)
        record["cache_hit"] = True
        report["run_id"] = first
        second = store.record_research_run(record, report, dataset)
        self.assertNotEqual(first, second)
        self.assertEqual(self.counts(store), (1, 2, 0))
        self.assertTrue(store.research_run(second)["record"]["cache_hit"])
        self.assertFalse(store.research_run(first)["record"]["cache_hit"])
        self.assertEqual(store.research_runs(1)[0]["id"], second)
        self.assertEqual(store.research_run(second)["report"]["run_id"], second)

    def test_equal_fingerprint_different_dataset_is_rejected_without_overwrite_or_run_append(self):
        store = self.store()
        record, report, dataset = inputs()
        identifier = store.record_research_run(record, report, dataset)
        changed = deepcopy(dataset)
        changed["candles"][0]["close"] = 1.19
        with self.assertRaisesRegex(ValueError, "immutable"):
            store.record_research_run(record, report, changed)
        self.assertEqual(store.research_dataset(dataset["fingerprint"]), dataset)
        self.assertEqual(store.research_runs()[0]["id"], identifier)
        self.assertEqual(self.counts(store), (1, 1, 0))

    def test_nonfinite_or_non_json_values_never_partially_insert_dataset_or_run(self):
        store = self.store()
        store.put("existing", {"preserved": True})
        for component in range(3):
            for invalid in (float("nan"), float("inf"), {1, 2}):
                values = list(inputs())
                values[component]["invalid"] = invalid
                with self.subTest(component=component, invalid=str(invalid)), self.assertRaises(ValueError):
                    store.record_research_run(*values)
                self.assertEqual(self.counts(store), (0, 0, 0))
        self.assertEqual(store.get("existing"), {"preserved": True})

    def test_duplicate_run_insert_rolls_back_a_new_dataset_in_the_same_transaction(self):
        store = self.store()
        first = store.record_research_run(*inputs())
        with patch("trading_agent.storage.uuid.uuid4") as generated:
            generated.return_value.hex = first
            with self.assertRaises(sqlite3.IntegrityError):
                store.record_research_run(*inputs("e"*64))
        self.assertIsNone(store.research_dataset("e"*64))
        self.assertEqual(self.counts(store), (1, 1, 0))

    def test_jobs_roundtrip_link_a_real_run_and_keep_terminal_results(self):
        store = self.store()
        payload = {"symbol": "XAUUSD", "horizon_bars": 4, "refresh_history": False}
        identifier = "a"*32
        store.create_research_job(identifier, payload, 1000.)
        payload["symbol"] = "caller mutation"
        self.assertEqual(store.research_job(identifier)["payload"]["symbol"], "XAUUSD")
        store.update_research_job(identifier, "running")
        with self.assertRaises(ValueError):
            store.update_research_job(identifier, "completed", run_id="b"*32)
        self.assertEqual(store.research_job(identifier)["status"], "running")
        run_id = store.record_research_run(*inputs())
        store.update_research_job(identifier, "completed", run_id=run_id)
        store.update_research_job(identifier, "completed")
        self.assertEqual(store.research_job(identifier)["run_id"], run_id)
        with self.assertRaises(ValueError):
            store.update_research_job(identifier, "failed", error="later error")
        self.assertEqual(store.research_jobs()[0]["status"], "completed")

    def test_invalid_jobs_limits_identifiers_and_states_do_not_modify_data(self):
        store = self.store()
        identifier = "a"*32
        for now in (0, -1, True, float("nan")):
            with self.assertRaises(ValueError):
                store.create_research_job(identifier, {}, now)
        with self.assertRaises(ValueError):
            store.create_research_job(identifier, {"invalid": float("inf")}, 1000)
        self.assertEqual(self.counts(store), (0, 0, 0))
        store.create_research_job(identifier, {}, 1000)
        for bad in ("../../bad", None, "A"*32):
            with self.assertRaises(ValueError):
                store.research_job(bad)
        with self.assertRaises(ValueError):
            store.update_research_job(identifier, "invented")
        with self.assertRaises(ValueError):
            store.update_research_job("b"*32, "running")
        for limit in (0, -1, True, 1001, "30"):
            with self.assertRaises(ValueError):
                store.research_runs(limit)
            with self.assertRaises(ValueError):
                store.research_jobs(limit)
        self.assertEqual(store.research_job(identifier)["status"], "queued")

    def test_fingerprint_mismatch_is_rejected_before_persisting_anything(self):
        store = self.store()
        record, report, dataset = inputs()
        record["dataset_fingerprint"] = "different"
        with self.assertRaises(ValueError):
            store.record_research_run(record, report, dataset)
        self.assertEqual(self.counts(store), (0, 0, 0))

    def test_real_worker_and_store_create_a_run_per_request_and_preserve_restart_history(self):
        store = self.store()
        calls = []
        def runner(payload, snapshot):
            record, report, dataset = inputs()
            record["cache_hit"] = payload.get("cache_hit", False)
            identifier = store.record_research_run(record, report, dataset)
            calls.append(identifier)
            return {**report, "run_id": identifier}
        jobs = ResearchJobs(store, runner, deepcopy)
        try:
            first = jobs.run_legacy({"symbol": "EURUSD"})
            second = jobs.run_legacy({"symbol": "EURUSD", "cache_hit": True})
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(self.counts(store), (1, 2, 2))
            for _ in range(5):
                self.assertEqual({row["status"] for row in jobs.state()["jobs"]}, {"completed"})
            self.assertEqual(len(calls), 2)
        finally:
            jobs.stop()
        interrupted_id = "c"*32
        store.create_research_job(interrupted_id, {"symbol": "XAUUSD"}, 1234.)
        restarted = ResearchJobs(self.store(), runner, deepcopy)
        try:
            self.assertEqual(store.research_job(interrupted_id)["status"], "interrupted")
            self.assertEqual(len(store.research_runs()), 2)
            self.assertEqual(sum(row["status"] == "completed" for row in store.research_jobs()), 2)
        finally:
            restarted.stop()


if __name__ == "__main__":
    unittest.main()
