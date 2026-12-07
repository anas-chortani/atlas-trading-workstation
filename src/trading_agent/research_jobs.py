"""Bounded, local research work queue. No computation on polling paths."""
from copy import deepcopy
import queue
import logging
import threading
import time
import uuid


class ResearchJobs:
    def __init__(self, store, runner, snapshotter, *, pending_limit=2):
        if type(pending_limit) is not int or not 1 <= pending_limit <= 4:
            raise ValueError('Research pending limit must be an integer from 1 to 4.')
        self.store, self.runner, self.snapshotter = store, runner, snapshotter
        self._queue = queue.Queue(maxsize=pending_limit)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last_error = ''
        with self.store.connect() as db:
            db.execute("UPDATE research_jobs SET status='interrupted', updated_at=?, error=? WHERE status IN ('queued','running')",
                       (time.time(), 'Server stopped before completion; submit a new request.',))

    def submit(self, payload):
        item = self._enqueue(payload)
        return self.get(item['id'])

    def _enqueue(self, payload):
        # Snapshot/validate before enqueueing, without provider calls or fitting.
        snapshot = deepcopy(self.snapshotter(deepcopy(payload)))
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError('Research worker is stopping.')
            if self._queue.full():
                raise RuntimeError('The research queue is full. Wait for a running job to finish.')
            identifier, now = uuid.uuid4().hex, time.time()
            item = {'id': identifier, 'payload': deepcopy(payload), 'snapshot': snapshot,
                    'done': threading.Event(), 'result': None, 'exception': None}
            self.store.create_research_job(identifier, payload, now)
            self._queue.put_nowait(item)
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name='atlas-research-worker', daemon=True)
                self._thread.start()
        return item

    def get(self, identifier):
        if not isinstance(identifier, str) or len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
            raise ValueError('Use a valid research job identifier.')
        record = self.store.research_job(identifier)
        if record is None:
            raise ValueError('Research job was not found.')
        return record

    def state(self):
        return {'worker': 'stopping' if self._stop.is_set() else 'ready',
                'pending_limit': self._queue.maxsize, 'last_error': self._last_error,
                'jobs': self.store.research_jobs(8)}

    def run_legacy(self, payload):
        item = self._enqueue(payload)
        # The HTTP compatibility endpoint waits, but fitting occurs solely on
        # the dedicated worker. The async endpoint returns immediately.
        item['done'].wait()
        if item['exception'] is not None:
            raise item['exception']
        return deepcopy(item['result'])

    def _work(self):
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=.25)
            except queue.Empty:
                continue
            identifier = item['id']
            try:
                self.store.update_research_job(identifier, 'running')
                result = self.runner(item['payload'], item['snapshot'])
                item['result'] = result
                self.store.update_research_job(identifier, 'completed', run_id=result.get('run_id'))
            except Exception as exc:
                # Unexpected exceptions never disclose provider headers/keys.
                safe = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else 'Research failed. Check the local log.'
                item['exception'] = exc if isinstance(exc, (ValueError, RuntimeError)) else RuntimeError(safe)
                try:
                    self.store.update_research_job(identifier, 'failed', error=safe)
                except Exception:
                    self._last_error = 'Could not persist research job failure; check local storage.'
                    logging.exception('Could not persist research job failure')
            finally:
                item['done'].set()
                self._queue.task_done()

    def stop(self):
        self._stop.set()
        with self._lock:
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.store.update_research_job(item['id'], 'interrupted', error='Server stopped before this job began.')
                except Exception:
                    logging.exception('Could not persist interrupted research job')
                finally:
                    item['exception'] = RuntimeError('Server stopped before this job began.')
                    item['done'].set()
                    self._queue.task_done()
        if self._thread is not None:
            self._thread.join(timeout=2)
