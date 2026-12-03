"""Craft timing option: stable fixed delays, or the main Settings delays for craft input only."""
import threading
import unittest
from unittest.mock import Mock, patch

from craftingexile.inventory_craft import CraftBackend
from craftingexile.inventory_reader import ReadOnlyReader
from craftingexile.inventory_transfer import TransferBackend
from craftingexile.windows import BackendError, WindowsBackend
from craftingexile.workflow import initialize
from craftingexile.workflow_actions import (STABLE_CRAFT_TIMINGS, craft_timing_mode, craft_timing_override,
                                            craft_timings, input_settings)
from craftingexile.workflow_live import LiveWorkflow

MINE = dict(click_delay=0.01, move_delay=0.02)


def live_with(override):
    live = LiveWorkflow.__new__(LiveWorkflow)
    live.input_settings = input_settings({})
    live.craft_timings = override
    live.bounds = [0, 0, 1920, 1080]
    live.desktop = Mock()
    return live


def craft_backend(stop):
    # The same settings craft_one gives a workflow craft.
    return CraftBackend(dict(clipboard_delay=.1, **STABLE_CRAFT_TIMINGS), {}, (100, 100), stop, Mock(), 'expected', Mock())


def adopt(live, reader):
    with patch('craftingexile.inventory_refill.LiveRefill.adopt', side_effect=lambda r: r), \
            patch('craftingexile.workflow_live.game_rect', return_value=live.bounds):
        reader._check = Mock()
        return live.adopt(reader)


class CraftTimingTests(unittest.TestCase):
    def test_new_and_existing_journals_default_to_stable(self):
        state = dict(catalog=dict(products=[]), workflow_config=dict(sell=True))
        initialize(state)
        self.assertEqual(state['workflow_config']['craft_timing'], 'stable')
        self.assertEqual(craft_timing_mode({}), 'stable')
        self.assertIsNone(craft_timing_override(state['workflow_config']))

    def test_stable_ignores_a_settings_copy(self):
        self.assertIsNone(craft_timing_override(dict(craft_timing='stable', craft_timings=MINE)))

    def test_mine_uses_the_copy_taken_at_resume(self):
        self.assertEqual(craft_timing_override(dict(craft_timing='mine', craft_timings=MINE)), MINE)

    def test_mine_without_a_valid_copy_refuses_instead_of_guessing(self):
        for config in (dict(craft_timing='mine'), dict(craft_timing='mine', craft_timings=dict(click_delay=.01))):
            with self.assertRaises(BackendError):
                craft_timing_override(config)

    def test_unknown_mode_is_refused(self):
        with self.assertRaises(BackendError):
            craft_timing_mode(dict(craft_timing='fast'))

    def test_settings_delays_are_validated(self):
        self.assertEqual(craft_timings(dict(click_delay=1, move_delay=.5, start_delay=3)),
                         dict(click_delay=1.0, move_delay=0.5))
        for bad in (0, .005, 6, float('nan'), float('inf'), True, '0.05', None):
            with self.subTest(bad=bad), self.assertRaises(BackendError):
                craft_timings(dict(click_delay=bad, move_delay=.05))

    def test_stable_keeps_the_fixed_craft_delays(self):
        reader = adopt(live_with(None), craft_backend(threading.Event()))
        self.assertEqual(reader.settings['click_delay'], .08)
        self.assertEqual(reader.settings['move_delay'], .12)

    def test_mine_changes_only_craft_input(self):
        stop = threading.Event()
        live = live_with(dict(MINE))
        craft = adopt(live, craft_backend(stop))
        self.assertEqual((craft.settings['click_delay'], craft.settings['move_delay']), (.01, .02))
        self.assertEqual(craft.settings['clipboard_delay'], .1)
        for reader in (ReadOnlyReader(stop), TransferBackend(stop, [(1, 1), (2, 2)])):
            before = {k: reader.settings.get(k) for k in ('click_delay', 'move_delay')}
            adopt(live, reader)
            self.assertEqual({k: reader.settings.get(k) for k in ('click_delay', 'move_delay')}, before)

    def test_fixed_safety_waits_do_not_follow_the_setting(self):
        # The pickup gap (1.0.22 missed click) and post-click wait (1.0.29 stale reads) stay class constants.
        reader = adopt(live_with(dict(MINE)), craft_backend(threading.Event()))
        self.assertEqual(reader.PICKUP_SETTLE, WindowsBackend.PICKUP_SETTLE)
        self.assertEqual(reader.APPLY_SETTLE, WindowsBackend.APPLY_SETTLE)
        self.assertNotIn('PICKUP_SETTLE', reader.settings)


if __name__ == '__main__':
    unittest.main()
