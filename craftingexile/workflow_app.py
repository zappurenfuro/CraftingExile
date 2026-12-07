"""Separate workflow release, retaining the normal crafting window."""
import copy
import json
import os
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import Qt, QTimer, QObject, Signal
from PySide6.QtGui import QFont, QIcon, QAction
from PySide6.QtWidgets import (QApplication, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QGridLayout, QBoxLayout, QLabel,
    QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit,
    QComboBox, QSpinBox, QCheckBox, QFormLayout, QPlainTextEdit, QMessageBox, QFileDialog, QStackedWidget, QSpacerItem, QSizePolicy)

from .app import MainWindow, warn
from .icons import icon
from .run_widgets import FlowLayout
from .storage import atomic_json, asset_path
from . import theme
from .theme import STYLE, ON_ACCENT, build_tab_style, build_menubar_style
from .workflow import initialize, startup, settings_issues, can_manual_craft, ACTIVE, log
from .workflow_activity import merged_activity
from .workflow_engine import WorkflowEngine
from .workflow_schedule import listing_view, countdown
from .workflow_sales import sales_view
from .workflow_market import MarketClient
from .workflow_live import LiveWorkflow, focus_game
from .workflow_input import PhysicalInputMonitor
from .workspaces import style_table, scroll


WORKFLOW_TAB_STYLE = """
QTabWidget::pane { border:0; background:transparent; margin-top:4px; }
QTabBar { background:transparent; }
QTabBar::tab {
    background:transparent; color:#85858b; border:0; border-bottom:2px solid transparent;
    padding:8px 14px; margin-right:2px; font-weight:500;
}
QTabBar::tab:hover { color:#ededed; }
QTabBar::tab:selected { color:#ededed; border-bottom:2px solid #d8bd83; font-weight:600; }
"""


def _wf_card(spacing=10, margins=(16, 14, 16, 14)):
    frame = QFrame(); frame.setObjectName('setupCard')
    box = QVBoxLayout(frame); box.setContentsMargins(*margins); box.setSpacing(spacing)
    return frame, box


def _wf_rule():
    line = QFrame(); line.setObjectName('rule'); line.setFixedHeight(1)
    return line


def _set_badge(widget, text, tone=''):
    widget.setText(text)
    if widget.property('tone') != tone:
        widget.setProperty('tone', tone)
        st = widget.style()
        if st: st.unpolish(widget); st.polish(widget)


def _center_checkbox(box):
    wrap = QWidget()
    hl = QHBoxLayout(wrap); hl.setContentsMargins(0, 0, 0, 0); hl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    hl.addWidget(box)
    return wrap


def _clear_table_widgets(table):
    for r in range(table.rowCount()):
        for c in range(table.columnCount()):
            w = table.cellWidget(r, c)
            if w is not None:
                table.removeCellWidget(r, c)
                w.hide()
                w.setParent(None)
                w.deleteLater()
    table.clearContents()
    table.setRowCount(0)


class Events(QObject):
    changed=Signal(object)
    finished=Signal()


class WorkflowPage(QWidget):
    def __init__(self,owner):
        super().__init__(); self.owner=owner
        layout=QVBoxLayout(self); layout.setContentsMargins(22,16,22,14); layout.setSpacing(10)

        # Top header with live state pill and utility buttons
        self.header_box=QBoxLayout(QBoxLayout.Direction.LeftToRight); self.header_box.setSpacing(10)
        title_row=QHBoxLayout(); title_row.setSpacing(10)
        label=QLabel('Cluster Workflow'); label.setObjectName('title'); title_row.addWidget(label)
        self.status_badge=QLabel('Paused'); self.status_badge.setObjectName('badge')
        self.status_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        title_row.addWidget(self.status_badge,0,Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch()
        self.header_box.addLayout(title_row, 1)
        util_row=QHBoxLayout(); util_row.setSpacing(8)
        self.setup_wizard_btn=QPushButton('Setup wizard')
        self.setup_wizard_btn.setProperty('_icon_name','sparkles'); self.setup_wizard_btn.setProperty('_icon_role','default')
        self.setup_wizard_btn.setIcon(icon('sparkles'))
        self.setup_wizard_btn.setToolTip('Reopen the guided Cluster Workflow setup wizard')
        self.setup_wizard_btn.hide()
        util_row.addWidget(self.setup_wizard_btn)
        self.manager=QPushButton('Inventory and recipes')
        self.manager.setProperty('_icon_name','tools'); self.manager.setProperty('_icon_role','default')
        self.manager.setIcon(icon('tools')); self.manager.clicked.connect(lambda:owner.open_manager())
        self.manager.setToolTip('Stash calibration, products and recipes, stash tab and merchant setup. Opens while the workflow is paused')
        util_row.addWidget(self.manager)
        self.header_box.addLayout(util_row)
        layout.addLayout(self.header_box)

        # Optional banner shown only when recovering an interrupted first-setup trial
        self.recovery_banner=QFrame(); self.recovery_banner.setObjectName('setupCard')
        self.recovery_banner.setProperty('tone','accent')
        rb=QHBoxLayout(self.recovery_banner); rb.setContentsMargins(14,10,14,10); rb.setSpacing(10)
        rb_lbl=QLabel('First-time setup is still in progress. Recover your item or update session limits, then return to setup.')
        rb_lbl.setWordWrap(True); rb.addWidget(rb_lbl,1)
        rb_btn=QPushButton('Return to setup'); rb_btn.setObjectName('primary')
        rb_btn.clicked.connect(owner.open_guide); rb.addWidget(rb_btn)
        self.recovery_banner.hide(); layout.addWidget(self.recovery_banner)

        # Unified operational control card
        cmd_card, cmd = _wf_card(spacing=8, margins=(16,12,16,12))
        self.actions_box=QBoxLayout(QBoxLayout.Direction.LeftToRight); self.actions_box.setSpacing(8)
        primary_grp=QHBoxLayout(); primary_grp.setSpacing(8)
        self.resume=QPushButton('Resume'); self.resume.setObjectName('primary')
        self.resume.setProperty('_icon_name','run'); self.resume.setProperty('_icon_role','primary')
        self.resume.setIcon(icon('run', theme.ON_ACCENT, theme.ON_ACCENT))
        self.resume.setMinimumHeight(34); self.resume.clicked.connect(owner.resume_workflow)
        self.resume.setToolTip('Saves this page, waits 3 seconds, then crafts, stores and lists on its own. Hands off the mouse and keyboard until it pauses')
        self.pause=QPushButton('Pause'); self.pause.setObjectName('stop')
        self.pause.setMinimumHeight(34); self.pause.clicked.connect(lambda:owner.pause_workflow('Paused by user'))
        self.pause.setToolTip('Stops at the next safe point. F8 or touching the mouse also pauses')
        primary_grp.addWidget(self.resume); primary_grp.addWidget(self.pause); primary_grp.addStretch()
        self.actions_box.addLayout(primary_grp, 1)
        secondary_grp=QHBoxLayout(); secondary_grp.setSpacing(8)
        self.recovery=QPushButton('Check recovery'); self.recovery.setMinimumHeight(32); self.recovery.clicked.connect(owner.check_recovery)
        self.recovery.setToolTip('After a pause in the middle of moving an item: reads the recorded cells and says whether the item can continue. Moves nothing and spends no currency')
        self.discard_craft=QPushButton('Discard craft'); self.discard_craft.setObjectName('stop')
        self.discard_craft.setMinimumHeight(32); self.discard_craft.clicked.connect(owner.discard_unfinished_job)
        self.discard_craft.setToolTip('Clear a stuck or unwanted unfinished craft from the queue so you can resume fresh or disable its recipe')
        self.discard_craft.hide()
        self.restart=QPushButton('Restart'); self.restart.setMinimumHeight(32); self.restart.clicked.connect(owner.restart_workflow)
        self.restart.setToolTip('Checks the current item, then starts stock and price checks again. Keeps settings and currency limits')
        self.new_session=QPushButton('New session'); self.new_session.setObjectName('quiet')
        self.new_session.setMinimumHeight(32); self.new_session.clicked.connect(owner.new_session)
        self.new_session.setToolTip('Resets the craft and currency counts. Listings, sales and setup are kept')
        for btn in (self.recovery,self.discard_craft,self.restart,self.new_session): secondary_grp.addWidget(btn)
        secondary_grp.addStretch()
        self.actions_box.addLayout(secondary_grp)
        cmd.addLayout(self.actions_box)
        self.status=QLabel(); self.status.setObjectName('subtitle'); self.status.setWordWrap(True); cmd.addWidget(self.status)
        self.next_step=QLabel(); self.next_step.setObjectName('muted'); self.next_step.setWordWrap(True); cmd.addWidget(self.next_step)
        cmd.addWidget(_wf_rule())
        self.cursor_box=QBoxLayout(QBoxLayout.Direction.LeftToRight); self.cursor_box.setSpacing(8)
        self.cursor_clear=QCheckBox('Nothing is held on the game cursor')
        self.cursor_clear.setToolTip('Resume and Restart need this. It clears itself after every pause')
        self.cursor_box.addWidget(self.cursor_clear, 1)
        hint_row=QHBoxLayout(); hint_row.setSpacing(6)
        f8=QLabel('F8'); f8.setObjectName('kbd'); f8.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed); hint_row.addWidget(f8)
        hint=QLabel('Pauses immediately · tick cursor check before Resume'); hint.setObjectName('muted'); hint.setWordWrap(True); hint_row.addWidget(hint)
        self.cursor_box.addLayout(hint_row)
        cmd.addLayout(self.cursor_box)
        layout.addWidget(cmd_card)

        self.tabs=QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.setStyleSheet(build_tab_style())
        layout.addWidget(self.tabs,1)

        from .workflow_setup_ui import SetupPage
        self.setup_page=SetupPage(); self.setup_page.open_target.connect(owner.open_setup_target)
        self.tabs.addTab(scroll(self.setup_page),'Setup')

        # Products tab
        self.products_page=products=QWidget(); pl=QVBoxLayout(products); pl.setContentsMargins(0,12,0,0); pl.setSpacing(10)
        pcard, pc = _wf_card(spacing=10)
        phead=QHBoxLayout(); phead.setSpacing(8)
        phead.addWidget(QLabel('Product targets & pricing', objectName='section'), 1)
        phead.addWidget(QLabel('Auto-reprices every 15 min down to Minimum', objectName='muted'))
        pc.addLayout(phead)
        intro=QLabel('Storage is how many spares to keep in Results. Listed is how many to keep for sale in Merchant. Minimum is the lowest listing price.')
        intro.setObjectName('muted'); intro.setWordWrap(True); pc.addWidget(intro)
        self.table=QTableWidget(0,6); style_table(self.table)
        self.table.verticalHeader().setDefaultSectionSize(44)
        self.table.setHorizontalHeaderLabels(['Product','Sell','Storage','Listed','Minimum','Currency'])
        for col,tip in enumerate(('Defined in Inventory and recipes > Products','Tick to list this product in your shop',
                                  'How many to keep in Results','How many to keep for sale in Merchant',
                                  'Lowest price it will list at, in the chosen currency','Currency for the listing and the minimum')):
            self.table.horizontalHeaderItem(col).setToolTip(tip)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        for col,width in ((1,54),(2,88),(3,88),(4,104),(5,108)): self.table.setColumnWidth(col,width)
        self.table.setMinimumWidth(400); pc.addWidget(self.table,1)
        urls=QHBoxLayout(); urls.setSpacing(10)
        ulbl=QLabel('Trade search URL'); ulbl.setObjectName('fieldLabel'); urls.addWidget(ulbl)
        self.urls=QStackedWidget(); self.urls.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        urls.addWidget(self.urls,1)
        self.save_button=QPushButton('Save products and settings')
        self.save_button.clicked.connect(self.save)
        urls.addWidget(self.save_button)
        pc.addLayout(urls)
        self.table.currentCellChanged.connect(lambda row,col,oldrow,oldcol:self.urls.setCurrentIndex(max(0,row)))
        pl.addWidget(pcard,1)
        self.tabs.addTab(products,'Products')

        # Settings tab (clean 2-column card layout + pinned save footer)
        self.settings_page=settings=QWidget(); s_outer=QVBoxLayout(settings); s_outer.setContentsMargins(0,12,0,0); s_outer.setSpacing(10)
        s_body=QWidget(); self.settings_cols=cols=QBoxLayout(QBoxLayout.Direction.LeftToRight, s_body); cols.setContentsMargins(0,0,4,4); cols.setSpacing(12)
        left_col=QVBoxLayout(); left_col.setSpacing(12)
        right_col=QVBoxLayout(); right_col.setSpacing(12)
        cols.addLayout(left_col,1); cols.addLayout(right_col,1)

        auto_card, auto_l = _wf_card(spacing=8)
        auto_l.addWidget(QLabel('What the workflow does', objectName='section'))
        self.refill=QCheckBox('Craft: fill Results up to each Storage target')
        self.sell=QCheckBox('Sell: fill Merchant up to each Listed target')
        self.reprice=QCheckBox('Update listing prices every 15 minutes')
        for box in (self.refill,self.sell,self.reprice): auto_l.addWidget(box)
        left_col.addWidget(auto_card)

        lim_card, lim_l = _wf_card(spacing=8)
        lim_l.addWidget(QLabel('Session limits', objectName='section'))
        lim_form=QFormLayout(); lim_form.setSpacing(8)
        lim_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.crafts=QSpinBox(); self.crafts.setRange(0,1000); self.crafts.setSpecialValueText('0 (unlimited)'); self.crafts.setMinimumWidth(140); self.crafts.setMaximumWidth(170)
        self.currency_cap=QSpinBox(); self.currency_cap.setRange(0,100000); self.currency_cap.setSpecialValueText('0 (unlimited)')
        self.currency_cap.setMinimumWidth(140); self.currency_cap.setMaximumWidth(170)
        lim_form.addRow(QLabel('Crafts per session', objectName='fieldLabel'), self.crafts)
        lim_form.addRow(QLabel('Currency attempts', objectName='fieldLabel'), self.currency_cap)
        lim_l.addLayout(lim_form)
        lnote=QLabel('Pauses when either limit is reached; 0 means unlimited. New session resets counts. Per-currency caps live on the Limits tab.')
        lnote.setObjectName('muted'); lnote.setWordWrap(True); lim_l.addWidget(lnote)
        left_col.addWidget(lim_card)
        left_col.addStretch()

        acct_card, acct_l = _wf_card(spacing=8)
        acct_l.addWidget(QLabel('Trade account', objectName='section'))
        acct_form=QFormLayout(); acct_form.setSpacing(8)
        acct_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.account=QLineEdit(); self.account.setPlaceholderText('YourName#1234'); self.account.setMinimumWidth(210); self.account.setMaximumWidth(270)
        self.league=QLineEdit(); self.league.setPlaceholderText('Current league'); self.league.setMinimumWidth(210); self.league.setMaximumWidth(270)
        acct_form.addRow(QLabel('Account', objectName='fieldLabel'), self.account)
        acct_form.addRow(QLabel('League', objectName='fieldLabel'), self.league)
        acct_l.addLayout(acct_form)
        anote=QLabel('Skips your own listings when pricing. Keep Awakened PoE Trade running while auto-selling.')
        anote.setObjectName('muted'); anote.setWordWrap(True); acct_l.addWidget(anote)
        right_col.addWidget(acct_card)

        speed_card, speed_l = _wf_card(spacing=8)
        speed_l.addWidget(QLabel('Craft speed & safety', objectName='section'))
        s_form=QFormLayout(); s_form.setSpacing(8)
        s_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.craft_timing=QComboBox(); self.craft_timing.setMinimumWidth(210); self.craft_timing.setMaximumWidth(270)
        self.craft_timing.addItem('Stable (fixed delays)','stable')
        self.craft_timing.addItem('Faster (my Settings delays)','mine')
        s_form.addRow(QLabel('Craft timing', objectName='fieldLabel'), self.craft_timing)
        speed_l.addLayout(s_form)
        snote=QLabel('Stable waits 0.12 s after mouse moves and 0.08 s after currency clicks. Faster uses your Settings delays for currency switching.')
        snote.setObjectName('muted'); snote.setWordWrap(True); speed_l.addWidget(snote)
        safe_note=QLabel('Moving the mouse, pressing a key, or switching windows pauses automatically. It never resumes by itself.')
        safe_note.setObjectName('muted'); safe_note.setWordWrap(True); speed_l.addWidget(safe_note)
        right_col.addWidget(speed_card)
        right_col.addStretch()

        s_outer.addWidget(scroll(s_body), 1)
        s_foot=QHBoxLayout(); s_foot.addStretch()
        save=QPushButton('Save products and settings'); save.clicked.connect(self.save)
        s_foot.addWidget(save); s_outer.addLayout(s_foot)
        self.tabs.addTab(settings,'Settings')

        # Activity tab
        history=QWidget(); hl=QVBoxLayout(history); hl.setContentsMargins(0,12,0,0); hl.setSpacing(10)
        hcard, hc = _wf_card(spacing=10)
        hhead=QHBoxLayout(); hhead.setSpacing(10)
        self.usage=QLabel(); self.usage.setWordWrap(True); hhead.addWidget(self.usage,1)
        export=QPushButton('Export log'); export.setObjectName('quiet'); export.clicked.connect(owner.export_workflow)
        hhead.addWidget(export,0,Qt.AlignmentFlag.AlignTop)
        hc.addLayout(hhead)
        self.history=QPlainTextEdit(); self.history.setObjectName('log'); self.history.setReadOnly(True); hc.addWidget(self.history,1)
        hl.addWidget(hcard,1)
        self.tabs.addTab(history,'Activity')

        # Active listings tab
        listings=QWidget(); ll=QVBoxLayout(listings); ll.setContentsMargins(0,12,0,0); ll.setSpacing(10)
        lcard, lc = _wf_card(spacing=8)
        self.listing_summary=QLabel(); self.listing_summary.setObjectName('section'); lc.addWidget(self.listing_summary)
        self.listing_notice=QLabel(); self.listing_notice.setObjectName('muted'); self.listing_notice.setWordWrap(True); lc.addWidget(self.listing_notice)
        self.listings=QTableWidget(0,6); style_table(self.listings)
        self.listings.verticalHeader().setDefaultSectionSize(36)
        self.listings.setHorizontalHeaderLabels(['Product','Price','Merchant slot','Last check','Next check','Result'])
        self.listings.setWordWrap(False)
        self.listings.setMinimumWidth(0)
        self.listings.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        for col,width in ((1,92),(2,108),(3,92),(4,132),(5,190)): self.listings.setColumnWidth(col,width)
        lc.addWidget(self.listings,1)
        note=QLabel('Each listing has its own 15-minute price timer. Timers keep counting while paused, and due checks run after Resume. Sold items move to Sold items once confirmed gone.')
        note.setObjectName('muted'); note.setWordWrap(True); lc.addWidget(note)
        ll.addWidget(lcard,1)
        self.tabs.addTab(listings,'Active listings')

        # Limits tab (clean cap bar + bug-free currency table)
        self.limits_page=QWidget(); budget=QVBoxLayout(self.limits_page); budget.setContentsMargins(0,12,0,0); budget.setSpacing(10)
        caps_card, caps_l = _wf_card(spacing=8)
        caps_l.addWidget(QLabel('Session spending caps', objectName='section'))
        caps_row=QHBoxLayout(); caps_row.setSpacing(16)
        self.limit_total=QSpinBox(); self.limit_total.setRange(0,100000); self.limit_total.setSpecialValueText('0 (unlimited)')
        self.limit_total.setMinimumWidth(145); self.limit_total.setMaximumWidth(175)
        self.limit_crafts=QSpinBox(); self.limit_crafts.setRange(0,1000); self.limit_crafts.setSpecialValueText('0 (unlimited)')
        self.limit_crafts.setMinimumWidth(110); self.limit_crafts.setMaximumWidth(140)
        caps_row.addWidget(QLabel('Total currency attempts', objectName='fieldLabel')); caps_row.addWidget(self.limit_total)
        caps_row.addSpacing(12)
        caps_row.addWidget(QLabel('Crafts per session', objectName='fieldLabel')); caps_row.addWidget(self.limit_crafts)
        caps_row.addStretch()
        caps_l.addLayout(caps_row)
        cnote=QLabel('Counts include what this session already spent. You can adjust limits while paused; saving does not resume.')
        cnote.setObjectName('muted'); cnote.setWordWrap(True); caps_l.addWidget(cnote)
        budget.addWidget(caps_card)

        lt_card, lt_l = _wf_card(spacing=8)
        lt_l.addWidget(QLabel('Per-currency limits', objectName='section'))
        self.limit_table=QTableWidget(0,4); style_table(self.limit_table)
        self.limit_table.verticalHeader().setDefaultSectionSize(44)
        self.limit_table.setHorizontalHeaderLabels(['Currency','Session limit','Spent attempts','Remaining'])
        self.limit_table.horizontalHeader().setSectionResizeMode(0,QHeaderView.ResizeMode.Stretch)
        for col,width in ((1,150),(2,120),(3,120)): self.limit_table.setColumnWidth(col,width)
        lt_l.addWidget(self.limit_table,1)
        lfoot=QHBoxLayout(); lfoot.setSpacing(10)
        self.limit_status=QLabel('0 means no per-currency limit (total cap still applies). Shared with Positions.'); self.limit_status.setObjectName('muted'); self.limit_status.setWordWrap(True)
        lfoot.addWidget(self.limit_status,1)
        self.save_limits_button=QPushButton('Save limits'); self.save_limits_button.clicked.connect(self.save_limits)
        lfoot.addWidget(self.save_limits_button)
        lt_l.addLayout(lfoot)
        budget.addWidget(lt_card,1)
        self.tabs.addTab(self.limits_page,'Limits')

        # Sold items tab
        sales=QWidget(); sl=QVBoxLayout(sales); sl.setContentsMargins(0,12,0,0); sl.setSpacing(10)
        scard, sc = _wf_card(spacing=8)
        self.sales_totals=QLabel(); self.sales_totals.setObjectName('section'); sc.addWidget(self.sales_totals)
        snote2=QLabel('A listing missing from a complete shop scan counts as sold at its last observed price. Collect currency from Faustus in-game.')
        snote2.setObjectName('muted'); snote2.setWordWrap(True); sc.addWidget(snote2)
        self.sales_table=QTableWidget(0,4); style_table(self.sales_table)
        self.sales_table.verticalHeader().setDefaultSectionSize(36)
        self.sales_table.setHorizontalHeaderLabels(['Detected','Product','Item','Sale price'])
        self.sales_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        for col,width in ((0,145),(2,175),(3,115)): self.sales_table.setColumnWidth(col,width)
        sc.addWidget(self.sales_table,1)
        sl.addWidget(scard,1)
        self.tabs.addTab(sales,'Sold items')

        self.listing_rows=[]; self.listing_active=False; self.last_notice=''
        self.listing_timer=QTimer(self); self.listing_timer.setInterval(1000)
        self.listing_timer.timeout.connect(self.tick_listings); self.listing_timer.start()
        self.load()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width()
        self.header_box.setDirection(QBoxLayout.Direction.TopToBottom if w < 660 else QBoxLayout.Direction.LeftToRight)
        self.actions_box.setDirection(QBoxLayout.Direction.TopToBottom if w < 680 else QBoxLayout.Direction.LeftToRight)
        self.cursor_box.setDirection(QBoxLayout.Direction.TopToBottom if w < 680 else QBoxLayout.Direction.LeftToRight)
        self.settings_cols.setDirection(QBoxLayout.Direction.TopToBottom if w < 740 else QBoxLayout.Direction.LeftToRight)
        self.limit_total.valueChanged.connect(self.refresh_limits)
        if self.setup_left(): self.tabs.setCurrentIndex(0)
        else: self.tabs.setCurrentWidget(self.products_page)

    def setup_left(self):
        return [s for s in self.setup_page.steps if not s['done']]

    def refresh_setup(self,state):
        if 'catalog' not in state:
            # A worker snapshot: setup cannot change during a run, so only the
            # current job's place in the item flow is updated.
            job=(state.get('workflow') or {}).get('job') or {}
            counts=dict(self.setup_page.flow.counts,listed=len(state.get('listing_view') or []),
                        active={'craft':'inventory','list':'shop','reprice':'shop'}.get(job.get('kind')))
            self.setup_page.flow.set_counts(counts); return
        busy=self.owner.workflow_busy or self.owner.running
        done,total,following=self.setup_page.refresh(state,self.owner.state_data.get('currencies'),not busy)
        self.next_step.setText(f"Setup {done} of {total} done. Next: {following['title']} (see the Setup tab)" if following else '')
        self.next_step.setVisible(bool(following))

    def tick_listings(self):
        stamp=time.time(); due=0
        for row,entry in enumerate(self.listing_rows):
            text=countdown(entry,stamp,self.listing_active)
            item=self.listings.item(row,4)
            if item.text()!=text: item.setText(text)
            item.setToolTip(text)
            due+=entry['enabled'] and entry['due']<=stamp
        count=len(self.listing_rows)
        locked=sum(1 for entry in self.listing_rows if entry.get('retry'))
        if not count: text='No active listings observed in Merchant'
        elif due: text=f'{count} active listings | {due} due'+(' on resume' if not self.listing_active else ' for checking')
        else: text=f'{count} active listings | '+('Monitoring' if self.listing_active else 'Workflow paused; timers continue')
        if locked: text+=f' | {locked} locked, price update retried every 15 min'
        self.listing_summary.setText(text)

    def load(self):
        state=self.owner.inventory; initialize(state); config=state['workflow_config']
        _clear_table_widgets(self.table)
        self.table.setRowCount(len(state['catalog']['products'])); self.rows=[]
        while self.urls.count():
            widget=self.urls.widget(0); self.urls.removeWidget(widget); widget.deleteLater()
        for row,product in enumerate(state['catalog']['products']):
            policy=config['policies'][product['id']]
            item=QTableWidgetItem(product['name']); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable); item.setToolTip(product['name']); self.table.setItem(row,0,item)
            enabled=QCheckBox(); enabled.setChecked(policy['enabled']); self.table.setCellWidget(row,1,_center_checkbox(enabled))
            storage=QSpinBox(); storage.setRange(0,144); storage.setValue(product['storage_target']); self.table.setCellWidget(row,2,storage)
            listed=QSpinBox(); listed.setRange(0,144); listed.setValue(product['listing_target']); self.table.setCellWidget(row,3,listed)
            floor=QLineEdit(policy['minimum']); floor.setPlaceholderText('Price'); self.table.setCellWidget(row,4,floor)
            currency=QComboBox(); currency.setStyleSheet('QComboBox { padding:4px 6px; } QComboBox::drop-down { width:20px; }'); currency.addItems(['Chaos','Divine']); currency.setCurrentIndex(0 if policy['currency']=='chaos' else 1); self.table.setCellWidget(row,5,currency)
            url=QLineEdit(policy['trade_url']); url.setPlaceholderText("Optional. Leave blank to search by the product's notables"); self.urls.addWidget(url)
            self.rows.append((product['id'],enabled,storage,listed,floor,currency,url))
        if state['catalog']['products']:
            self.table.setCurrentCell(0,0)
        self.sell.setChecked(config['sell']); self.refill.setChecked(config['refill']); self.reprice.setChecked(config['reprice'])
        self.account.setText(config['account']); self.league.setText(config['league']); self.crafts.setValue(config['max_crafts']); self.currency_cap.setValue(config['max_currency'])
        self.craft_timing.setCurrentIndex(max(0,self.craft_timing.findData(config.get('craft_timing','stable'))))
        self.load_limits()
        self.refresh(state)

    def load_limits(self):
        from .storage import CURRENCIES
        from .inventory_craft import default_config
        state=self.owner.inventory; config=state.get('craft_config',default_config())
        from .workflow_limits import total_ceiling
        self.limit_total.setValue(total_ceiling(config['total_limit'],state['workflow_config']['max_currency']))
        self.limit_crafts.setValue(state['workflow_config']['max_crafts'])
        _clear_table_widgets(self.limit_table)
        self.limit_spins={}; self.limit_table.setRowCount(len(config['currencies']))
        for row,(key,entry) in enumerate(config['currencies'].items()):
            item=QTableWidgetItem(CURRENCIES[key][0]); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable); self.limit_table.setItem(row,0,item)
            spin=QSpinBox(); spin.setRange(0,100000); spin.setSpecialValueText('0 (unlimited)'); spin.setValue(entry['limit']); self.limit_table.setCellWidget(row,1,spin)
            self.limit_spins[key]=(row,spin)
            spin.valueChanged.connect(self.refresh_limits)
        self.refresh_limits()

    def refresh_limits(self):
        spent=self.owner.inventory['workflow']['attempts']
        total_left=max(0,self.limit_total.value()-sum(spent.values())) if self.limit_total.value() else None
        for key,(row,spin) in self.limit_spins.items():
            entry=self.owner.inventory.get('craft_config',{}).get('currencies',{}).get(key,{})
            per_left=max(0,spin.value()-spent.get(key,0)) if spin.value() else None
            caps=[v for v in (total_left,per_left) if v is not None]
            remaining=min(caps) if caps else 'Unlimited'
            if not entry.get('positions'): remaining='No position'
            for col,value in ((2,spent.get(key,0)),(3,remaining)):
                item=QTableWidgetItem(str(value)); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.limit_table.setItem(row,col,item)

    def save_limits(self):
        if self.owner.workflow_busy or self.owner.running: return False
        from .workflow_limits import update_limits
        before=copy.deepcopy(self.owner.inventory)
        try:
            update_limits(self.owner.inventory,{key:spin.value() for key,(_,spin) in self.limit_spins.items()},self.limit_total.value(),self.limit_crafts.value())
            self.owner.save_inventory(self.owner.inventory)
            for key,(_,spin) in self.limit_spins.items(): self.owner.state_data['currencies'][key]['limit']=spin.value()
            self.owner.persist()
            if not self.owner.positions_page.dirty: self.owner.positions_page.reload()
        except (ValueError,OSError) as exc:
            self.owner.inventory=before; self.limit_status.setText(str(exc)); return False
        self.currency_cap.setValue(self.limit_total.value()); self.crafts.setValue(self.limit_crafts.value())
        self.limit_status.setText('Limits saved. Current item and spent attempts kept. Resume when ready.')
        self.refresh_limits(); return True

    def save(self):
        owner=self.owner
        if owner.workflow_busy: return False
        config=owner.inventory['workflow_config']
        # An unfinished listing or price update keeps its product's currency.
        flow=owner.inventory['workflow']; job=flow.get('job') or {}
        locked=(owner.inventory.get('merchant_listing') or {}).get('product_id') if job.get('kind') in ('list','reprice') else None
        for pid,enabled,storage,listed,floor,currency,url in self.rows:
            if pid==locked and currency.currentText().lower()!=config['policies'][pid]['currency']:
                name=next((p['name'] for p in owner.inventory['catalog']['products'] if p['id']==pid),'this product')
                warn(owner,'The currency of '+name+' cannot change while its listing or price update is unfinished. Resume first, then change it')
                return False
        for pid,enabled,storage,listed,floor,currency,url in self.rows:
            policy=config['policies'][pid]
            policy.update(enabled=enabled.isChecked(),minimum=floor.text().strip(),currency=currency.currentText().lower(),trade_url=url.text().strip())
            product=next(p for p in owner.inventory['catalog']['products'] if p['id']==pid)
            product.update(storage_target=storage.value(),listing_target=listed.value())
        config.update(sell=self.sell.isChecked(),refill=self.refill.isChecked(),reprice=self.reprice.isChecked(),account=self.account.text().strip(),league=self.league.text().strip(),max_crafts=self.crafts.value(),max_currency=self.currency_cap.value(),craft_timing=self.craft_timing.currentData())
        owner.inventory['craft_config']['total_limit']=self.currency_cap.value()
        owner.save_inventory(owner.inventory); self.refresh(owner.inventory); return True

    def refresh(self,state):
        flow=state['workflow']; active=self.owner.workflow_busy
        sales=state.get('sales_view') or sales_view(state)
        self.sales_totals.setText(f"{len(sales['rows'])} sold items   |   {sales['totals']['chaos']} Chaos   |   {sales['totals']['divine']} Divine")
        self.sales_table.setRowCount(len(sales['rows']))
        for row,entry in enumerate(sales['rows']):
            for col,key in enumerate(('time','product','name','price')):
                item=QTableWidgetItem(entry[key]); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip(entry[key]+'\n'+entry['evidence']); self.sales_table.setItem(row,col,item)
        pending=flow.get('job') or flow.get('suspended_craft')
        self.listing_rows=copy.deepcopy(state.get('listing_view',listing_view(state) if 'catalog' in state else []))
        self.listing_active=flow['status'] in ('starting','running','waiting')
        self.listings.setRowCount(len(self.listing_rows))
        for row,entry in enumerate(self.listing_rows):
            last=time.strftime('%H:%M:%S',time.localtime(entry['checked'])) if entry['checked'] is not None else 'Not checked'
            values=[entry['product'],entry['price'],f"R{entry['cell'][0]} C{entry['cell'][1]}",last,'',entry['result']]
            for col,text in enumerate(values):
                item=QTableWidgetItem(text); item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip(entry['name']+'\n'+text if col==0 else text)
                self.listings.setItem(row,col,item)
        notice=flow.get('stock_notice','')
        self.listing_notice.setText(notice or 'Each item is checked every 15 minutes. Results update after a completed check.')
        if notice and notice!=self.last_notice and self.owner.state_data['settings'].get('sound'): QApplication.beep()
        self.last_notice=notice
        self.tick_listings()
        self.status.setText(flow['status'].capitalize()+': '+flow['reason'])
        if flow['status'] in ('starting','running','waiting'):
            _set_badge(self.status_badge, flow['status'].capitalize(), 'active')
        elif pending:
            _set_badge(self.status_badge, 'Needs recovery', 'error')
        elif flow['status']=='paused':
            _set_badge(self.status_badge, 'Paused', '')
        else:
            _set_badge(self.status_badge, flow['status'].capitalize(), 'success')
        self.refresh_setup(state)
        self.resume.setEnabled(not active and not self.owner.running)
        self.restart.setEnabled(not active and not self.owner.running)
        self.pause.setEnabled(active); self.recovery.setEnabled(not active and not self.owner.running)
        self.discard_craft.setVisible(bool(pending))
        self.discard_craft.setEnabled(not active and not self.owner.running and bool(pending))
        self.new_session.setEnabled(not active and not pending)
        # Editing is allowed whenever paused; with an open job the editor
        # opens in edit-only mode (no tab that sends game input).
        self.manager.setEnabled(not active and not self.owner.running)
        self.limits_page.setEnabled(not active and not self.owner.running)
        # Update counters from this UI snapshot; never read worker-owned state.
        if not active: self.refresh_limits()
        self.products_page.setEnabled(not active)
        self.settings_page.setEnabled(not active)
        counts=flow['counts']; self.usage.setText('Crafts stored: '+str(flow['crafts'])+'   |   Currency attempts: '+str(sum(flow['attempts'].values()))+'\n'+', '.join(k+': '+str(v) for k,v in counts.items()))
        events=merged_activity(flow,300)
        lines='\n'.join(str(e['time'])+'  '+e['message'] for e in events)
        if self.history.toPlainText()!=lines:
            self.history.setPlainText(lines)
            self.history.verticalScrollBar().setValue(self.history.verticalScrollBar().maximum())


class WorkflowWindow(MainWindow):
    DEV_VERSION='1.1.0-dev'
    def __init__(self,inventory_path,dev=False):
        self.dev_build=dev
        self.inventory_path=Path(inventory_path)
        self.fresh_profile=not self.inventory_path.exists()
        if self.fresh_profile:
            from .onboarding import new_inventory
            self.inventory=new_inventory()
        else:
            self.inventory=json.loads(self.inventory_path.read_text(encoding='utf-8'))
        startup(self.inventory)
        self.workflow_busy=False; self.flow_worker=None; self.flow_stop=threading.Event(); self.monitor=None
        self.pause_reason=''; self.pending_manual=None; self.manager_window=None; self.flow_guard=None; self.flow_adapter=None
        self.no_foreground_since=None
        self.last_flow_ui=0; self.pending_flow_ui=None; self.flow_ui_queued=False
        super().__init__()
        from .workflow_positions import migrate_positions, sync_positions
        if migrate_positions(self.inventory,self.state_data):
            from .storage import save_state
            save_state(self.state_data)
            self.positions_page.reload(); self.refresh_locations()
        sync_positions(self.inventory,self.state_data['currencies'])
        from .workflow_limits import sync_currency_limits
        sync_currency_limits(self.inventory,self.state_data['currencies'])
        self.setWindowTitle('Crafting Exile | Cluster Workflow '+(self.DEV_VERSION if dev else '1.0.38'))
        self.flow_events=Events(); self.flow_events.changed.connect(self.flow_changed); self.flow_events.finished.connect(self.flow_finished)
        self.workflow_page=WorkflowPage(self); self.workspace.addWidget(self.workflow_page)
        nav=QPushButton('Cluster Workflow'); nav.setObjectName('nav'); nav.setCheckable(True); nav.clicked.connect(lambda:self.show_workspace(5))
        self.nav_buttons.append(nav); self.sidebar.layout().insertWidget(7,nav)
        self.tools_btn.menu().addAction('Cluster Workflow',lambda:self.show_workspace(5))
        self.tools_btn.menu().addAction('Resume Cluster Workflow',self.resume_workflow)
        self.tools_btn.menu().addAction('Restart Cluster Workflow',self.restart_workflow)
        self.tools_btn.menu().addAction('Pause Cluster Workflow',lambda:self.pause_workflow('Paused by user'))
        from .onboarding_ui import SetupGuide
        from .onboarding import ensure_progress, should_show
        from .icons import icon
        # Existing profiles are left on their familiar workspace until Help is opened.
        if not self.fresh_profile and 'onboarding' not in self.inventory:
            ensure_progress(self.inventory)['dismissed']=True
        self.guide=SetupGuide(self); self.workspace.addWidget(self.guide)
        self.guide_nav=QPushButton('First-use setup'); self.guide_nav.setObjectName('nav')
        self.guide_nav.setIcon(icon('recipe')); self.guide_nav.setCheckable(True)
        self.guide_nav.clicked.connect(self.open_guide)
        self.nav_buttons.append(self.guide_nav); self.sidebar.layout().insertWidget(8,self.guide_nav)
        nav.setProperty('_icon_name','grid'); nav.setProperty('_icon_role','nav')
        nav.setIcon(icon('grid', theme.TEXT_2, theme.NAV_ON_FG))
        self.help_menu=self.menuBar().addMenu('&Help')
        self.menuBar().setStyleSheet(build_menubar_style())
        self.help_menu.addAction('First-use setup',self.open_guide)
        self.help_menu.addAction('Crafting reference',lambda:MainWindow.show_help(self))
        self.tools_btn.menu().addAction('First-use setup',self.open_guide)
        help_shortcut=QAction(self); help_shortcut.setShortcut('F1'); help_shortcut.triggered.connect(self.open_guide)
        self.addAction(help_shortcut)
        self.guide_context=None
        self.guard_timer=QTimer(self); self.guard_timer.setInterval(70); self.guard_timer.timeout.connect(self.guard_tick); self.guard_timer.start()
        from .monitor_feed import Publisher, resolve_feed
        self.status_publisher=Publisher(resolve_feed(self.inventory_path.parent.parent, dev=dev)); self.status_snapshot=None; self.status_saved_at=None
        self.status_timer=QTimer(self); self.status_timer.setInterval(1000)
        self.status_timer.timeout.connect(self.publish_monitor_status); self.status_timer.start()
        self.save_inventory(self.inventory); self.show_workspace(5)
        if should_show(self.inventory): self.open_guide()

    def show_workspace(self,index):
        super().show_workspace(index)
        if hasattr(self,'guide'):
            # Only one primary task while setting up; the real Stop action remains available.
            in_guide=index==self.workspace.indexOf(self.guide)
            self.start_btn.setVisible(not in_guide); self.chain_btn.setVisible(not in_guide)
            self.run_panel.setVisible(not in_guide)
            if self.guide_context: self.guide_context.setVisible(not in_guide and index in (1,5))

    def show_help(self):
        if hasattr(self,'guide'): self.open_guide()
        else: super().show_help()

    def set_compact(self,enabled):
        if enabled and hasattr(self,'guide'):
            self.run_panel.show()
            self.start_btn.show(); self.chain_btn.show()
            if self.guide_context: self.guide_context.hide()
        super().set_compact(enabled)

    def open_guide(self):
        if self.workflow_busy or self.running:
            warn(self,'Pause crafting before opening setup'); return
        if self.manager_window and self.manager_window.isVisible():
            self.manager_window.close()
            if self.manager_window.isVisible(): return
        from .onboarding import reopen
        reopen(self.inventory)
        self.guide.refresh(); self.show_workspace(self.workspace.indexOf(self.guide))
        self.guide.save(); self.guide.next.setFocus()

    def show_guide_context(self,step):
        if step['target'][0]=='manager': return
        from .onboarding_context import GuidanceBar
        if self.guide_context:
            self.guide_context.deleteLater(); self.guide_context=None
        self.guide_context=GuidanceBar(self,step['title'],step['how'],self.open_guide)
        target=(self.workflow_page.account if step['key']=='account' else self.workflow_page.table if step['key']=='prices'
                else self.positions_page.table if step['key']=='currency' else None)
        self.guide_context.set_context(step['title'],step['how'],target)
        self.workspace.parentWidget().layout().insertWidget(0,self.guide_context)
        self.guide_context.show()

    def persist(self):
        super().persist()
        if (hasattr(self,'workflow_page') and not self.workflow_busy and not self.running
                and not self.loading and self.inventory['workflow']['status'] not in ACTIVE):
            from .workflow_limits import sync_currency_limits
            from .workflow_positions import sync_positions
            positions_changed=sync_positions(self.inventory,self.state_data['currencies'])
            if sync_currency_limits(self.inventory,self.state_data['currencies']) or positions_changed:
                self.save_inventory(self.inventory)
                self.workflow_page.load_limits()
            self.workflow_page.refresh_setup(self.inventory)

    def save_inventory(self,state):
        # Compact: saved twice per currency action, so size is time.
        atomic_json(self.inventory_path,state,compact=True)
        # The worker projects its own just-saved state; the UI timer only reads
        # this detached snapshot, never the live journal or mutable worker state.
        try:
            from .monitor_feed import project
            self.status_snapshot=(project(state),time.time())
        except (ValueError,KeyError,TypeError,AttributeError):
            self.status_snapshot=None
        if hasattr(self,'flow_events'):
            flow=state['workflow']
            view={key:copy.deepcopy(flow[key]) for key in ('status','reason','job','crafts','counts','attempts')}
            view['events']=copy.deepcopy(merged_activity(flow,300))
            view['stock_notice']=flow.get('stock_notice','')
            view['suspended_craft']=copy.deepcopy(flow.get('suspended_craft'))
            self.flow_events.changed.emit(dict(workflow=view,listing_view=listing_view(state),sales_view=sales_view(state)))

    def publish_monitor_status(self,running=True):
        snapshot=self.status_snapshot
        if snapshot is None: return
        from .monitor_feed import publish_status
        profile = self.profile_combo.currentText() if hasattr(self, 'profile_combo') and self.profile_combo.count() else ''
        publish_status(self.status_publisher,snapshot[0],snapshot[1],
                       'CraftingExileWorkflow-'+(self.DEV_VERSION if self.dev_build else '1.0.38'),running,profile=profile)

    def flow_changed(self,state):
        self.pending_flow_ui=state
        if self.workflow_busy and time.monotonic()-self.last_flow_ui<.25:
            if not self.flow_ui_queued:
                self.flow_ui_queued=True; QTimer.singleShot(250,self.flush_flow_ui)
            return
        self.flush_flow_ui()

    def flush_flow_ui(self):
        self.flow_ui_queued=False
        state=self.pending_flow_ui
        if state is None: return
        self.pending_flow_ui=None; self.last_flow_ui=time.monotonic()
        self.workflow_page.refresh(state)
        if self.workflow_busy:
            self.set_status('Cluster Workflow: '+state['workflow']['status'])
            self.compact_message.setText(state['workflow']['reason'])
            self.usage.update_counts(state['workflow']['counts'])

    def pause_workflow(self,reason='Paused by user'):
        if not self.workflow_busy: return
        if not self.pause_reason: self.pause_reason=reason
        self.flow_stop.set()
        if self.monitor: self.monitor.close(); self.monitor=None
        self.workflow_page.status.setText('Pausing: '+reason)

    def guard_tick(self):
        if not self.workflow_busy or not self.flow_guard or self.flow_stop.is_set(): return
        from .windows import foreground_window, key_pressed
        from .inventory_setup import WindowFocus
        hwnd,geometry=self.flow_guard
        foreground=foreground_window()
        if getattr(self.flow_adapter,'overlay_closing',False):
            # The price checker is closing and the worker is handing focus back
            # to the game (at most 1.5 s, then verified). Physical input is still
            # caught by PhysicalInputMonitor; F8 still stops at once.
            if key_pressed('F8'): self.pause_workflow('F8 stop signal detected')
            return
        if not foreground:
            # Windows briefly reports no foreground window during a focus
            # handoff. Physical input is still caught by PhysicalInputMonitor;
            # a NULL that lasts is treated as lost focus.
            if key_pressed('F8'): self.pause_workflow('F8 stop signal detected'); return
            now=time.monotonic()
            if self.no_foreground_since is None: self.no_foreground_since=now
            if now-self.no_foreground_since<1.5: return
        else: self.no_foreground_since=None
        if getattr(self.flow_adapter,'overlay_opening',False) and foreground and foreground!=hwnd:
            from .windows import _process_name
            if _process_name(foreground).casefold()=='awakened poe trade.exe':
                self.flow_adapter.overlay_hwnd=foreground
        # Escape is also injected by currency-selection cleanup. GetAsyncKeyState
        # cannot distinguish that from a physical key, and checking an owned-key
        # flag races the worker's SendInput. Device Escape (and any other physical
        # key) is handled by PhysicalInputMonitor. F8 is never injected by us.
        if key_pressed('F8'): self.pause_workflow('F8 stop signal detected')
        elif foreground not in (hwnd,getattr(self.flow_adapter,'overlay_hwnd',None)): self.pause_workflow('Game focus changed')
        elif WindowFocus().geometry(hwnd)!=geometry: self.pause_workflow('PoE moved or changed size')

    def resume_workflow(self):
        if self.running or self.workflow_busy: return
        if not self.workflow_page.save(): return
        issues=settings_issues(self.inventory)
        if issues: warn(self,'\n'.join(issues)); return
        if not self.workflow_page.cursor_clear.isChecked():
            warn(self,'Clear any item or currency from the game cursor, then tick the cursor checkbox'); return
        left=self.workflow_page.setup_left()
        if left:
            self.workflow_page.tabs.setCurrentIndex(0)
            names='\n'.join(f"{s['number']}. {s['title']}: {s['detail']}" for s in left)
            if QMessageBox.question(self,'Setup is not finished','These setup steps are not done yet:\n\n'+names
                    +'\n\nThe workflow will probably pause with an error. Resume anyway?',
                    QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)!=QMessageBox.StandardButton.Yes: return
        self.launch_workflow(False)

    def check_recovery(self):
        if not self.running and not self.workflow_busy: self.launch_workflow(True)

    def restart_workflow(self):
        if self.running or self.workflow_busy: return
        if not self.workflow_page.save(): return
        issues=settings_issues(self.inventory)
        if issues: warn(self,'\n'.join(issues)); return
        if not self.workflow_page.cursor_clear.isChecked():
            warn(self,'Place any held item safely and close the price dialog, then tick the cursor checkbox. Restart will verify the current item before continuing'); return
        self.launch_workflow(False,restart=True)

    def launch_workflow(self,recovery,restart=False):
        if self.manager_window and self.manager_window.isVisible(): warn(self,'Close Inventory and recipes first'); return
        if self.positions_page.dirty:
            self.show_workspace(1); warn(self,'Save or discard the currency position edits before starting the workflow'); return
        if not self.guide.save(): return
        from .workflow_positions import sync_positions
        sync_positions(self.inventory,self.state_data['currencies'])
        from .workflow_actions import input_settings,craft_timings,craft_timing_mode,STABLE_CRAFT_TIMINGS
        config=self.inventory['workflow_config']
        config['input_settings']=input_settings(self.state_data['settings'])
        try:
            config['craft_timings']=craft_timings(self.state_data['settings'])
            mode=craft_timing_mode(config)
        except Exception as exc:
            warn(self,str(exc)); return
        used=config['craft_timings'] if mode=='mine' else STABLE_CRAFT_TIMINGS
        log(self.inventory,('Craft timing: your Settings' if mode=='mine' else 'Craft timing: stable')
            +f" (action {used['click_delay']:g} s, post-move {used['move_delay']:g} s)",craft_timing=mode)
        self.workflow_busy=True; self.pause_reason=''; self.flow_guard=None; self.flow_stop=threading.Event()
        self.guide.setEnabled(False)
        self.show_workspace(5)
        if self.guide_context: self.guide_context.hide()
        self.inventory['workflow'].update(status='starting',reason='Starting in 3 seconds. Release the mouse and keys')
        self.save_inventory(self.inventory)
        self.locations_btn.setChecked(False); self.locations_btn.setEnabled(False); self.item_btn.setEnabled(False); self.area_btn.setEnabled(False)
        self.positions_page.setEnabled(False)
        for action in self.setup_actions: action.setEnabled(False)
        self.stop_btn.setEnabled(True)
        QTimer.singleShot(3000,lambda:self.begin_workflow(recovery,restart))

    def begin_workflow(self,recovery,restart=False):
        if self.flow_stop.is_set(): self.flow_finished(); return
        try:
            hwnd=focus_game(self.inventory['empty_reference']['window_rect'])
            from .inventory_setup import WindowFocus
            self.flow_guard=(hwnd,WindowFocus().geometry(hwnd))
            self.monitor=PhysicalInputMonitor(QApplication.instance(),int(self.winId()),self.pause_workflow)
            adapter=LiveWorkflow(self.inventory,self.flow_stop)
            adapter.diagnostic_path=self.inventory_path.parent/'diagnostics'
            self.flow_adapter=adapter
        except Exception as exc:
            self.pause_reason=str(exc); self.flow_finished(); return
        def work():
            try:
                if recovery:
                    message=adapter.recover(self.save_inventory)
                    self.inventory['workflow'].update(status='paused',reason=message)
                    log(self.inventory,message); self.save_inventory(self.inventory)
                else:
                    market=MarketClient(self.flow_stop,self.inventory_path.parent/'trade-stats-cache.json')
                    engine=WorkflowEngine(self.inventory,self.flow_stop,self.save_inventory,adapter,market)
                    if restart: engine.prepare_restart()
                    engine.run()
            except Exception as exc:
                self.inventory['workflow'].update(status='paused',reason=str(exc))
                log(self.inventory,str(exc)); self.save_inventory(self.inventory)
            finally:
                try: adapter.close()
                finally: self.flow_events.finished.emit()
        self.flow_worker=threading.Thread(target=work,daemon=True); self.flow_worker.start()

    def flow_finished(self):
        if self.monitor: self.monitor.close(); self.monitor=None
        self.flow_guard=None; self.flow_adapter=None; self.workflow_busy=False; self.flow_worker=None
        self.guide.setEnabled(True)
        self.workflow_page.cursor_clear.setChecked(False)
        flow=self.inventory['workflow']; flow['status']='paused'; flow['epoch']+=1
        if self.pause_reason: flow['reason']=self.pause_reason; log(self.inventory,self.pause_reason)
        self.pause_reason=''; self.save_inventory(self.inventory)
        self.locations_btn.setEnabled(True); self.item_btn.setEnabled(True); self.area_btn.setEnabled(True); self.stop_btn.setEnabled(False)
        self.positions_page.setEnabled(True)
        for action in self.setup_actions: action.setEnabled(True)
        self.set_status('Cluster Workflow paused'); self.compact_message.setText(flow['reason']); QApplication.beep()
        if self.pending_manual is not None:
            action=self.pending_manual; self.pending_manual=None
            QTimer.singleShot(0,lambda:self.run_demo() if action=='demo' else self.start_run(action))

    def start_run(self,chain=False):
        if self.workflow_busy:
            self.pending_manual=chain; self.pause_workflow('Paused for normal crafting'); return
        if self.manager_window and self.manager_window.isVisible(): warn(self,'Close Inventory and recipes first'); return
        allowed,reason=can_manual_craft(self.inventory)
        if not allowed: warn(self,reason); return
        if not self.guide.save(): return
        super().start_run(chain)
        if self.running:
            self.guide.setEnabled(False)
            self.workflow_page.refresh(self.inventory)

    def run_demo(self):
        if self.workflow_busy:
            self.pending_manual='demo'; self.pause_workflow('Paused for recipe replay'); return
        allowed,reason=can_manual_craft(self.inventory)
        if not allowed: warn(self,reason); return
        if not self.guide.save(): return
        super().run_demo()
        self.guide.setEnabled(not self.running)

    def stop_run(self):
        self.pending_manual=None; self.pause_workflow('Stopped by user'); super().stop_run()

    def on_event(self,event):
        super().on_event(event)
        if hasattr(self,'guide'): self.guide.setEnabled(not self.running and not self.workflow_busy)
        if event.get('type')=='worker_finished' and hasattr(self,'workflow_page'): self.workflow_page.refresh(self.inventory)

    EDIT_ONLY_TABS=('Products','Recipes','Matches','Test item')
    # Setup order first, then the optional tools. Tab widgets keep their state.
    MANAGER_ORDER=('Stash grid','Empty cells','Inventory cell','Products','Recipes','Stash tabs','Merchant',
                   'Matches','Test item','Work plan','Craft one item')
    MANAGER_TIPS={'Stash grid':'Setup step 1: where the stash cells are','Empty cells':'Setup step 2: a picture of an empty tab',
                  'Inventory cell':'Setup step 3: the inventory cell bases are crafted in','Products':'Setup step 5: the jewels you want',
                  'Recipes':'Setup step 6: presets, bases and the products they make','Stash tabs':'Setup steps 7 and 8: tab names and the setup check',
                  'Merchant':'Setup step 9: your chosen shop tab at Faustus','Matches':'Optional: which stored items match which product',
                  'Test item':'Optional: paste an item to see which product it matches','Work plan':'Optional: preview the next crafts',
                  'Craft one item':'Optional: craft a single staged base by hand'}

    def arrange_manager(self,nav):
        bar=nav.tabBar()
        for target,name in enumerate(self.MANAGER_ORDER):
            index=next((i for i in range(nav.count()) if nav.tabText(i)==name),-1)
            if index>=0 and index!=target: bar.moveTab(index,target)
        for i in range(nav.count()): nav.setTabToolTip(i,self.MANAGER_TIPS.get(nav.tabText(i),''))

    def open_setup_target(self,target):
        kind,where=target
        if kind=='workflow':
            page=self.workflow_page
            self.show_workspace(5); page.tabs.setCurrentWidget(page.products_page if where=='Products' else page.tabs.widget(2))
        elif kind=='workspace': self.show_workspace(where)
        else: self.open_manager(where)

    def open_manager(self,tab=None):
        if self.workflow_busy or self.running: return
        if self.manager_window and self.manager_window.isVisible():
            self.manager_window.raise_(); self.manager_window.activateWindow(); self.select_manager_tab(tab); return
        edit_only=bool(self.inventory['workflow'].get('job') or self.inventory['workflow'].get('suspended_craft'))
        from .inventory_app import InventoryWindow
        owner=self
        class Manager(InventoryWindow):
            def closeEvent(self,event):
                super().closeEvent(event)
                if event.isAccepted():
                    if not self.save():
                        event.ignore(); return
                    owner.inventory=json.loads(owner.inventory_path.read_text(encoding='utf-8'))
                    initialize(owner.inventory); owner.workflow_page.load()
                    if hasattr(owner,'guide'): owner.guide.refresh()
                    if hasattr(owner,'cluster_changed'): owner.cluster_changed()
        self.save_inventory(self.inventory)
        self.manager_window=Manager(self.inventory_path)
        self.manager_window.setWindowTitle('Inventory and recipes')
        self.arrange_manager(self.manager_window.navigation)
        from .onboarding_context import install_manager_guidance
        install_manager_guidance(self.manager_window,self)
        if edit_only:
            # An item is mid-craft, mid-listing or parked: allow catalog edits
            # only. Every tab that scans, transfers, crafts or lists is locked.
            nav=self.manager_window.navigation
            for index in range(nav.count()):
                nav.setTabEnabled(index,nav.tabText(index) in self.EDIT_ONLY_TABS)
            nav.setCurrentIndex(next(i for i in range(nav.count()) if nav.tabText(i)=='Products'))
            self.manager_window.set_busy=lambda busy:None  # nothing may re-enable the locked tabs
            self.manager_window.setWindowTitle('Inventory and recipes (edit only: an item is mid-job and finishes with its original recipe)')
        self.manager_window.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.select_manager_tab(tab)
        self.manager_window.show()

    def select_manager_tab(self,tab):
        if not tab: return
        nav=self.manager_window.navigation
        index=next((i for i in range(nav.count()) if nav.tabText(i)==tab),-1)
        if index>=0 and nav.isTabEnabled(index): nav.setCurrentIndex(index)

    def discard_unfinished_job(self, *, confirm=True):
        flow=self.inventory['workflow']
        pending=flow.get('job') or flow.get('suspended_craft')
        if self.running or self.workflow_busy or not pending:
            return False
        recipe_name=(self.inventory.get('transfer_session') or {}).get('recipe') or ''
        kind=pending.get('kind','craft')
        label=f"unfinished craft ({recipe_name})" if kind=='craft' and recipe_name else f"unfinished {kind} job"
        if confirm:
            answer=QMessageBox.question(
                self,
                'Discard unfinished craft',
                f"Clear the {label} from the workflow queue?\n\n"
                "Make sure nothing is held on your cursor and remove any unwanted item from the inventory staging slot first. "
                "Your active listings, sales history, and settings are kept.",
            )
            if answer!=QMessageBox.StandardButton.Yes:
                return False
        flow['job']=None
        flow['suspended_craft']=None
        flow['phase']='idle'
        flow['status']='paused'
        flow['reason']=f'Discarded {label}. Ready to resume'
        if 'transfer_session' in self.inventory:
            self.inventory['transfer_session']=dict(phase='idle',events=[])
        if kind in ('list','reprice') and 'merchant_listing' in self.inventory:
            self.inventory['merchant_listing']=dict(phase='idle',events=[])
            merchant_snap=(self.inventory.get('merchant') or {}).get('snapshot')
            if isinstance(merchant_snap,dict):
                merchant_snap['state']='Needs rescan after listing transfer'
        for tab in ('3','4'):
            snap=(self.inventory.get('snapshots') or {}).get(tab)
            if isinstance(snap,dict):
                snap['state']='Needs rescan after transfer'
        log(self.inventory,f'Discarded {label}; tabs will rescan on next resume')
        self.save_inventory(self.inventory)
        self.workflow_page.load()
        if hasattr(self,'guide'): self.guide.refresh()
        if hasattr(self,'cluster_changed'): self.cluster_changed()
        return True

    def new_session(self):
        flow=self.inventory['workflow']
        if self.workflow_busy or flow.get('job') or flow.get('suspended_craft'): return
        if QMessageBox.question(self,'New Cluster Workflow session','Reset the craft and currency limits for a new session? Listings and history will be kept.')!=QMessageBox.StandardButton.Yes: return
        flow.update(session_id=None,attempts={},counts={},crafts=0,reason='New session ready',status='paused')
        log(self.inventory,'Started a new session; spend counters reset'); self.save_inventory(self.inventory)

    def export_workflow(self):
        filename,_=QFileDialog.getSaveFileName(self,'Export Cluster Workflow log','workflow-log.json','JSON (*.json)')
        if filename: atomic_json(filename,self.inventory['workflow'])

    def closeEvent(self,event):
        if self.workflow_busy:
            self.pause_workflow('App closed'); event.ignore(); QTimer.singleShot(300,self.close); return
        if self.manager_window and self.manager_window.isVisible():
            self.manager_window.close()
            if self.manager_window.isVisible(): event.ignore(); return
        self.guard_timer.stop(); self.save_inventory(self.inventory)
        self.status_timer.stop(); self.publish_monitor_status(False)
        super().closeEvent(event)


def main(root=None,dev=False):
    root=Path(root or os.environ.get('CRAFTINGEXILE_WORKFLOW_ROOT') or (
        Path(sys.executable).parent if getattr(sys,'frozen',False) else
        Path(__file__).resolve().parents[1]/('build/onboarding-dev' if dev else 'build/workflow-seed')))
    os.environ['CRAFTINGEXILE_DATA_DIR']=str(root/'userdata')
    app=QApplication(sys.argv); app.setApplicationName('Crafting Exile Cluster Workflow'); app.setStyle('Fusion'); app.setStyleSheet(STYLE)
    font=QFont('Segoe UI'); font.setPixelSize(13); app.setFont(font); app.setWindowIcon(QIcon(str(asset_path('app.ico'))))
    window=WorkflowWindow(root/'workflow-data/inventory.json',dev=dev); window.quit_on_close=True; window.show()
    return app.exec()
