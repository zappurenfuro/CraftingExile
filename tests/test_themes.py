"""Tests for grouped sidebar layout, bundled fonts, and 7 switchable color themes."""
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
    ('swiss_alabaster', 'Swiss Alabaster'),
    ('nordic_slate_matte', 'Nordic Slate Matte'),
    ('snow_country_frost', 'Snow Country Frost'),
    ('snow_country_midnight', 'Snow Country Midnight'),
    ('obsidian_linear', 'Obsidian Linear'),
    ('graphite_gold', 'Graphite & Gold'),
    ('shrine_gate', 'Shrine Gate'),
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

    def test_bundled_fonts_load_fraunces_jakarta_jetbrains(self):
        heading, body, mono = theme.load_bundled_fonts()
        self.assertEqual(heading, 'Fraunces')
        self.assertEqual(body, 'Plus Jakarta Sans')
        self.assertEqual(mono, 'JetBrains Mono')

    def test_seven_curated_themes_and_stylesheets(self):
        self.assertEqual([(t.id, t.name) for t in theme.THEMES], EXPECTED_THEME_ORDER)
        self.assertEqual(theme.DEFAULT_THEME, 'swiss_alabaster')
        for tid, _ in EXPECTED_THEME_ORDER:
            css = theme.build_stylesheet(tid)
            self.assertIn('Fraunces', css)
            self.assertIn('Plus Jakarta Sans', css)
            self.assertIn('JetBrains Mono', css)
            self.assertIn('QFrame#itemCard', css)
            self.assertTrue(theme.build_tab_style(tid))
            self.assertTrue(theme.build_menubar_style(tid))

    def test_sidebar_layout_has_grouped_sections_and_theme_card_above_profile(self):
        win = self._make_window()
        try:
            sections = [lbl.text() for lbl in win.sidebar.findChildren(QLabel) if lbl.objectName() == 'navSection']
            self.assertEqual(sections, ['AUTOMATION', 'CONFIGURATION', 'SYSTEM'])
            sv = win.sidebar.layout()
            theme_idx = sv.indexOf(win.theme_card)
            profile_idx = sv.indexOf(win.profile_box)
            self.assertGreaterEqual(theme_idx, 0)
            self.assertEqual(theme_idx + 1, profile_idx)
            combo_items = [(win.theme_combo.itemData(i), win.theme_combo.itemText(i))
                           for i in range(win.theme_combo.count())]
            self.assertEqual(combo_items, EXPECTED_THEME_ORDER)
            self.assertEqual(win.theme_combo.currentData(), 'swiss_alabaster')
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
            win.apply_color_theme('graphite_gold', persist=True)
        finally:
            win.close(); win.deleteLater(); self.app.processEvents()

        # Re-open a fresh ClusterWindow on the same folder: chosen color theme must persist.
        theme.set_theme('swiss_alabaster')
        win2 = self._make_window()
        try:
            self.assertEqual(theme.CURRENT_THEME, 'graphite_gold')
            self.assertEqual(win2.theme_combo.currentData(), 'graphite_gold')
        finally:
            win2.close(); win2.deleteLater(); self.app.processEvents()

    def test_popup_no_black_corners_responsive_overview_and_compact_buttons_stay_visible(self):
        css = theme.build_stylesheet('swiss_alabaster')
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
            self.assertEqual(win.sidebar.width(), 60)
            self.assertEqual(win.cluster_overview._kpi_cols, 2)
            # Compact view must keep Full view & Tools buttons visible so the user can always exit compact mode.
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
