"""Bounded local market-event fanout; publishing never waits on a browser."""
from collections import deque
from copy import deepcopy
import threading
import time
import uuid


class MarketEvents:
    def __init__(self, capacity=1024, clients=8):
        self.session=uuid.uuid4().hex
        self._events=deque(maxlen=capacity)
        self._sequence=0
        self._condition=threading.Condition()
        self._clients=threading.BoundedSemaphore(clients)
        self.closed=False

    def publish(self, kind, payload):
        with self._condition:
            self._sequence+=1
            event={**deepcopy(payload),"type":kind,"sequence":self._sequence,
                   "session":self.session,"published_at_ms":int(time.time()*1000)}
            self._events.append(event)
            self._condition.notify_all()
            return event["sequence"]

    def since(self, cursor=0, timeout=15):
        with self._condition:
            if not self.closed and self._sequence<=cursor:self._condition.wait(timeout)
            reset=bool(self._events and cursor and cursor<self._events[0]["sequence"]-1)
            events=[deepcopy(e) for e in self._events if e["sequence"]>cursor]
            return {"events":events,"sequence":self._sequence,"reset":reset,"closed":self.closed}

    def acquire(self):return self._clients.acquire(blocking=False)
    def release(self):self._clients.release()

    def close(self):
        with self._condition:
            self.closed=True
            self._condition.notify_all()
