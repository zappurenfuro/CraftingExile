"""Fallbacks when currency leaves the item text unchanged (1.0.23)."""
import unittest
from unittest.mock import patch

from craftingexile.core import Decision
from craftingexile.runner import run_craft
from test_runner import RECIPE, SETTINGS, item


class ScriptedBackend:
    """Live-like backend: item reads and stack verdicts follow a script."""
    is_live = True
    item_position = (1, 1)
    currencies = {}

    def __init__(self, reads, verdicts):
        self.reads, self.verdicts = list(reads), list(verdicts)
        self.applied, self.confirmed, self.classified = [], [], []

    def read_item(self, position=None):
        return self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]

    def apply_currency(self, key, position=None):
        self.applied.append(key)

    def classify_unchanged(self, key, position=None):
        self.classified.append(key)
        return self.verdicts.pop(0)

    def confirm_action(self, key, position=None):
        self.confirmed.append(key)


def augment_until_changed(item_, raw, decision):
    # Force the always-changing currency from the 1.0.22 stop.
    return Decision('success', 'done') if '+20 ' in raw else Decision('augmentation', 'open suffix')


def run(backend):
    events = []
    with patch('craftingexile.runner.key_pressed', return_value=False), \
            patch('craftingexile.runner.UNCHANGED_WINDOW', 60), patch('craftingexile.runner.UNCHANGED_PAUSE', 0), \
            patch('craftingexile.runner.UNCHANGED_MAX_REREADS', 2), \
            patch('craftingexile.runner.LATE_UPDATE_WINDOW', .3):
        result = run_craft(backend, RECIPE, [], {**SETTINGS, 'start_delay': 0}, on_event=events.append,
                           decision_hook=augment_until_changed)
    return result, events


class FallbackTests(unittest.TestCase):
    def test_unused_augmentation_is_applied_again_and_crafting_continues(self):
        # 1.0.22: the click was ignored, the stack stayed at 1295, the item
        # never changed. Now: proven unused -> try again -> success.
        # Reads: start, after click, two re-reads, fresh proof; then the retry's read.
        backend = ScriptedBackend([item(5)] * 5 + [item(20)], ['not_consumed'])
        result, events = run(backend)
        self.assertEqual(result['status'], 'success', result['message'])
        self.assertEqual(backend.applied, ['augmentation', 'augmentation'])
        self.assertEqual(result['counts'], {'augmentation': 1})
        self.assertEqual(backend.confirmed, ['augmentation'])  # only the use that changed the item
        self.assertTrue(any('trying again (1/3)' in e.get('message', '') for e in events))

    def test_item_change_after_unused_verdict_stops(self):
        # The stack says unused but a fresh copy shows a change: contradictory,
        # so no second click.
        backend = ScriptedBackend([item(5), item(5), item(5), item(20)], ['not_consumed'])
        backend.read_item = lambda position=None, reads=iter([item(5), item(5), item(5), item(5), item(20)]): next(reads)
        result, _ = run(backend)
        self.assertEqual(result['status'], 'error')
        self.assertIn('changed although its currency stack did not', result['message'])
        self.assertEqual(backend.applied, ['augmentation'])

    def test_used_augmentation_with_late_update_waits_instead_of_spending(self):
        reads = iter([item(5)] * 5 + [item(20)] * 5)
        backend = ScriptedBackend([], ['consumed'])
        backend.read_item = lambda position=None: next(reads)
        result, events = run(backend)
        self.assertEqual(result['status'], 'success', result['message'])
        self.assertEqual(backend.applied, ['augmentation'])
        self.assertTrue(any('update arrived late' in e.get('message', '') for e in events))

    def test_used_augmentation_without_any_change_stops(self):
        backend = ScriptedBackend([item(5)], ['consumed'])
        result, _ = run(backend)
        self.assertEqual(result['status'], 'error')
        self.assertIn('was used but the item did not change', result['message'])
        self.assertEqual(backend.applied, ['augmentation'])

    def test_unknown_verdict_still_stops(self):
        backend = ScriptedBackend([item(5)], ['unknown'])
        result, _ = run(backend)
        self.assertEqual(result['status'], 'error')
        self.assertIn('consumption could not be confirmed', result['message'])
        self.assertEqual(backend.applied, ['augmentation'])


if __name__ == '__main__':
    unittest.main()
