"""User-facing guide regression checks. All data and input adapters isolated."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from craftingexile import onboarding
from craftingexile.workflow_app import WorkflowWindow
from craftingexile.theme import STYLE
from test_onboarding import ready_state


class GuideUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ('segoeui.ttf', 'segoeuib.ttf', 'seguisb.ttf', 'consola.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + name)
        cls.font = QFont('Segoe UI'); cls.font.setPixelSize(13)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(self.root / 'userdata')})
        self.env.start()
        self.hotkeys = patch.object(WorkflowWindow, 'poll_hotkeys'); self.hotkeys.start()
        self.external = patch('craftingexile.workflow_app.LiveWorkflow', side_effect=AssertionError('Guide started input'))
        self.external.start()
        self.path = self.root / 'workflow-data/inventory.json'
        self.window = WorkflowWindow(self.path, dev=True)
        self.window.setStyleSheet(STYLE); self.window.setFont(self.font)
        self.guide = self.window.guide
        self.window.hotkeys.stop(); self.window.guard_timer.stop(); self.window.status_timer.stop()
        self.window.show(); self.app.processEvents()

    def tearDown(self):
        if self.guide.parent() is not self.window.workspace:
            self.guide.hide(); self.window.workspace.addWidget(self.guide)
        self.window.close(); self.app.processEvents()
        self.external.stop(); self.hotkeys.stop(); self.env.stop(); self.temp.cleanup()

    def test_first_launch_keyboard_validation_and_real_saved_product(self):
        self.assertIs(self.window.workspace.currentWidget(), self.guide)
        self.assertFalse(self.guide.selling.isChecked())
        self.assertTrue(self.guide.defaults.isChecked())
        self.guide.next.setFocus(); QTest.keyClick(self.guide.next, Qt.Key.Key_Space)
        self.assertEqual(self.guide.current['key'], 'practice')
        self.guide.item_text.setPlainText('broken text')
        QTest.keyClick(self.guide.check, Qt.Key.Key_Space)
        self.assertIn('Paste the complete', self.guide.evidence.text())
        self.guide.go_next(); self.assertEqual(self.guide.current['key'], 'practice')
        QTest.keyClick(self.guide.example, Qt.Key.Key_Space)
        QTest.keyClick(self.guide.check, Qt.Key.Key_Space)
        self.assertTrue(self.guide.current['done'])
        self.guide.item_text.setFocus(); QTest.keyClick(self.guide.item_text, Qt.Key.Key_Tab)
        self.assertIsNot(self.app.focusWidget(), self.guide.item_text)
        self.guide.go_next(); self.guide.create_example()
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(len(saved['catalog']['products']), 1)
        self.assertEqual(len(saved['catalog']['recipes']), 1)
        self.assertFalse(self.window.running or self.window.workflow_busy)
        self.assertEqual(saved['workflow']['attempts'], {})

    def test_failed_save_keeps_step_and_prevents_opening_setup(self):
        with patch.object(self.window, 'save_inventory', side_effect=PermissionError('Folder is read-only')):
            self.guide.go_next()
            self.assertEqual(self.guide.current['key'], 'intro')
            self.assertIn('Could not save', self.guide.save_message.text())
        self.guide.go_next()
        onboarding.select(self.window.inventory, 'currency'); self.guide.refresh()
        with patch.object(self.window, 'save_inventory', side_effect=PermissionError('locked')), \
             patch.object(self.window, 'open_setup_target') as opening:
            self.guide.open_target(); opening.assert_not_called()

    def test_optional_selling_skip_keeps_other_work_and_is_saved(self):
        onboarding.begin(self.window.inventory, sell=True)
        onboarding.create_example_product(self.window.inventory)
        onboarding.select(self.window.inventory, 'merchant'); self.guide.refresh()
        self.guide.skip_optional()
        self.assertFalse(self.window.inventory['workflow_config']['sell'])
        self.assertEqual(self.guide.current['key'], 'finish')
        self.assertEqual(len(self.window.inventory['catalog']['products']), 1)

    def test_finish_requires_evidence_then_stays_closed_on_restart(self):
        onboarding.select(self.window.inventory, 'finish'); self.guide.refresh(); self.guide.go_next()
        self.assertFalse(self.window.inventory['onboarding']['completed'])
        self.window.inventory = ready_state()
        self.window.state_data['currencies'] = copy.deepcopy(self.window.inventory['craft_config']['currencies'])
        onboarding.select(self.window.inventory, 'finish'); self.guide.refresh(); self.guide.go_next()
        self.assertTrue(self.window.inventory['onboarding']['completed'])
        self.assertIs(self.window.workspace.currentWidget(), self.window.workflow_page)
        self.window.close(); self.app.processEvents()
        self.window = WorkflowWindow(self.path, dev=True); self.guide = self.window.guide
        self.window.hotkeys.stop(); self.window.guard_timer.stop(); self.window.status_timer.stop()
        self.assertIs(self.window.workspace.currentWidget(), self.window.workflow_page)
        self.window.show_help()
        self.assertIs(self.window.workspace.currentWidget(), self.guide)
        self.assertTrue(self.window.inventory['onboarding']['completed'])

    def test_currency_guidance_targets_the_real_positions_table(self):
        onboarding.select(self.window.inventory, 'currency'); self.guide.refresh()
        self.guide.open_target(); self.app.processEvents()
        self.assertIs(self.window.workspace.currentWidget(), self.window.positions_page)
        bar = self.window.guide_context
        bar.focus_control()
        self.assertIs(self.app.focusWidget(), self.window.positions_page.table)
        self.assertIsNone(self.window.active_capture)
        self.window.open_guide()
        self.assertFalse(bar.isVisible())

    def test_phone_width_guide_has_no_horizontal_overflow_and_actions_stay_visible(self):
        self.guide.setParent(None); self.guide.resize(390, 844); self.guide.show()
        for step in onboarding.STEP_ORDER:
            onboarding.select(self.window.inventory, step); self.guide.refresh(); self.app.processEvents()
            with self.subTest(step=step):
                self.assertEqual(self.guide.width(), 390)
                self.assertEqual(self.guide.scroller.horizontalScrollBar().maximum(), 0)
                self.assertTrue(self.guide.next.isVisible())
                self.assertTrue(self.guide.rect().contains(self.guide.next.geometry()))

    def test_compact_view_from_guide_keeps_controls_and_restores_guide(self):
        self.window.compact_btn.setChecked(True); self.app.processEvents()
        self.assertTrue(self.window.run_panel.isVisible())
        self.assertTrue(self.window.start_btn.isVisible())
        self.assertFalse(self.window.workspace.isVisible())
        self.window.compact_btn.setChecked(False); self.app.processEvents()
        self.assertIs(self.window.workspace.currentWidget(), self.guide)
        self.assertFalse(self.window.run_panel.isVisible())

    def test_workflow_countdown_leaves_guide_locks_edits_and_exposes_stop(self):
        # No game focus, input or worker: hold the countdown callback.
        with patch('craftingexile.workflow_app.QTimer.singleShot'):
            self.window.launch_workflow(False)
        self.app.processEvents()
        self.assertTrue(self.window.workflow_busy)
        self.assertIs(self.window.workspace.currentWidget(), self.window.workflow_page)
        self.assertTrue(self.window.stop_btn.isVisible())
        self.assertFalse(self.guide.isEnabled())
        self.assertFalse(self.guide.draft_timer.isActive())
        saved = copy.deepcopy(self.window.inventory)
        self.guide.go_next(); self.guide.create_example(); self.guide.check_item()
        self.assertEqual(saved, self.window.inventory)
        self.window.flow_finished()
        self.assertTrue(self.guide.isEnabled())


if __name__ == '__main__': unittest.main()
