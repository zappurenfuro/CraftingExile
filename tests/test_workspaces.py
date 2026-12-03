"""Workflow regressions for the task-based native UI, with no game input."""
import copy
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QCheckBox
from PySide6.QtCore import Qt
from craftingexile.app import MainWindow
from craftingexile.storage import default_state
from craftingexile.demo import DEMO_RECIPE, DEMO_ITEMS


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': self.temp.name})
        self.env.start()
        self.w = MainWindow()
        self.w.hotkeys.stop()

    def tearDown(self):
        self.w.close()
        self.env.stop()
        self.temp.cleanup()

    def test_navigation_preserves_rules_and_selected_stage(self):
        r = dict(DEMO_RECIPE, mode='regal', magic_rules=DEMO_RECIPE['rules'], rare_rules=DEMO_RECIPE['rules'], group_rules=DEMO_RECIPE['rules'], regal_group=True, exalt_affix='P')
        self.w.load_recipe(r)
        self.w.rule_tabs.setCurrentIndex(3)
        before = self.w.recipe()
        for index in [1, 2, 3, 4, 0]:
            self.w.nav_buttons[index].click()
            self.assertEqual(self.w.workspace.currentIndex(), index)
            self.assertEqual(self.w.recipe(), before)
        self.assertEqual(self.w.rule_tabs.currentIndex(), 3)
        self.w.group_check.setChecked(False)
        self.assertEqual(self.w.rule_tabs.currentIndex(), 2)

    def test_currency_stacks_roundtrip_and_invalid_save_is_atomic(self):
        cfg = self.w.state_data['currencies']
        cfg['alteration'] = {'positions': [[-1200, 300], [-1150, 300]], 'limit': 100}
        self.w.positions_page.reload()
        self.assertEqual(self.w.positions_page.values(), cfg)
        page = self.w.positions_page
        r = next(i for i in range(page.table.rowCount()) if page.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == 'alteration')
        before = copy.deepcopy(cfg)
        page.table.item(r, 1).setText('bad coordinate')
        page.commit()
        self.assertEqual(self.w.state_data['currencies'], before)
        self.assertIn('Check row', page.feedback.text())
        page.table.item(r, 1).setText('-1100')
        page.commit()
        self.assertEqual(self.w.state_data['currencies']['alteration']['positions'], [[-1100, 300], [-1150, 300]])
        self.assertFalse(page.dirty)

    def test_unsaved_currency_edits_block_start_before_backend_creation(self):
        page = self.w.positions_page
        page.table.item(0, 1).setText('20')
        with patch('craftingexile.app.warn') as warning, patch('craftingexile.app.WindowsBackend') as backend:
            self.w.start_run()
            warning.assert_called_once()
            backend.assert_not_called()
        self.assertEqual(self.w.workspace.currentIndex(), 1)

    def test_setup_locked_and_stop_available_across_workspaces(self):
        self.w.show()
        self.w.running = True
        self.w.stop_btn.setEnabled(True)
        for index in range(5):
            self.w.show_workspace(index)
            self.assertFalse(self.w.recipe_page.isEnabled())
            self.assertFalse(self.w.positions_page.body.isEnabled())
            self.assertFalse(self.w.settings_page.isEnabled())
            self.assertTrue(self.w.stop_btn.isVisible())
        self.w.stop_btn.click()
        self.assertTrue(self.w.stop_event.is_set())
        self.w.running = False

    def test_run_grid_uses_selected_positions_and_keeps_final_counts(self):
        area = {'left': -200, 'top': 100, 'width': 80, 'height': 60, 'columns': 2, 'rows': 3}
        self.w.state_data['chain_area'] = area
        positions = [(-180, 110), (-180, 150), (-140, 130)]
        self.w.run_view.begin(positions)
        self.w.on_event({'type': 'progress', 'index': 2, 'completed': 1, 'total': 3})
        grid = self.w.run_view.chain
        self.assertEqual(grid.item(0, 0).text(), '1')
        self.assertEqual(grid.item(2, 0).text(), '2')
        self.assertEqual(grid.item(1, 1).text(), '3')
        self.assertIsNone(grid.item(1, 0))
        self.w.on_event({'type': 'done', 'status': 'stopped', 'counts': {'alteration': 100, 'regal': 4}, 'currency_used': 104, 'completed': 1, 'elapsed': 72})
        self.assertIn('Stopped', grid.item(2, 0).toolTip())
        self.assertEqual(self.w.run_view.total.text(), 'Total: 104')
        self.assertEqual(self.w.elapsed.text(), 'Craft time 01:12')
        self.w.compact_btn.setChecked(True)
        self.w.compact_btn.setChecked(False)
        self.assertEqual(self.w.usage.counts, {'alteration': 100, 'regal': 4})

    def test_settings_save_discard_and_duplicate_hotkey_validation(self):
        page = self.w.settings_page
        old = self.w.state_data['settings']['click_delay']
        page.fields['click_delay'].setValue(.12)
        from craftingexile.workspaces import reset_settings
        reset_settings(self.w)
        self.assertEqual(page.fields['click_delay'].value(), old)
        page.fields['click_delay'].setValue(.12)
        page.commit()
        self.assertEqual(self.w.state_data['settings']['click_delay'], .12)
        page.fields['stop_hotkey'].setCurrentText(page.fields['start_hotkey'].currentText())
        with patch('craftingexile.app.warn') as warning:
            page.commit()
            warning.assert_called_once()
        self.assertNotEqual(self.w.state_data['settings']['start_hotkey'], self.w.state_data['settings']['stop_hotkey'])

    def test_app_labels_do_not_contain_em_dash(self):
        for cls in (QLabel, QPushButton, QCheckBox):
            for widget in self.w.findChildren(cls):
                self.assertNotIn('\u2014', widget.text())

    def test_saved_preset_name_updates_footer_and_idle_run_view(self):
        self.w.state_data['presets']['Saved recipe'] = copy.deepcopy(DEMO_RECIPE)
        self.w.state_data['last_preset'] = 'Saved recipe'
        self.w.refresh_presets()
        self.assertIn('Saved recipe', self.w.footer_recipe.text())
        self.assertIn('Saved recipe', self.w.run_view.recipe_name.text())


if __name__ == '__main__':
    unittest.main()
