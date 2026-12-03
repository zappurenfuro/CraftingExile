import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from craftingexile import windows
from craftingexile.monitor_feed import project
from craftingexile.runner import ReplayBackend, run_craft
from craftingexile.workflow import DETAIL_LIMIT, EVENT_LIMIT, log, log_detail
from craftingexile.workflow_activity import merged_activity
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_perf import NULL, Perf, perf_of, publish
from test_runner import RECIPE, SETTINGS, item
from test_windows import FakeWindows


class Clock:
    def __init__(self): self.value = 0.0
    def __call__(self): return self.value


class PerfRecorderTests(unittest.TestCase):
    def test_summary_reports_counts_percentiles_and_counters(self):
        clock = Clock(); perf = Perf(clock)
        for ms in range(1, 101):
            perf.add('x', ms / 1000)
        perf.count('c'); perf.count('c', 2)
        summary = perf.summary()
        x = summary['metrics']['x']
        self.assertEqual((x['count'], x['p50_ms'], x['p95_ms'], x['max_ms'], x['last_ms']), (100, 50.0, 95.0, 100.0, 100.0))
        self.assertEqual(x['mean_ms'], 50.5)
        self.assertEqual(summary['counters'], {'c': 3})

    def test_bad_values_and_failing_clock_never_raise(self):
        perf = Perf(clock=Mock(side_effect=RuntimeError('clock')))
        for value in (float('nan'), -1, float('inf'), 'slow', None):
            perf.add('x', value)
        perf.count('c', 'many')
        with perf.time('t'):
            pass
        self.assertEqual(perf.metrics.get('x'), None)
        self.assertIsNotNone(perf.summary())

    def test_timer_counts_failures_and_reraises(self):
        clock = Clock(); perf = Perf(clock)
        with self.assertRaises(ValueError):
            with perf.time('step'):
                raise ValueError('boom')
        self.assertEqual(perf.counters, {'step.failed': 1})
        self.assertNotIn('step', perf.metrics)

    def test_only_real_recorders_are_used(self):
        self.assertIs(perf_of(Mock()), NULL)
        self.assertIs(perf_of(SimpleNamespace(perf='yes')), NULL)
        perf = Perf()
        self.assertIs(perf_of(SimpleNamespace(perf=perf)), perf)

    def test_publish_keeps_meaningful_previous_run(self):
        state = {'workflow': {'performance': {'capture': {'count': 1}}}}
        old = Perf(Clock())
        for _ in range(60): old.add('a', .01)
        publish(state, old, rotate=True)
        new = Perf(Clock()); new.add('b', .02)
        publish(state, new, rotate=True)
        performance = state['workflow']['performance']
        self.assertIn('a', performance['previous_timings']['metrics'])
        self.assertIn('b', performance['timings']['metrics'])
        self.assertEqual(performance['capture'], {'count': 1})
        # A short run is overwritten instead of replacing the useful previous run.
        publish(state, Perf(Clock()), rotate=True)
        self.assertIn('a', performance['previous_timings']['metrics'])


class CopyTimingTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeWindows()
        self.stop = threading.Event()
        self.logs = []
        patches = [patch('craftingexile.windows._api', return_value=self.fake),
                   patch('craftingexile.windows.foreground_is_game', side_effect=lambda *args: self.fake.focused)]
        for p in patches:
            p.start(); self.addCleanup(p.stop)

    def backend(self, perf=None, **settings):
        backend = windows.WindowsBackend({'hold_shift': True, 'stop_hotkey': 'F8', 'clipboard_delay': .03,
                                          'move_delay': 0, 'click_delay': 0, 'clipboard_timeout': .06, **settings},
                                         {'alteration': {'positions': [(10, 20)]},
                                          'augmentation': {'positions': [(30, 40)]}},
                                         (100, 200), self.stop, self.logs.append)
        backend._clipboard_clear = self.fake.clear
        backend._clipboard_text = lambda: self.fake.clipboard
        if perf is not None:
            backend.perf, backend.perf_scope = perf, 'craft'
        return backend

    def test_copy_text_is_used_as_soon_as_it_arrives_without_extra_input(self):
        plain = self.backend()
        plain.read_item()
        baseline = [e[:3] for e in self.fake.events]
        self.fake.events.clear(); self.fake.position = (0, 0)
        perf = Perf()
        timed = self.backend(perf)
        timed.read_item()
        self.assertEqual([e[:3] for e in self.fake.events], baseline)
        metrics = perf.summary()['metrics']
        self.assertEqual(metrics['craft.copy.total']['count'], 1)
        # The fake answers at the chord; the text is used on the first poll,
        # not after the former fixed 0.03 s clipboard_delay.
        self.assertLess(metrics['craft.copy.arrival']['max_ms'], 20)
        self.assertLess(metrics['craft.copy.idle_after_arrival']['max_ms'], 20)

    def test_timeout_records_resends_and_wait(self):
        perf = Perf()
        backend = self.backend(perf)
        with patch.object(self.fake, 'copy'), self.assertRaises(windows.ClipboardReadTimeout):
            backend.read_item()
        summary = perf.summary()
        # Budget 0.06 s + 0.03 s clipboard_delay leaves room for one quick resend.
        self.assertEqual(summary['counters'], {'craft.copy.resends': 1, 'craft.copy.timeouts': 1})
        self.assertEqual(summary['metrics']['craft.copy.timeout_wait']['count'], 1)
        self.assertNotIn('craft.copy.arrival', summary['metrics'])

    def test_currency_paths_are_named_by_selection_work(self):
        perf = Perf()
        backend = self.backend(perf)
        backend.apply_currency('alteration'); backend.confirm_action('alteration')
        backend.apply_currency('alteration'); backend.confirm_action('alteration')
        backend.apply_currency('augmentation'); backend.confirm_action('augmentation')
        backend.apply_currency('alteration')
        metrics = perf.summary()['metrics']
        self.assertEqual(metrics['craft.currency.reselect_read_stack']['count'], 2)
        self.assertEqual(metrics['craft.currency.retained']['count'], 1)
        self.assertEqual(metrics['craft.currency.reselect']['count'], 1)
        known = [line for line in self.logs if 'known stack count' in line]
        self.assertEqual(len(known), 1)
        self.assertTrue(windows.routine_log(known[0]))
        self.assertFalse(windows.routine_log('Copy not received yet; retrying (1/2) without applying currency.'))

    def test_no_recorder_means_no_probe(self):
        backend = self.backend()
        calls = []
        original = self.fake.GetClipboardSequenceNumber
        with patch.object(self.fake, 'GetClipboardSequenceNumber', side_effect=lambda: (calls.append(1), original())[1]):
            backend.read_item()
        # Baseline plus the first poll only; the timing probe is inactive.
        self.assertEqual(len(calls), 2)


class ClickMoveTests(CopyTimingTests):
    """1.0.22: one cursor move per click, reads in place, calibration unchanged."""

    def moves(self):
        return [e[1] for e in self.fake.events if e[0] == 'move']

    def traced(self, **settings):
        backend = self.backend(Perf(), move_delay=.12, **settings)
        waits = []
        real_wait = backend._wait
        backend._wait = lambda seconds, **kw: (waits.append(round(seconds, 3)), real_wait(0, **kw))[1]
        return backend, waits

    def test_randomized_actions_move_once_per_click_and_read_in_place(self):
        backend, waits = self.traced(random_click_position=True, click_radius=3)
        with patch('craftingexile.windows.random.randint', side_effect=[1, -1, 2, 2, -3, 0, 3, 3, 0, 1]):
            backend.apply_currency('alteration'); backend.read_item(); backend.confirm_action('alteration')
            # First use reads the stack size at its center, then one move per click.
            self.assertEqual(self.moves(), [(10, 20), (11, 19), (102, 202)])
            del waits[:]
            backend.apply_currency('alteration'); backend.read_item(); backend.confirm_action('alteration')
            self.assertEqual(self.moves()[3:], [(97, 200)])  # retained: one short in-item move
            self.assertIn(windows.WindowsBackend.JITTER_SETTLE, waits)
            self.assertNotIn(.12, waits)
            backend.apply_currency('augmentation')
        self.assertEqual(self.moves()[4:], [(30, 40), (33, 43), (100, 201)])
        clicks = [e[3] for e in self.fake.events if e[0] == 'mouse' and e[2]]
        self.assertEqual(clicks, [(11, 19), (102, 202), (97, 200), (33, 43), (100, 201)])
        self.assertTrue(all(max(abs(a - b) for a, b in zip(p, n)) <= 3
                            for p, n in zip(clicks, [(10, 20), (100, 200), (100, 200), (30, 40), (100, 200)])))
        self.assertEqual(backend.currencies['alteration']['positions'], [(10, 20)])
        self.assertEqual(backend.item_position, (100, 200))

    def test_exact_clicks_need_no_moves_for_retained_actions(self):
        backend, waits = self.traced()
        backend.apply_currency('alteration'); backend.read_item(); backend.confirm_action('alteration')
        backend.apply_currency('alteration'); backend.read_item()
        self.assertEqual(self.moves(), [(10, 20), (100, 200)])
        self.assertEqual(waits.count(.12), 3)  # two moves plus the currency pickup wait

    def test_moved_mouse_still_stops_an_in_place_read(self):
        backend, _ = self.traced(random_click_position=True, click_radius=3)
        with patch('craftingexile.windows.random.randint', return_value=2):
            backend.apply_currency('alteration')
        self.fake.position = (101, 201)  # User nudged the mouse after the click.
        with self.assertRaisesRegex(windows.BackendError, 'mouse moved'):
            backend.read_item()


class LiveRereadTests(unittest.TestCase):
    def test_quick_rereads_accept_the_first_changed_text(self):
        reads = iter([item(5), item(5), item(5), item(5), item(20), item(60)])
        backend = SimpleNamespace(is_live=True, item_position=(1, 1), currencies={}, perf=Perf(),
                                  read_item=lambda position=None: next(reads),
                                  apply_currency=lambda key, position=None: None)
        with patch('craftingexile.runner.key_pressed', return_value=False):
            result = run_craft(backend, RECIPE, [], {**SETTINGS, 'start_delay': 0})
        self.assertEqual(result['status'], 'success', result['message'])
        counters = backend.perf.summary()['counters']
        self.assertEqual(counters['craft.unchanged.rereads'], 3)
        self.assertNotIn('craft.unchanged.consumption_checks', counters)


class CompactJournalTests(unittest.TestCase):
    def test_compact_save_has_identical_content(self):
        import json, tempfile
        from pathlib import Path
        from craftingexile.storage import atomic_json
        value = {'workflow': {'events': [{'message': 'Ünïcode ok'}]}, 'n': [1, 2]}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'inventory.json'
            atomic_json(path, value, compact=True)
            text = path.read_text(encoding='utf-8')
        self.assertNotIn('\n', text)
        self.assertEqual(json.loads(text), value)


class RunnerTimingTests(unittest.TestCase):
    def run_with_perf(self, frames, **kwargs):
        backend = ReplayBackend(frames, **kwargs)
        backend.perf = Perf()
        events = []
        result = run_craft(backend, RECIPE, [], SETTINGS, on_event=events.append)
        return backend.perf.summary(), events, result

    def test_actions_are_timed_and_roll_lines_marked(self):
        summary, events, result = self.run_with_perf([item(5), item(20), item(60)])
        self.assertEqual(result['status'], 'success')
        metrics = summary['metrics']
        self.assertEqual(metrics['craft.action.total']['count'], 2)
        self.assertEqual(metrics['craft.action.cycle']['count'], 1)
        self.assertEqual(metrics['craft.action.first_read']['count'], 2)
        logs = [e for e in events if e['type'] == 'log']
        self.assertTrue(all(e.get('detail') for e in logs if e['message'].startswith(('Using ', 'Magic weight', 'Currency weight'))))
        self.assertFalse(any(e.get('detail') for e in logs if e['message'].startswith(('Start crafting', 'Total currency', 'Craft time'))))

    def test_unchanged_reads_are_counted(self):
        summary, _, result = self.run_with_perf([item(5), item(5)])
        self.assertEqual(result['status'], 'error')
        self.assertEqual(summary['counters'], {'craft.unchanged.consumption_checks': 1,
                                               'craft.unchanged.first_read': 1, 'craft.unchanged.rereads': 2})


class ActivityStreamTests(unittest.TestCase):
    def test_detail_lines_cannot_push_out_durable_events(self):
        state = {'catalog': {'products': []}}
        log(state, 'Listed product')
        for i in range(EVENT_LIMIT + 50):
            log_detail(state, 'roll ' + str(i))
        flow = state['workflow']
        self.assertEqual(flow['events'][0]['message'], 'Listed product')
        self.assertEqual(len(flow['craft_events']), DETAIL_LIMIT)
        log(state, 'Sold product')
        shown = [e['message'] for e in merged_activity(flow, 5)]
        self.assertEqual(shown, ['roll 2046', 'roll 2047', 'roll 2048', 'roll 2049', 'Sold product'])

    def test_old_unsequenced_events_stay_first_and_monitor_uses_merge(self):
        state = {'catalog': {'products': []}, 'workflow': {'events': [{'time': 't0', 'message': 'old'}]}}
        log_detail(state, 'roll'); log(state, 'new')
        flow = state['workflow']
        self.assertEqual([e['message'] for e in merged_activity(flow, 10)], ['old', 'roll', 'new'])
        self.assertEqual([e['message'] for e in project(state)['events']], ['old', 'roll', 'new'])


class EngineTimingTests(unittest.TestCase):
    def engine(self, persist):
        state = {'catalog': {'products': []}}
        live = SimpleNamespace(perf=Perf())
        market = SimpleNamespace()
        return WorkflowEngine(state, threading.Event(), persist, live, market), state, live, market

    def test_saves_are_timed_and_publish_is_throttled(self):
        saved = []
        engine, state, live, market = self.engine(saved.append)
        self.assertIs(market.perf, live.perf)
        with patch('craftingexile.workflow_engine.publish', wraps=publish) as published:
            engine.persist(state); engine.persist(state)
            self.assertEqual(published.call_count, 1)
            live.perf.clock = lambda: 1e9  # Far later on the recorder's clock.
            engine.persist(state)
            self.assertEqual(published.call_count, 2)
        self.assertEqual(len(saved), 3)
        self.assertIn('timings', state['workflow']['performance'])
        self.assertEqual(live.perf.metrics['journal.save']['count'], 3)

    def test_failed_save_still_raises(self):
        engine, state, live, _ = self.engine(Mock(side_effect=OSError('disk')))
        with self.assertRaises(OSError):
            engine.persist(state)
        self.assertEqual(live.perf.counters['journal.save.failed'], 1)

    def test_mock_live_keeps_the_original_persist(self):
        persist = Mock()
        engine = WorkflowEngine({'catalog': {'products': []}}, threading.Event(), persist, Mock(), Mock())
        self.assertIs(engine.persist, persist)


if __name__ == '__main__':
    unittest.main()
