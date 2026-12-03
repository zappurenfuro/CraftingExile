"""Tests for named saved profiles, legacy 1.0.38 import, and live switching."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from craftingexile import profiles
from craftingexile.cluster_window import ClusterWindow
from craftingexile.storage import default_state
from craftingexile.workflow import initialize


def _make_legacy_1038_folder(folder: Path, *, calibrated: bool = True, active_status: str = 'paused'):
    (folder / 'userdata').mkdir(parents=True, exist_ok=True)
    (folder / 'workflow-data').mkdir(parents=True, exist_ok=True)
    state = default_state()
    state['settings']['advanced_copy'] = False
    state['currencies']['alteration']['positions'] = [[111, 222], [111, 260]]
    state['currencies']['alteration']['limit'] = 500
    state['item_position'] = [333, 444]

    bounds = [-1920, 0, 0, 1080]
    grid = {'first': [-1800, 150], 'last': [-1250, 700]}
    inv = {
        'schema': 1,
        'grid': copy.deepcopy(grid),
        'snapshots': {},
        'catalog': {'version': 1, 'products': [], 'recipes': [], 'excluded_outcomes': []},
        'craft_config': {
            'total_limit': 5000,
            'currencies': {k: {'positions': list(v['positions']), 'limit': v['limit']}
                           for k, v in state['currencies'].items()},
        },
        'currency_positions_sync_version': 1,
    }
    initialize(inv)
    inv['workflow_config'].update(
        sell=True, refill=True, reprice=True,
        account='TestExile#1234', league='Keepers',
        max_crafts=25, max_currency=5000,
        viewport={'origin': [-1920, 0], 'size': [1920, 1080], 'bounds': bounds},
    )
    inv['workflow'].update(status=active_status, crafts=12)
    if calibrated:
        inv['empty_reference'] = {
            'version': 1, 'id': 'ref-1', 'grid': copy.deepcopy(grid),
            'window_rect': bounds, 'accepted': True, 'verified': True, 'image': '',
        }
        inv['transfer_setup'] = {
            'point': [-500, 650], 'neutral': [-900, 100],
            'reference': {'accepted': True, 'grid': copy.deepcopy(grid), 'window_rect': bounds,
                          'point': [-500, 650], 'neutral': [-900, 100]},
        }
        inv['refill_tabs'] = {
            key: {'accepted': True, 'grid': copy.deepcopy(grid), 'window_rect': bounds, 'point': [-1700, 120]}
            for key in ('3', '4', 'currency')
        }
        inv['setup_audit'] = {'finished': '2026-12-01T00:00:00+00:00', 'staging_empty': True, 'window_rect': bounds}

    (folder / 'userdata' / 'state.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
    (folder / 'workflow-data' / 'inventory.json').write_text(json.dumps(inv, indent=2), encoding='utf-8')
    return state, inv


class ProfileStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'app'
        self.root.mkdir()
        self.source = Path(self.temp.name) / 'duo-1038'

    def tearDown(self):
        self.temp.cleanup()

    def test_fresh_root_has_virtual_default_without_creating_files(self):
        self.assertFalse(profiles.has_profiles(self.root))
        active, items = profiles.list_profiles(self.root)
        self.assertEqual(active, 'default')
        self.assertEqual([x['name'] for x in items], ['Default'])
        self.assertFalse(profiles.has_profiles(self.root))

    def test_create_switch_rename_and_delete_profiles(self):
        created = profiles.create_profile(self.root, 'Farm B', duplicate=False, activate=True)
        self.assertEqual(created['name'], 'Farm B')
        active, items = profiles.list_profiles(self.root)
        self.assertEqual(active, created['slug'])
        self.assertEqual([x['name'] for x in items], ['Default', 'Farm B'])

        # Mutate Farm B state, switch back to Default, verify isolation.
        state_file = self.root / 'userdata' / 'state.json'
        data = json.loads(state_file.read_text(encoding='utf-8'))
        data['currencies']['chaos']['positions'] = [[99, 88]]
        state_file.write_text(json.dumps(data), encoding='utf-8')

        profiles.switch_profile(self.root, 'default')
        default_data = json.loads(state_file.read_text(encoding='utf-8'))
        self.assertEqual(default_data['currencies']['chaos']['positions'], [])

        profiles.switch_profile(self.root, created['slug'])
        reloaded = json.loads(state_file.read_text(encoding='utf-8'))
        self.assertEqual(reloaded['currencies']['chaos']['positions'], [[99, 88]])

        profiles.rename_profile(self.root, created['slug'], 'Farm B Renamed')
        active, items = profiles.list_profiles(self.root)
        self.assertEqual(next(x['name'] for x in items if x['slug'] == active), 'Farm B Renamed')

        with self.assertRaises(profiles.ProfileError):
            profiles.delete_profile(self.root, active)
        profiles.switch_profile(self.root, 'default')
        profiles.delete_profile(self.root, created['slug'])
        _, items = profiles.list_profiles(self.root)
        self.assertEqual([x['slug'] for x in items], ['default'])

    def test_import_1038_preserves_config_and_never_modifies_source(self):
        _make_legacy_1038_folder(self.source, calibrated=True)
        before_state = (self.source / 'userdata' / 'state.json').read_bytes()
        before_inv = (self.source / 'workflow-data' / 'inventory.json').read_bytes()

        entry = profiles.import_profile(self.root, self.source, 'Duo 1.0.38', activate=True)
        self.assertEqual(entry['name'], 'Duo 1.0.38')
        # Source is strictly untouched.
        self.assertEqual((self.source / 'userdata' / 'state.json').read_bytes(), before_state)
        self.assertEqual((self.source / 'workflow-data' / 'inventory.json').read_bytes(), before_inv)

        active_state = json.loads((self.root / 'userdata' / 'state.json').read_text(encoding='utf-8'))
        active_inv = json.loads((self.root / 'workflow-data' / 'inventory.json').read_text(encoding='utf-8'))
        self.assertEqual(active_state['currencies']['alteration']['positions'], [[111, 222], [111, 260]])
        self.assertEqual(active_inv['workflow_config']['account'], 'TestExile#1234')
        self.assertEqual(active_inv['workflow_config']['league'], 'Keepers')
        self.assertTrue(active_inv['cluster_setup']['completed'])
        self.assertTrue(active_inv['cluster_setup']['dismissed'])

    def test_import_rejects_active_workflow_status(self):
        _make_legacy_1038_folder(self.source, calibrated=True, active_status='running')
        with self.assertRaises(profiles.ProfileError):
            profiles.import_profile(self.root, self.source, 'Duo 1.0.38')


class ProfileWindowIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'app'
        self.root.mkdir()
        self.source = Path(self.temp.name) / 'duo-1038'
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(self.root / 'userdata')})
        self.env.start()
        self.hotkeys = patch.object(ClusterWindow, 'poll_hotkeys'); self.hotkeys.start()
        self.guard = patch.object(ClusterWindow, 'guard_tick'); self.guard.start()
        self.window = ClusterWindow(self.root / 'workflow-data' / 'inventory.json')
        for timer in (self.window.hotkeys, self.window.guard_timer, self.window.status_timer):
            timer.stop()

    def tearDown(self):
        self.window.workflow_busy = False
        self.window.close(); self.window.deleteLater(); self.app.processEvents()
        self.hotkeys.stop(); self.guard.stop(); self.env.stop(); self.temp.cleanup()

    def test_window_switches_between_fresh_and_imported_duo_1038(self):
        _make_legacy_1038_folder(self.source, calibrated=True)
        entry = profiles.import_profile(self.root, self.source, 'Duo 1.0.38', activate=False)
        self.window.refresh_profile_controls()
        self.assertEqual(self.window.profile_combo.count(), 2)

        self.assertTrue(self.window.switch_profile(entry['slug']))
        self.assertEqual(self.window.state_data['currencies']['alteration']['positions'], [[111, 222], [111, 260]])
        self.assertEqual(self.window.inventory['workflow_config']['account'], 'TestExile#1234')
        self.assertEqual(self.window.workspace.currentIndex(), 5)

        self.assertTrue(self.window.switch_profile('default'))
        self.assertEqual(self.window.state_data['currencies']['alteration']['positions'], [])
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)

    def test_compact_toggle_preserves_cluster_narrow_minimum_size(self):
        self.assertEqual(self.window.minimumSize().width(), 480)
        self.window.set_compact(True)
        self.window.set_compact(False)
        self.assertEqual(self.window.minimumSize().width(), 480)
        self.assertEqual(self.window.minimumSize().height(), 600)


class Phase1AuditFixTests(unittest.TestCase):
    def test_veiled_prefix_and_suffix_are_counted_in_affix_slots(self):
        from craftingexile.core import parse_item
        raw = (
            'Item Class: Rings\nRarity: Rare\nDoom Band\nRuby Ring\n--------\n'
            'Item Level: 84\n--------\n'
            '{ Prefix Modifier "Healthy" (Tier: 1) }\n+70 to maximum Life\n'
            '{ Prefix Modifier "Veiled" }\nVeiled Prefix\n'
            '{ Suffix Modifier "Veiled" }\nVeiled Suffix\n'
        )
        item = parse_item(raw)
        self.assertEqual(item.prefix_count, 2)
        self.assertEqual(item.suffix_count, 1)
        self.assertTrue(item.affixes_known)

    def test_append_file_handles_transient_permission_error(self):
        from craftingexile.app import MainWindow
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'run.log'
            real_open = Path.open
            calls = {'n': 0}

            def flaky_open(self_path, *args, **kwargs):
                calls['n'] += 1
                if calls['n'] == 1:
                    raise PermissionError('transient antivirus lock')
                return real_open(self_path, *args, **kwargs)

            with patch.object(Path, 'open', flaky_open):
                MainWindow._append_file(target, 'line one\n')
            self.assertEqual(target.read_text(encoding='utf-8'), 'line one\n')
            self.assertEqual(calls['n'], 2)


if __name__ == '__main__':
    unittest.main()
