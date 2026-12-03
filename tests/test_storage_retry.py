import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from craftingexile import storage
from craftingexile.storage import atomic_json, last_save_retries
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_perf import Perf
from types import SimpleNamespace


class FakeClock:
    def __init__(self): self.now = 0.0
    def __call__(self): return self.now
    def sleep(self, seconds): self.now += seconds


def refusing(times, error=None):
    real = os.replace
    calls = []
    def replace(src, dst):
        calls.append((src, dst))
        if len(calls) <= times:
            raise error or PermissionError(13, 'Access is denied')
        return real(src, dst)
    return replace, calls


class AtomicJsonRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'inventory.json'
        atomic_json(self.path, {'version': 'old'})
        last_save_retries()
        self.clock = FakeClock()

    def save(self, value, **kwargs):
        return atomic_json(self.path, value, sleep=self.clock.sleep, clock=self.clock, **kwargs)

    def test_brief_refusal_is_retried_and_saves_the_new_file(self):
        replace, calls = refusing(3)
        with patch('craftingexile.storage.os.replace', side_effect=replace):
            self.assertEqual(self.save({'version': 'new'}), 3)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'new'})
        self.assertEqual(len(calls), 4)
        self.assertEqual(last_save_retries(), 3)
        self.assertEqual(last_save_retries(), 0)  # Read once.
        self.assertLess(self.clock.now, storage.REPLACE_RETRY_SECONDS)

    def test_lasting_refusal_raises_within_budget_and_keeps_old_file(self):
        replace, calls = refusing(10_000)
        with patch('craftingexile.storage.os.replace', side_effect=replace):
            with self.assertRaises(PermissionError):
                self.save({'version': 'new'})
        self.assertLessEqual(self.clock.now, storage.REPLACE_RETRY_SECONDS)
        self.assertGreater(len(calls), 3)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'old'})

    def test_other_errors_are_not_retried(self):
        replace, calls = refusing(1, OSError(28, 'No space left on device'))
        with patch('craftingexile.storage.os.replace', side_effect=replace):
            with self.assertRaises(OSError):
                self.save({'version': 'new'})
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.clock.now, 0)

    def test_refused_temporary_write_is_retried(self):
        real = Path.write_text
        calls = []
        def write_text(target, *args, **kwargs):
            calls.append(target)
            if len(calls) == 1:
                raise PermissionError(13, 'Access is denied')
            return real(target, *args, **kwargs)
        with patch.object(Path, 'write_text', write_text):
            self.assertEqual(self.save({'version': 'new'}), 1)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf-8')), {'version': 'new'})

    def test_engine_counts_retried_saves(self):
        perf = Perf()
        state = {'catalog': {'products': []}}
        engine = WorkflowEngine(state, threading.Event(), lambda s: self.save({'version': 'new'}),
                                SimpleNamespace(perf=perf), SimpleNamespace())
        replace, _ = refusing(2)
        with patch('craftingexile.storage.os.replace', side_effect=replace):
            engine.persist(state)
        engine.persist(state)
        self.assertEqual(perf.counters['journal.save_retries'], 2)
        self.assertEqual(perf.counters['journal.saves_retried'], 1)


if __name__ == '__main__':
    unittest.main()
