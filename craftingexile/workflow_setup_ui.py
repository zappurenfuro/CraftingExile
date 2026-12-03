"""Setup tab: where items go, the setup checklist, and the words the app uses."""
from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QFrame, QSizePolicy)

from . import theme
from .workflow_setup import GROUPS, GLOSSARY, BEFORE_RESUME, setup_steps, progress, flow_counts

BUTTONS = (
    ('Resume', 'Saves this page, waits 3 seconds, then crafts, stores and lists on its own until '
                        'a limit is reached or something needs you'),
    ('Pause', 'Stops at the next safe point. An unfinished item stays journalled and continues on Resume'),
    ('Check recovery', 'Use after a pause in the middle of moving an item. It reads the recorded cells and '
                       'says whether the item can continue. It moves nothing and spends no currency'),
    ('Restart', 'Checks the current item, then starts stock and price checks again. Settings and '
                         'limits are kept'),
    ('New session', 'Resets the craft and currency counts for a new session. Listings, sales and setup are kept'),
)


def label(text, name=None, wrap=False):
    widget = QLabel(text)
    if name: widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def panel():
    frame = QFrame(); frame.setObjectName('panel')
    return frame


class FlowStrip(QWidget):
    """Assigned stash roles to inventory and merchant, drawn as item slots."""
    NODES = (('bases', 'Bases', 'To craft'), ('inventory', 'Inventory', 'Crafting'),
             ('stored', 'Results', 'Finished items'), ('shop', 'Merchant', 'For sale'))
    ARROWS = ('craft', 'store', 'list')

    def __init__(self):
        super().__init__()
        self.counts = dict(bases=0, stored=0, listed=0, active=None)
        self.setMinimumHeight(112); self.setMaximumHeight(112)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip('Counts for Bases and Results come from the last stash scan. Listings come from the journal')

    def set_counts(self, counts):
        if counts != self.counts:
            self.counts = dict(counts); self.update()

    def _node_text(self, key):
        c = self.counts
        if key == 'bases': return c['bases'], f"{c['bases']} bases"
        if key == 'inventory': return (1, 'crafting now') if c['active'] == 'inventory' else (0, 'empty')
        if key == 'stored': return c['stored'], f"{c['stored']} stored"
        return c['listed'], f"{c['listed']} listed"

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        gap = 44; node = (width - gap * 3) / 4
        small = QFont(self.font()); small.setPixelSize(12)
        strong = QFont(self.font()); strong.setPixelSize(13); strong.setWeight(QFont.Weight.DemiBold)
        mono = QFont(theme.MONO_FONT); mono.setPixelSize(12)
        hair = QColor(theme.TEXT); hair.setAlphaF(.08)
        for index, (key, place, role) in enumerate(self.NODES):
            x = index * (node + gap)
            rect = QRectF(x + .5, .5, node - 1, height - 1)
            active = key in ('inventory', 'shop') and self.counts['active'] == key
            p.setPen(QPen(QColor(theme.ACCENT) if active else hair, 1)); p.setBrush(QColor(theme.PANEL))
            p.drawRoundedRect(rect, 10, 10)
            p.setFont(small); p.setPen(QColor(theme.TEXT_3))
            p.drawText(QRectF(x + 14, 12, node - 28, 16), Qt.AlignmentFlag.AlignLeft, place)
            p.setFont(strong); p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x + 14, 30, node - 28, 18), Qt.AlignmentFlag.AlignLeft, role)
            filled, caption = self._node_text(key)
            # Stash slots: one inventory cell, or a 6 x 2 strip of tab cells.
            slots = 1 if key == 'inventory' else 12
            size, step = 12, 15
            for slot in range(slots):
                sx = x + 14 + (slot % 6) * step; sy = 60 + (slot // 6) * step
                cell = QRectF(sx, sy, size, size)
                full = slot < filled
                p.setPen(QPen(hair, 1))
                p.setBrush(QColor(theme.ACCENT if full and active else '#3a3a3e' if full else theme.FIELD))
                p.drawRoundedRect(cell, 2, 2)
            p.setFont(mono); p.setPen(QColor(theme.TEXT_2))
            p.drawText(QRectF(x + 14, height - 26, node - 28, 16),
                       Qt.AlignmentFlag.AlignRight if slots > 1 else Qt.AlignmentFlag.AlignLeft, caption
                       if slots > 1 else '')
            if slots == 1:
                p.drawText(QRectF(x + 34, 58, node - 48, 16), Qt.AlignmentFlag.AlignLeft, caption)
            if index < 3:
                ax = x + node + 8; bx = x + node + gap - 8; y = height / 2
                p.setPen(QPen(QColor(theme.TEXT_3), 1.5))
                p.drawLine(QPointF(ax, y), QPointF(bx, y))
                head = QPainterPath(); head.moveTo(bx - 5, y - 4); head.lineTo(bx, y); head.lineTo(bx - 5, y + 4)
                p.setBrush(Qt.BrushStyle.NoBrush); p.drawPath(head)
                p.setFont(small); p.setPen(QColor(theme.TEXT_3))
                p.drawText(QRectF(x + node, y - 24, gap, 16), Qt.AlignmentFlag.AlignHCenter, self.ARROWS[index])
        p.end()


class StepRow(QWidget):
    def __init__(self, opener):
        super().__init__()
        grid = QGridLayout(self); grid.setContentsMargins(16, 12, 16, 12)
        grid.setHorizontalSpacing(12); grid.setVerticalSpacing(4)
        self.marker = QLabel(); self.marker.setFixedSize(10, 10)
        self.number = label('', 'meta'); self.number.setFixedWidth(20)
        self.title = label('', 'section')
        self.how = label('', 'subtitle', True)
        self.detail = label('', 'muted', True)
        self.open = QPushButton('Open'); self.open.setFixedWidth(84)
        self.open.clicked.connect(lambda: opener(self.target))
        grid.addWidget(self.marker, 0, 0, Qt.AlignmentFlag.AlignCenter); grid.addWidget(self.number, 0, 1); grid.addWidget(self.title, 0, 2)
        grid.addWidget(self.how, 1, 2); grid.addWidget(self.detail, 2, 2)
        grid.addWidget(self.open, 0, 3, 3, 1, Qt.AlignmentFlag.AlignVCenter)
        grid.setColumnStretch(2, 1)
        self.target = None

    def show_step(self, step, current, can_open):
        self.target = step['target']
        # Signature pips: filled when done, a brass ring for the next step, a quiet ring otherwise.
        if step['done']: style = f'background:{theme.POSITIVE}; border:0;'
        elif current: style = f'background:transparent; border:1.5px solid {theme.ACCENT};'
        else: style = f'background:transparent; border:1.5px solid {theme.TEXT_3};'
        self.marker.setStyleSheet(style + 'border-radius:5px;')
        self.marker.setToolTip('Done' if step['done'] else 'Next step' if current else 'To do')
        self.number.setText(str(step['number']))
        self.title.setText(step['title']); self.how.setText(step['how']); self.detail.setText(step['detail'])
        self.open.setObjectName('primary' if current else '')
        self.open.style().unpolish(self.open); self.open.style().polish(self.open)
        self.open.setEnabled(can_open or step['target'][0] == 'workflow')
        self.open.setToolTip('' if self.open.isEnabled() else 'Pause the workflow first')


class SetupPage(QWidget):
    open_target = Signal(object)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 16, 12, 16); layout.setSpacing(12)
        top = QHBoxLayout(); top.setSpacing(12)
        self.summary = label('', 'heading')
        top.addWidget(self.summary); top.addStretch()
        layout.addLayout(top)
        self.next_line = label('', 'subtitle', True); layout.addWidget(self.next_line)
        layout.addSpacing(4)
        layout.addWidget(label('Where items go', 'section'))
        self.flow = FlowStrip(); layout.addWidget(self.flow)
        layout.addWidget(label('The workflow takes one base from Bases into your inventory, crafts it until it '
                               'matches a product, stores it in Results, then lists it in Merchant when a '
                               'Listed target needs more', 'muted', True))
        self.rows = {}
        for key, title in GROUPS:
            layout.addSpacing(8)
            layout.addWidget(label(title, 'section'))
            card = panel(); column = QVBoxLayout(card); column.setContentsMargins(0, 0, 0, 0); column.setSpacing(0)
            self.rows[key] = (card, column, [])
            layout.addWidget(card)
        layout.addSpacing(8)
        layout.addWidget(label('Before every Resume', 'section'))
        layout.addWidget(self._list_card([(str(i), text) for i, text in enumerate(BEFORE_RESUME, 1)], mono_terms=True))
        layout.addSpacing(8)
        layout.addWidget(label('What the buttons do', 'section'))
        layout.addWidget(self._list_card(BUTTONS))
        layout.addSpacing(8)
        layout.addWidget(label('Words used here', 'section'))
        layout.addWidget(self._list_card(GLOSSARY))
        layout.addStretch()
        self.steps = []

    def _list_card(self, entries, mono_terms=False):
        card = panel(); grid = QGridLayout(card)
        grid.setContentsMargins(16, 12, 16, 12); grid.setHorizontalSpacing(16); grid.setVerticalSpacing(8)
        for row, (term, text) in enumerate(entries):
            name = label(term, 'meta' if mono_terms else 'fieldLabel')
            name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            if not mono_terms: name.setMinimumWidth(128)
            grid.addWidget(name, row, 0); grid.addWidget(label(text, wrap=True), row, 1)
        grid.setColumnStretch(1, 1)
        return card

    def refresh(self, state, currencies, can_open):
        steps = setup_steps(state, currencies)
        done, total, following = progress(steps)
        self.steps = steps
        self.summary.setText(f'{done} of {total} setup steps done' if following else 'Setup complete')
        self.next_line.setText(
            f"Next: step {following['number']}, {following['title']}. {following['how']}" if following else
            'Everything Cluster Workflow needs is in place. Tick the cursor box, then choose Resume')
        for key, _ in GROUPS:
            card, column, rows = self.rows[key]
            group = [s for s in steps if s['group'] == key]
            while len(rows) < len(group):
                if rows:
                    rule = QFrame(); rule.setObjectName('cardRule'); column.addWidget(rule)
                row = StepRow(self.open_target.emit); column.addWidget(row); rows.append(row)
            for row, step in zip(rows, group):
                row.show_step(step, following is step, can_open)
        self.flow.set_counts(flow_counts(state))
        return done, total, following
