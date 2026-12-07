"""Tests for flat workbench themes, typography, sidebar layout, Ledger, and responsive UI."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from craftingexile import theme
from craftingexile.cluster_window import ClusterWindow


EXPECTED_THEME_ORDER = [
    ('dark_graphite', 'Dark Graphite'),
    ('neutral_light', 'Neutral Light'),
]


class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_data = os.environ.get('CRAFTINGEXILE_DATA_DIR')
        os.environ['CRAFTINGEXILE_DATA_DIR'] = str(self.root / 'userdata')
        theme.set_theme(theme.DEFAULT_THEME)

    def tearDown(self):
        theme.set_theme(theme.DEFAULT_THEME)
        if self.old_data is None:
            os.environ.pop('CRAFTINGEXILE_DATA_DIR', None)
        else:
            os.environ['CRAFTINGEXILE_DATA_DIR'] = self.old_data
        self.tmp.cleanup()

    def _make_window(self):
        with patch.object(ClusterWindow, 'poll_hotkeys'), patch.object(ClusterWindow, 'guard_tick'):
            win = ClusterWindow(self.root / 'workflow-data' / 'inventory.json')
            for t in (win.hotkeys, win.guard_timer, win.status_timer):
                t.stop()
            return win

    def test_bundled_fonts_use_jakarta_and_jetbrains_without_fraunces(self):
        heading, body, mono = theme.load_bundled_fonts()
        self.assertEqual(heading, 'Plus Jakarta Sans')
        self.assertEqual(body, 'Plus Jakarta Sans')
        self.assertEqual(mono, 'JetBrains Mono')

    def test_two_flat_workbench_themes_and_legacy_migration(self):
        self.assertEqual([(t.id, t.name) for t in theme.THEMES], EXPECTED_THEME_ORDER)
        self.assertEqual(theme.DEFAULT_THEME, 'dark_graphite')
        self.assertEqual(theme.normalize_theme_id('swiss_alabaster'), 'neutral_light')
        self.assertEqual(theme.normalize_theme_id('snow_country_frost'), 'neutral_light')
        self.assertEqual(theme.normalize_theme_id('graphite_gold'), 'dark_graphite')
        self.assertEqual(theme.normalize_theme_id('shrine_gate'), 'dark_graphite')
        for tid, _ in EXPECTED_THEME_ORDER:
            css = theme.build_stylesheet(tid)
            self.assertNotIn('Fraunces', css)
            self.assertIn('Plus Jakarta Sans', css)
            self.assertIn('JetBrains Mono', css)
            self.assertIn('QFrame#itemCard', css)
            self.assertTrue(theme.build_tab_style(tid))
            self.assertTrue(theme.build_menubar_style(tid))

    def test_flat_sidebar_has_no_uppercase_eyebrows_and_retires_legacy_manager_button(self):
        win = self._make_window()
        try:
            sections = [lbl.text() for lbl in win.sidebar.findChildren(QLabel) if lbl.objectName() == 'navSection']
            self.assertEqual(sections, [])
            sv = win.sidebar.layout()
            theme_idx = sv.indexOf(win.theme_card)
            profile_idx = sv.indexOf(win.profile_box)
            self.assertGreaterEqual(theme_idx, 0)
            self.assertEqual(theme_idx + 1, profile_idx)
            combo_items = [(win.theme_combo.itemData(i), win.theme_combo.itemText(i))
                           for i in range(win.theme_combo.count())]
            self.assertEqual(combo_items, EXPECTED_THEME_ORDER)
            self.assertEqual(win.theme_combo.currentData(), 'dark_graphite')
            self.assertTrue(win.workflow_page.manager.isHidden())
            self.assertTrue(win.workflow_page.status_badge.isHidden())
            self.assertTrue(win.workflow_page.stuck_banner.isHidden())
        finally:
            win.close(); win.deleteLater(); self.app.processEvents()

    def test_live_theme_switch_and_persistence_across_restart(self):
        win = self._make_window()
        try:
            for tid, _ in EXPECTED_THEME_ORDER:
                win.apply_color_theme(tid, persist=True)
                self.assertEqual(theme.CURRENT_THEME, tid)
                self.assertEqual(win.theme_combo.currentData(), tid)
                self.assertEqual(win.state_data['settings']['color_theme'], tid)
            win.apply_color_theme('neutral_light', persist=True)
        finally:
            win.close(); win.deleteLater(); self.app.processEvents()

        theme.set_theme('dark_graphite')
        win2 = self._make_window()
        try:
            self.assertEqual(theme.CURRENT_THEME, 'neutral_light')
            self.assertEqual(win2.theme_combo.currentData(), 'neutral_light')
        finally:
            win2.close(); win2.deleteLater(); self.app.processEvents()

    def test_ledger_workspace_recovery_banner_activity_drawer_and_compact_view(self):
        css = theme.build_stylesheet('dark_graphite')
        self.assertIn('combobox-popup: 0;', css)
        self.assertIn('border-radius:0px;', css)
        win = self._make_window()
        try:
            win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            win.inventory['cluster_setup']['completed'] = True
            win.show_workspace(5)
            win.show()
            win.resize(740, 760)
            self.app.processEvents()
            self.assertEqual(win.sidebar.width(), 56)

            # Contextual recovery banner shows only when a job is pending
            win.inventory['workflow']['job'] = {'kind': 'craft'}
            win.workflow_page.refresh(win.inventory)
            self.assertFalse(win.workflow_page.stuck_banner.isHidden())
            self.assertFalse(win.workflow_page.status_badge.isHidden())
            win.inventory['workflow']['job'] = None
            win.workflow_page.refresh(win.inventory)
            self.assertTrue(win.workflow_page.stuck_banner.isHidden())
            self.assertTrue(win.workflow_page.status_badge.isHidden())

            # Activity drawer starts collapsed and toggles cleanly
            self.assertTrue(win.workflow_page.activity_body.isHidden())
            win.workflow_page._toggle_activity_drawer(True)
            self.assertFalse(win.workflow_page.activity_body.isHidden())
            win.workflow_page._toggle_activity_drawer(False)
            self.assertTrue(win.workflow_page.activity_body.isHidden())

            # Ledger workspace mounts cleanly at index 6
            win.show_workspace(6)
            self.app.processEvents()
            self.assertIs(win.workspace.currentWidget(), win.ledger_page)
            self.assertTrue(win.nav_buttons[6].isChecked())

            # Compact view keeps Full view & Tools buttons visible
            win.set_compact(True)
            self.app.processEvents()
            self.assertTrue(win.compact_btn.isVisibleTo(win))
            self.assertTrue(win.tools_btn.isVisibleTo(win))
            win.set_compact(False)
            self.app.processEvents()
        finally:
            win.close(); win.deleteLater(); self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
