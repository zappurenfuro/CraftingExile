"""Unit tests for Phase 2 UI/runtime polish and future-proof Monitor publishing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from craftingexile.app import MainWindow
from craftingexile.core import parse_item
from craftingexile.demo import DEMO_ITEMS
from craftingexile.monitor_feed import Publisher, default_feed, project, publish_status, resolve_feed
from craftingexile.monitor_app import MonitorWindow, local_time
from craftingexile.workspaces import reset_settings


class MonitorFutureBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_resolve_feed_uses_shared_feed_for_live_packaged_builds_including_dev(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Packaged live dev/future build publishes to shared default_feed()
            self.assertEqual(resolve_feed(root, dev=True, frozen=True, platform='windows', env={}), default_feed())
            self.assertEqual(resolve_feed(root, dev=False, frozen=True, platform='windows', env={}), default_feed())
            # Headless self-test (--self-test) stays isolated even when frozen
            self.assertEqual(resolve_feed(root, dev=True, frozen=True, platform='offscreen', env={}),
                             root / 'monitor' / 'status.json')
            # Source dev run stays isolated
            self.assertEqual(resolve_feed(root, dev=True, frozen=False, platform='windows', env={}),
                             root / 'monitor' / 'status.json')
            # Explicit env override wins
            override = root / 'custom.json'
            self.assertEqual(resolve_feed(root, dev=True, frozen=True, platform='windows',
                                          env={'CRAFTINGEXILE_MONITOR_FEED': str(override)}), override)

    def test_monitor_renders_profile_name_and_no_em_dash(self):
        self.assertEqual(local_time('invalid'), '-')
        with tempfile.TemporaryDirectory() as tmp:
            feed = Path(tmp) / 'status.json'
            pub = Publisher(feed)
            snapshot = project(dict(
                catalog={'products': [], 'recipes': []},
                workflow=dict(status='paused', reason='Ready', phase='idle', job=None,
                              crafts=1, counts={}, attempts={}, events=[], listings=[], sales=[]),
            ))
            self.assertTrue(publish_status(pub, snapshot, 1700000000, 'CraftingExileWorkflow-1.3.6-dev',
                                           running=True, profile='Duo 1.0.38'))
            win = MonitorWindow(feed)
            try:
                win.timer.stop()
                win.refresh()
                self.assertIn('CraftingExileWorkflow-1.3.6-dev', win.footer.text())
                self.assertIn('Duo 1.0.38', win.footer.text())
                self.assertNotIn('\u2014', win.footer.text())
            finally:
                win.close(); win.deleteLater(); self.app.processEvents()


class Phase2UiPolishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(Path(self.temp.name) / 'userdata')})
        self.env.start()
        self.window = MainWindow()
        self.window.hotkeys.stop()

    def tearDown(self):
        self.window.close(); self.window.deleteLater(); self.app.processEvents()
        self.env.stop(); self.temp.cleanup()

    def test_start_hotkey_requires_game_or_app_focus_but_stop_stays_global(self):
        self.window.last_keys = {}
        with patch('craftingexile.app.key_pressed', side_effect=lambda k: k == 'F6'), \
             patch.object(self.window, '_hotkey_target_active', return_value=False), \
             patch.object(self.window, 'start_run') as start:
            self.window.poll_hotkeys()
            start.assert_not_called()

        self.window.last_keys = {}
        with patch('craftingexile.app.key_pressed', side_effect=lambda k: k == 'F6'), \
             patch.object(self.window, '_hotkey_target_active', return_value=True), \
             patch.object(self.window, 'start_run') as start:
            self.window.poll_hotkeys()
            start.assert_called_once_with(False)

        self.window.last_keys = {}
        with patch('craftingexile.app.key_pressed', side_effect=lambda k: k == 'F8'), \
             patch.object(self.window, '_hotkey_target_active', return_value=False), \
             patch.object(self.window, 'stop_run') as stop:
            self.window.poll_hotkeys()
            stop.assert_called_once()

    def test_unsaved_settings_and_chain_edits_block_start_run(self):
        self.assertFalse(self.window.settings_page.dirty)
        self.window.settings_page.fields['sound'].toggle()
        self.assertTrue(self.window.settings_page.dirty)
        with patch('craftingexile.app.warn') as warning, patch.object(self.window, 'launch_runner') as launch:
            self.window.start_run(False)
            warning.assert_called_once()
            launch.assert_not_called()
        reset_settings(self.window)
        self.assertFalse(self.window.settings_page.dirty)

        chain = self.window.positions_page.chain
        self.assertFalse(chain.dirty)
        chain.fields['rows'].setValue(chain.fields['rows'].value() + 1)
        self.assertTrue(chain.dirty)
        with patch('craftingexile.app.warn') as warning, patch.object(self.window, 'launch_runner') as launch:
            self.window.start_run(True)
            warning.assert_called_once()
            launch.assert_not_called()
        self.window.positions_page.reload_chain()
        self.assertFalse(chain.dirty)

    def test_item_event_reuses_parsed_item_without_redundant_parsing(self):
        self.window.show_workspace(2)
        parsed = parse_item(DEMO_ITEMS[-1])
        with patch('craftingexile.workspaces.parse_item', side_effect=AssertionError('Should reuse parsed Item')), \
             patch('craftingexile.app.parse_item', side_effect=AssertionError('Should not re-parse on Run tab')):
            self.window.on_event({'type': 'item', 'item': parsed, 'text': DEMO_ITEMS[-1],
                                  'evaluation': {'matched': True, 'weight': 1.0, 'target_weight': 1.0},
                                  'decision': {'action': 'success', 'reason': 'Matched'}})
        self.assertEqual(self.window.item_text.toPlainText(), DEMO_ITEMS[-1])

    def test_log_lines_bounded_and_hidden_log_dialog_skips_timer_refresh(self):
        self.window.MAX_LOG_LINES = 5
        for i in range(10):
            self.window.append_log(f'msg {i}')
        self.assertEqual(len(self.window.log_lines), 5)
        self.assertIn('msg 9', self.window.log_lines[-1])

        self.window.log_page.hide()
        with patch.object(self.window.log_page, 'refresh') as refresh:
            self.window.log_page._tick()
            refresh.assert_not_called()


if __name__ == '__main__':
    unittest.main()
