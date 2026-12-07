"""Cluster development shell using the original graphite/brass workspaces."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                              QBoxLayout, QFrame, QLabel, QPushButton, QSizePolicy, QComboBox,
                              QMenu, QInputDialog, QFileDialog, QMessageBox, QPlainTextEdit)

from .app import MainWindow, warn
from .workflow_app import WorkflowWindow
from .storage import asset_path, atomic_json, data_path, load_state
from . import theme
from .theme import STYLE
from .icons import icon, pixmap
from .run_widgets import ItemCard, FlowLayout, apply_ux_polish
from .workspaces import scroll
from . import profiles


def _stat_card(title_text):
    frame = QFrame(); frame.setObjectName('kpiCard')
    frame.setMinimumWidth(0)
    box = QVBoxLayout(frame); box.setContentsMargins(16, 14, 16, 14); box.setSpacing(3)
    heading = QLabel(title_text); heading.setObjectName('subtitle'); heading.setWordWrap(True)
    value = QLabel('-'); value.setObjectName('figure')
    sub = QLabel(''); sub.setObjectName('muted'); sub.setWordWrap(True)
    box.addWidget(heading); box.addWidget(value); box.addWidget(sub)
    return frame, value, sub


class ClusterOverview(QWidget):
    """Overview panel: 4 counter cards, active recipes/targets, and latest jewel card."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self._kpi_cols = None
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 12, 0, 0); outer.setSpacing(0)
        body = QWidget(); body.setMinimumWidth(0)
        layout = QVBoxLayout(body); layout.setContentsMargins(0, 0, 4, 8); layout.setSpacing(14)

        # Responsive KPI metric grid (1x4 wide, 2x2 narrow)
        self.stats_grid = QGridLayout(); self.stats_grid.setHorizontalSpacing(12); self.stats_grid.setVerticalSpacing(12)
        c1, self.stat_bases, self.stat_bases_sub = _stat_card('Bases Ready')
        c2, self.stat_stored, self.stat_stored_sub = _stat_card('Stored in Results')
        c3, self.stat_listed, self.stat_listed_sub = _stat_card('Active Listings')
        c4, self.stat_crafts, self.stat_crafts_sub = _stat_card('Session Crafts')
        self._kpi_cards = [c1, c2, c3, c4]
        self._layout_kpis(4)
        layout.addLayout(self.stats_grid)

        # Responsive 2-column split (side-by-side wide, stacked narrow)
        self.split = QBoxLayout(QBoxLayout.Direction.LeftToRight); self.split.setSpacing(14)

        plan_card = QFrame(); plan_card.setObjectName('setupCard'); plan_card.setMinimumWidth(0)
        pl = QVBoxLayout(plan_card); pl.setContentsMargins(18, 16, 18, 16); pl.setSpacing(10)
        phead = QHBoxLayout(); phead.setSpacing(8)
        self.name = QLabel(); self.name.setObjectName('section'); self.name.setWordWrap(True)
        phead.addWidget(self.name, 1)
        self.enabled_badge = QLabel('0 enabled'); self.enabled_badge.setObjectName('badge')
        self.enabled_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        phead.addWidget(self.enabled_badge)
        self.setup = QPushButton('Review setup'); self.setup.setObjectName('quiet')
        self.setup.setProperty('_icon_name', 'positions'); self.setup.setProperty('_icon_role', 'default')
        self.setup.setIcon(icon('positions'))
        self.setup.clicked.connect(owner.open_guide); phead.addWidget(self.setup)
        pl.addLayout(phead)
        self.recipes_list = QVBoxLayout(); self.recipes_list.setSpacing(10)
        pl.addLayout(self.recipes_list)
        # Retained text summaries for programmatic inspection / screen readers.
        self.base = QLabel(); self.base.setObjectName('subtitle'); self.base.setWordWrap(True); self.base.hide()
        self.products = QLabel(); self.products.setWordWrap(True); self.products.hide()
        self.stock = QLabel(); self.stock.setObjectName('muted'); self.stock.setWordWrap(True)
        pl.addWidget(self.base); pl.addWidget(self.products); pl.addWidget(self.stock)
        pl.addStretch()
        foot = QHBoxLayout(); foot.setSpacing(8)
        kbd = QLabel('F8'); kbd.setObjectName('kbd')
        kbd.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        foot.addWidget(kbd, 0, Qt.AlignmentFlag.AlignTop)
        self.feedback = QLabel(); self.feedback.setObjectName('muted'); self.feedback.setWordWrap(True)
        foot.addWidget(self.feedback, 1)
        pl.addLayout(foot)
        self.split.addWidget(plan_card, 135)

        jewel_card = QFrame(); jewel_card.setObjectName('setupCard'); jewel_card.setMinimumWidth(0)
        jl = QVBoxLayout(jewel_card); jl.setContentsMargins(18, 16, 18, 16); jl.setSpacing(12)
        jhead = QHBoxLayout(); jhead.setSpacing(8)
        jtitle = QLabel('Latest Verified Jewel'); jtitle.setObjectName('section'); jtitle.setWordWrap(True)
        jhead.addWidget(jtitle, 1)
        self.jewel_slot_badge = QLabel('Waiting'); self.jewel_slot_badge.setObjectName('badge')
        self.jewel_slot_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        jhead.addWidget(self.jewel_slot_badge)
        jl.addLayout(jhead)
        self.latest_item_card = ItemCard()
        self.latest_item_card.setMinimumHeight(180)
        jl.addWidget(self.latest_item_card)
        self.mini_log = QPlainTextEdit(); self.mini_log.setObjectName('log')
        self.mini_log.setReadOnly(True); self.mini_log.setMaximumHeight(92)
        self.mini_log.setPlaceholderText('Recent workflow activity appears here once a scan or craft runs.')
        jl.addWidget(self.mini_log)
        jl.addStretch()
        self.split.addWidget(jewel_card, 100)

        layout.addLayout(self.split, 1)
        sc = scroll(body)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(sc, 1)

    def _layout_kpis(self, cols):
        if cols == self._kpi_cols:
            return
        self._kpi_cols = cols
        for card in self._kpi_cards:
            self.stats_grid.removeWidget(card)
        for c in range(4):
            self.stats_grid.setColumnStretch(c, 1 if c < cols else 0)
        for idx, card in enumerate(self._kpi_cards):
            r, c = divmod(idx, cols)
            self.stats_grid.addWidget(card, r, c)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        self._layout_kpis(2 if w < 700 else 4)
        self.split.setDirection(QBoxLayout.Direction.TopToBottom if w < 760 else QBoxLayout.Direction.LeftToRight)

    def _clear_recipes_list(self):
        while self.recipes_list.count():
            entry = self.recipes_list.takeAt(0)
            w = entry.widget()
            if w:
                w.hide(); w.setParent(None); w.deleteLater()

    def refresh(self):
        state = self.owner.inventory
        recipes = [r for r in state['catalog']['recipes'] if r.get('enabled')]
        products = {p['id']: p for p in state['catalog']['products']}
        selling = bool(state.get('workflow_config', {}).get('sell'))
        flow = state.get('workflow') or {}
        config = state.get('workflow_config') or {}
        from .workflow_setup import flow_counts
        counts = flow_counts(state)
        observed = bool(state.get('snapshots'))

        self.stat_bases.setText(str(counts['bases']) if observed else '-')
        self.stat_bases_sub.setText('Eligible in Bases tab' if observed else 'Scan on next run')
        self.stat_stored.setText(str(counts['stored']) if observed else '-')
        self.stat_stored_sub.setText('Finished in Results' if observed else 'Not scanned yet')
        if selling:
            self.stat_listed.setText(str(counts['listed']) if observed else '0')
            self.stat_listed_sub.setText('Faustus shop active')
        else:
            self.stat_listed.setText('Off')
            self.stat_listed_sub.setText('Auto-selling disabled')
        spent = sum((flow.get('attempts') or {}).values())
        limit = config.get('max_crafts', 1)
        self.stat_crafts.setText(f"{flow.get('crafts', 0)} / {limit}" if limit else f"{flow.get('crafts', 0)} / no limit")
        cap = config.get('max_currency', 0)
        self.stat_crafts_sub.setText(f"{spent:,} / {cap:,} attempts" if cap else f"{spent:,} attempts used")
        self.enabled_badge.setText(f'{len(recipes)} enabled')

        self._clear_recipes_list()
        if not recipes:
            self.name.setText('Active Recipes & Targets')
            self.base.setText('Open Setup wizard to configure a recipe, stash tabs, and currency stacks.')
            self.products.clear()
            empty_lbl = QLabel('No recipes are enabled in this profile yet. Open Review setup to add one.')
            empty_lbl.setObjectName('muted'); empty_lbl.setWordWrap(True)
            self.recipes_list.addWidget(empty_lbl)
        else:
            self.name.setText('Active Recipes & Targets')
            descriptions, names = [], []
            for recipe in recipes:
                rule = recipe.get('filters', {})
                detail = ' · '.join(str(x) for x in (rule.get('base'), rule.get('family')) if x)
                descriptions.append((recipe['name'] + '\n' if len(recipes) > 1 else '') + detail)
                row_frame = QFrame(); row_frame.setObjectName('recipeSubCard')
                row_frame.setMinimumWidth(0)
                rl = QVBoxLayout(row_frame); rl.setContentsMargins(14, 12, 14, 12); rl.setSpacing(6)
                rname = QLabel(recipe['name']); rname.setStyleSheet('font-weight:700;'); rname.setWordWrap(True)
                rl.addWidget(rname)
                pills_flow = FlowLayout(hspacing=6, vspacing=4)
                if rule.get('base'):
                    bp = QLabel(str(rule['base'])); bp.setObjectName('specPill')
                    bp.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                    pills_flow.addWidget(bp)
                pmin, pmax = rule.get('passives_min') or 'Any', rule.get('passives_max') or 'Any'
                imin, imax = rule.get('ilvl_min') or 'Any', rule.get('ilvl_max') or 'Any'
                rp = QLabel(f'{pmin}-{pmax}p · ilvl {imin}-{imax}'); rp.setObjectName('specPill')
                rp.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                pills_flow.addWidget(rp)
                rl.addLayout(pills_flow)
                if rule.get('family'):
                    fam = QLabel(str(rule['family'])); fam.setObjectName('muted'); fam.setWordWrap(True); rl.addWidget(fam)
                rule_sep = QFrame(); rule_sep.setObjectName('rule'); rule_sep.setFixedHeight(1)
                rl.addWidget(rule_sep)
                for pid in recipe.get('products', []):
                    if pid not in products: continue
                    p = products[pid]
                    caption = f"{p['name']}  ·  Storage target: {p['storage_target']}"
                    if selling:
                        caption += f"  ·  Listed target: {p['listing_target']}"
                    names.append(caption)
                    prow = QHBoxLayout(); prow.setSpacing(6)
                    plbl = QLabel('•  ' + p['name']); plbl.setWordWrap(True); prow.addWidget(plbl, 1)
                    sp = QLabel(f"Store {p['storage_target']}"); sp.setObjectName('badge')
                    sp.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
                    prow.addWidget(sp, 0, Qt.AlignmentFlag.AlignVCenter)
                    if selling:
                        lp = QLabel(f"List {p['listing_target']}"); lp.setObjectName('badge'); lp.setProperty('tone', 'success')
                        lp.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
                        prow.addWidget(lp, 0, Qt.AlignmentFlag.AlignVCenter)
                    rl.addLayout(prow)
                self.recipes_list.addWidget(row_frame)
            self.base.setText('\n\n'.join(descriptions))
            self.products.setText('\n\n'.join(dict.fromkeys(names)))

        # Update Latest Verified Jewel card & recent journal strip
        last_text = ''
        last_slot = ''
        results_snap = (state.get('snapshots') or {}).get('results') or {}
        cells = results_snap.get('cells') or {}
        for cell_key in reversed(list(cells.keys())):
            cell = cells.get(cell_key) or {}
            if cell.get('raw_text'):
                last_text = cell['raw_text']; last_slot = f'Results {cell_key}'; break
        if not last_text:
            job = flow.get('job') or {}
            if job.get('raw_text'):
                last_text = job['raw_text']; last_slot = 'Active Craft'
        if last_text:
            try:
                from .core import parse_item
                self.latest_item_card.set_item(parse_item(last_text))
                self.jewel_slot_badge.setText(last_slot or 'Verified')
                self.jewel_slot_badge.setProperty('tone', 'success')
            except Exception:
                self.latest_item_card.clear('Waiting for verified jewel', 'Your latest crafted jewel appears here once stored in Results.')
                self.jewel_slot_badge.setText('Ready')
                self.jewel_slot_badge.setProperty('tone', '')
        else:
            self.latest_item_card.clear('Waiting for verified jewel', 'Your latest crafted jewel appears here once stored in Results.')
            self.jewel_slot_badge.setText('Ready')
            self.jewel_slot_badge.setProperty('tone', '')
        st = self.jewel_slot_badge.style()
        if st: st.unpolish(self.jewel_slot_badge); st.polish(self.jewel_slot_badge)

        log_entries = list(flow.get('log') or [])[-4:]
        if log_entries:
            lines = []
            for entry in log_entries:
                if isinstance(entry, dict):
                    ts = str(entry.get('at', ''))[-8:]
                    msg = str(entry.get('message') or entry.get('text') or '')
                    lines.append(f'{ts}  {msg}'.strip())
                else:
                    lines.append(str(entry))
            self.mini_log.setPlainText('\n'.join(lines))
        else:
            self.mini_log.setPlainText('')

        self.stock.setText((f"Last scan: {counts['bases']} bases · {counts['stored']} stored · {counts['listed']} listed")
                           if observed else 'Stock counts update automatically on the next Resume or scan.')
        done = bool(state.get('cluster_setup', {}).get('completed'))
        self.setup.setText('Review setup' if done else 'Continue setup')
        self.feedback.setText('Pauses crafting immediately. Keep PoE in its calibrated window position.' if done
                              else 'Finish first-time setup to unlock automated crafting.')


class ClusterWindow(WorkflowWindow):
    DEV_VERSION = '1.4.6-dev'

    def __init__(self, inventory_path, dev=True):
        self._cluster_ready = False
        self._cluster_saving = False
        self._cluster_refreshing = False
        self._recipe_editing = False
        self._elevation_pending = False
        self._recovery_override = False
        super().__init__(inventory_path, dev=dev)
        self.profile_root = self.inventory_path.parent.parent
        if self.fresh_profile:
            # Recipe decisions need real modifier metadata. Use one copy mode
            # consistently for scans, staging, crafting and final verification.
            self.inventory['workflow_config']['advanced_copy'] = True
            self.state_data['settings']['advanced_copy'] = True
        else:
            self.inventory['workflow_config'].setdefault('advanced_copy',
                bool(self.state_data['settings'].get('advanced_copy', False)))
        from .workspaces import reset_settings
        reset_settings(self)
        from .cluster_products import ensure_example
        ensure_example(self.state_data, self.inventory)
        self.refresh_presets()
        from .cluster_setup import ClusterSetup
        old = self.guide
        index = self.workspace.indexOf(old)
        self.workspace.removeWidget(old); old.deleteLater()
        self.guide = ClusterSetup(self)
        from .cluster_notifications import SetupNotifications
        self.notifications = SetupNotifications(self)
        self.workspace.insertWidget(index, self.guide)
        # Unify Setup and Cluster Workflow into a single sidebar destination.
        if self.guide_nav in self.nav_buttons:
            self.nav_buttons.remove(self.guide_nav)
        self.guide_nav.hide()
        self.nav_buttons[5].setText('Cluster Workflow')
        self.nav_buttons[5].setAccessibleName('Cluster Workflow')
        self.guide.changed.connect(self.cluster_changed)
        self._nav_labels = [b.text() for b in self.nav_buttons]
        # The new guide replaces the long checklist in this dev shell. The
        # retained checklist object still supplies legacy diagnostic helpers.
        self.workflow_page.tabs.removeTab(0)
        self.cluster_overview = ClusterOverview(self)
        self.workflow_page.tabs.insertTab(0, self.cluster_overview, 'Overview')
        self.workflow_page.tabs.setCurrentIndex(0)
        self.workflow_page.next_step.hide()
        self.workflow_page.manager.setText('Detailed tools')
        self.workflow_page.manager.setToolTip('Inventory, recipe assignments and manual calibration')
        if hasattr(self.workflow_page, 'setup_wizard_btn'):
            self.workflow_page.setup_wizard_btn.clicked.connect(self.open_guide)
            self.workflow_page.setup_wizard_btn.show()
        self.recipe_return = QWidget()
        row = QHBoxLayout(self.recipe_return); row.setContentsMargins(24, 10, 24, 10)
        hint = QLabel('Edit the recipe, then use it in Cluster Workflow.'); hint.setWordWrap(True)
        row.addWidget(hint, 1)
        back = QPushButton('Back to setup'); back.clicked.connect(self.open_guide); row.addWidget(back)
        use = QPushButton('Use this recipe'); use.setObjectName('primary')
        use.clicked.connect(self.cluster_use_recipe); row.addWidget(use)
        self.workspace.parentWidget().layout().insertWidget(0, self.recipe_return)
        self.recipe_return.hide()
        self._arrange_sidebar_groups()
        self._build_theme_controls()
        self._build_profile_controls()
        self.workspace.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._full_min_size = (480, 600)
        self.setMinimumSize(*self._full_min_size); self.resize(1240, 840)
        self._cluster_ready = True
        saved_theme = self.state_data.get('settings', {}).get('color_theme', theme.DEFAULT_THEME)
        self.apply_color_theme(saved_theme, persist=False)
        apply_ux_polish(self)
        self.refresh_profile_controls()
        self.cluster_save()
        self.cluster_changed()
        progress = self.inventory.get('cluster_setup', {})
        if progress.get('completed'):
            self.show_workspace(5)
        elif not progress.get('dismissed'):
            self.open_guide()
        else:
            self.show_workspace(0)

    def _arrange_sidebar_groups(self):
        """Arrange grouped sidebar sections while preserving nav_buttons indices."""
        sv = self.sidebar.layout()
        # Detach nav buttons cleanly from the flat default list before re-inserting in groups.
        for btn in self.nav_buttons:
            sv.removeWidget(btn)
        self._nav_section_labels = []
        groups = [
            ('AUTOMATION', [self.nav_buttons[5], self.nav_buttons[2]]),
            ('CONFIGURATION', [self.nav_buttons[0], self.nav_buttons[1]]),
            ('SYSTEM', [self.nav_buttons[3], self.nav_buttons[4]]),
        ]
        insert_at = 2  # directly beneath brand_row + spacer
        for heading, buttons in groups:
            lbl = QLabel(heading)
            lbl.setObjectName('navSection')
            self._nav_section_labels.append(lbl)
            sv.insertWidget(insert_at, lbl)
            insert_at += 1
            for btn in buttons:
                sv.insertWidget(insert_at, btn)
                insert_at += 1

    def _build_theme_controls(self):
        self.theme_card = QFrame()
        self.theme_card.setObjectName('sideCard')
        box = QVBoxLayout(self.theme_card)
        box.setContentsMargins(11, 9, 11, 10)
        box.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(1, 0, 0, 0)
        header.setSpacing(4)
        lbl = QLabel('COLOR THEME')
        lbl.setObjectName('sideCardLabel')
        header.addWidget(lbl, 1)
        count_lbl = QLabel(str(len(theme.THEMES)))
        count_lbl.setObjectName('muted')
        header.addWidget(count_lbl)
        box.addLayout(header)
        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName('Color theme')
        self.theme_combo.setMinimumWidth(0)
        self.theme_combo.setIconSize(QSize(14, 14))
        self.theme_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.theme_combo.setMinimumContentsLength(10)
        self.theme_combo.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for spec in theme.THEMES:
            self.theme_combo.addItem(theme.swatch_icon(spec.id), spec.name, spec.id)
        self.theme_combo.activated.connect(self._on_theme_selected)
        box.addWidget(self.theme_combo)
        self.sidebar.layout().insertWidget(self.sidebar.layout().count() - 1, self.theme_card)

    def _on_theme_selected(self, index):
        theme_id = self.theme_combo.itemData(index)
        if theme_id:
            self.apply_color_theme(theme_id, persist=True)

    def apply_color_theme(self, theme_id=None, *, persist=False):
        theme.load_bundled_fonts()
        spec = theme.set_theme(theme_id or theme.DEFAULT_THEME)
        css = theme.STYLE
        app = QApplication.instance()
        if app is not None and app.font().family() != theme.UI_FONT:
            app.setFont(theme.app_font(13))
        if self.styleSheet() != css:
            self.setStyleSheet(css)
        if app is not None and len(app.topLevelWidgets()) <= 6 and app.styleSheet() != css:
            app.setStyleSheet(css)
        tab_css = theme.build_tab_style(spec.id)
        if self.workflow_page.tabs.styleSheet() != tab_css:
            self.workflow_page.tabs.setStyleSheet(tab_css)
        mb_css = theme.build_menubar_style(spec.id)
        if self.menuBar().styleSheet() != mb_css:
            self.menuBar().setStyleSheet(mb_css)
        if self.manager_window and self.manager_window.isVisible():
            self.manager_window.setStyleSheet(css)
            self.manager_window.navigation.setStyleSheet(tab_css)
            if hasattr(self.manager_window, 'result_tabs'):
                self.manager_window.result_tabs.setStyleSheet(tab_css)
        self._refresh_theme_icons()
        if hasattr(self, 'theme_combo'):
            self.theme_combo.blockSignals(True)
            idx = self.theme_combo.findData(spec.id)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)
                self.theme_combo.setToolTip('Color theme: ' + spec.name)
            self.theme_combo.blockSignals(False)
        if persist:
            self.state_data.setdefault('settings', {})['color_theme'] = spec.id
            self.persist()

    def _refresh_theme_icons(self):
        if hasattr(self, 'brand_icon'):
            self.brand_icon.setPixmap(pixmap('layers', theme.ACCENT, 18))
        for btn in self.findChildren(QPushButton):
            glyph = btn.property('_icon_name')
            if not glyph:
                continue
            role = btn.property('_icon_role') or 'default'
            if role == 'nav':
                btn.setIcon(icon(glyph, theme.TEXT_2, theme.NAV_ON_FG, theme.DISABLED))
            elif role == 'primary':
                btn.setIcon(icon(glyph, theme.ON_ACCENT, theme.ON_ACCENT, theme.DISABLED))
            else:
                btn.setIcon(icon(glyph, theme.TEXT_2, theme.TEXT, theme.DISABLED))

    def _build_profile_controls(self):
        self.profile_box = QFrame()
        self.profile_box.setObjectName('sideCard')
        box = QVBoxLayout(self.profile_box)
        box.setContentsMargins(11, 9, 11, 10)
        box.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(1, 0, 0, 0)
        header.setSpacing(4)
        lbl = QLabel('ACTIVE PROFILE')
        lbl.setObjectName('sideCardLabel')
        header.addWidget(lbl, 1)
        self.profile_menu_btn = QPushButton('Manage')
        self.profile_menu_btn.setObjectName('quiet')
        self.profile_menu_btn.setStyleSheet('padding: 2px 20px 2px 6px; min-height: 16px; font-size: 11px;')
        self.profile_menu_btn.setAccessibleName('Manage saved profiles')
        menu = QMenu(self.profile_menu_btn)
        menu.addAction('New blank profile…', lambda: self.create_profile_dialog(False))
        menu.addAction('Duplicate current profile…', lambda: self.create_profile_dialog(True))
        menu.addAction('Import profile from folder…', self.import_profile_dialog)
        menu.addSeparator()
        menu.addAction('Rename current profile…', self.rename_profile_dialog)
        menu.addAction('Delete a saved profile…', self.delete_profile_dialog)
        self.profile_menu_btn.setMenu(menu)
        header.addWidget(self.profile_menu_btn)
        box.addLayout(header)
        self.profile_combo = QComboBox()
        self.profile_combo.setAccessibleName('Active profile')
        self.profile_combo.setMinimumWidth(0)
        self.profile_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.profile_combo.setMinimumContentsLength(10)
        self.profile_combo.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.profile_combo.activated.connect(self._on_profile_selected)
        box.addWidget(self.profile_combo)
        self.sidebar.layout().insertWidget(self.sidebar.layout().count() - 1, self.profile_box)
        profiles_submenu = self.tools_btn.menu().addMenu('Profiles')
        profiles_submenu.addAction('New blank profile…', lambda: self.create_profile_dialog(False))
        profiles_submenu.addAction('Duplicate current profile…', lambda: self.create_profile_dialog(True))
        profiles_submenu.addAction('Import profile from folder…', self.import_profile_dialog)
        profiles_submenu.addSeparator()
        profiles_submenu.addAction('Rename current profile…', self.rename_profile_dialog)
        profiles_submenu.addAction('Delete a saved profile…', self.delete_profile_dialog)

    def refresh_profile_controls(self):
        if not hasattr(self, 'profile_combo'):
            return
        try:
            active, items = profiles.list_profiles(self.profile_root)
        except profiles.ProfileError:
            return
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        for entry in items:
            self.profile_combo.addItem(entry['name'], entry['slug'])
        idx = self.profile_combo.findData(active)
        if idx >= 0:
            self.profile_combo.setCurrentIndex(idx)
            self.profile_combo.setToolTip('Active profile: ' + items[idx]['name'])
        self.profile_combo.blockSignals(False)

    def _profiles_locked(self):
        if self.running or self.workflow_busy or self.guide.busy or self.active_capture is not None:
            warn(self, 'Pause crafting and finish any active check before changing profiles.')
            return True
        if self.manager_window and self.manager_window.isVisible():
            warn(self, 'Close Detailed tools before changing profiles.')
            return True
        if self.positions_page.dirty:
            self.show_workspace(1)
            warn(self, 'Save or discard your currency position edits before changing profiles.')
            return True
        if getattr(self.settings_page, 'dirty', False):
            self.show_workspace(4)
            warn(self, 'Save or discard your settings edits before changing profiles.')
            return True
        return False

    def _on_profile_selected(self, index):
        slug = self.profile_combo.itemData(index)
        if not slug:
            return
        try:
            active, _ = profiles.list_profiles(self.profile_root)
        except profiles.ProfileError:
            return
        if slug == active:
            return
        if not self.switch_profile(slug):
            self.refresh_profile_controls()

    def switch_profile(self, slug):
        if self._profiles_locked():
            return False
        if not self.guide.save() or not self.cluster_save():
            return False
        try:
            entry = profiles.switch_profile(self.profile_root, slug)
        except (OSError, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        self._reload_active_profile(entry['name'])
        return True

    def create_profile_dialog(self, duplicate=False):
        if self._profiles_locked():
            return False
        title = 'Duplicate profile' if duplicate else 'New blank profile'
        name, ok = QInputDialog.getText(self, title, 'Profile name:')
        if not ok or not name.strip():
            return False
        if not self.guide.save() or not self.cluster_save():
            return False
        try:
            entry = profiles.create_profile(self.profile_root, name, duplicate=duplicate, activate=True)
        except (OSError, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        self._reload_active_profile(entry['name'])
        return True

    def import_profile_dialog(self):
        if self._profiles_locked():
            return False
        folder = QFileDialog.getExistingDirectory(self, 'Select Crafting Exile build folder to import')
        if not folder:
            return False
        default_name = Path(folder).name
        name, ok = QInputDialog.getText(self, 'Import profile', 'Name for imported profile:', text=default_name)
        if not ok or not name.strip():
            return False
        if not self.guide.save() or not self.cluster_save():
            return False
        try:
            entry = profiles.import_profile(self.profile_root, folder, name, activate=True)
        except (OSError, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        self._reload_active_profile(entry['name'])
        return True

    def rename_profile_dialog(self):
        if self._profiles_locked():
            return False
        try:
            active, items = profiles.list_profiles(self.profile_root)
            current = next(x for x in items if x['slug'] == active)
        except (StopIteration, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        name, ok = QInputDialog.getText(self, 'Rename profile', 'New profile name:', text=current['name'])
        if not ok or not name.strip():
            return False
        try:
            profiles.rename_profile(self.profile_root, active, name)
        except (OSError, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        self.refresh_profile_controls()
        self.set_status('Profile renamed to ' + name.strip())
        return True

    def delete_profile_dialog(self):
        if self._profiles_locked():
            return False
        try:
            active, items = profiles.list_profiles(self.profile_root)
        except profiles.ProfileError as exc:
            warn(self, str(exc))
            return False
        removable = [x for x in items if x['slug'] != active]
        if not removable:
            warn(self, 'Switch to another profile first. The active profile cannot be deleted.')
            return False
        labels = [x['name'] for x in removable]
        chosen, ok = QInputDialog.getItem(self, 'Delete saved profile', 'Profile to delete:', labels, 0, False)
        if not ok or not chosen:
            return False
        target = next(x for x in removable if x['name'] == chosen)
        if QMessageBox.question(self, 'Delete saved profile',
                f"Delete saved profile '{target['name']}'? This removes its saved copy from profiles/.") != QMessageBox.StandardButton.Yes:
            return False
        try:
            profiles.delete_profile(self.profile_root, target['slug'])
        except (OSError, profiles.ProfileError) as exc:
            warn(self, str(exc))
            return False
        self.refresh_profile_controls()
        self.set_status('Deleted profile: ' + target['name'])
        return True

    def _reload_active_profile(self, display_name=''):
        from .cluster_products import ensure_example
        from .workflow import initialize, startup
        from .workflow_positions import migrate_positions, sync_positions
        from .workflow_limits import sync_currency_limits
        from .workspaces import reset_settings
        self._cluster_picture_cache = {}
        self.state_data = load_state()
        self.inventory = json.loads(self.inventory_path.read_text(encoding='utf-8'))
        initialize(self.inventory)
        startup(self.inventory)
        self.inventory['workflow_config'].setdefault(
            'advanced_copy', bool(self.state_data['settings'].get('advanced_copy', False)))
        migrate_positions(self.inventory, self.state_data)
        sync_positions(self.inventory, self.state_data['currencies'])
        sync_currency_limits(self.inventory, self.state_data['currencies'])
        ensure_example(self.state_data, self.inventory)
        self.load_recipe(self.state_data['recipe'])
        self.refresh_presets()
        self.positions_page.reload()
        self.positions_page.reload_chain()
        self.update_positions()
        reset_settings(self)
        self.apply_settings()
        self.workflow_page.load()
        self.guide._recipe_signature = None
        self.guide._loaded_recipe = None
        self.guide._configured_signature = None
        self.guide.example = ensure_example(self.state_data, self.inventory)
        for cal in self.guide.calibrations:
            cal.frame = None
            cal.candidate = None
            cal.point = None
            cal._show_frame()
        self.guide._load_saved()
        self.guide.refresh()
        self.cluster_overview.refresh()
        self.apply_color_theme(self.state_data.get('settings', {}).get('color_theme', theme.DEFAULT_THEME), persist=False)
        self.refresh_profile_controls()
        self.cluster_save()
        self._recovery_override = False
        progress = self.inventory.get('cluster_setup', {})
        if progress.get('completed'):
            self.show_workspace(5)
        elif not progress.get('dismissed'):
            self.open_guide()
        else:
            self.show_workspace(0)
        if display_name:
            self.set_status('Switched to profile: ' + display_name)
            self.append_log('Switched to profile: ' + display_name)

    def cluster_save(self):
        if self.running or self.workflow_busy or self._cluster_saving: return False
        self._cluster_saving = True
        paths = (data_path() / 'state.json', self.inventory_path)
        previous = {}
        try:
            previous = {path: path.read_bytes() if path.exists() else None for path in paths}
            self.persist()
            self.save_inventory(self.inventory)
            if profiles.has_profiles(self.profile_root):
                profiles.save_active_snapshot(self.profile_root)
            if hasattr(self, 'workflow_page'): self.workflow_page.load()
            if not self.positions_page.dirty: self.positions_page.reload()
            return True
        except (OSError, ValueError) as exc:
            for path, content in previous.items():
                try:
                    if content is None:
                        if path.exists(): path.unlink()
                    else: atomic_json(path, json.loads(content))
                except OSError: pass
            self.set_status('Could not save setup: ' + str(exc))
            return False
        finally:
            self._cluster_saving = False

    def persist(self):
        if self._cluster_ready:
            config = self.inventory['workflow_config']
            chosen = bool(self.state_data['settings'].get('advanced_copy', False))
            previous = bool(config.get('advanced_copy', False))
            if chosen != previous:
                flow = self.inventory['workflow']
                phase = self.inventory.get('transfer_session', {}).get('phase', 'idle')
                if (self.running or self.workflow_busy or self.guide.busy or flow.get('job')
                        or flow.get('suspended_craft') or phase not in ('idle', 'complete', 'recovered')):
                    self.state_data['settings']['advanced_copy'] = previous
                    self.set_status('Finish or recover the current item before changing item-copy mode.')
                    from .workspaces import reset_settings
                    QTimer.singleShot(0, lambda: reset_settings(self))
                else:
                    config['advanced_copy'] = chosen
                    self.inventory['snapshots'] = {}
                    self.inventory.pop('setup_audit', None)
                    if 'merchant' in self.inventory: self.inventory['merchant'].pop('snapshot', None)
                    self.save_inventory(self.inventory)
        super().persist()

    def cluster_changed(self):
        if not self._cluster_ready or self._cluster_refreshing: return
        self._cluster_refreshing = True
        try:
            if not self.workflow_busy and not self.running:
                self.guide.refresh()
                self.cluster_overview.refresh()
            busy = bool(self.running or self.workflow_busy or self.guide.busy)
            for b in self.nav_buttons: b.setEnabled(not self.guide.busy)
            self.compact_btn.setEnabled(not self.guide.busy)
            self.tools_btn.setEnabled(not self.guide.busy)
            if hasattr(self, 'profile_combo'):
                self.profile_combo.setEnabled(not busy)
                self.profile_menu_btn.setEnabled(not busy)
            self.workflow_page.resume.setEnabled(not busy)
            self.workflow_page.manager.setEnabled(not busy)
            self.workflow_page.next_step.hide()
        finally:
            self._cluster_refreshing = False

    def open_guide(self):
        if not self._cluster_ready: return
        if self.running or self.workflow_busy or self.guide.busy: return
        if self.manager_window and self.manager_window.isVisible():
            self.manager_window.close()
            if self.manager_window.isVisible(): return
        self._recovery_override = False
        self.guide.reopen()
        self.show_workspace(self.workspace.indexOf(self.guide))

    def show_workspace(self, index):
        if self._cluster_ready and self.guide.busy: return
        guide_index = self.workspace.indexOf(self.guide) if self._cluster_ready else -1
        if self._cluster_ready and index == 5:
            completed = bool(self.inventory.get('cluster_setup', {}).get('completed'))
            if not completed and not self._recovery_override:
                self.guide.reopen()
                index = guide_index
        elif self._cluster_ready and index != 5:
            self._recovery_override = False
        super().show_workspace(index)
        if self._cluster_ready:
            if index == guide_index:
                self.nav_buttons[5].setChecked(True)
            self.recipe_return.setVisible(index == 0 and self._recipe_editing)
            if index in (5, guide_index):
                self.run_panel.hide()
            if hasattr(self.workflow_page, 'recovery_banner'):
                self.workflow_page.recovery_banner.setVisible(
                    index == 5 and self._recovery_override and not self.inventory.get('cluster_setup', {}).get('completed')
                )
            self.workflow_page.next_step.hide()
            self.cluster_changed()

    def cluster_open_recovery(self):
        if not self.guide.save(): return
        self._recovery_override = True
        self.show_workspace(5)

    def cluster_leave_setup(self):
        if not self.guide.save(): return
        self._recovery_override = False
        completed = bool(self.inventory.get('cluster_setup', {}).get('completed'))
        self.show_workspace(5 if completed else 0)

    def cluster_open_recipes(self):
        if not self.guide.save(): return
        assignment = self.guide.assignment()
        if assignment:
            self.load_recipe(copy.deepcopy(assignment['recipe']))
            index = self.preset.findText(assignment['name'])
            if index >= 0:
                self.preset.blockSignals(True); self.preset.setCurrentIndex(index); self.preset.blockSignals(False)
        self._recipe_editing = True
        self.show_workspace(0)

    def cluster_use_recipe(self):
        from .core import validate_recipe
        from .inventory_catalog import filters
        recipe = self.recipe()
        issues = validate_recipe(recipe)
        if issues:
            warn(self, '\n'.join(issues)); return
        name = self.preset.currentText().strip() or 'My cluster recipe'
        assignment = dict(id=uuid.uuid4().hex, name=name, recipe=copy.deepcopy(recipe),
                          filters=filters(), products=[], enabled=False, source='Recipe editor')
        self.inventory['catalog']['recipes'].append(assignment)
        progress = self.inventory.setdefault('cluster_setup', {})
        progress.setdefault('draft', {})['recipe_id'] = assignment['id']
        progress['draft']['recipe_part'] = 0
        progress['stage'] = 'recipe'
        self._recipe_editing = False
        if self.cluster_save(): self.guide.refresh(); self.open_guide()

    def cluster_start(self):
        if self.running or self.workflow_busy or self.guide.busy: return False
        if not self.guide.save(): return False
        from .cluster_setup_model import ready_issues
        issues = ready_issues(self.inventory, self.state_data)
        if issues:
            warn(self, '\n'.join(issues)); return False
        from .inventory import now
        flow = self.inventory['workflow']
        if flow.get('job') or flow.get('suspended_craft'):
            warn(self, 'Finish or recover the current item before starting a first-craft test.'); return False
        self.inventory['cluster_setup']['first_run'] = dict(active=True,
            crafts_before=flow['crafts'], started=now(), session_id=flow.get('session_id'))
        self.inventory['workflow_config']['max_crafts'] = flow['crafts'] + 1
        self.inventory['craft_config']['total_limit'] = self.inventory['workflow_config']['max_currency']
        if not self.cluster_save(): return False
        self.workflow_page.cursor_clear.setChecked(True)
        self.launch_workflow(False)
        return bool(self.workflow_busy)

    cluster_start_trial = cluster_start

    def cluster_notify(self, title, message, *, failed=False):
        self.notifications.notify(title, message, failed=failed)

    def ensure_game_access(self):
        """Elevate only for a verified game/app privilege mismatch."""
        if self._elevation_pending: return False
        from .inventory_setup import WindowFocus
        from .windows_privileges import needs_elevation, request_elevation
        try:
            candidates = WindowFocus().candidates()
            # The calibration/runner reports missing or ambiguous game windows.
            if len(candidates) != 1 or not needs_elevation(candidates[0]): return True
            if self.running or self.workflow_busy or self.guide.busy:
                raise ValueError('Pause the current operation before restarting as administrator.')
            if not self.guide.save():
                raise ValueError('Could not save setup. Fix the save error before restarting as administrator.')
            self.set_status('PoE is running as administrator. Saving setup and restarting with the same access…')
            request_elevation(self.inventory_path.parent.parent)
            self._elevation_pending = True
            for timer in (self.hotkeys, self.guard_timer, self.status_timer): timer.stop()
            self.setEnabled(False)
            QTimer.singleShot(0, self.close)
            return False
        except Exception as exc:
            self.set_status(str(exc)); self.guide.say(str(exc), error=True)
            return False

    def launch_workflow(self, recovery, restart=False):
        if self._cluster_ready:
            if self.guide.busy or self.active_capture is not None: return
            flow = self.inventory['workflow']
            if (not recovery and not flow.get('job') and not flow.get('suspended_craft')
                    and not self.inventory.get('cluster_setup', {}).get('completed')):
                from .cluster_setup_model import ready_issues
                issues = ready_issues(self.inventory, self.state_data)
                if issues:
                    self.open_guide(); self.guide.say(issues[0], error=True); return
            if not self.ensure_game_access(): return
            from .inventory_setup import focus_preserving_geometry
            try:
                focus_preserving_geometry(self.inventory['empty_reference']['window_rect'])
            except Exception as exc:
                self.guide.say(str(exc), error=True); self.set_status(str(exc)); return
        return super().launch_workflow(recovery, restart)

    def resume_workflow(self):
        if not self._cluster_ready:
            return super().resume_workflow()
        if self.running or self.workflow_busy or self.guide.busy: return
        if not self.workflow_page.save(): return
        from .workflow import settings_issues
        issues = settings_issues(self.inventory)
        if not self.inventory.get('cluster_setup', {}).get('completed') and not self.inventory['workflow'].get('job'):
            self.open_guide(); return
        if issues: warn(self, '\n'.join(issues)); return
        if not self.workflow_page.cursor_clear.isChecked():
            warn(self, 'Clear the game cursor, then tick Nothing is held on the game cursor.'); return
        self.launch_workflow(False)

    def flow_finished(self):
        was_running = self.workflow_busy
        super().flow_finished()
        if self._cluster_ready:
            self.guide.refresh()
            self.cluster_changed()
            setup = self.inventory.get('cluster_setup', {})
            if setup.get('first_run') and not setup.get('completed'):
                self.show_workspace(self.workspace.indexOf(self.guide))
            if was_running:
                from .cluster_setup_model import trial_result
                result = trial_result(self.inventory)
                if result and not setup.get('completed'):
                    self.cluster_notify('Your first cluster is ready', 'Return to setup to review the finished item.')
                else:
                    self.cluster_notify('Cluster Workflow stopped', self.inventory['workflow'].get('reason') or 'Return to Crafting Exile to review the run.')

    def flush_flow_ui(self):
        super().flush_flow_ui()
        if self._cluster_ready:
            self.workflow_page.next_step.hide()
            if not self.workflow_busy: self.cluster_changed()

    def start_run(self, chain=False):
        if self._cluster_ready and self.guide.busy: return
        return super().start_run(chain)

    def run_demo(self):
        if self._cluster_ready and self.guide.busy: return
        return super().run_demo()

    def stop_run(self):
        if self._cluster_ready and self.guide.busy: self.guide.cancel()
        super().stop_run()

    def open_manager(self, tab=None):
        if self._cluster_ready and self.guide.busy: return
        super().open_manager(tab)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._cluster_ready: return
        if self.compact_mode:
            self.tools_btn.setVisible(True)
            self.compact_btn.setVisible(True)
            return
        narrow = self.width() < 840
        self.sidebar.setFixedWidth(60 if narrow else 246)
        self.sidebar.layout().setContentsMargins(6 if narrow else 14, 20, 6 if narrow else 14, 14)
        for button, name in zip(self.nav_buttons, self._nav_labels):
            button.setText('' if narrow else name)
            button.setToolTip(name); button.setAccessibleName(name)
        for label in self.sidebar.findChildren(QLabel):
            if label.objectName() in ('brand', 'navSection'):
                label.setVisible(not narrow)
        self.tools_btn.setVisible(not narrow); self.compact_btn.setVisible(not narrow)
        if hasattr(self, 'theme_card'): self.theme_card.setVisible(not narrow)
        if hasattr(self, 'profile_box'): self.profile_box.setVisible(not narrow)

    def closeEvent(self, event):
        if self._cluster_ready:
            if self.guide.busy:
                self.guide.cancel(); event.ignore(); QTimer.singleShot(200, self.close); return
            if not self.workflow_busy and not self.running and not self.guide.save():
                event.ignore(); return
        super().closeEvent(event)
        if event.isAccepted(): self.notifications.close()


def main(root=None):
    root = Path(root or (Path(sys.executable).parent if getattr(sys, 'frozen', False) else
        os.environ.get('CRAFTINGEXILE_WORKFLOW_ROOT') or
        Path(__file__).resolve().parents[1] / 'build/cluster-dev-1.4.6'))
    os.environ['CRAFTINGEXILE_DATA_DIR'] = str(root / 'userdata')
    app = QApplication(sys.argv)
    theme.load_bundled_fonts()
    app.setApplicationName('Crafting Exile Cluster Workflow')
    app.setStyle('Fusion')
    app.setFont(theme.app_font(13))
    app.setStyleSheet(theme.STYLE)
    app.setWindowIcon(QIcon(str(asset_path('app.ico'))))
    window = ClusterWindow(root / 'workflow-data/inventory.json')
    window.quit_on_close = True; window.show()
    return app.exec()
