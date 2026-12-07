"""Built-in Ledger workspace: earnings, per-recipe craft cost/time, listings, and sales.

Works directly from local workflow state so single-PC users have the exact same
analytics as Duo + Monitor setups without running a second app.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
import time

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import theme
from .monitor_app import Sales, figure, price_text
from .monitor_feed import project
from .workflow_schedule import countdown
from .workspaces import scroll


class MerchantStrip(QWidget):
    """Compact 3x12 grid of Faustus merchant rows 1-3, adapting to active theme."""
    ROWS = 3
    COLS = 12

    def __init__(self, cell_size: int = 16, gap: int = 3):
        super().__init__()
        self._cell = cell_size
        self._gap = gap
        self._occupied: dict[tuple[int, int], dict] = {}
        self.setFixedHeight(self.ROWS * cell_size + (self.ROWS - 1) * gap + 2)
        self.setMinimumWidth(self.COLS * cell_size + (self.COLS - 1) * gap + 2)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_listings(self, listings):
        occ = {}
        for row in listings or []:
            cell = row.get('cell')
            if isinstance(cell, list) and len(cell) == 2:
                occ[(int(cell[0]), int(cell[1]))] = row
        self._occupied = occ
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        spec = theme.get_theme()
        avail_w = max(1, self.width() - 2)
        cell_w = max(10, min(22, (avail_w - (self.COLS - 1) * self._gap) // self.COLS))
        cell_h = self._cell
        empty_fill = QColor(spec.panel)
        empty_border = QColor(spec.line)
        occ_fill = QColor(spec.accent)
        occ_fill.setAlpha(46)
        occ_border = QColor(spec.accent)
        for r in range(1, self.ROWS + 1):
            for c in range(1, self.COLS + 1):
                x = 1 + (c - 1) * (cell_w + self._gap)
                y = 1 + (r - 1) * (cell_h + self._gap)
                rect = QRectF(x, y, cell_w - 1, cell_h - 1)
                if (r, c) in self._occupied:
                    p.fillRect(rect, occ_fill)
                    p.setPen(QPen(occ_border, 1))
                else:
                    p.fillRect(rect, empty_fill)
                    p.setPen(QPen(empty_border, 1))
                p.drawRect(rect)


def _format_duration(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0.0))
    if seconds < 60:
        return f'{seconds:.0f}s'
    mins = seconds / 60.0
    if mins < 60:
        return f'{mins:.1f}m'
    return f'{mins / 60.0:.1f}h'


def _mono_font(size: int = 12) -> QFont:
    f = QFont(theme.MONO_FONT)
    f.setPixelSize(size)
    return f


def _make_flat_table(headers: list[str], right_cols: tuple[int, ...] = ()) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setObjectName('flatTable')
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setShowGrid(False)
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(32)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.horizontalHeader().setHighlightSections(False)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table.setWordWrap(False)
    for col in right_cols:
        item = table.horizontalHeaderItem(col)
        if item:
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return table


class LedgerPage(QWidget):
    """Unified flat Ledger workspace: earnings, By recipe costs, listings, and recent sales."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body.setMinimumWidth(0)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 18, 24, 24)
        layout.setSpacing(18)

        # Top flat header + earnings strip
        top = QHBoxLayout()
        top.setSpacing(24)
        left_head = QVBoxLayout()
        left_head.setSpacing(4)
        title = QLabel('Ledger')
        title.setObjectName('title')
        left_head.addWidget(title)
        self.sales_summary = QLabel('No recorded sales yet')
        self.sales_summary.setObjectName('muted')
        left_head.addWidget(self.sales_summary)
        top.addLayout(left_head)

        totals_row = QHBoxLayout()
        totals_row.setSpacing(20)
        self.chaos_total = QLabel('0 c')
        self.chaos_total.setObjectName('chaosFigure')
        self.divine_total = QLabel('0 div')
        self.divine_total.setObjectName('divineFigure')
        totals_row.addWidget(self.chaos_total, 0, Qt.AlignmentFlag.AlignBottom)
        totals_row.addWidget(self.divine_total, 0, Qt.AlignmentFlag.AlignBottom)
        top.addLayout(totals_row)
        top.addStretch(1)

        self.window_labels: dict[str, tuple[QLabel, QLabel]] = {}
        windows_row = QHBoxLayout()
        windows_row.setSpacing(24)
        for key, label_text in (('today', 'Today'), ('last_hour', 'Last hour'), ('yesterday', 'Yesterday')):
            col = QVBoxLayout()
            col.setSpacing(2)
            k_lbl = QLabel(label_text)
            k_lbl.setObjectName('muted')
            v_lbl = QLabel('0')
            v_lbl.setObjectName('meta')
            col.addWidget(k_lbl)
            col.addWidget(v_lbl)
            windows_row.addLayout(col)
            self.window_labels[key] = (k_lbl, v_lbl)
        top.addLayout(windows_row)
        layout.addLayout(top)

        rule1 = QFrame()
        rule1.setObjectName('rule')
        layout.addWidget(rule1)

        # By recipe efficiency table
        rec_head = QHBoxLayout()
        rec_title = QLabel('By recipe')
        rec_title.setObjectName('section')
        rec_head.addWidget(rec_title)
        rec_head.addStretch()
        self.recipe_meta = QLabel('Measured from completed crafts')
        self.recipe_meta.setObjectName('muted')
        rec_head.addWidget(self.recipe_meta)
        layout.addLayout(rec_head)

        self.recipe_table = _make_flat_table(
            ['Recipe', 'Crafts', 'Avg time', 'Alts/craft', 'Augs', 'Regals', 'Scours', 'Exalts', 'Orbs/craft'],
            right_cols=(1, 2, 3, 4, 5, 6, 7, 8),
        )
        self.recipe_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 9):
            self.recipe_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.recipe_table.setMinimumHeight(180)
        layout.addWidget(self.recipe_table)

        rule2 = QFrame()
        rule2.setObjectName('rule')
        layout.addWidget(rule2)

        # Lower split: Active listings + 3x12 grid (left) | Recent sales (right)
        self.lower_split = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.lower_split.setSpacing(24)

        left_col = QVBoxLayout()
        left_col.setSpacing(10)
        lh = QHBoxLayout()
        ltitle = QLabel('Active listings')
        ltitle.setObjectName('section')
        lh.addWidget(ltitle)
        lh.addStretch()
        self.listings_meta = QLabel('0 / 144')
        self.listings_meta.setObjectName('meta')
        lh.addWidget(self.listings_meta)
        left_col.addLayout(lh)

        self.shop_strip = MerchantStrip()
        left_col.addWidget(self.shop_strip)

        self.listings_table = _make_flat_table(['Product', 'Price', 'Slot', 'Next check'], right_cols=(1, 2, 3))
        self.listings_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3):
            self.listings_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.listings_table.setMinimumHeight(220)
        left_col.addWidget(self.listings_table, 1)
        left_wrap = QWidget()
        left_wrap.setMinimumWidth(0)
        left_wrap.setLayout(left_col)

        right_col = QVBoxLayout()
        right_col.setSpacing(10)
        rh = QHBoxLayout()
        rtitle = QLabel('Recent sales')
        rtitle.setObjectName('section')
        rh.addWidget(rtitle)
        rh.addStretch()
        self.recent_meta = QLabel('')
        self.recent_meta.setObjectName('meta')
        rh.addWidget(self.recent_meta)
        right_col.addLayout(rh)

        self.sales_table = _make_flat_table(['Time', 'Product', 'Price'], right_cols=(2,))
        self.sales_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2):
            self.sales_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.sales_table.setMinimumHeight(260)
        right_col.addWidget(self.sales_table, 1)
        right_wrap = QWidget()
        right_wrap.setMinimumWidth(0)
        right_wrap.setLayout(right_col)

        self.lower_split.addWidget(left_wrap, 1)
        self.lower_split.addWidget(right_wrap, 1)
        layout.addLayout(self.lower_split, 1)

        sc = scroll(body)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(sc, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.lower_split.setDirection(
            QBoxLayout.Direction.TopToBottom if self.width() < 860 else QBoxLayout.Direction.LeftToRight
        )

    @staticmethod
    def _set_cell(table: QTableWidget, row: int, col: int, text: str, *, right: bool = False, mono: bool = False,
                  color: str | None = None, tip: str | None = None):
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        align = (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
        item.setTextAlignment(align)
        if mono:
            item.setFont(_mono_font(12))
        if color:
            item.setForeground(QColor(color))
        if tip:
            item.setToolTip(tip)
        table.setItem(row, col, item)

    def refresh(self):
        state = getattr(self.owner, 'inventory', None)
        if not state or 'workflow' not in state:
            return
        spec = theme.get_theme()
        snap = project(state)
        now = time.time()
        sales = Sales(snap, now)

        chaos = sales.totals.get('chaos', Decimal(0))
        divine = sales.totals.get('divine', Decimal(0))
        self.chaos_total.setText(f'{figure(chaos)} c')
        self.divine_total.setText(f'{figure(divine)} div')
        first = sales.rows[0]['time'].strftime('%d %b, %H:%M') if sales.rows else ''
        if sales.count:
            self.sales_summary.setText(f'{sales.count:,} sales' + (f' since {first}' if first else ''))
        else:
            self.sales_summary.setText('No recorded sales yet')

        for key in ('today', 'last_hour', 'yesterday'):
            win = getattr(sales, key)
            parts = []
            if 'chaos' in win['sums']:
                parts.append(f"+{figure(win['sums']['chaos'])} c")
            if 'divine' in win['sums']:
                parts.append(f"+{figure(win['sums']['divine'])} div")
            text = ' · '.join(parts) if parts else '0'
            self.window_labels[key][1].setText(f"{text} ({win['count']})")

        # By recipe table
        stats = snap.get('recipe_stats') or []
        if not stats:
            self.recipe_table.setRowCount(1)
            self._set_cell(self.recipe_table, 0, 0, 'Completed craft cost and timing appear here after the next finished craft', color=spec.text_3)
            for c in range(1, 9):
                self._set_cell(self.recipe_table, 0, c, '')
        else:
            self.recipe_table.setRowCount(len(stats))
            for r, entry in enumerate(stats):
                crafts = int(entry.get('crafts') or 0)
                c = entry.get('counts') or {}
                secs = float(entry.get('seconds') or 0.0)
                tot_orbs = sum(int(v or 0) for v in c.values())
                avg = lambda k: f"{int(c.get(k, 0)) / crafts:.1f}" if crafts and c.get(k, 0) else '-'
                totals_txt = ', '.join(f"{k.title()}: {int(v):,}" for k, v in sorted(c.items(), key=lambda x: -int(x[1])))
                prods = entry.get('products') or {}
                hits_txt = ', '.join(f"{k} ({int(v)}x)" for k, v in sorted(prods.items(), key=lambda x: -int(x[1])))
                tip = f"{entry.get('name', '')}\nCompleted: {crafts:,} · Craft time: {_format_duration(secs)}"
                if totals_txt:
                    tip += f"\nTotals: {totals_txt}"
                if hits_txt:
                    tip += f"\nCrafted hits: {hits_txt}"
                self._set_cell(self.recipe_table, r, 0, str(entry.get('name') or ''), color=spec.text, tip=tip)
                self._set_cell(self.recipe_table, r, 1, f'{crafts:,}', right=True, mono=True, color=spec.text)
                self._set_cell(self.recipe_table, r, 2, _format_duration(secs / crafts) if crafts and secs > 0 else '-', right=True, mono=True, color=spec.text_2)
                self._set_cell(self.recipe_table, r, 3, avg('alteration'), right=True, mono=True, color=spec.accent if c.get('alteration') else spec.text_3)
                self._set_cell(self.recipe_table, r, 4, avg('augmentation'), right=True, mono=True, color=spec.text_2 if c.get('augmentation') else spec.text_3)
                self._set_cell(self.recipe_table, r, 5, avg('regal'), right=True, mono=True, color=spec.text_2 if c.get('regal') else spec.text_3)
                self._set_cell(self.recipe_table, r, 6, avg('scouring'), right=True, mono=True, color=spec.text_2 if c.get('scouring') else spec.text_3)
                self._set_cell(self.recipe_table, r, 7, avg('exalted'), right=True, mono=True, color=spec.divine if c.get('exalted') else spec.text_3)
                self._set_cell(self.recipe_table, r, 8, f'{tot_orbs / crafts:.1f}' if crafts and tot_orbs else '-', right=True, mono=True, color=spec.text)

        # Active listings + 3x12 grid
        listings = snap.get('listings') or []
        self.shop_strip.set_listings(listings)
        self.listings_meta.setText(f'{len(listings)} / 144 listed')
        active = snap.get('status') in ('starting', 'running', 'waiting', 'pausing')
        if not listings:
            self.listings_table.setRowCount(1)
            self._set_cell(self.listings_table, 0, 0, 'No active listings', color=spec.text_3)
            for c in range(1, 4):
                self._set_cell(self.listings_table, 0, c, '')
        else:
            self.listings_table.setRowCount(len(listings))
            for r, entry in enumerate(listings):
                cell = entry.get('cell') or [0, 0]
                tip = f"{entry.get('product', '')}\n{entry.get('name', '')}\n{entry.get('result', '')}"
                self._set_cell(self.listings_table, r, 0, str(entry.get('product', '')), color=spec.text, tip=tip)
                price_str = price_text(entry.get('price', ''))
                pcol = spec.divine if 'div' in price_str else spec.accent
                self._set_cell(self.listings_table, r, 1, price_str, right=True, mono=True, color=pcol)
                self._set_cell(self.listings_table, r, 2, f'R{cell[0]} C{cell[1]}', right=True, mono=True, color=spec.text_3)
                self._set_cell(self.listings_table, r, 3, countdown(entry, now, active), right=True, mono=True, color=spec.text_2)

        # Recent sales
        recent = list(reversed(sales.rows))[:120]
        self.recent_meta.setText(f'Latest {len(recent)}' if sales.count > len(recent) else f'{len(recent)} total' if recent else '')
        if not recent:
            self.sales_table.setRowCount(1)
            self._set_cell(self.sales_table, 0, 0, '')
            self._set_cell(self.sales_table, 0, 1, 'No sales recorded yet', color=spec.text_3)
            self._set_cell(self.sales_table, 0, 2, '')
        else:
            today = datetime.now().date()
            self.sales_table.setRowCount(len(recent))
            for r, entry in enumerate(recent):
                t_txt = entry['time'].strftime('%H:%M') if entry['time'].date() == today else entry['time'].strftime('%d %b %H:%M')
                unit = 'div' if entry['currency'] == 'divine' else 'c' if entry['currency'] == 'chaos' else entry['currency']
                pcol = spec.divine if entry['currency'] == 'divine' else spec.accent
                self._set_cell(self.sales_table, r, 0, t_txt, mono=True, color=spec.text_3)
                self._set_cell(self.sales_table, r, 1, entry['product'], color=spec.text)
                self._set_cell(self.sales_table, r, 2, f"{figure(entry['value'])} {unit}", right=True, mono=True, color=pcol)
