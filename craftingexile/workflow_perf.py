"""In-memory workflow timings. Recording never raises into the caller.

The workflow worker records most timings; the background quote thread
records trade request timings, so updates are locked. The engine copies a small summary
into ``workflow.performance.timings`` before an ordinary journal save, so no
extra file, reader or writer is involved.
"""
import math
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone

SAMPLES = 512


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Perf:
    enabled = True

    def __init__(self, clock=time.perf_counter):
        self.clock = clock
        self.started = _stamp()
        self.metrics = {}
        self.counters = {}
        self._lock = threading.Lock()

    def now(self):
        try:
            return self.clock()
        except Exception:
            return 0.0

    def add(self, name, seconds):
        try:
            value = float(seconds)
            if not math.isfinite(value) or value < 0:
                return
            with self._lock:
                metric = self.metrics.get(name)
                if metric is None:
                    metric = self.metrics[name] = dict(count=0, total=0.0, max=0.0, recent=deque(maxlen=SAMPLES))
                metric['count'] += 1
                metric['total'] += value
                metric['max'] = max(metric['max'], value)
                metric['recent'].append(value)
        except Exception:
            pass

    def since(self, name, started):
        self.add(name, self.now() - started)

    def count(self, name, amount=1):
        try:
            amount = int(amount)
            with self._lock:
                self.counters[name] = self.counters.get(name, 0) + amount
        except Exception:
            pass

    @contextmanager
    def time(self, name):
        """Record successful durations; count failures separately."""
        started = self.now()
        try:
            yield
        except BaseException:
            self.count(name + '.failed')
            raise
        else:
            self.since(name, started)

    def summary(self):
        try:
            with self._lock:
                snapshot = {name: dict(metric, recent=list(metric['recent'])) for name, metric in self.metrics.items()}
                counters = dict(self.counters)
            metrics = {}
            for name, metric in sorted(snapshot.items()):
                recent = sorted(metric['recent'])
                pick = lambda q: recent[min(len(recent) - 1, max(0, math.ceil(q * len(recent)) - 1))]
                metrics[name] = dict(count=metric['count'],
                                     mean_ms=round(1000 * metric['total'] / metric['count'], 1),
                                     p50_ms=round(1000 * pick(.5), 1), p95_ms=round(1000 * pick(.95), 1),
                                     max_ms=round(1000 * metric['max'], 1),
                                     last_ms=round(1000 * metric['recent'][-1], 1))
            return dict(started=self.started, updated=_stamp(), samples=SAMPLES,
                        metrics=metrics, counters=dict(sorted(counters.items())))
        except Exception:
            return None


class NullPerf:
    enabled = False

    def now(self): return 0.0
    def add(self, name, seconds): pass
    def since(self, name, started): pass
    def count(self, name, amount=1): pass
    def summary(self): return None

    @contextmanager
    def time(self, name):
        yield


NULL = NullPerf()


def perf_of(owner):
    # Only a real recorder counts; test doubles may invent a ``perf`` attribute.
    perf = vars(owner).get('perf') if hasattr(owner, '__dict__') else None
    return perf if isinstance(perf, (Perf, NullPerf)) else NULL


ROTATE_MIN_SAMPLES = 50


def _samples(summary):
    try:
        return sum(m.get('count', 0) for m in summary.get('metrics', {}).values())
    except Exception:
        return 0


def publish(state, perf, rotate):
    """Copy the summary into the journal.

    On a run's first publish, ``rotate`` keeps the earlier run's summary as
    ``previous_timings`` for before/after comparison, unless that run was too
    short to be useful.
    """
    try:
        summary = perf.summary()
        if summary is None:
            return False
        performance = state.setdefault('workflow', {}).setdefault('performance', {})
        if rotate and _samples(performance.get('timings')) >= ROTATE_MIN_SAMPLES:
            performance['previous_timings'] = performance['timings']
        performance['timings'] = summary
        return True
    except Exception:
        return False
