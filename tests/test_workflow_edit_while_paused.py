"""1.0.28: products and recipes can be edited whenever the workflow is paused."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from test_workflow import state
from craftingexile.inventory_catalog import catalog_in_use
from craftingexile.workflow import record_listing


class CatalogInUseTests(unittest.TestCase):
    def test_open_jobs_and_active_listings_protect_what_they_use(self):
        s = state(); s['workflow']['job'] = None; s['workflow']['listings'] = []
        self.assertEqual(catalog_in_use(s), ({}, {}))
        s['workflow']['job'] = {'kind': 'reprice'}
        products, recipes = catalog_in_use(s)
        self.assertIn(s['merchant_listing']['product_id'], products)
        s['workflow']['job'] = None
        s['workflow']['suspended_craft'] = {'kind': 'craft'}
        s['transfer_session'] = dict(assignment=dict(id='r1', products=['p9']))
        products, recipes = catalog_in_use(s)
        self.assertEqual(set(recipes), {'r1'}); self.assertIn('p9', products)
        s['workflow']['suspended_craft'] = None
        row = record_listing(s, s['merchant_listing'], 0)
        self.assertIn(row['product_id'], catalog_in_use(s)[0])


class EditWhilePausedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.path = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(self.path / 'userdata')}); self.env.start()
        feed = patch('craftingexile.monitor_feed.default_feed', return_value=self.path / 'monitor-status.json')
        feed.start(); self.addCleanup(feed.stop)
        vision = patch('craftingexile.inventory_vision_ui.VisionPage.refresh')  # fixture has no reference image
        vision.start(); self.addCleanup(vision.stop)
        s = state(); s['workflow']['job'] = {'kind': 'craft'}; s['workflow']['status'] = 'paused'
        s['workflow']['listings'] = []
        (self.path / 'inventory.json').write_text(json.dumps(s))
        from craftingexile.workflow_app import WorkflowWindow
        self.window = WorkflowWindow(self.path / 'inventory.json'); self.window.hotkeys.stop(); self.window.guard_timer.stop()

    def tearDown(self):
        if self.window.manager_window: self.window.manager_window.close()
        self.window.workflow_busy = False; self.window.close(); self.app.processEvents(); self.env.stop(); self.temp.cleanup()

    def test_editor_opens_mid_craft_with_only_catalog_tabs(self):
        self.window.workflow_page.refresh(self.window.inventory)
        self.assertTrue(self.window.workflow_page.manager.isEnabled())
        self.assertTrue(self.window.workflow_page.products_page.isEnabled())
        self.window.open_manager()
        nav = self.window.manager_window.navigation
        enabled = {nav.tabText(i) for i in range(nav.count()) if nav.isTabEnabled(i)}
        self.assertEqual(enabled, {'Products', 'Recipes', 'Matches', 'Test item'})
        self.assertEqual(nav.tabText(nav.currentIndex()), 'Products')
        self.assertIn('edit only', self.window.manager_window.windowTitle())
        self.window.manager_window.set_busy(False)  # nothing re-enables the locked tabs
        self.assertFalse(any(nav.isTabEnabled(i) for i in range(nav.count()) if nav.tabText(i) == 'Inventory cell'))

    def test_without_an_open_job_every_tab_is_available(self):
        self.window.inventory['workflow']['job'] = None
        self.window.open_manager()
        nav = self.window.manager_window.navigation
        self.assertTrue(all(nav.isTabEnabled(i) for i in range(nav.count())))

    def test_setup_tab_comes_first_and_open_lands_on_the_named_step(self):
        # 1.0.37: the checklist's Open buttons reach the right page; manager tabs follow setup order.
        self.window.inventory['workflow']['job'] = None
        page = self.window.workflow_page
        self.assertEqual(page.tabs.tabText(0), 'Setup')
        self.assertEqual(len(page.setup_page.steps), 11)
        self.window.open_setup_target(('manager', 'Recipes'))
        nav = self.window.manager_window.navigation
        self.assertEqual(nav.tabText(nav.currentIndex()), 'Recipes')
        self.assertEqual([nav.tabText(i) for i in range(nav.count())], list(self.window.MANAGER_ORDER))
        self.window.manager_window.close()
        self.window.open_setup_target(('workflow', 'Settings'))
        self.assertEqual(page.tabs.tabText(page.tabs.currentIndex()), 'Settings')
        self.window.open_setup_target(('workspace', 1))
        self.assertEqual(self.window.workspace.currentIndex(), 1)

    def test_unfinished_setup_asks_before_resume_and_no_keeps_the_game_untouched(self):
        from PySide6.QtWidgets import QMessageBox
        self.window.inventory['workflow']['job'] = None
        self.window.inventory['workflow_config']['sell'] = False; self.window.workflow_page.sell.setChecked(False)
        self.window.workflow_page.cursor_clear.setChecked(True)
        left = [dict(number=2, title='Empty cells', detail='No empty-tab picture yet', done=False)]
        with patch.object(self.window.workflow_page, 'setup_left', return_value=left), \
             patch('craftingexile.workflow_app.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as ask, \
             patch.object(self.window, 'launch_workflow') as launch:
            self.window.resume_workflow()
        ask.assert_called_once(); self.assertIn('2. Empty cells', ask.call_args[0][2]); launch.assert_not_called()
        self.assertEqual(self.window.workflow_page.tabs.currentIndex(), 0)

    def test_a_product_in_use_cannot_be_removed_but_others_can_be_added(self):
        self.window.inventory['workflow']['job'] = {'kind': 'reprice'}
        self.window.open_manager()
        ui = self.window.manager_window.catalog_ui
        pid = self.window.inventory['merchant_listing']['product_id']
        before = len(ui.catalog['products'])
        ui.product_id = pid; ui.remove_product()
        self.assertEqual(len(ui.catalog['products']), before)
        self.assertIn('cannot be removed now', ui.messages[0].text())
        ui.add_product(); ui.product_name.setText('Brand New'); ui.notables.setPlainText('Fuel the Fight')
        ui.save_product()
        self.assertEqual(len(ui.catalog['products']), before + 1)

    def test_settings_save_while_paused_mid_job(self):
        page = self.window.workflow_page
        self.assertTrue(page.save())
        self.window.inventory['workflow']['job'] = {'kind': 'reprice'}
        pid = self.window.inventory['merchant_listing']['product_id']
        row = next(r for r in page.rows if r[0] == pid)
        other = 'divine' if row[5].currentText().lower() == 'chaos' else 'chaos'
        row[5].setCurrentText(other.capitalize())
        if row[5].currentText().lower() != other: row[5].setCurrentText(other)
        with patch('craftingexile.workflow_app.warn') as warned:
            self.assertFalse(page.save())
        warned.assert_called_once()


if __name__ == '__main__':
    unittest.main()
