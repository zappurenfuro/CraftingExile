import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from craftingexile.inventory_app import InventoryWindow
from craftingexile.onboarding_context import install_manager_guidance


class Owner:
    def __init__(self):
        self.opened = 0

    def open_guide(self):
        self.opened += 1


class ContextGuidanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'inventory.json'
        self.path.write_text(json.dumps(dict(schema=1, grid=dict(first=[0, 0], last=[0, 0]),
                                            snapshots={}, catalog=dict(version=1, products=[], recipes=[]))), encoding='utf-8')
        self.owner = Owner()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def window(self, active=True):
        window = InventoryWindow(self.path)
        window.state['onboarding'] = dict(started=active, dismissed=False)
        self.windows.append(window)
        return window

    def test_no_instructions_appear_until_requested(self):
        window = self.window(active=False)
        self.assertIsNone(install_manager_guidance(window, self.owner))
        self.assertIs(window.centralWidget(), window.navigation)

    def test_keyboard_action_focuses_real_control_without_capture(self):
        window = self.window()
        guidance = install_manager_guidance(window, self.owner)
        window.show()
        self.app.processEvents()
        guidance.bar.focus_button.setFocus()
        QTest.keyClick(guidance.bar.focus_button, Qt.Key.Key_Space)
        self.assertIs(self.app.focusWidget(), window.capture_buttons[0])
        self.assertFalse(window.busy)
        self.assertFalse(window.timer.isActive())

    def test_return_keeps_unsaved_product_draft_separate_from_catalog(self):
        window = self.window()
        guidance = install_manager_guidance(window, self.owner)
        window.catalog_ui.product_name.setText('My first jewel')
        window.catalog_ui.notables.setPlainText('Life from Death\nBlessed Rebirth')
        window.catalog_ui.storage_target.setValue(1)
        window.show()
        guidance.return_to_guide()
        self.app.processEvents()
        self.assertEqual(self.owner.opened, 1)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['catalog']['products'], [])
        reopened = InventoryWindow(self.path)
        self.windows.append(reopened)
        install_manager_guidance(reopened, self.owner)
        self.assertEqual(reopened.catalog_ui.product_name.text(), 'My first jewel')
        self.assertEqual(reopened.catalog_ui.storage_target.value(), 1)
        self.assertEqual(reopened.catalog_ui.notables.toPlainText(), 'Life from Death\nBlessed Rebirth')

    def test_busy_and_failed_save_keep_manager_open(self):
        window = self.window()
        guidance = install_manager_guidance(window, self.owner)
        window.show()
        window.busy = True
        guidance.return_to_guide()
        self.assertTrue(window.isVisible())
        self.assertEqual(self.owner.opened, 0)
        window.busy = False
        original_save = window.save
        window.save = lambda: False
        guidance.return_to_guide()
        self.assertTrue(window.isVisible())
        self.assertIn('could not be saved', guidance.bar.body.text())
        window.save = original_save


class WorkflowGuidanceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.environment = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(self.root / 'userdata')})
        self.environment.start()
        from craftingexile.workflow_app import WorkflowWindow
        self.window = WorkflowWindow(self.root / 'workflow-data' / 'inventory.json', dev=True)
        self.window.hotkeys.stop()
        self.window.guard_timer.stop()
        self.window.status_timer.stop()
        self.window.resize(980, 720)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        self.environment.stop()
        self.temp.cleanup()

    def test_real_manager_return_keeps_draft_and_returns_to_current_guide_step(self):
        from craftingexile.onboarding import select
        select(self.window.inventory, 'products')
        self.window.guide.refresh()
        self.window.guide.open_target()
        manager = self.window.manager_window
        manager.catalog_ui.product_name.setText('Unfinished jewel definition')
        manager.catalog_ui.notables.setPlainText('Life from Death')
        manager.setup_guidance.return_to_guide()
        self.app.processEvents()
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)
        self.assertEqual(self.window.guide.current['key'], 'products')
        self.assertEqual(self.window.inventory['catalog']['products'], [])
        self.window.guide.open_target()
        self.assertEqual(self.window.manager_window.catalog_ui.product_name.text(), 'Unfinished jewel definition')
        self.assertFalse(self.window.workflow_busy)
        self.assertFalse(self.window.running)

    def test_small_window_scrolls_actual_controls_and_keyboard_focus_does_not_capture(self):
        self.window.open_manager('Stash grid')
        manager = self.window.manager_window
        manager.resize(980, 720)
        self.app.processEvents()
        guidance = manager.setup_guidance
        self.assertGreaterEqual(manager.navigation.height(), 680)
        self.assertGreater(guidance.workspace_scroll.verticalScrollBar().maximum(), 0)
        guidance.bar.focus_button.setFocus()
        QTest.keyClick(guidance.bar.focus_button, Qt.Key.Key_Space)
        self.assertIs(self.app.focusWidget(), manager.capture_buttons[0])
        self.assertFalse(manager.busy)
        self.assertFalse(manager.timer.isActive())

    def test_close_button_keeps_window_when_profile_cannot_be_saved(self):
        self.window.open_manager('Products')
        manager = self.window.manager_window
        with patch.object(manager, 'save', return_value=False):
            manager.close()
            self.assertTrue(manager.isVisible())


if __name__ == '__main__':
    unittest.main()
