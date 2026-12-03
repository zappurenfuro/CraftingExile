"""Background trade quotes for due listings. Network only.

The service never sends game input and never touches workflow state. The
workflow worker requests a quote, keeps crafting, and later reads the result;
only the worker decides what to do with it. All trade requests still go
through the one MarketClient, whose lock keeps the 3 s spacing and Awakened's
rate limits shared with foreground lookups.
"""
import queue
import threading
import time


class QuoteService:
    def __init__(self, market, stop, clock=time.time, inline=False):
        self.market, self.stop, self.clock, self.inline = market, stop, clock, inline
        self.lock = threading.Lock()
        self.jobs = {}
        self.queue = queue.Queue()
        self.thread = None
        self.closed = False

    def request(self, key, args):
        """Start a lookup unless one for ``key`` is already pending or done."""
        with self.lock:
            if key in self.jobs or self.closed:
                return
            self.jobs[key] = dict(state='pending', requested=self.clock())
        if self.inline:  # Deterministic mode for tests.
            self._lookup(key, args)
            return
        self.queue.put((key, args))
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name='workflow-quotes', daemon=True)
            self.thread.start()

    def get(self, key):
        with self.lock:
            job = self.jobs.get(key)
            return dict(job) if job else None

    def forget(self, key):
        with self.lock:
            self.jobs.pop(key, None)

    def close(self):
        self.closed = True
        self.queue.put(None)

    def _run(self):
        while not self.closed and not self.stop.is_set():
            try:
                item = self.queue.get(timeout=.5)
            except queue.Empty:
                continue
            if item is None:
                break
            self._lookup(*item)

    def _lookup(self, key, args):
        try:
            result = self.market.search(*args)
        except BaseException as exc:  # Reported to the worker, never raised here.
            update = dict(state='error', error=exc, finished=self.clock())
        else:
            update = dict(state='done', result=result, finished=self.clock())
        with self.lock:
            if key in self.jobs:
                self.jobs[key].update(update)
