"""Explicit per-profile advanced copies, without any real game input."""
import threading
import unittest
from unittest.mock import Mock, patch

from craftingexile.inventory_reader import ReadOnlyReader, copy_mode
from craftingexile.inventory_transfer import TransferBackend, run_leg, new_session
from craftingexile.inventory_refill import LiveRefill
from craftingexile.inventory_craft import CraftBackend, craft_one
from craftingexile.workflow_live import PriceInput
from craftingexile.windows import BackendError
from test_inventory_craft import craft_state, Factory, NORMAL, MAGIC, PRODUCT


class ClusterCopyTests(unittest.TestCase):
    def test_explicit_boolean_profile_only(self):
        for state in ({}, {'workflow_config': {}}, {'workflow_config': {'advanced_copy': 'true'}},
                      {'workflow_config': {'advanced_copy': False}}):
            self.assertFalse(copy_mode(state))
        self.assertTrue(copy_mode({'workflow_config': {'advanced_copy': True}}))

    def test_advanced_reader_sends_ctrl_alt_c_and_releases_every_key(self):
        from test_windows import FakeWindows
        fake = FakeWindows()
        reader = ReadOnlyReader(threading.Event(), advanced_copy=True)
        with patch('craftingexile.windows._api', return_value=fake), \
             patch('craftingexile.windows.foreground_is_game', return_value=True), \
             patch.object(reader, '_clipboard_clear', side_effect=fake.clear), \
             patch.object(reader, '_clipboard_text', side_effect=lambda: fake.clipboard), \
             patch.object(reader, '_wait', side_effect=lambda *a, **k: reader._check()), \
             patch('ctypes.WinDLL', side_effect=AssertionError('Real Windows input forbidden')):
            reader.read((100, 200))
            reader.close()
        self.assertEqual({e[1] for e in fake.events if e[0] == 'key'}, {0x11, 0x12, ord('C')})
        self.assertFalse(any(e[0] == 'mouse' for e in fake.events))
        self.assertEqual(fake.keys, set())
        for key in (0x10, 0x1B, ord('V')):
            with self.assertRaises(BackendError):
                reader._key(key, True)
        with self.assertRaises(BackendError):
            ReadOnlyReader(threading.Event())._key(0x12, True)

    def test_transfer_requires_explicit_advanced_copy_opt_in(self):
        reader = TransferBackend(threading.Event(), [(1, 1), (2, 2)], advanced_copy=True)
        with patch.object(reader, '_copy', return_value='copied') as copied:
            self.assertEqual(reader.read((1, 1)), 'copied')
            copied.assert_called_once_with((1, 1), advanced=True)
        reader.route.pop(0)
        with self.assertRaisesRegex(BackendError, 'between pickup and placement'):
            reader.read((2, 2))

    def test_workflow_propagates_same_mode_to_scan_transfer_merchant_and_craft(self):
        stop = threading.Event()
        live = LiveRefill({'workflow_config': {'advanced_copy': True}}, stop)
        readers = [ReadOnlyReader(stop), TransferBackend(stop, [(1, 1), (2, 2)]), PriceInput(stop),
                   CraftBackend({}, {}, (1, 1), stop, Mock(), 'expected', Mock())]
        for reader in readers:
            reader._check = Mock()
            live.adopt(reader)
            self.assertIs(reader.settings['advanced_copy'], True)
        live.state['workflow_config']['advanced_copy'] = False
        for reader in readers:
            live.adopt(reader)
            self.assertIs(reader.settings['advanced_copy'], False)

    def test_craft_uses_profile_mode_and_never_changes_it_mid_job(self):
        state = craft_state()
        state['workflow_config'] = {'advanced_copy': True}
        state['transfer_session']['advanced_copy'] = True
        factory = Factory([NORMAL, MAGIC, PRODUCT])
        settings = []
        def make(*args):
            settings.append(args[0])
            return factory(*args)
        result = craft_one(state, threading.Event(), lambda s: None,
                           backend_factory=make, preflight=lambda s, b: None)
        self.assertEqual(result['status'], 'success')
        self.assertIs(settings[0]['advanced_copy'], True)
        state = craft_state()
        state['workflow_config'] = {'advanced_copy': True}
        state['transfer_session']['advanced_copy'] = False
        with self.assertRaisesRegex(ValueError, 'item-copy setting changed'):
            craft_one(state, threading.Event(), lambda s: None, backend_factory=Mock())
        with self.assertRaisesRegex(ValueError, 'item-copy setting changed'):
            run_leg(state, 2, Mock(), Mock(), Mock())

    def test_merchant_scan_uses_explicit_profile_mode(self):
        from craftingexile.merchant import live_scan
        from test_inventory_merchant import config as merchant_config
        config = merchant_config()
        with patch('craftingexile.merchant.ReadOnlyReader') as factory, \
             patch('craftingexile.merchant.verify_identity', side_effect=BackendError('wrong panel')):
            with self.assertRaises(BackendError):
                live_scan(config, {}, threading.Event(), advanced_copy=True)
            self.assertIs(factory.call_args.kwargs['advanced_copy'], True)

    def test_old_copy_mode_snapshot_cannot_start_a_new_job(self):
        state = craft_state()
        state['workflow_config'] = {'advanced_copy': True}
        state['snapshots']['3']['advanced_copy'] = False
        session = state['transfer_session']
        job = dict(status='Preview available', source=session['source'],
                   destination=session['destination'], recipe=session['recipe'])
        with self.assertRaisesRegex(ValueError, 'Rescan the bases tab'):
            new_session(state, job)


if __name__ == '__main__':
    unittest.main()
