"""Task workspaces for the native desktop interface.

These widgets edit the existing recipe/state model. Crafting remains in runner.py.
Layout: a quiet sidebar, one workspace at a time, and a run bar that is always
visible so Start, Chain craft and Stop never need an extra click.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QSize, QEvent
from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFormLayout, QComboBox, QCheckBox, QLineEdit, QListWidget, QPlainTextEdit,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QTabWidget,
    QStackedWidget, QScrollArea, QMenu, QProgressBar, QDialog, QApplication,
    QSizePolicy, QSplitter, QFrame, QBoxLayout,
)

from .storage import CURRENCIES, METHODS
from .craftlog import CURRENCY_LABELS
from .core import parse_item, evaluate, chain_points
from .craftlog import matching_snapshot
from .run_widgets import (CurrencyUsage, CompactLabel, KeyButton, MenuButton, AffixPips, ItemCard, MiniItemCard, RuleDelegate,
                          MonoDelegate, ModResultDelegate, SlotDelegate, ChainCellDelegate, STATE_ROLE,
                          status_dot, apply_tone, rule_line)
from .icons import icon, ON_ACCENT
from . import theme


def text(value, role=None):
    widget = QLabel(value)
    widget.setWordWrap(True)
    if role:
        widget.setObjectName(role)
    return widget


def panel(role=None, margin=16):
    """A plain column. role='panel' draws a card surface with a hairline."""
    widget = QFrame() if role in ('panel', 'rail') else QWidget()
    if role == 'rail':
        role = 'panel'
    if role:
        widget.setObjectName(role)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(8)
    return widget, layout


def row(*widgets, spacing=8):
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch()
        else:
            layout.addWidget(widget)
    return layout


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setWidget(widget)
    return area


def page_layout(widget):
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(0)
    return layout


def header(title, *widgets):
    label = text(title, 'title')
    label.setWordWrap(False)
    layout = row(label, None, *widgets)
    return layout


def with_icon(button, name, color=None, active=None, role='default'):
    button.setProperty('_icon_name', name)
    button.setProperty('_icon_role', role)
    if role == 'nav':
        button.setIcon(icon(name, theme.TEXT_2 if color is None else color,
                            theme.NAV_ON_FG if active is None else active))
    elif role == 'primary':
        c = theme.ON_ACCENT if color is None else color
        button.setIcon(icon(name, c, c))
    else:
        button.setIcon(icon(name, color, active))
    button.setIconSize(QSize(16, 16))
    return button


def menu_button(button):
    button.setProperty('hasMenu', True)
    return button


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def style_table(table, row_height=36):
    table.verticalHeader().hide()
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    table.horizontalHeader().setFixedHeight(32)
    table.setShowGrid(False)
    table.setWordWrap(False)
    return table


def style_rule_table(table):
    style_table(table)
    table.setItemDelegate(RuleDelegate(table))
    for column, width in [(1, 96), (2, 80), (3, 80), (4, 72), (5, 72)]:
        table.setColumnWidth(column, width)
    return table


class PositionsPage(QWidget):
    """Currency rows use one stack per row; serialization stays unchanged."""
    def __init__(self, owner):
        from .app import button, ChainDialog
        super().__init__()
        self.owner = owner
        self.dirty = False
        self.loading = False
        layout = page_layout(self)
        with_icon(owner.locations_btn, 'eye')
        layout.addLayout(header('Positions', owner.locations_btn))
        layout.addSpacing(4)
        layout.addWidget(text('Where the app clicks. Captures read the pointer after a 3 second countdown.', 'subtitle'))
        layout.addSpacing(20)
        self.body = QWidget()
        body = QHBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(16)

        left, lv = panel('panel', 20)
        lv.setSpacing(0)
        lv.addWidget(text('Currency stacks', 'section'))
        lv.addSpacing(4)
        lv.addWidget(text('Backups are used when a stack runs out. A limit of 0 uses the overall run limit.', 'muted'))
        lv.addSpacing(12)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Currency / stack', 'X', 'Y', 'Limit / run', ''])
        style_table(self.table, 36)
        self.table.setItemDelegate(MonoDelegate((1, 2, 3), self.table))
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in [(1, 68), (2, 68), (3, 86), (4, 122)]:
            self.table.setColumnWidth(col, width)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        lv.addWidget(self.table, 1)
        lv.addSpacing(12)
        lv.addLayout(row(with_icon(button('Add backup', self.add_backup), 'plus'), button('Remove stack', self.remove_stack), None,
                         button('Import Crafter config', self.import_config, 'quiet')))
        lv.addSpacing(16)
        lv.addWidget(rule_line())
        lv.addSpacing(16)
        self.feedback = text('', 'muted')
        self.feedback.setWordWrap(True)
        lv.addLayout(row(self.feedback, None, button('Discard edits', self.reload), button('Save currencies', self.commit, 'primary')))
        body.addWidget(left, 3)

        right = QWidget()
        right.setMinimumWidth(320)
        right.setMaximumWidth(440)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(16)
        item_card = QFrame()
        item_card.setObjectName('panel')
        iv = QHBoxLayout(item_card)
        iv.setContentsMargins(20, 16, 16, 16)
        iv.setSpacing(12)
        item_text = QVBoxLayout()
        item_text.setSpacing(4)
        item_text.addWidget(text('Item target', 'section'))
        owner.position_label = text('', 'meta')
        item_text.addWidget(owner.position_label)
        iv.addLayout(item_text, 1)
        owner.item_btn = with_icon(button('Capture item', owner.set_item), 'crosshair')
        iv.addWidget(owner.item_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        rv.addWidget(item_card)

        chain_card, cv = panel('panel', 20)
        cv.setSpacing(0)
        cv.addWidget(text('Chain area', 'section'))
        cv.addSpacing(4)
        self.chain = ChainDialog(owner, embedded=True)
        self.chain.setParent(chain_card, Qt.WindowType.Widget)
        self.chain.setMinimumSize(0, 0)
        self.chain.setStyleSheet('QDialog { background:transparent; }')
        self.chain.accept = lambda: owner.append_log('Chain area saved.')
        # Inline editing has explicit save and discard actions.
        cancel = self.chain.buttons['Cancel']
        cancel.setText('Discard edits')
        cancel.clicked.disconnect()
        cancel.clicked.connect(self.reload_chain)
        cv.addWidget(self.chain, 1)
        rv.addWidget(chain_card, 1)
        body.addWidget(right, 2)
        self.left, self.right = left, right
        # Native scrolling keeps every control reachable at the 980 x 720 minimum size.
        self.body.setMinimumHeight(600)
        layout.addWidget(scroll(self.body), 1)
        self.table.itemChanged.connect(self.changed)
        self.reload()

    def resizeEvent(self, event):
        # Side by side when there is room; stacked at the 980 px minimum window width.
        super().resizeEvent(event)
        wide = self.width() >= 1000
        layout = self.body.layout()
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if layout.direction() != direction:
            layout.setDirection(direction)
            self.right.setMaximumWidth(440 if wide else 16777215)
            self.left.setMinimumHeight(0 if wide else 440)
            self.body.setMinimumHeight(600 if wide else 440 + 16 + self.right.minimumSizeHint().height())

    def reload_chain(self):
        area = self.owner.state_data['chain_area']
        self.chain._loading = True
        try:
            for key, widget in self.chain.fields.items():
                widget.setValue(area.get(key, 1))
            self.chain.generate()
            selected = {tuple(p) for p in self.owner.state_data.get('chain_positions', [])}
            self.chain.grid.blockSignals(True)
            for r in range(self.chain.grid.rowCount()):
                for c in range(self.chain.grid.columnCount()):
                    item = self.chain.grid.item(r, c)
                    item.setCheckState(Qt.CheckState.Checked if tuple(item.data(Qt.ItemDataRole.UserRole)) in selected else Qt.CheckState.Unchecked)
            self.chain.grid.blockSignals(False)
            self.chain.dirty = False
        finally:
            self.chain._loading = False
        self.chain.update_count()

    def reload(self):
        self.loading = True
        self.table.setRowCount(0)
        for key in CURRENCIES:
            cfg = self.owner.state_data['currencies'].get(key, {})
            for index, point in enumerate(cfg.get('positions', []) or [None]):
                self.add_row(key, point, cfg.get('limit', 0), index)
        self.loading = False
        self.dirty = False
        self.feedback.setText('')
        self.owner.location_currency_preview = None
        self.owner.refresh_locations()

    def add_row(self, key, point, limit, index):
        from .app import button
        r = self.table.rowCount()
        self.table.insertRow(r)
        label = CURRENCY_LABELS.get(key, CURRENCIES[key][0])
        name = QTableWidgetItem(label if index == 0 else f'    Backup {index}')
        name.setToolTip(f'{label} / primary' if index == 0 else f'{label} / backup {index}')
        if index:
            name.setForeground(Qt.GlobalColor.gray)
        name.setData(Qt.ItemDataRole.UserRole, key)
        name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(r, 0, name)
        for col, value in [(1, point[0] if point else ''), (2, point[1] if point else ''), (3, limit if index == 0 else '')]:
            item = QTableWidgetItem(str(value))
            if col == 3 and index:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(r, col, item)
        capture = with_icon(button('Capture', lambda checked=False, item=name: self.capture(item), 'quiet'), 'crosshair')
        capture.setStyleSheet('padding: 4px 8px;')
        self.table.setCellWidget(r, 4, capture)

    def capture(self, item):
        from .app import PositionCapture
        if self.owner.running:
            return
        cap = PositionCapture(self.owner, 'Capture currency stack')
        self.owner.active_capture = cap
        def picked(point):
            r = self.table.row(item)
            if r >= 0:
                self.table.item(r, 1).setText(str(point[0]))
                self.table.item(r, 2).setText(str(point[1]))
        cap.picked.connect(picked)
        cap.finished.connect(lambda _: setattr(self.owner, 'active_capture', None))
        cap.show()

    def add_backup(self):
        r = self.table.currentRow()
        if r < 0:
            self.feedback.setText('Select a currency row first.')
            return
        key = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
        count = sum(self.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == key for i in range(self.table.rowCount()))
        self.loading = True
        self.add_row(key, None, 0, count)
        self.loading = False
        self.table.selectRow(self.table.rowCount() - 1)
        self.table.scrollToBottom()
        self.changed()

    def remove_stack(self):
        r = self.table.currentRow()
        if r < 0:
            return
        key = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
        indices = [i for i in range(self.table.rowCount()) if self.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == key]
        self.loading = True
        if r == indices[0]:
            # Keep the currency row and its run limit even with no coordinates.
            self.table.item(r, 1).setText('')
            self.table.item(r, 2).setText('')
        else:
            self.table.removeRow(r)
        self.loading = False
        self.changed()

    def values(self, strict=True):
        result = {key: {'positions': [], 'limit': 0} for key in CURRENCIES}
        seen = set()
        for r in range(self.table.rowCount()):
            key = self.table.item(r, 0).data(Qt.ItemDataRole.UserRole)
            x, y, limit = [self.table.item(r, c).text().strip() for c in (1, 2, 3)]
            try:
                if key not in seen:
                    result[key]['limit'] = int(limit or 0)
                    if result[key]['limit'] < 0:
                        raise ValueError('Currency limits cannot be negative.')
                seen.add(key)
                if x or y:
                    point = [int(x), int(y)]
                    if point not in result[key]['positions']:
                        result[key]['positions'].append(point)
            except ValueError:
                if strict:
                    raise ValueError(f'Check row {r + 1}: enter whole numbers for X, Y, and a nonnegative limit.')
        return result

    def changed(self, *_):
        if self.loading:
            return
        self.dirty = True
        self.feedback.setText('Currency edits are not saved.')
        self.owner.location_currency_preview = self.values(False)
        self.owner.refresh_locations()

    def commit(self):
        if self.owner.running:
            return
        try:
            values = self.values()
        except ValueError as error:
            self.feedback.setText(str(error))
            return
        self.owner.state_data['currencies'] = values
        self.owner.location_currency_preview = None
        self.owner.persist()
        self.reload()
        self.feedback.setText('Currency positions saved.')

    def import_config(self):
        self.owner.import_config()
        self.reload()
        self.reload_chain()


class RunView(QWidget):
    CARD_MIN = 200
    CARD_SHARE = 0.5

    def __init__(self, owner):
        from .app import button
        super().__init__()
        self.owner = owner
        self.started = None
        self.targets = []
        self.completed = 0
        self.current = 0
        self.finished = False
        layout = page_layout(self)
        self.recipe_name = text('No run started', 'title')
        self.recipe_name.setWordWrap(False)
        self.recipe_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.recipe_name)
        layout.addSpacing(4)
        self.limits = text('', 'meta')
        layout.addWidget(self.limits)
        layout.addSpacing(20)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(16)
        split.setChildrenCollapsible(False)
        left, lv = panel('panel', 16)
        left.setMinimumWidth(168)
        lv.setSpacing(0)
        lv.addWidget(text('Chain', 'section'))
        lv.addSpacing(12)
        self.chain = QTableWidget(0, 1)
        self.chain.horizontalHeader().hide()
        self.chain.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.chain.verticalHeader().hide()
        self.chain.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chain.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.chain.verticalHeader().setDefaultSectionSize(40)
        self.chain.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.chain.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chain.setShowGrid(False)
        self.chain.setItemDelegate(SlotDelegate(self.chain))
        self.chain.setStyleSheet('QTableWidget { background:transparent; border:0; }')
        self.chain.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chain.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chain.hide()
        self.cells = []
        lv.addWidget(self.chain)
        lv.addSpacing(8)
        self.chain_note = text('Start a single item or a chain', 'muted')
        lv.addWidget(self.chain_note)
        lv.addStretch()

        middle = QWidget()
        middle.setMinimumWidth(300)
        mv = QVBoxLayout(middle)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)
        self.card = ItemCard()
        self.item_name = self.card.name
        # The card may change size inside its frame; the area keeps a fixed
        # height so the match line and live log below never move.
        self.card_area = scroll(self.card)
        self.card_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.card_reserved = 0
        self.middle = middle
        middle.installEventFilter(self)
        mv.addWidget(self.card_area)
        mv.addSpacing(12)
        self.match = CompactLabel('Item checks appear after the run copies an item', lines=4, role='result')
        raw = button('Copied item text', self.show_raw, 'quiet')
        with_icon(raw, 'clipboard')
        match_row = QHBoxLayout()
        match_row.setSpacing(8)
        match_row.addWidget(self.match, 1)
        match_row.addWidget(raw, 0, Qt.AlignmentFlag.AlignTop)
        mv.addLayout(match_row)
        mv.addSpacing(20)
        mv.addLayout(row(text('Live log', 'section'), None, button('Open full log', owner.show_log, 'quiet')))
        mv.addSpacing(8)
        owner.console = QPlainTextEdit()
        owner.console.setObjectName('log')
        owner.console.setReadOnly(True)
        owner.console.setMaximumBlockCount(400)
        mv.addWidget(owner.console, 1)

        right, rv = panel('panel', 16)
        right.setMinimumWidth(196)
        rv.setSpacing(0)
        rv.addWidget(text('Currency used', 'section'))
        rv.addSpacing(12)
        self.currency = QTableWidget(len(CURRENCY_LABELS), 2)
        self.currency.setHorizontalHeaderLabels(['Currency', 'Used'])
        style_table(self.currency, 28)
        self.currency.setItemDelegate(MonoDelegate((1,), self.currency))
        self.currency.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.currency.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.currency.horizontalHeaderItem(1).setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.currency.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.currency.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.currency.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.currency.setStyleSheet('QTableWidget { background:transparent; border:0; } QHeaderView::section { background:transparent; }')
        self.currency.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for r, name in enumerate(CURRENCY_LABELS.values()):
            label = QTableWidgetItem(name)
            label.setForeground(Qt.GlobalColor.lightGray)
            self.currency.setItem(r, 0, label)
            value = QTableWidgetItem('0')
            value.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.currency.setItem(r, 1, value)
        rv.addWidget(self.currency)
        rv.addSpacing(8)
        rv.addWidget(rule_line())
        rv.addSpacing(8)
        self.total = text('Total: 0', 'section')
        rv.addWidget(self.total)
        rv.addSpacing(16)
        self.unused = QCheckBox('Show unused currencies')
        self.unused.toggled.connect(self.refresh_counts)
        rv.addWidget(self.unused)
        rv.addSpacing(12)
        rv.addWidget(text('Counts record click attempts in this run. An interrupted final click may be unconfirmed.', 'muted'))
        rv.addStretch()
        for widget in (left, middle, right):
            split.addWidget(widget)
        split.setStretchFactor(1, 1)
        split.setSizes([216, 720, 248])
        layout.addWidget(split, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'middle', None) and event.type() == QEvent.Type.Resize:
            if event.oldSize().height() != event.size().height():
                QTimer.singleShot(0, self.fit_card)
        return super().eventFilter(watched, event)

    def fit_card(self):
        """Give the item card a fixed share of the column.

        The frame depends only on the column height, never on the item, so the
        match line and live log below it stay put on every roll. An item taller
        than the frame scrolls inside the card. Only resizing the window moves it.
        """
        reserved = max(self.CARD_MIN, int(self.middle.height() * self.CARD_SHARE))
        if reserved != self.card_reserved:
            self.card_reserved = reserved
            self.card_area.setFixedHeight(reserved)

    def begin(self, positions):
        self.started = time.monotonic()
        self.finished = False
        self.completed = 0
        self.current = 0
        self.targets = list(positions)
        area = self.owner.state_data['chain_area']
        try:
            grid = [tuple(p) for p in chain_points(area)]
        except (ValueError, KeyError, TypeError):
            grid = []
        use_grid = len(positions) > 1 and all(tuple(p) in grid for p in positions)
        rows, columns = (area['rows'], area['columns']) if use_grid else (min(len(positions), 8), (len(positions) + 7) // 8)
        self.chain.clearContents()
        self.chain.setRowCount(rows)
        self.chain.setColumnCount(columns)
        self.chain.setFixedHeight(min(320, rows * 40 + 2))
        self.chain.show()
        self.cells = []
        for index, point in enumerate(positions):
            cell_index = grid.index(tuple(point)) if use_grid else index
            r, c = cell_index % rows, cell_index // rows
            item = QTableWidgetItem(str(index + 1))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            item.setData(STATE_ROLE, 'Waiting')
            item.setToolTip(f'Item {index + 1}: waiting\nX {point[0]}, Y {point[1]}')
            self.chain.setItem(r, c, item)
            self.cells.append(item)
        self.recipe_name.setText(f'{self.owner.preset.currentText()} · {self.owner.title.text()}')
        self.card.clear('Waiting for the first item copy', 'The run copies the item before each currency use')
        self.fit_card()
        self.match.setText('')
        apply_tone(self.match, '')
        self.owner.compact_pips.set_item(None)
        if hasattr(self.owner, 'update_compact_progress'):
            self.owner.update_compact_progress()
        settings = self.owner.state_data['settings']
        self.limits.setText(f"Currency limit {settings['currency_limit']:,}   ·   Maximum actions {settings['max_actions']:,}")
        self.refresh_counts()
        self.chain_note.setText(f'0 complete / {len(positions)} items')
        self.owner.progress.show()
        self.owner.elapsed.show()
        self.tick()

    def tick(self):
        if self.started is not None and not self.finished:
            elapsed = int(time.monotonic() - self.started)
            self.owner.elapsed.setText(f'Craft time {elapsed // 60:02}:{elapsed % 60:02}')

    def refresh_counts(self, *_):
        counts = self.owner.usage.counts
        for r, key in enumerate(CURRENCY_LABELS):
            value = counts.get(key, 0)
            self.currency.item(r, 1).setText(f'{value:,}')
            self.currency.setRowHidden(r, not value and not self.unused.isChecked())
        self.total.setText(f'Total: {self.owner.usage.total:,}')
        visible = sum(not self.currency.isRowHidden(r) for r in range(self.currency.rowCount()))
        self.currency.setFixedHeight(32 + max(1, visible) * 28 + 2)

    def receive(self, event):
        from dataclasses import is_dataclass
        kind = event.get('type')
        if kind == 'item':
            try:
                parsed = event.get('item')
                item = parsed if is_dataclass(parsed) and hasattr(parsed, 'mods') else parse_item(self.owner.item_text.toPlainText())
                self.card.set_item(item)
                self.fit_card()
                self.owner.compact_pips.set_item(item)
                recipe = self.owner.recipe()
                snapshot = event.get('evaluation') or matching_snapshot(item, recipe)
                if recipe['mode'] == 'regal':
                    magic = evaluate(item, recipe['magic_rules'], recipe['magic_target_weight'])
                    rare = evaluate(item, recipe['group_rules'] if recipe['regal_group'] else recipe['rare_rules'], recipe['rare_target_weight'], recipe['regal_group'])
                    final = ('group matched' if rare.matched else 'group not matched') if recipe['regal_group'] else f"{rare.weight:g}/{recipe['rare_target_weight']:g}"
                    summary = f"Magic weight: {magic.weight:g}/{recipe['magic_target_weight']:g} · Rare target: {final}"
                else:
                    summary = ('Group matched' if snapshot['matched'] else 'Group not matched') if recipe['use_groups'] else f"Weight: {snapshot['weight']:g}/{float(snapshot['target_weight']):g}"
                reason = str(event.get('decision', {}).get('reason', '')).strip()
                self.match.setText(summary + (' · ' + reason if reason else ''))
                apply_tone(self.match, 'success' if snapshot.get('matched') else '')
            except (ValueError, AttributeError, TypeError):
                self.match.setText('See the live log for the item check.')
        elif kind in ('count', 'done'):
            self.refresh_counts()
        if kind in ('progress', 'done'):
            self.completed = event.get('completed', self.completed)
            self.current = event.get('index', self.current)
            for r, cell in enumerate(self.cells):
                state = 'Complete' if r < self.completed else 'Current' if r + 1 == self.current and kind != 'done' else 'Waiting'
                if kind == 'done' and r + 1 == self.current and r >= self.completed:
                    state = 'Stopped'
                cell.setData(STATE_ROLE, state)
                cell.setToolTip(f'Item {r + 1}: {state}\nX {self.targets[r][0]}, Y {self.targets[r][1]}')
            self.chain_note.setText(f'{self.completed} complete / {len(self.targets)} items')
        if kind == 'done':
            self.finished = True
            elapsed = int(event.get('elapsed', 0))
            self.owner.elapsed.setText(f'Craft time {elapsed // 60:02}:{elapsed % 60:02}')
        if kind == 'worker_finished':
            self.finished = True

    def show_raw(self):
        from .app import button
        dialog = QDialog(self.owner)
        dialog.setWindowTitle('Copied item text')
        dialog.resize(620, 620)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        raw = QPlainTextEdit(self.owner.item_text.toPlainText())
        raw.setObjectName('itemText')
        raw.setReadOnly(True)
        layout.addWidget(raw)
        layout.addLayout(row(None, button('Close', dialog.accept)))
        dialog.exec()


def build_sidebar(w):
    from .app import button
    from .icons import pixmap
    w.sidebar = QWidget()
    w.sidebar.setObjectName('sidebar')
    w.sidebar.setFixedWidth(246)
    sv = QVBoxLayout(w.sidebar)
    sv.setContentsMargins(14, 20, 14, 14)
    sv.setSpacing(3)
    brand_row = QWidget(); brand_row.setObjectName('brandRow')
    bl = QHBoxLayout(brand_row); bl.setContentsMargins(8, 0, 4, 0); bl.setSpacing(8)
    w.brand_icon = QLabel()
    w.brand_icon.setPixmap(pixmap('layers', theme.ACCENT, 18))
    w.brand_icon.setFixedSize(20, 20)
    bl.addWidget(w.brand_icon, 0, Qt.AlignmentFlag.AlignVCenter)
    brand = text('Crafting Exile', 'brand')
    brand.setWordWrap(False)
    bl.addWidget(brand, 1, Qt.AlignmentFlag.AlignVCenter)
    w.brand_label = brand
    w.brand_row = brand_row
    sv.addWidget(brand_row)
    sv.addSpacing(14)
    w.nav_buttons = []
    for index, (name, glyph) in enumerate((('Recipe', 'recipe'), ('Positions', 'positions'), ('Run', 'run'), ('Log', 'log'), ('Settings', 'settings'))):
        b = button(name, lambda checked=False, i=index: w.show_workspace(i), 'nav')
        b.setCheckable(True)
        with_icon(b, glyph, role='nav')
        w.nav_buttons.append(b)
        sv.addWidget(b)
    sv.addStretch()
    w.view_controls = QVBoxLayout()
    w.view_controls.setSpacing(4)
    sv.addLayout(w.view_controls)
    w.sidebar_edge = QFrame()
    w.sidebar_edge.setObjectName('sidebarEdge')
    w.sidebar_edge.setFixedWidth(1)


def build_recipe(w):
    from .app import button, decimal, spin, RuleTable
    recipe = QWidget()
    w.recipe_page = recipe
    rv = page_layout(recipe)
    w.preset = QComboBox()
    w.preset.setMinimumWidth(260)
    w.preset.activated.connect(w.select_preset)
    w.save_btn = button('Save', w.save_preset)
    w.preset_more = MenuButton('Preset actions')
    menu = QMenu(w.preset_more)
    w.preset_more.setMenu(menu)
    for name, callback in [('Save as', lambda: w.save_preset(True)), ('Import', w.import_preset), ('Export', w.export_preset), ('Delete', w.delete_preset)]:
        menu.addAction(name, callback)
    w.mode_select = QComboBox()
    w.mode_select.addItem('Basic craft', 'basic')
    w.mode_select.addItem('Regal-Group', 'regal')
    w.mode_select.activated.connect(lambda: w.switch_mode(w.mode_select.currentData()))
    w.method = QComboBox()
    for name, key in METHODS:
        w.method.addItem(name, key)
    rv.addLayout(row(w.preset, w.save_btn, w.preset_more, None, text('Method', 'fieldLabel'), w.mode_select, w.method))
    rv.addSpacing(8)
    w.recipe_summary = CompactLabel(role='muted')
    rv.addWidget(w.recipe_summary)
    rv.addSpacing(16)

    stepper = QFrame()
    stepper.setObjectName('stepper')
    sh = QHBoxLayout(stepper)
    sh.setContentsMargins(0, 0, 0, 0)
    sh.setSpacing(0)
    w.stage_buttons = []
    for index, name in enumerate(('Result rules', 'Magic result', 'Rare result', 'Rare groups', 'Exalt / Annul weights', 'Currency policy', 'Test recipe')):
        b = button(name, lambda checked=False, i=index: w.rule_tabs.setCurrentIndex(i), 'step')
        b.setCheckable(True)
        w.stage_buttons.append(b)
        sh.addWidget(b)
    sh.addStretch()
    sh.addWidget(button('Review all stages', lambda: review_recipe(w), 'quiet'), 0, Qt.AlignmentFlag.AlignVCenter)
    rv.addWidget(stepper)
    rv.addSpacing(20)

    w.editor = QWidget()
    ev = QVBoxLayout(w.editor)
    ev.setContentsMargins(0, 0, 0, 0)
    ev.setSpacing(0)
    w.stage_title = text('Result rules', 'heading')
    w.add_mod_btn = with_icon(button('Add modifier', lambda: open_picker(w), 'primary'), 'plus', ON_ACCENT)
    ev.addLayout(row(w.stage_title, None, w.add_mod_btn))
    ev.addSpacing(4)
    w.subtitle = text('', 'subtitle')
    ev.addWidget(w.subtitle)
    ev.addSpacing(16)
    w.stage_options = QWidget()
    ov = QHBoxLayout(w.stage_options)
    ov.setContentsMargins(0, 0, 0, 12)
    ov.setSpacing(8)
    w.group_check = QCheckBox('Match groups')
    w.group_check.setToolTip('All conditions in at least one numbered group must match. Recovery weights are separate.')
    w.target_label = text('Target weight', 'fieldLabel')
    w.target = decimal(1)
    w.target.setFixedWidth(112)
    w.rare_label = text('Rare weight', 'fieldLabel')
    w.rare_target = decimal(1)
    w.rare_target.setFixedWidth(112)
    for widget in (w.group_check,):
        ov.addWidget(widget)
    ov.addSpacing(16)
    for widget in (w.target_label, w.target, w.rare_label, w.rare_target):
        ov.addWidget(widget)
    ov.addStretch()
    ev.addWidget(w.stage_options)

    w.rule_tabs = QTabWidget()
    w.rule_tabs.tabBar().hide()
    w.rule_tabs.setDocumentMode(True)
    w.basic_table, w.magic_table, w.rare_table, w.group_table, w.basic_weight_table = [style_rule_table(RuleTable()) for _ in range(5)]
    for table, name in [(w.basic_table, 'Result rules'), (w.magic_table, 'Magic affixes'), (w.rare_table, 'Rare affixes'), (w.group_table, 'Rare groups'), (w.basic_weight_table, 'Exalt / Annul weights')]:
        w.rule_tabs.addTab(table, name)
        table.itemChanged.connect(lambda *_: update_summary(w))
        table.model().rowsRemoved.connect(lambda *_: update_summary(w))
    w.rule_tabs.addTab(scroll(build_policy(w)), 'Currency policy')
    w.rule_tabs.addTab(build_inspector(w), 'Test recipe')
    ev.addWidget(w.rule_tabs, 1)
    ev.addSpacing(12)

    w.table_actions = QWidget()
    av = QHBoxLayout(w.table_actions)
    av.setContentsMargins(0, 0, 0, 0)
    av.setSpacing(8)
    av.addWidget(button('Remove selected', lambda: w.active_table().remove_selected()))
    av.addWidget(button('Clear conditions', lambda: w.active_table().setRowCount(0), 'quiet'))
    av.addSpacing(8)
    hint = text('Double-click a cell to edit. Blank value or tier accepts any roll.', 'muted')
    hint.setWordWrap(False)
    hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    av.addWidget(hint, 1)
    w.previous_stage = with_icon(button('Previous', lambda: step_stage(w, -1), 'quiet'), 'chevron-left')
    w.next_stage = button('Next', lambda: step_stage(w, 1))
    w.next_stage.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    with_icon(w.next_stage, 'chevron-right')
    bottom = QHBoxLayout()
    bottom.setSpacing(8)
    bottom.addWidget(w.table_actions, 1)
    bottom.addStretch()
    bottom.addSpacing(16)
    bottom.addWidget(w.previous_stage)
    bottom.addWidget(w.next_stage)
    ev.addLayout(bottom)
    rv.addWidget(w.editor, 1)
    w.workspace.addWidget(recipe)


def build_policy(w):
    from .app import decimal
    w.controls = QWidget()
    cv = QVBoxLayout(w.controls)
    cv.setContentsMargins(0, 0, 0, 0)
    cv.setSpacing(16)
    w.augment = QCheckBox('Use Augment')
    w.always_augment = QCheckBox('Always Augment')
    w.aug_before = QCheckBox('Augment before Regal')
    w.allow_scour = QCheckBox('Allow Scouring')
    w.allow_scour.setToolTip('Scouring clears a failed rare item so crafting can restart. It removes non-fractured explicit modifiers.')
    first, fv = panel('panel', 20)
    fv.setSpacing(12)
    fv.addWidget(text('Before the final result', 'section'))
    for control in (w.augment, w.always_augment, w.aug_before, w.allow_scour):
        fv.addWidget(control)
    second, sv = panel('panel', 20)
    sv.setSpacing(12)
    sv.addWidget(text('Exalt and Annul', 'section'))
    w.exalt = QCheckBox('Exalt at weight ≥')
    w.exalt_min = decimal(1)
    w.annul = QCheckBox('Annul at weight ≥')
    w.annul_min = decimal(1)
    for field in (w.exalt_min, w.annul_min):
        field.setFixedWidth(112)
    w.exalt_affix = QComboBox()
    for name, key in [('Any open affix', 'any'), ('Open prefix', 'P'), ('Open suffix', 'S')]:
        w.exalt_affix.addItem(name, key)
    w.exalt_affix.setToolTip('Requires an available slot before using Exalted. It does not force the roll to use that slot type.')
    grid = QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(12)
    grid.addWidget(w.exalt, 0, 0)
    grid.addWidget(w.exalt_min, 0, 1)
    grid.addWidget(text('Requires', 'fieldLabel'), 0, 2)
    grid.addWidget(w.exalt_affix, 0, 3)
    grid.addWidget(w.annul, 1, 0)
    grid.addWidget(w.annul_min, 1, 1)
    grid.setColumnStretch(4, 1)
    sv.addLayout(grid)
    w.exalt_upgrade = QCheckBox('Exalt finished items toward a fuller group')
    w.exalt_upgrade.setToolTip('Group mode. When a rare already meets a result group and a larger group that '
                               'contains it can still roll in an open slot, Exalt instead of stopping. If the '
                               'Exalt misses, the item is kept as the smaller group. Uses the Exalt threshold above.')
    sv.addWidget(w.exalt_upgrade)
    sv.addWidget(text('In group mode, the Exalt / Annul weights stage controls these thresholds. Result groups still decide when to stop.', 'muted'))
    for card in (first, second):
        card.setMaximumWidth(640)
        cv.addWidget(card)
    cv.addStretch()
    return w.controls


def build_inspector(w):
    from .app import button
    inspector = QWidget()
    iv = QHBoxLayout(inspector)
    iv.setContentsMargins(0, 0, 0, 0)
    iv.setSpacing(16)
    left = QVBoxLayout()
    left.setSpacing(12)
    w.item_text = QPlainTextEdit()
    w.item_text.setObjectName('itemText')
    w.item_text.setPlaceholderText('Paste copied item text. Prefix, suffix, and tier checks need modifier headers')
    left.addWidget(w.item_text, 1)
    paste = with_icon(button('Paste item', lambda: w.item_text.setPlainText(QApplication.clipboard().text())), 'clipboard')
    left.addLayout(row(paste, button('Check recipe', w.check_item, 'primary'), None))
    iv.addLayout(left, 3)
    side, sv = panel('panel', 20)
    side.setMinimumWidth(280)
    side.setMaximumWidth(380)
    sv.setSpacing(0)
    sv.addWidget(text('Result', 'section'))
    sv.addSpacing(8)
    w.match_info = text('No item inspected', 'result')
    w.match_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    sv.addWidget(w.match_info)
    sv.addSpacing(12)
    w.test_pips = AffixPips()
    sv.addWidget(w.test_pips)
    sv.addStretch()
    sv.addWidget(rule_line())
    sv.addSpacing(16)
    sv.addWidget(text('Replay demo', 'section'))
    sv.addSpacing(4)
    sv.addWidget(text('Runs a sample Life from Death recipe with no game input. It replaces the recipe on screen, so save edits first.', 'muted'))
    sv.addSpacing(12)
    sv.addLayout(row(button('Run replay demo', w.run_demo), None))
    iv.addWidget(side, 2)
    return inspector


def show_check_result(w, item, matched):
    """Presentation for Check recipe: tone of the result and the item's affix slots."""
    if hasattr(w, 'test_pips'):
        w.test_pips.set_item(item)
        apply_tone(w.match_info, 'success' if matched else '')


def build_run_panel(w):
    from .app import button
    w.run_panel = QFrame()
    w.run_panel.setObjectName('runBar')
    rp = QVBoxLayout(w.run_panel)
    rp.setSpacing(8)
    # Compact pieces
    w.compact_header = QWidget()
    w.compact_header_row = QHBoxLayout(w.compact_header)
    w.compact_header_row.setContentsMargins(0, 0, 0, 4)
    w.compact_header_row.setSpacing(4)
    # Status leads the compact header: it is what you glance at beside the game.
    w.compact_dot = status_dot()
    w.compact_status = CompactLabel('Ready', role='status')
    w.compact_status.setStyleSheet('font-size:15px;')
    w.compact_recipe = CompactLabel(role='muted')
    # The mini item card is the compact view's moment. It reuses the
    # compact_pips entry point RunView already calls for every copied item.
    w.compact_card = MiniItemCard()
    w.compact_pips = w.compact_card
    w.compact_message = CompactLabel('Choose a recipe, then start crafting.', lines=2, role='subtitle')
    w.compact_progress_row = QWidget()
    pr = QHBoxLayout(w.compact_progress_row)
    pr.setContentsMargins(0, 0, 0, 0)
    pr.setSpacing(12)
    w.compact_progress_label = QLabel('')
    w.compact_progress_label.setObjectName('meta')
    w.compact_progress_label.setFixedWidth(88)
    w.compact_progress_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    # Full bar pieces
    w.bar = QWidget()
    w.bar_row = QHBoxLayout(w.bar)
    w.bar_row.setContentsMargins(0, 0, 0, 0)
    w.bar_row.setSpacing(12)
    w.status_dot = status_dot()
    w.status = CompactLabel('Ready', role='status')
    w.status.setMinimumWidth(100)
    w.footer_recipe = CompactLabel(role='muted')
    w.footer_recipe.setMinimumWidth(0)
    w.footer_recipe.min_readable = 160
    w.progress = QProgressBar()
    w.progress.setRange(0, 1)
    w.progress.setValue(0)
    w.progress.setTextVisible(False)
    w.progress.setFixedHeight(4)
    w.elapsed = text('Craft time 00:00', 'meta')
    w.elapsed.setWordWrap(False)
    w.start_btn = KeyButton('Start · F6')
    w.start_btn.setObjectName('primary')
    w.start_btn.clicked.connect(lambda: w.start_run(False))
    w.chain_btn = KeyButton('Chain craft · F7')
    w.chain_btn.clicked.connect(lambda: w.start_run(True))
    w.stop_btn = KeyButton('Stop · F8')
    w.stop_btn.setObjectName('stop')
    w.stop_btn.clicked.connect(w.stop_run)
    w.stop_btn.setEnabled(False)
    for b in (w.start_btn, w.chain_btn, w.stop_btn):
        b.setFixedHeight(36)
        b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    w.run_buttons = QWidget()
    buttons = QHBoxLayout(w.run_buttons)
    buttons.setContentsMargins(0, 0, 0, 0)
    buttons.setSpacing(8)
    for b in (w.start_btn, w.chain_btn, w.stop_btn):
        buttons.addWidget(b, 1)
    w.usage = CurrencyUsage()
    w.count_label = w.usage.figure
    w.usage.expanded_changed.connect(w.resize_compact)

    def progress_text(*_):
        started = getattr(getattr(w, 'run_view', None), 'started', None)
        w.compact_progress_label.setText(f'{w.progress.value()} / {w.progress.maximum()} items' if started is not None else '')
    w.progress.valueChanged.connect(progress_text)
    w.update_compact_progress = progress_text


def _clear(layout):
    while layout.count():
        layout.takeAt(0)


def arrange_run_panel(w, compact):
    """Same widgets in both views: a one-row run bar, or the compact window."""
    rp = w.run_panel.layout()
    _clear(rp)
    _clear(w.bar_row)
    _clear(w.compact_header_row)
    _clear(w.view_controls)
    w.run_panel.setObjectName('runPanel' if compact else 'runBar')
    repolish(w.run_panel)
    for control in (w.compact_btn, w.tools_btn):
        control.setObjectName('quiet' if compact else 'nav')
        repolish(control)
    w.compact_btn.setIcon(icon('full' if compact else 'compact', theme.TEXT_3))
    w.tools_btn.setIcon(icon('tools', theme.TEXT_3))
    if compact:
        rp.setContentsMargins(16, 12, 16, 16)
        rp.setSpacing(0)
        # Icon buttons keep their names as tooltips and accessible names.
        for control, name in ((w.compact_btn, 'Full view'), (w.tools_btn, 'Tools')):
            control.setText('')
            control.setToolTip(name)
            control.setAccessibleName(name)
        w.compact_header_row.addWidget(w.compact_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        w.compact_header_row.addSpacing(4)
        w.compact_header_row.addWidget(w.compact_status, 1, Qt.AlignmentFlag.AlignVCenter)
        w.compact_header_row.addWidget(w.elapsed, 0, Qt.AlignmentFlag.AlignVCenter)
        w.compact_header_row.addSpacing(4)
        w.compact_header_row.addWidget(w.compact_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        w.compact_header_row.addWidget(w.tools_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        w.compact_progress_row.layout().addWidget(w.progress, 1, Qt.AlignmentFlag.AlignVCenter)
        w.compact_progress_row.layout().addWidget(w.compact_progress_label, 0, Qt.AlignmentFlag.AlignVCenter)
        for widget, after in ((w.compact_header, 2), (w.compact_recipe, 12), (w.compact_card, 12), (w.compact_message, 12),
                              (w.compact_progress_row, 12), (w.run_buttons, 16), (w.usage, 0)):
            rp.addWidget(widget)
            if after:
                rp.addSpacing(after)
            widget.setVisible(True)
        for widget in (w.compact_dot, w.compact_status, w.progress, w.compact_progress_label):
            widget.setVisible(True)
        for control in (w.compact_btn, w.tools_btn):
            control.setFixedSize(48 if control is w.tools_btn else 32, 32)
        w.elapsed.setVisible(w.running or w.run_view.started is not None)
        w.update_compact_progress()
        # Spare height (a manual resize) collects below the rows, never between them.
        rp.addStretch(1)
        w.bar.hide()
        w.run_buttons.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for control in (w.start_btn, w.chain_btn, w.stop_btn):
            control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            control.setMinimumWidth(0)
        w.progress.setMaximumWidth(16777215)
    else:
        rp.setContentsMargins(20, 12, 16, 12)
        rp.setSpacing(8)
        w.compact_btn.setText('Compact view')
        w.tools_btn.setText('Tools')
        for control in (w.compact_btn, w.tools_btn):
            control.setMinimumSize(0, 0)
            control.setMaximumSize(16777215, 16777215)
        for control in (w.compact_btn, w.tools_btn):
            control.setToolTip('')
        w.view_controls.addWidget(w.compact_btn)
        w.view_controls.addWidget(w.tools_btn)
        _clear(w.compact_progress_row.layout())
        for widget in (w.compact_header, w.compact_recipe, w.compact_card, w.compact_message, w.compact_progress_row, w.usage):
            widget.hide()
        w.compact_dot.setParent(w.compact_header)
        w.compact_status.setParent(w.compact_header)
        w.compact_dot.hide()
        w.compact_status.hide()
        w.bar_row.addWidget(w.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        w.bar_row.addWidget(w.status, 2, Qt.AlignmentFlag.AlignVCenter)
        w.bar_row.addWidget(w.footer_recipe, 3, Qt.AlignmentFlag.AlignVCenter)
        w.bar_row.addWidget(w.progress, 0, Qt.AlignmentFlag.AlignVCenter)
        w.bar_row.addWidget(w.elapsed, 0, Qt.AlignmentFlag.AlignVCenter)
        w.bar_row.addWidget(w.run_buttons)
        w.progress.setFixedWidth(96)
        w.run_buttons.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        for control in (w.start_btn, w.chain_btn, w.stop_btn):
            control.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            control.setMinimumWidth(control.sizeHint().width())
        rp.addWidget(w.bar)
        w.bar.show()
        w.run_buttons.show()
    if compact:
        w.progress.setMinimumWidth(0)
        w.progress.setMaximumWidth(16777215)
    rp.invalidate()


def build_interface(w):
    from .app import button, spin, LogDialog
    root = QWidget()
    outer = QHBoxLayout(root)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    w.setCentralWidget(root)
    build_sidebar(w)
    outer.addWidget(w.sidebar)
    outer.addWidget(w.sidebar_edge)
    content = QWidget()
    cv = QVBoxLayout(content)
    cv.setContentsMargins(0, 0, 0, 0)
    cv.setSpacing(0)
    outer.addWidget(content, 1)

    w.compact_btn = button('Compact view')
    w.compact_btn.setCheckable(True)
    w.compact_btn.toggled.connect(w.set_compact)
    w.tools_btn = MenuButton('Tools')
    tools = QMenu(w.tools_btn)
    w.tools_btn.setMenu(tools)
    w.locations_btn = button('Show locations')
    w.locations_btn.setCheckable(True)
    w.locations_btn.toggled.connect(w.toggle_locations)
    w.location_action = tools.addAction('Show locations')
    w.location_action.setCheckable(True)
    w.location_action.toggled.connect(w.locations_btn.setChecked)
    w.locations_btn.toggled.connect(w.location_action.setChecked)
    w.setup_actions = [tools.addAction(name, callback) for name, callback in [
        ('Currency setup', w.currency_dialog), ('Set item', w.set_item), ('Chain area', w.chain_dialog), ('Settings', w.settings_dialog)]]
    tools.addSeparator()
    tools.addAction('Log', w.show_log)
    tools.addAction('Help', w.show_help)
    tools.aboutToShow.connect(w.sync_tools)

    w.workspace = QStackedWidget()
    w.workspace_scroll = w.workspace
    cv.addWidget(w.workspace, 1)
    build_recipe(w)
    # Hidden compatibility controls carry existing mode enable/disable behavior.
    w.basic_nav = button('Basic craft', lambda: w.switch_mode('basic'))
    w.regal_nav = button('Regal-Group', lambda: w.switch_mode('regal'))
    for widget in (w.basic_nav, w.regal_nav):
        widget.setParent(root)
        widget.setCheckable(True)
        widget.hide()
    w.title = QLabel()
    w.title.setParent(root)
    w.title.hide()
    w.area_btn = button('Chain area', w.chain_dialog)
    w.area_btn.setParent(root)
    w.area_btn.hide()
    build_run_panel(w)
    w.positions_page = PositionsPage(w)
    w.workspace.addWidget(w.positions_page)
    w.run_view = RunView(w)
    w.workspace.addWidget(w.run_view)
    w.log_page = LogDialog(w)
    w.log_page.setParent(w.workspace, Qt.WindowType.Widget)
    w.workspace.addWidget(w.log_page)
    w.settings_page = SettingsPage(w)
    w.workspace.addWidget(w.settings_page)
    cv.addWidget(w.run_panel)
    arrange_run_panel(w, False)

    # The modifier picker opens only when needed; the rule table keeps the width.
    w.mod_picker = QDialog(w)
    w.mod_picker.setWindowTitle('Add modifier')
    w.mod_picker.resize(760, 520)
    picker = QVBoxLayout(w.mod_picker)
    picker.setContentsMargins(20, 20, 20, 20)
    picker.setSpacing(12)
    w.search = QLineEdit()
    w.search.setPlaceholderText('Search modifiers')
    w.search.setClearButtonEnabled(True)
    w.search.textChanged.connect(w.search_mods)
    w.category = QComboBox()
    w.category.addItem('All categories', '')
    for cat in sorted({x['category'] for x in w.catalog}):
        w.category.addItem(cat.title(), cat)
    w.category.currentIndexChanged.connect(w.search_mods)
    picker.addLayout(row(w.search, w.category))
    w.results = QListWidget()
    w.results.setItemDelegate(ModResultDelegate(w.results))
    w.results.setUniformItemSizes(True)
    w.results.itemDoubleClicked.connect(w.add_search_mod)
    picker.addWidget(w.results, 1)
    w.group_number = spin(1, 999, 1)
    w.group_number.setFixedWidth(88)
    hint = text('Double-click a result to add it', 'muted')
    hint.setWordWrap(False)
    picker.addLayout(row(text('Group', 'fieldLabel'), w.group_number, button('Next group', w.next_group, 'quiet'), None, hint))
    picker.addWidget(rule_line())
    picker.addLayout(row(button('Add custom modifier', w.add_custom, 'quiet'), None, button('Close', w.mod_picker.accept),
                         with_icon(button('Add selected', w.add_search_mod, 'primary'), 'plus', ON_ACCENT)))
    w.group_check.toggled.connect(w.group_mode_changed)
    w.rule_tabs.currentChanged.connect(lambda *_: update_stage(w))
    for control in (w.target, w.rare_target, w.exalt_min, w.annul_min):
        control.valueChanged.connect(lambda *_: update_summary(w))
    for control in (w.augment, w.always_augment, w.aug_before, w.allow_scour, w.exalt, w.annul, w.exalt_upgrade):
        control.toggled.connect(lambda *_: update_summary(w))
    w.exalt_affix.currentIndexChanged.connect(lambda *_: update_summary(w))
    w.preset.currentTextChanged.connect(lambda *_: update_summary(w))
    w.search_mods()
    w.run_view.refresh_counts()
    w.show_workspace(0)
    # Start with focus on the window itself, so no control shows a keyboard ring on launch.
    root.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    root.setFocus()


def reset_settings(w):
    w.settings_page._loading = True
    try:
        for key, control in w.settings_page.fields.items():
            value = w.state_data['settings'].get(key)
            if isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            elif isinstance(control, QComboBox):
                control.setCurrentText(str(value))
            else:
                control.setValue(value)
        w.settings_page.dirty = False
        w.settings_page.feedback.setText('')
    finally:
        w.settings_page._loading = False


class SettingsPage(QWidget):
    def __init__(self, owner):
        from .app import build_settings_fields, button
        super().__init__()
        self.dirty = False
        self._loading = False
        self.fields = build_settings_fields(owner.state_data['settings'])
        self.owner = owner
        layout = page_layout(self)
        layout.addLayout(header('Settings'))
        layout.addSpacing(4)
        layout.addWidget(text('Timing, limits, hotkeys and how the app sends input to the game', 'subtitle'))
        layout.addSpacing(20)
        groups_area = QWidget()
        columns = QHBoxLayout(groups_area)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(16)
        left = QVBoxLayout()
        right = QVBoxLayout()
        left.setSpacing(16)
        right.setSpacing(16)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        groups = [
            (left, 'Timing', [('click_delay', 'Action delay'), ('clipboard_delay', 'Clipboard delay'), ('move_delay', 'Post-move delay'), ('start_delay', 'Start countdown')]),
            (left, 'Run limits', [('max_actions', 'Maximum actions'), ('currency_limit', 'Currency limit')]),
            (left, 'Hotkeys', [('start_hotkey', 'Start'), ('chain_hotkey', 'Chain craft'), ('stop_hotkey', 'Stop')]),
            (right, 'Game input', [('hold_shift', None), ('advanced_copy', None), ('hold_alt_currency', None)]),
            (right, 'Randomization', [('random_click_position', None), ('click_radius', 'Maximum click offset'), ('random_delay', None)]),
            (right, 'Window and sound', [('always_on_top', None), ('sound', None)]),
        ]
        self.fields['advanced_copy'].setText('Copy with Ctrl+Alt+C instead of Ctrl+C')
        for key in ('click_delay', 'clipboard_delay', 'move_delay', 'start_delay'):
            self.fields[key].setSuffix(' s')
        self.fields['click_radius'].setSuffix(' px')
        for key in ('max_actions', 'currency_limit'):
            self.fields[key].setGroupSeparatorShown(True)
        for column, title, fields in groups:
            card, cv = panel('panel', 16)
            cv.setContentsMargins(20, 16, 20, 16)
            cv.setSpacing(12)
            cv.addWidget(text(title, 'section'))
            form = QFormLayout()
            form.setContentsMargins(0, 0, 0, 0)
            form.setVerticalSpacing(8)
            form.setHorizontalSpacing(16)
            form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
            for key, label in fields:
                widget = self.fields[key]
                if label:
                    widget.setFixedWidth(136)
                    caption = text(label, 'fieldLabel')
                    caption.setWordWrap(False)
                    caption.setMinimumWidth(160)
                    form.addRow(caption, widget)
                else:
                    form.addRow(widget)
            cv.addLayout(form)
            column.addWidget(card)
        left.addStretch()
        right.addStretch()
        layout.addWidget(scroll(groups_area), 1)
        layout.addSpacing(16)
        layout.addWidget(rule_line())
        layout.addSpacing(16)
        self.feedback = text('', 'muted')
        note = text('Escape also stops crafting. Keep Path of Exile and this app at the same Windows privilege level.', 'muted')
        status = QVBoxLayout()
        status.setSpacing(4)
        status.addWidget(note)
        status.addWidget(self.feedback)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addLayout(status, 1)
        footer.addWidget(button('Discard edits', lambda: reset_settings(owner)))
        footer.addWidget(button('Save settings', self.commit, 'primary'))
        layout.addLayout(footer)
        for control in self.fields.values():
            if isinstance(control, QCheckBox):
                control.toggled.connect(self._mark_dirty)
            elif isinstance(control, QComboBox):
                control.currentIndexChanged.connect(self._mark_dirty)
            else:
                control.valueChanged.connect(self._mark_dirty)

    def commit(self):
        from .app import commit_settings
        if commit_settings(self.owner, self.fields, self):
            self.saved()

    def _mark_dirty(self, *_):
        if self._loading:
            return
        self.dirty = True
        self.feedback.setText('Settings edits are not saved.')

    def saved(self):
        self.dirty = False
        self.feedback.setText('Settings saved.')
        self.owner.append_log('Settings saved.')


def update_stage(w):
    if not hasattr(w, 'stage_buttons'):
        return
    index = w.rule_tabs.currentIndex()
    for i, b in enumerate(w.stage_buttons):
        visible = w.rule_tabs.isTabVisible(i)
        b.setVisible(visible)
        b.setEnabled(w.rule_tabs.isTabEnabled(i))
        b.setChecked(i == index)
    w.stage_buttons[2].setText('Exalt / Annul weights' if w.current_mode == 'regal' and w.group_check.isChecked() else 'Rare result')
    w.stage_title.setText(w.stage_buttons[index].text())
    descriptions = {
        0: 'Stop when the item satisfies these conditions',
        1: 'Roll a magic item to this weight before using Regal',
        2: 'Score these modifiers for Exalt and Annul' if w.group_check.isChecked() else 'Stop when the rare item reaches this weight',
        3: 'Stop when every condition in any one numbered group matches',
        4: 'Score these modifiers for Exalt and Annul. Result rules decide when to stop.',
        5: 'Choose which currencies the recipe may use',
        6: 'Check the recipe against copied item text before crafting',
    }
    w.subtitle.setText(descriptions.get(index, ''))
    is_table = index < 5
    w.add_mod_btn.setVisible(is_table)
    w.table_actions.setVisible(is_table)
    w.group_check.setVisible(index in (0, 2, 3))
    w.target_label.setVisible(index in (0, 1))
    w.target.setVisible(index in (0, 1))
    w.rare_label.setVisible(index == 2 and not w.group_check.isChecked())
    w.rare_target.setVisible(index == 2 and not w.group_check.isChecked())
    w.stage_options.setVisible(index in (0, 1, 2, 3))
    available = [i for i in range(7) if w.rule_tabs.isTabVisible(i) and w.rule_tabs.isTabEnabled(i)]
    pos = available.index(index) if index in available else 0
    w.previous_stage.setEnabled(pos > 0)
    w.next_stage.setEnabled(pos < len(available) - 1)
    update_summary(w)


def step_stage(w, offset):
    available = [i for i in range(7) if w.rule_tabs.isTabVisible(i) and w.rule_tabs.isTabEnabled(i)]
    current = w.rule_tabs.currentIndex()
    if current in available:
        pos = available.index(current) + offset
        if 0 <= pos < len(available):
            w.rule_tabs.setCurrentIndex(available[pos])


def update_summary(w):
    if not hasattr(w, 'footer_recipe'):
        return
    r = w.recipe()
    if r['mode'] == 'regal':
        lines = [f"Magic: {len(r['magic_rules'])} conditions, weight {r['magic_target_weight']:g}"]
        lines.append(f"Rare: {'groups' if r['regal_group'] else 'weight ' + format(r['rare_target_weight'], 'g')}")
    else:
        lines = [f"Result: {len(r['rules'])} conditions", 'Match groups' if r['use_groups'] else f"Target weight: {r['target_weight']:g}"]
    if r['exalt']:
        lines.append(f"Exalt: weight ≥ {r['exalt_min']:g}, {w.exalt_affix.currentText().lower()}"
                     + (", toward fuller groups" if r.get('exalt_upgrade') and r.get('regal_group') else ""))
    if r['annul']:
        lines.append(f"Annul: weight ≥ {r['annul_min']:g}")
    w.recipe_summary.setText('   ·   '.join(lines))
    w.footer_recipe.setText(f'{w.preset.currentText()} · {w.title.text()}')
    if w.run_view.started is None:
        w.run_view.recipe_name.setText(w.footer_recipe.text())
        settings = w.state_data['settings']
        w.run_view.limits.setText(f"Currency limit {settings['currency_limit']:,}   ·   Maximum actions {settings['max_actions']:,}")


def open_picker(w):
    if w.running or w.rule_tabs.currentIndex() >= 5:
        return
    w.search.setFocus()
    w.mod_picker.exec()


def review_recipe(w):
    from .app import button, RuleTable
    dialog = QDialog(w)
    dialog.setWindowTitle('Review recipe')
    dialog.resize(900, 720)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(0, 0, 0, 20)
    content, cv = panel(margin=24)
    cv.setSpacing(0)
    cv.addWidget(text(f'{w.preset.currentText()} · {w.title.text()}', 'title'))
    cv.addSpacing(4)
    cv.addWidget(text(w.recipe_summary.text(), 'subtitle'))
    for i in range(5):
        if w.rule_tabs.isTabVisible(i) and w.rule_tabs.isTabEnabled(i):
            cv.addSpacing(24)
            cv.addWidget(text(w.stage_buttons[i].text(), 'section'))
            cv.addSpacing(8)
            table = style_rule_table(RuleTable())
            table.set_rules(w.rule_tabs.widget(i).rules())
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.setFixedHeight(max(110, min(300, 36 + table.rowCount() * 36)))
            cv.addWidget(table)
    cv.addStretch()
    layout.addWidget(scroll(content))
    footer = row(None, button('Close', dialog.accept))
    footer.setContentsMargins(24, 0, 24, 0)
    layout.addLayout(footer)
    dialog.exec()
