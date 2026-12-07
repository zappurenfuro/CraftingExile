"""Cluster development shell using the original graphite/brass workspaces."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QFont, QIcon, QColor, QBrush
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                              QBoxLayout, QFrame, QLabel, QPushButton, QSizePolicy, QComboBox,
                              QMenu, QInputDialog, QFileDialog, QMessageBox, QPlainTextEdit,
                              QTableWidget, QTableWidgetItem, QHeaderView, QCheckBox)

from .app import MainWindow, warn
from .workflow_app import WorkflowWindow, _clear_table_widgets, _center_checkbox
from .storage import asset_path, atomic_json, data_path, load_state
from . import theme
from .theme import STYLE
from .icons import icon, pixmap
from .run_widgets import ItemCard, FlowLayout, apply_ux_polish
from .workspaces import scroll, style_table
from .ledger_ui import LedgerPage, MerchantStrip, _format_duration
from . import profiles


def _metric_pair(caption):
    wrap = QWidget()
    wrap.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    hl = QHBoxLayout(wrap); hl.setContentsMargins(0, 0, 0, 0); hl.setSpacing(6)
    lbl = QLabel(caption); lbl.setObjectName('muted')
    val = QLabel('-'); val.setObjectName('mono')
    val.setStyleSheet('font-weight: 600;')
    hl.addWidget(lbl); hl.addWidget(val)
    return wrap, val


def _hairline():
    line = QFrame(); line.setObjectName('rule'); line.setFixedHeight(1)
    return line


def _recipe_filter_summary(rule):
    parts = []
    base = str(rule.get('base') or '').replace(' Cluster Jewel', '').strip()
    if base:
        parts.append(base)
    pmin, pmax = rule.get('passives_min'), rule.get('passives_max')
    if pmin or pmax:
        parts.append(f"{pmin or 'Any'}-{pmax or 'Any'}p")
    imin, imax = rule.get('ilvl_min'), rule.get('ilvl_max')
    if imin or imax:
        parts.append(f"i{imin or '1'}-{imax or '100'}")
    return ' · '.join(parts)


class ClusterOverview(QWidget):
    """Flat asymmetric overview: inline metric strip, recipes/stock table, and right context rail."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self._toggling = False
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 10, 0, 0); outer.setSpacing(0)
        body = QWidget(); body.setMinimumWidth(0)
        layout = QVBoxLayout(body); layout.setContentsMargins(0, 0, 4, 8); layout.setSpacing(12)

        # Flat single-line metric strip (zero KPI card boxes)
        self.metric_flow = FlowLayout(hspacing=18, vspacing=6)
        w_crafts, self.stat_crafts = _metric_pair('Crafts')
        w_bases, self.stat_bases = _metric_pair('Bases')
        w_stored, self.stat_stored = _metric_pair('Stored')
        w_listed, self.stat_listed = _metric_pair('Listed')
        w_chaos, self.stat_chaos = _metric_pair('Chaos')
        w_div, self.stat_divine = _metric_pair('Divine')
        for w in (w_crafts, w_bases, w_stored, w_listed, w_chaos, w_div):
            self.metric_flow.addWidget(w)
        # Hidden secondary text labels kept for compatibility
        self.stat_bases_sub = QLabel(); self.stat_bases_sub.hide()
        self.stat_stored_sub = QLabel(); self.stat_stored_sub.hide()
        self.stat_listed_sub = QLabel(); self.stat_listed_sub.hide()
        self.stat_crafts_sub = QLabel(); self.stat_crafts_sub.hide()
        layout.addLayout(self.metric_flow)
        layout.addWidget(_hairline())

        # Asymmetric 2-pane split: Left 65% recipes & stock table | Right 300px context rail
        self.split = QBoxLayout(QBoxLayout.Direction.LeftToRight); self.split.setSpacing(18)

        left_wrap = QWidget(); left_wrap.setMinimumWidth(0)
        pl = QVBoxLayout(left_wrap); pl.setContentsMargins(0, 0, 0, 0); pl.setSpacing(8)
        phead = QHBoxLayout(); phead.setSpacing(8)
        self.name = QLabel('Recipes & stock'); self.name.setObjectName('section')
        phead.addWidget(self.name, 1)
        self.setup = QPushButton('Edit in setup'); self.setup.setObjectName('quiet')
        self.setup.setProperty('_icon_name', 'positions'); self.setup.setProperty('_icon_role', 'default')
        self.setup.setIcon(icon('positions'))
        self.setup.clicked.connect(owner.open_guide); phead.addWidget(self.setup)
        pl.addLayout(phead)

        self.toggle_error = QLabel(''); self.toggle_error.setObjectName('status')
        self.toggle_error.setProperty('tone', 'error'); self.toggle_error.setWordWrap(True)
        self.toggle_error.hide(); pl.addWidget(self.toggle_error)

        self.recipes_table = QTableWidget(0, 6); style_table(self.recipes_table)
        self.recipes_table.setObjectName('flatTable')
        self.recipes_table.verticalHeader().setDefaultSectionSize(34)
        self.recipes_table.setHorizontalHeaderLabels(['On', 'Recipe / Product', 'Stock', 'Target', 'Min', 'Measured'])
        self.recipes_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.recipes_table.setColumnWidth(0, 38)
        for col in (2, 3, 4, 5):
            self.recipes_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.recipes_table.setMinimumHeight(220)
        pl.addWidget(self.recipes_table, 1)

        self.empty_label = QLabel('No recipes configured yet. Open Setup to add a cluster recipe and targets.')
        self.empty_label.setObjectName('muted'); self.empty_label.setWordWrap(True)
        self.empty_label.hide(); pl.addWidget(self.empty_label)

        # Retained text summaries for programmatic inspection / screen readers.
        self.base = QLabel(); self.base.setObjectName('subtitle'); self.base.setWordWrap(True); self.base.hide()
        self.products = QLabel(); self.products.setWordWrap(True); self.products.hide()
        self.stock = QLabel(); self.stock.setObjectName('muted'); self.stock.setWordWrap(True)
        self.feedback = QLabel(); self.feedback.setObjectName('muted'); self.feedback.setWordWrap(True); self.feedback.hide()
        pl.addWidget(self.base); pl.addWidget(self.products); pl.addWidget(self.stock); pl.addWidget(self.feedback)
        self.split.addWidget(left_wrap, 1)

        # Right context rail (hairline left divider on wide, top divider when stacked)
        self.context_rail = QFrame(); self.context_rail.setObjectName('contextRail')
        self.context_rail.setMinimumWidth(260); self.context_rail.setMaximumWidth(320)
        rl = QVBoxLayout(self.context_rail); rl.setContentsMargins(16, 0, 0, 0); rl.setSpacing(8)

        jhead = QHBoxLayout(); jhead.setSpacing(6)
        jhead.addWidget(QLabel('Current item', objectName='section'), 1)
        self.jewel_slot_label = QLabel(''); self.jewel_slot_label.setObjectName('monoMuted')
        jhead.addWidget(self.jewel_slot_label)
        rl.addLayout(jhead)
        self.latest_item_card = ItemCard()
        self.latest_item_card.setMinimumHeight(136)
        rl.addWidget(self.latest_item_card)
        rl.addWidget(_hairline())

        mhead = QHBoxLayout(); mhead.setSpacing(6)
        mhead.addWidget(QLabel('Merchant shop', objectName='section'), 1)
        self.merchant_count_lbl = QLabel('0 / 144'); self.merchant_count_lbl.setObjectName('monoMuted')
        mhead.addWidget(self.merchant_count_lbl)
        rl.addLayout(mhead)
        self.merchant_strip = MerchantStrip()
        rl.addWidget(self.merchant_strip, 0, Qt.AlignmentFlag.AlignLeft)
        open_ledger = QPushButton('Open Ledger →'); open_ledger.setObjectName('quiet')
        open_ledger.setStyleSheet('padding: 2px 4px; min-height: 22px; font-size: 12px; text-align: left;')
        open_ledger.clicked.connect(lambda: owner.show_workspace(6))
        rl.addWidget(open_ledger, 0, Qt.AlignmentFlag.AlignLeft)
        rl.addWidget(_hairline())

        rl.addWidget(QLabel('Session currency', objectName='section'))
        self.orbs_grid = QGridLayout(); self.orbs_grid.setContentsMargins(0, 0, 0, 0)
        self.orbs_grid.setHorizontalSpacing(14); self.orbs_grid.setVerticalSpacing(4)
        rl.addLayout(self.orbs_grid)
        self.orbs_empty = QLabel('No orbs spent yet'); self.orbs_empty.setObjectName('muted')
        rl.addWidget(self.orbs_empty)
        rl.addStretch()
        self.split.addWidget(self.context_rail, 0)

        layout.addLayout(self.split, 1)
        sc = scroll(body)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(sc, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 780
        self.split.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        if narrow:
            self.context_rail.setMaximumWidth(16777215)
            self.context_rail.layout().setContentsMargins(0, 10, 0, 0)
        else:
            self.context_rail.setMaximumWidth(320)
            self.context_rail.layout().setContentsMargins(16, 0, 0, 0)

    def _toggle_recipe(self, recipe_id, enabled):
        if self._toggling or self.owner.workflow_busy or self.owner.running:
            return
        self._toggling = True
        self.toggle_error.hide()
        try:
            from .cluster_products import remove_assignment, restore_assignment
            if enabled:
                restore_assignment(self.owner.inventory, recipe_id)
            else:
                remove_assignment(self.owner.inventory, recipe_id)
            self.owner.save_inventory(self.owner.inventory)
            self.owner.workflow_page.load()
            self.owner.cluster_changed()
        except Exception as exc:
            self.toggle_error.setText(str(exc))
            self.toggle_error.show()
            self.refresh()
        finally:
            self._toggling = False

    def _clear_orbs_grid(self):
        while self.orbs_grid.count():
            item = self.orbs_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide(); w.setParent(None); w.deleteLater()

    def refresh(self):
        state = self.owner.inventory
        all_recipes = list(state['catalog']['recipes'])
        configured_recipes = [r for r in all_recipes if r.get('enabled') or r.get('products')]
        enabled_recipes = [r for r in all_recipes if r.get('enabled')]
        products = {p['id']: p for p in state['catalog']['products']}
        selling = bool(state.get('workflow_config', {}).get('sell'))
        flow = state.get('workflow') or {}
        config = state.get('workflow_config') or {}
        policies = config.get('policies') or {}
        from .workflow_setup import flow_counts
        from .monitor_feed import project
        counts = flow_counts(state)
        observed = bool(state.get('snapshots'))
        snap = project(state)
        rec_sales = snap.get('recorded_sales') or {}

        # Update top inline metric strip
        limit = config.get('max_crafts', 1)
        crafts_txt = f"{flow.get('crafts', 0)} / {limit}" if limit else f"{flow.get('crafts', 0)}"
        self.stat_crafts.setText(crafts_txt)
        self.stat_bases.setText(str(counts['bases']) if observed else '—')
        self.stat_stored.setText(str(counts['stored']) if observed else '—')
        self.stat_listed.setText((str(counts['listed']) if observed else '0') if selling else 'Off')
        chaos_val = str(rec_sales.get('chaos') or '0')
        div_val = str(rec_sales.get('divine') or '0')
        self.stat_chaos.setText(f"{chaos_val} c")
        self.stat_chaos.setStyleSheet(f"font-weight: 600; color: {theme.ACCENT};")
        self.stat_divine.setText(f"{div_val} d")
        self.stat_divine.setStyleSheet(f"font-weight: 600; color: {theme.DIVINE};")

        # Count current stored & listed per product_id
        listed_by_pid = {}
        for lrow in (flow.get('listings') or []):
            if lrow.get('status') in ('listed', 'missing') and lrow.get('product_id'):
                listed_by_pid[lrow['product_id']] = listed_by_pid.get(lrow['product_id'], 0) + 1
        stored_by_pid = {}
        results_snap = (state.get('snapshots') or {}).get('results') or {}
        for cell in (results_snap.get('cells') or {}).values():
            pid = cell.get('product_id') if isinstance(cell, dict) else None
            if pid:
                stored_by_pid[pid] = stored_by_pid.get(pid, 0) + 1
        raw_stats = snap.get('recipe_stats') or []
        recipe_stats = {s.get('name') or s.get('recipe'): s for s in raw_stats if isinstance(s, dict) and (s.get('name') or s.get('recipe'))} if isinstance(raw_stats, list) else dict(raw_stats)

        # Populate flat recipes & products table
        _clear_table_widgets(self.recipes_table)
        has_rows = bool(configured_recipes)
        self.recipes_table.setVisible(has_rows)
        self.empty_label.setVisible(not has_rows)

        descriptions, names = [], []
        busy = bool(self.owner.workflow_busy or self.owner.running)
        group_bg = QBrush(QColor(theme.RAISED))
        dim_fg = QBrush(QColor(theme.TEXT_3))
        text_fg = QBrush(QColor(theme.TEXT))
        mono_font = QFont(theme.MONO_FONT); mono_font.setPixelSize(12)
        bold_font = QFont(theme.UI_FONT); bold_font.setPixelSize(13); bold_font.setWeight(QFont.Weight.DemiBold)

        row_idx = 0
        for recipe in configured_recipes:
            is_on = bool(recipe.get('enabled'))
            rule = recipe.get('filters', {})
            detail = _recipe_filter_summary(rule)
            if is_on:
                full_desc = ' · '.join(str(x) for x in (rule.get('base'), rule.get('family')) if x)
                descriptions.append((recipe['name'] + '\n' if len(enabled_recipes) > 1 else '') + full_desc)

            self.recipes_table.insertRow(row_idx)
            chk = QCheckBox()
            chk.setChecked(is_on)
            chk.setEnabled(not busy)
            chk.setAccessibleName(f"Enable {recipe['name']}")
            chk.setToolTip('Toggle this recipe on or off in Cluster Workflow')
            rid = recipe['id']
            chk.toggled.connect(lambda checked, recipe_id=rid: self._toggle_recipe(recipe_id, checked))
            self.recipes_table.setCellWidget(row_idx, 0, _center_checkbox(chk))

            title_text = recipe['name'] + (f"   ·   {detail}" if detail else '')
            it_name = QTableWidgetItem(title_text)
            it_name.setFlags(it_name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_name.setFont(bold_font)
            it_name.setForeground(text_fg if is_on else dim_fg)
            it_name.setToolTip(f"{recipe['name']}\n{rule.get('family', '')}".strip())

            stat = recipe_stats.get(recipe['name']) or {}
            crafts_done = int(stat.get('crafts', 0))
            state_txt = f"{crafts_done} crafted" if crafts_done else ('Active' if is_on else 'Paused')
            it_stock = QTableWidgetItem(state_txt)
            it_stock.setFlags(it_stock.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_stock.setForeground(dim_fg)
            it_stock.setFont(mono_font)

            prod_ids = [pid for pid in recipe.get('products', []) if pid in products]
            it_target = QTableWidgetItem(f"{len(prod_ids)} product{'s' if len(prod_ids) != 1 else ''}")
            it_target.setFlags(it_target.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_target.setForeground(dim_fg)

            it_min = QTableWidgetItem('')
            it_min.setFlags(it_min.flags() & ~Qt.ItemFlag.ItemIsEditable)

            avg_txt = ''
            if crafts_done:
                avg_s = float(stat.get('seconds', 0.0)) / crafts_done
                alts = int((stat.get('counts') or {}).get('alteration', 0))
                avg_alt = alts / crafts_done
                avg_txt = f"{_format_duration(avg_s)} · {avg_alt:.0f} Alt" if alts else _format_duration(avg_s)
            it_avg = QTableWidgetItem(avg_txt)
            it_avg.setFlags(it_avg.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_avg.setFont(mono_font)
            it_avg.setForeground(dim_fg)

            for c, item in ((1, it_name), (2, it_stock), (3, it_target), (4, it_min), (5, it_avg)):
                item.setBackground(group_bg)
                self.recipes_table.setItem(row_idx, c, item)
            # Fill col 0 background cleanly behind checkbox
            c0 = QTableWidgetItem('')
            c0.setFlags(c0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            c0.setBackground(group_bg)
            self.recipes_table.setItem(row_idx, 0, c0)
            row_idx += 1

            # Product sub-rows (show all products when recipe is enabled, or if a disabled recipe still has active listings)
            for pid in prod_ids:
                p = products[pid]
                cur_l = listed_by_pid.get(pid, 0)
                if not is_on and cur_l == 0:
                    continue
                cur_s = stored_by_pid.get(pid, 0)
                if is_on:
                    caption = f"{p['name']}  ·  Storage target: {p['storage_target']}"
                    if selling:
                        caption += f"  ·  Listed target: {p['listing_target']}"
                    names.append(caption)

                self.recipes_table.insertRow(row_idx)
                c_blank = QTableWidgetItem(''); c_blank.setFlags(c_blank.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.recipes_table.setItem(row_idx, 0, c_blank)

                p_name = QTableWidgetItem('    ' + p['name'])
                p_name.setFlags(p_name.flags() & ~Qt.ItemFlag.ItemIsEditable)
                p_name.setForeground(text_fg if is_on else dim_fg)
                p_name.setToolTip(p['name'])
                self.recipes_table.setItem(row_idx, 1, p_name)

                stock_str = f"{cur_s}S / {cur_l}L" if selling else f"{cur_s}S"
                p_stock = QTableWidgetItem(stock_str)
                p_stock.setFlags(p_stock.flags() & ~Qt.ItemFlag.ItemIsEditable)
                p_stock.setFont(mono_font)
                p_stock.setForeground(text_fg if is_on else dim_fg)
                self.recipes_table.setItem(row_idx, 2, p_stock)

                tgt_str = f"S {p['storage_target']} · L {p['listing_target']}" if selling else f"Store {p['storage_target']}"
                p_tgt = QTableWidgetItem(tgt_str)
                p_tgt.setFlags(p_tgt.flags() & ~Qt.ItemFlag.ItemIsEditable)
                p_tgt.setFont(mono_font)
                p_tgt.setForeground(dim_fg)
                self.recipes_table.setItem(row_idx, 3, p_tgt)

                pol = policies.get(pid) or {}
                min_val = str(pol.get('minimum') or '').strip()
                cur_sym = 'd' if str(pol.get('currency', 'chaos')).lower().startswith('d') else 'c'
                min_str = f"{min_val} {cur_sym}" if min_val else '—'
                p_min = QTableWidgetItem(min_str)
                p_min.setFlags(p_min.flags() & ~Qt.ItemFlag.ItemIsEditable)
                p_min.setFont(mono_font)
                p_min.setForeground(QBrush(QColor(theme.DIVINE if cur_sym == 'd' else theme.ACCENT)) if min_val else dim_fg)
                self.recipes_table.setItem(row_idx, 4, p_min)

                p_extra = QTableWidgetItem('Repricing' if (not is_on and cur_l > 0) else '')
                p_extra.setFlags(p_extra.flags() & ~Qt.ItemFlag.ItemIsEditable)
                p_extra.setForeground(dim_fg)
                self.recipes_table.setItem(row_idx, 5, p_extra)
                row_idx += 1

        if not enabled_recipes:
            self.base.setText('Open Setup to configure a recipe, stash tabs, and currency stacks.')
            self.products.clear()
        else:
            self.base.setText('\n\n'.join(descriptions))
            self.products.setText('\n\n'.join(dict.fromkeys(names)))

        # Update right rail: Current item (zero perpetual Waiting/Ready pills!)
        last_text = ''
        last_slot = ''
        cells = results_snap.get('cells') or {}
        for cell_key in reversed(list(cells.keys())):
            cell = cells.get(cell_key) or {}
            if cell.get('raw_text'):
                last_text = cell['raw_text']; last_slot = f'Results {cell_key}'; break
        if not last_text:
            job = flow.get('job') or {}
            if job.get('raw_text'):
                last_text = job['raw_text']; last_slot = 'Staging'
        if last_text:
            try:
                from .core import parse_item
                self.latest_item_card.set_item(parse_item(last_text))
                self.jewel_slot_label.setText(last_slot)
                self.jewel_slot_label.show()
            except Exception:
                self.latest_item_card.clear('No jewel scanned yet', 'The latest crafted jewel appears here once stored in Results.')
                self.jewel_slot_label.hide()
        else:
            self.latest_item_card.clear('No jewel scanned yet', 'The latest crafted jewel appears here once stored in Results.')
            self.jewel_slot_label.hide()

        # Update right rail: Merchant strip
        active_listings = snap.get('listings') or []
        self.merchant_strip.set_listings(active_listings)
        self.merchant_count_lbl.setText(f"{len(active_listings)} / 144")

        # Update right rail: Session currency counts (2-col mono grid)
        self._clear_orbs_grid()
        orb_counts = {k: int(v) for k, v in (flow.get('counts') or {}).items() if int(v or 0) > 0}
        if orb_counts:
            self.orbs_empty.hide()
            short_names = {
                'alteration': 'Alt', 'augmentation': 'Aug', 'regal': 'Regal',
                'scouring': 'Scour', 'transmutation': 'Trans', 'exalted': 'Exalt',
                'annulment': 'Annul', 'chaos': 'Chaos', 'alchemy': 'Alch',
            }
            for idx, (k, v) in enumerate(sorted(orb_counts.items(), key=lambda kv: -kv[1])[:8]):
                r, c = divmod(idx, 2)
                row_w = QWidget()
                rh = QHBoxLayout(row_w); rh.setContentsMargins(0, 0, 0, 0); rh.setSpacing(6)
                kl = QLabel(short_names.get(k, k[:6].capitalize())); kl.setObjectName('muted')
                vl = QLabel(f"{v:,}"); vl.setObjectName('mono')
                rh.addWidget(kl, 1); rh.addWidget(vl)
                self.orbs_grid.addWidget(row_w, r, c)
        else:
            self.orbs_empty.show()

        self.stock.setText(
            f"Last scan: {counts['bases']} bases · {counts['stored']} stored · {counts['listed']} listed"
            if observed else 'Stock counts update on the next Resume or scan.'
        )
        done = bool(state.get('cluster_setup', {}).get('completed'))
        self.setup.setText('Edit in setup' if done else 'Continue setup')
        self.feedback.setText('F8 pauses crafting immediately.' if done else 'Finish first-time setup to unlock automated crafting.')


class ClusterWindow(WorkflowWindow):
    DEV_VERSION = '1.5.0-dev'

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
        self.ledger_page = LedgerPage(self)
        self.workspace.insertWidget(index, self.ledger_page)  # index 6 matches nav_buttons[6]
        self.guide = ClusterSetup(self)
        from .cluster_notifications import SetupNotifications
        self.notifications = SetupNotifications(self)
        self.workspace.insertWidget(index + 1, self.guide)  # index 7
        # Unify Setup and Cluster Workflow into a single sidebar destination; add Ledger at index 6.
        if self.guide_nav in self.nav_buttons:
            self.nav_buttons.remove(self.guide_nav)
        self.guide_nav.hide()
        self.nav_buttons[5].setText('Cluster Workflow')
        self.nav_buttons[5].setAccessibleName('Cluster Workflow')
        ledger_nav = QPushButton('Ledger')
        ledger_nav.setObjectName('nav')
        ledger_nav.setCheckable(True)
        ledger_nav.setProperty('_icon_name', 'ledger')
        ledger_nav.setProperty('_icon_role', 'nav')
        ledger_nav.setIcon(icon('ledger', theme.TEXT_2, theme.NAV_ON_FG))
        ledger_nav.clicked.connect(lambda: self.show_workspace(6))
        self.nav_buttons.append(ledger_nav)
        self.tools_btn.menu().addAction('Ledger', lambda: self.show_workspace(6))
        self.guide.changed.connect(self.cluster_changed)
        self._nav_labels = [b.text() for b in self.nav_buttons]
        # Replace legacy Setup checklist with Overview; move Listings & Sold to Ledger workspace.
        self.workflow_page.tabs.removeTab(0)
        for redundant in (self.workflow_page.listings_page, self.workflow_page.sales_page):
            tidx = self.workflow_page.tabs.indexOf(redundant)
            if tidx >= 0:
                self.workflow_page.tabs.removeTab(tidx)
                redundant.hide()
        self.cluster_overview = ClusterOverview(self)
        self.workflow_page.tabs.insertTab(0, self.cluster_overview, 'Overview')
        self.workflow_page.tabs.setCurrentIndex(0)
        self.workflow_page.next_step.hide()
        # Retire the legacy Inventory and recipes popup button from the visible UI.
        self.workflow_page.manager.hide()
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
        """Arrange flat sidebar nav with a single hairline divider (no uppercase eyebrows)."""
        sv = self.sidebar.layout()
        for btn in self.nav_buttons:
            sv.removeWidget(btn)
        self._nav_section_labels = []
        primary_nav = [self.nav_buttons[5], self.nav_buttons[6], self.nav_buttons[2]]
        secondary_nav = [self.nav_buttons[0], self.nav_buttons[1], self.nav_buttons[3], self.nav_buttons[4]]
        insert_at = 2  # directly beneath brand_row + spacer
        for btn in primary_nav:
            sv.insertWidget(insert_at, btn)
            insert_at += 1
        self._nav_divider = _hairline()
        sv.insertWidget(insert_at, self._nav_divider)
        insert_at += 1
        for btn in secondary_nav:
            sv.insertWidget(insert_at, btn)
            insert_at += 1

    def _build_theme_controls(self):
        self.theme_card = QWidget()
        box = QVBoxLayout(self.theme_card)
        box.setContentsMargins(2, 6, 2, 4)
        box.setSpacing(4)
        box.addWidget(_hairline())
        lbl = QLabel('Theme'); lbl.setObjectName('muted')
        lbl.setContentsMargins(0, 4, 0, 0)
        box.addWidget(lbl)
        self.theme_combo = QComboBox()
        self.theme_combo.setAccessibleName('Color theme')
        self.theme_combo.setMinimumWidth(0)
        self.theme_combo.setIconSize(QSize(12, 12))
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
        if hasattr(self, 'cluster_overview'):
            self.cluster_overview.merchant_strip.update()
            self.cluster_overview.refresh()
        if hasattr(self, 'ledger_page'):
            self.ledger_page.shop_strip.update()
            self.ledger_page.refresh()
        if hasattr(self, 'theme_combo'):
            self.theme_combo.blockSignals(True)
            idx = self.theme_combo.findData(spec.id)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)
                self.theme_combo.setToolTip('Theme: ' + spec.name)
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
        self.profile_box = QWidget()
        box = QVBoxLayout(self.profile_box)
        box.setContentsMargins(2, 2, 2, 4)
        box.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(4)
        lbl = QLabel('Profile'); lbl.setObjectName('muted')
        header.addWidget(lbl, 1)
        self.profile_menu_btn = QPushButton('Manage')
        self.profile_menu_btn.setObjectName('quiet')
        self.profile_menu_btn.setStyleSheet('padding: 1px 18px 1px 6px; min-height: 18px; font-size: 11px;')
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
        if hasattr(self, 'ledger_page'):
            self.ledger_page.refresh()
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
                if hasattr(self, 'ledger_page'):
                    self.ledger_page.refresh()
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
            if index in (5, 6, guide_index):
                self.run_panel.hide()
            if index == 6 and hasattr(self, 'ledger_page'):
                self.ledger_page.refresh()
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
            if self.workspace.currentIndex() == 6 and hasattr(self, 'ledger_page'):
                self.ledger_page.refresh()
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
        self.sidebar.setFixedWidth(56 if narrow else 224)
        self.sidebar.layout().setContentsMargins(6 if narrow else 12, 18, 6 if narrow else 12, 12)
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
        Path(__file__).resolve().parents[1] / 'build/cluster-dev-1.5.0'))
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
