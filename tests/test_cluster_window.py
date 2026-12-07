"""Fresh-profile integration and launch gates in the shipping dev shell."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from craftingexile.cluster_window import ClusterWindow


class ClusterWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {'CRAFTINGEXILE_DATA_DIR': str(self.root/'userdata')})
        self.env.start()
        self.hotkeys = patch.object(ClusterWindow, 'poll_hotkeys'); self.hotkeys.start()
        self.guard = patch.object(ClusterWindow, 'guard_tick'); self.guard.start()
        self.window = ClusterWindow(self.root/'workflow-data/inventory.json')
        for timer in (self.window.hotkeys, self.window.guard_timer, self.window.status_timer): timer.stop()

    def tearDown(self):
        self.window.workflow_busy = False
        self.window.close(); self.window.deleteLater(); self.app.processEvents()
        self.hotkeys.stop(); self.guard.stop(); self.env.stop(); self.temp.cleanup()

    def test_fresh_start_cannot_bypass_calibration(self):
        with patch('craftingexile.cluster_window.warn') as warning, patch.object(self.window, 'launch_workflow') as launch:
            self.assertFalse(self.window.cluster_start())
        launch.assert_not_called(); warning.assert_called_once()
        self.assertFalse(self.window.inventory['cluster_setup']['completed'])

    def test_new_profile_uses_metadata_copies_and_original_sidebar(self):
        self.assertTrue(self.window.inventory['workflow_config']['advanced_copy'])
        self.assertTrue(self.window.state_data['settings']['advanced_copy'])
        self.assertTrue(self.window.settings_page.fields['advanced_copy'].isChecked())
        self.assertEqual([b.text() for b in self.window.nav_buttons],
                         ['Recipe', 'Positions', 'Run', 'Log', 'Settings', 'Cluster Workflow', 'Ledger'])
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)
        self.assertTrue(self.window.nav_buttons[5].isChecked())

    def test_cluster_workflow_gates_inner_dashboard_until_first_setup_completes(self):
        # Before first setup completes, clicking Cluster Workflow stays in First-time setup.
        self.window.show_workspace(5)
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)
        self.assertTrue(self.window.nav_buttons[5].isChecked())
        # Save and close mid-setup leaves cleanly without exposing the unconfigured dashboard.
        self.window.guide.pause()
        self.assertEqual(self.window.workspace.currentIndex(), 0)
        # Clicking Cluster Workflow again resumes setup where it left off.
        self.window.show_workspace(5)
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)
        # Once setup completes, Cluster Workflow opens the operational dashboard directly.
        self.window.inventory['cluster_setup'].update(completed=True, dismissed=True)
        self.window.show_workspace(5)
        self.assertIs(self.window.workspace.currentWidget(), self.window.workflow_page)
        # Repeated loads must not leak duplicate spinbox cell widgets in Limits.
        self.window.workflow_page.load()
        self.window.workflow_page.load()
        from PySide6.QtWidgets import QSpinBox
        spins = self.window.workflow_page.limit_table.findChildren(QSpinBox)
        self.assertEqual(len(spins), self.window.workflow_page.limit_table.rowCount())

    def test_restart_cannot_bypass_first_use_checks(self):
        with patch('craftingexile.workflow_app.WorkflowWindow.launch_workflow') as launch:
            self.window.launch_workflow(False, restart=True)
        launch.assert_not_called()
        self.assertIs(self.window.workspace.currentWidget(), self.window.guide)
        self.assertTrue(self.window.guide.feedback.text())

    def test_copy_mode_change_invalidates_stock_but_not_positions(self):
        self.window.inventory['snapshots'] = {'3': {'old': True}}
        self.window.inventory['setup_audit'] = {'finished': 'old'}
        self.window.state_data['currencies']['alteration']['positions'] = [[400, 500]]
        self.window.state_data['settings']['advanced_copy'] = False
        self.window.persist()
        self.assertFalse(self.window.inventory['workflow_config']['advanced_copy'])
        self.assertFalse(self.window.inventory['snapshots'])
        self.assertNotIn('setup_audit', self.window.inventory)
        self.assertEqual(self.window.state_data['currencies']['alteration']['positions'], [[400, 500]])

    def test_copy_mode_change_is_blocked_with_a_paused_item(self):
        self.window.inventory['workflow']['job'] = {'kind': 'craft'}
        self.window.inventory['transfer_session'] = {'phase': 'craft_stopped'}
        self.window.state_data['settings']['advanced_copy'] = False
        self.window.persist()
        self.assertTrue(self.window.state_data['settings']['advanced_copy'])
        self.assertTrue(self.window.inventory['workflow_config']['advanced_copy'])

    def test_packaged_style_selftest_uses_the_whole_fresh_flow(self):
        from craftingexile.cluster_selftest import run
        report = self.root/'report.json'
        self.assertEqual(run(report), 0, report.read_text() if report.exists() else 'No report')
        result = json.loads(report.read_text())
        self.assertTrue(result['passed'])
        self.assertFalse(result['desktop_input'])
        self.assertFalse(result['live_game_verified'])
        self.assertEqual(len(result['checks']), 8)

    def test_completed_guide_stays_closed_after_later_workflow_runs(self):
        self.window.inventory['cluster_setup'].update(completed=True, dismissed=True,
                                                     first_run={'finished': 'earlier'})
        self.window.show_workspace(5)
        with patch('craftingexile.workflow_app.WorkflowWindow.flow_finished'):
            self.window.flow_finished()
        self.assertEqual(self.window.workspace.currentIndex(), 5)

    def test_matching_game_privileges_do_not_request_administrator(self):
        with patch('craftingexile.inventory_setup.WindowFocus') as focus, \
                patch('craftingexile.windows_privileges.needs_elevation', return_value=False), \
                patch('craftingexile.windows_privileges.request_elevation') as restart:
            focus.return_value.candidates.return_value = [12]
            self.assertTrue(self.window.ensure_game_access())
            restart.assert_not_called()

    def test_privilege_restart_saves_exact_profile_and_stops_original_input(self):
        with patch('craftingexile.inventory_setup.WindowFocus') as focus, \
                patch('craftingexile.windows_privileges.needs_elevation', return_value=True), \
                patch('craftingexile.windows_privileges.request_elevation') as restart, \
                patch('craftingexile.cluster_window.QTimer.singleShot') as scheduled:
            focus.return_value.candidates.return_value = [12]
            self.assertFalse(self.window.ensure_game_access())
            restart.assert_called_once_with(self.root)
            self.assertTrue(self.window._elevation_pending)
            self.assertFalse(self.window.isEnabled())
            self.assertTrue(self.window.inventory_path.exists())
            self.assertFalse(self.window.hotkeys.isActive())
            scheduled.assert_called_once()

    def test_cancelled_uac_keeps_current_app_and_setup(self):
        from craftingexile.windows_privileges import PrivilegeError
        with patch('craftingexile.inventory_setup.WindowFocus') as focus, \
                patch('craftingexile.windows_privileges.needs_elevation', return_value=True), \
                patch('craftingexile.windows_privileges.request_elevation', side_effect=PrivilegeError('Administrator access was cancelled')):
            focus.return_value.candidates.return_value = [12]
            self.assertFalse(self.window.ensure_game_access())
            self.assertFalse(self.window._elevation_pending)
            self.assertTrue(self.window.isEnabled())
            self.assertIn('cancelled', self.window.guide.feedback.text())

    def test_failed_save_prevents_administrator_restart(self):
        with patch('craftingexile.inventory_setup.WindowFocus') as focus, \
                patch('craftingexile.windows_privileges.needs_elevation', return_value=True), \
                patch('craftingexile.windows_privileges.request_elevation') as restart, \
                patch.object(self.window.guide, 'save', return_value=False):
            focus.return_value.candidates.return_value = [12]
            self.assertFalse(self.window.ensure_game_access())
            restart.assert_not_called()
            self.assertTrue(self.window.isEnabled())


if __name__ == '__main__': unittest.main()
