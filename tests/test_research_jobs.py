"""Offline staged worker lifecycle tests using a private in-memory store."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.research_jobs import ResearchJobs


class MemoryStore:
    def __init__(self):
        self.rows = {}
        self.finished = {}
        self.lock = threading.Lock()

    @contextmanager
    def connect(self):
        yield self

    def execute(self, sql, args):
        # The only constructor SQL marks work from a previous process as
        # interrupted; no real workspace SQLite file is read or modified.
        if "UPDATE research_jobs" not in sql:
            raise AssertionError(sql)
        with self.lock:
            for row in self.rows.values():
                if row["status"] in ("queued", "running"):
                    row.update(status="interrupted", updated_at=args[0], error=args[1])

    def create_research_job(self, identifier, payload, now):
        with self.lock:
            self.rows[identifier] = {"id": identifier, "payload": deepcopy(payload), "status": "queued",
                                     "created_at": now, "updated_at": now, "error": None, "run_id": None}
            self.finished[identifier] = threading.Event()

    def update_research_job(self, identifier, status, *, run_id=None, error=None):
        with self.lock:
            self.rows[identifier].update(status=status, run_id=run_id, error=error)
            if status in ("completed", "failed", "interrupted"):
                self.finished[identifier].set()

    def research_job(self, identifier):
        with self.lock:
            return deepcopy(self.rows.get(identifier))

    def research_jobs(self, limit):
        with self.lock:
            return deepcopy(list(self.rows.values())[-limit:])


class ResearchJobsTests(unittest.TestCase):
    def test_runner_is_off_caller_thread_and_polling_does_not_fit(self):
        store, ran, release = MemoryStore(), threading.Event(), threading.Event()
        worker_ids = []
        def runner(payload, snapshot):
            worker_ids.append(threading.get_ident())
            ran.set()
            release.wait(1)
            return {"run_id": "run-one"}
        jobs = ResearchJobs(store, runner, deepcopy)
        try:
            job = jobs.submit({"symbol": "EURUSD"})
            self.assertTrue(ran.wait(1))
            self.assertNotEqual(worker_ids[0], threading.get_ident())
            for _ in range(20):
                jobs.get(job["id"])
                jobs.state()
            self.assertEqual(len(worker_ids), 1)
        finally:
            release.set()
            jobs.stop()
        self.assertEqual(jobs.get(job["id"])["status"], "completed")

    def test_pending_queue_capacity_does_not_create_unrunnable_records(self):
        store, began, release = MemoryStore(), threading.Event(), threading.Event()
        def runner(payload, snapshot):
            began.set()
            release.wait(1)
            return {"run_id": payload["symbol"]}
        jobs = ResearchJobs(store, runner, deepcopy, pending_limit=2)
        try:
            jobs.submit({"symbol": "EURUSD"})
            self.assertTrue(began.wait(1))
            jobs.submit({"symbol": "GBPUSD"})
            jobs.submit({"symbol": "XAUUSD"})
            with self.assertRaisesRegex(RuntimeError, "queue.*full"):
                jobs.submit({"symbol": "USDJPY"})
            self.assertEqual(len(store.rows), 3)
        finally:
            release.set()
            jobs.stop()

    def test_snapshot_is_owned_even_if_snapshotter_returns_a_shared_mutable_value(self):
        store, began, release = MemoryStore(), threading.Event(), threading.Event()
        shared = {"bars": [1, 2, 3]}
        observed = []
        def runner(payload, snapshot):
            if payload["symbol"] == "block":
                began.set()
                release.wait(1)
            observed.append(deepcopy(snapshot))
            return {"run_id": payload["symbol"]}
        jobs = ResearchJobs(store, runner, lambda payload: shared)
        try:
            jobs.submit({"symbol": "block"})
            self.assertTrue(began.wait(1))
            queued = jobs.submit({"symbol": "next"})
            shared["bars"][0] = 999
            release.set()
            self.assertTrue(store.finished[queued["id"]].wait(1))
            self.assertEqual(observed[-1]["bars"], [1, 2, 3])
        finally:
            release.set()
            jobs.stop()

    def test_legacy_call_preserves_result_and_expected_error(self):
        def runner(payload, snapshot):
            if payload["symbol"] == "bad":
                raise ValueError("Invalid research history.")
            return {"run_id": "fixed", "data": [1, 2]}
        store = MemoryStore()
        jobs = ResearchJobs(store, runner, deepcopy)
        try:
            self.assertEqual(jobs.run_legacy({"symbol": "EURUSD"}), {"run_id": "fixed", "data": [1, 2]})
            with self.assertRaisesRegex(ValueError, "Invalid research history"):
                jobs.run_legacy({"symbol": "bad"})
            statuses = {row["status"] for row in jobs.state()["jobs"]}
            self.assertEqual(statuses, {"completed", "failed"})
        finally:
            jobs.stop()

    def test_startup_interrupts_only_previous_unfinished_work(self):
        store = MemoryStore()
        for index, status in enumerate(("queued", "running", "completed", "failed")):
            identifier = f"{index:032x}"
            store.create_research_job(identifier, {"symbol": "EURUSD"}, 1)
            store.update_research_job(identifier, status)
        jobs = ResearchJobs(store, lambda payload, snapshot: {}, deepcopy)
        try:
            self.assertEqual([row["status"] for row in jobs.state()["jobs"]],
                             ["interrupted", "interrupted", "completed", "failed"])
            with self.assertRaises(ValueError):
                jobs.get("../../secret")
        finally:
            jobs.stop()

    def test_invalid_pending_limit_cannot_disable_the_capacity_bound(self):
        for value in (0, -1, True, 1.5):
            with self.subTest(limit=value), self.assertRaises(ValueError):
                ResearchJobs(MemoryStore(), lambda payload, snapshot: {}, deepcopy, pending_limit=value)

    def test_stop_releases_a_queued_legacy_waiter(self):
        store, began, release = MemoryStore(), threading.Event(), threading.Event()
        def runner(payload, snapshot):
            if payload["symbol"] == "running":
                began.set()
                release.wait(1)
            return {"run_id": payload["symbol"]}
        jobs = ResearchJobs(store, runner, deepcopy)
        errors = []
        waiter_done = threading.Event()
        queued_created = threading.Event()
        original = store.create_research_job
        def create(identifier, payload, now):
            original(identifier, payload, now)
            if payload["symbol"] == "queued":
                queued_created.set()
        store.create_research_job = create
        def legacy():
            try:
                jobs.run_legacy({"symbol": "queued"})
            except RuntimeError as exc:
                errors.append(str(exc))
            finally:
                waiter_done.set()
        try:
            jobs.submit({"symbol": "running"})
            self.assertTrue(began.wait(1))
            waiter = threading.Thread(target=legacy)
            waiter.start()
            self.assertTrue(queued_created.wait(1))
            # Let the already-running fit exit shortly after stop begins; the
            # queued legacy caller must still receive interruption, not a fit.
            threading.Timer(.05, release.set).start()
            jobs.stop()
            self.assertTrue(waiter_done.wait(1))
            self.assertTrue(errors)
        finally:
            release.set()
            jobs.stop()

    def test_failed_status_persistence_does_not_kill_worker_or_hang_later_legacy_request(self):
        class BrokenOnceStore(MemoryStore):
            first = None
            def create_research_job(self, identifier, payload, now):
                super().create_research_job(identifier, payload, now)
                if self.first is None:
                    self.first = identifier
            def update_research_job(self, identifier, status, **kwargs):
                if identifier == self.first:
                    raise OSError("Test-only unavailable status storage.")
                super().update_research_job(identifier, status, **kwargs)
        store = BrokenOnceStore()
        jobs = ResearchJobs(store, lambda payload, snapshot: {"run_id": "okay"}, deepcopy)
        errors, results = [], []
        def call(symbol, done):
            try:
                results.append(jobs.run_legacy({"symbol": symbol}))
            except RuntimeError as exc:
                errors.append(str(exc))
            finally:
                done.set()
        first_done, second_done = threading.Event(), threading.Event()
        try:
            threading.Thread(target=call, args=("first", first_done), daemon=True).start()
            self.assertTrue(first_done.wait(1))
            threading.Thread(target=call, args=("second", second_done), daemon=True).start()
            self.assertTrue(second_done.wait(1))
            self.assertTrue(errors)
            self.assertEqual(results, [{"run_id": "okay"}])
        finally:
            jobs.stop()


if __name__ == "__main__":
    unittest.main()
