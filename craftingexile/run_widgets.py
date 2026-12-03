"""Presentation-only widgets and painters shared by the workspaces and compact view."""
from html import escape

from PySide6.QtCore import Qt, Signal, QSize, QEvent, QRectF, QRect, QPoint, QObject
from PySide6.QtGui import QTextLayout, QTextOption, QColor, QPainter, QPen, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLayout, QLabel, QToolButton, QSizePolicy,
    QPushButton, QStyle, QStyleOptionButton, QStyledItemDelegate, QFrame,
    QComboBox, QAbstractSpinBox, QCheckBox, QTabBar,
)

from .craftlog import CURRENCY_LABELS, currency_label
from . import theme
from .icons import icon

STATE_ROLE = Qt.ItemDataRole.UserRole + 1


def mono(size=12):
    font = QFont(theme.MONO_FONT)
    font.setPixelSize(size)
    return font


def apply_tone(widget, tone):
    widget.setProperty('tone', tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class FlowLayout(QLayout):
    """Height-for-width wrapping layout for pills, chips, and compact action rows."""
    def __init__(self, parent=None, margin=0, hspacing=6, vspacing=6):
        super().__init__(parent)
        self._items = []
        self._hspacing = hspacing
        self._vspacing = vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize(0, 0)
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return QSize(min(size.width(), 120), size.height())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = eff.x()
        y = eff.y()
        line_h = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._hspacing
            if next_x - self._hspacing > eff.right() + 1 and line_h > 0:
                x = eff.x()
                y = y + line_h + self._vspacing
                next_x = x + hint.width() + self._hspacing
                line_h = 0
            if not test_only:
                avail_w = min(hint.width(), max(1, eff.right() - x + 1))
                item.setGeometry(QRect(QPoint(x, y), QSize(avail_w, hint.height())))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class UXInteractionFilter(QObject):
    """Prevents accidental wheel mutations on unfocused combos/spins."""
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and isinstance(obj, (QComboBox, QAbstractSpinBox)):
            if not obj.hasFocus():
                event.ignore()
                return True
        return super().eventFilter(obj, event)


def apply_ux_polish(root_widget):
    """Install wheel guard on combos/spins and pointing-hand cursor on clickable controls."""
    guard = getattr(root_widget, '_ce_wheel_guard', None)
    if guard is None:
        guard = UXInteractionFilter(root_widget)
        root_widget._ce_wheel_guard = guard
    for widget in root_widget.findChildren(QWidget):
        if isinstance(widget, (QComboBox, QAbstractSpinBox)) and not widget.property('_ce_wheel_guarded'):
            widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            widget.installEventFilter(guard)
            widget.setProperty('_ce_wheel_guarded', True)
        if isinstance(widget, (QPushButton, QToolButton, QCheckBox, QComboBox, QTabBar)):
            widget.setCursor(Qt.CursorShape.PointingHandCursor)


class CompactLabel(QLabel):
    """Fixed line budget, with the complete text available on hover."""
    def __init__(self, value='', lines=1, role=None):
        super().__init__()
        self.lines = lines
        self.min_readable = 0
        self.full_text = str(value)
        if role:
            self.setObjectName(role)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(0)
        self.refresh_height()
        self.setText(value)

    def sizeHint(self):
        return QSize(0, self.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def refresh_height(self):
        self.setFixedHeight(self.fontMetrics().lineSpacing() * self.lines + 2)

    def setText(self, value):
        self.full_text = str(value)
        self.setToolTip(self.full_text)
        self.setAccessibleName(self.full_text)
        self.refresh_text()

    def text(self):
        return self.full_text

    def refresh_text(self):
        value = ' '.join(self.full_text.split())
        width = max(1, self.contentsRect().width())
        if width < getattr(self, 'min_readable', 0):
            # Too narrow to read; the full text stays in the tooltip.
            super().setText('')
            return
        layout = QTextLayout(value, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        lines = []
        for index in range(self.lines):
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start = line.textStart()
            if index == self.lines - 1:
                lines.append(self.fontMetrics().elidedText(value[start:], Qt.TextElideMode.ElideRight, width))
            else:
                lines.append(value[start:start + line.textLength()].rstrip())
        layout.endLayout()
        super().setText('\n'.join(lines))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.refresh_text()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange) and hasattr(self, 'lines'):
            self.refresh_height()
            self.refresh_text()


def status_dot():
    dot = QLabel()
    dot.setObjectName('dot')
    dot.setFixedSize(8, 8)
    return dot


class KeyButton(QPushButton):
    """A run button whose hotkey sits in a small keycap: 'Start · F6' paints as Start [F6]."""
    def _colors(self):
        spec = theme.get_theme()
        name = self.objectName()
        if name == 'primary':
            return spec.on_accent, spec.pri_dis_fg
        if name == 'stop':
            return spec.negative_text, spec.disabled
        return spec.text, spec.disabled

    def parts(self):
        label, _, key = super().text().partition(' · ')
        return label, key

    def sizeHint(self):
        label, key = self.parts()
        width = self.fontMetrics().horizontalAdvance(label) + 32
        if key:
            width += 8 + QFontMetrics(mono(11)).horizontalAdvance(key) + 10
        return QSize(width, 36)

    def minimumSizeHint(self):
        return QSize(0, 36)

    def setText(self, value):
        super().setText(value)
        if self.sizePolicy().horizontalPolicy() != QSizePolicy.Policy.Ignored:
            self.setMinimumWidth(self.sizeHint().width())

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ''
        painter = QPainter(self)
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        label, key = self.parts()
        enabled, disabled = self._colors()
        color = QColor(enabled if self.isEnabled() else disabled)
        font = QFont(self.font())
        if self.objectName() == 'primary':
            font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        key_font = mono(11)
        key_width = QFontMetrics(key_font).horizontalAdvance(key) + 10 if key else 0
        gap = 8 if key else 0
        available = self.width() - 24 - key_width - gap
        label = metrics.elidedText(label, Qt.TextElideMode.ElideRight, max(0, available))
        total = metrics.horizontalAdvance(label) + gap + key_width
        x = (self.width() - total) / 2
        painter.setFont(font)
        painter.setPen(color)
        painter.drawText(QRectF(x, 0, metrics.horizontalAdvance(label) + 1, self.height()), Qt.AlignmentFlag.AlignVCenter, label)
        if key:
            box = QRectF(x + metrics.horizontalAdvance(label) + gap, (self.height() - 18) / 2, key_width, 18)
            cap = QColor(color)
            cap.setAlphaF(0.35)
            painter.setPen(QPen(cap, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            cap.setAlphaF(0.85)
            painter.setPen(cap)
            painter.setFont(key_font)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, key)


class MenuButton(QPushButton):
    """A push button with a menu, drawn like its siblings plus a small chevron.

    Qt drops left padding on menu buttons, which pulls the label off the column."""
    def __init__(self, text_value):
        super().__init__(text_value)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width() + 20, hint.height())

    def paintEvent(self, event):
        from PySide6.QtWidgets import QStylePainter
        from .icons import pixmap
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.features &= ~QStyleOptionButton.ButtonFeature.HasMenu
        painter = QStylePainter(self)
        if self.objectName() == 'nav':
            painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        else:
            # Centered labels shift left to leave room for the chevron.
            painter.drawControl(QStyle.ControlElement.CE_PushButtonBevel, option)
            option.rect = option.rect.adjusted(0, 0, -16, 0)
            painter.drawControl(QStyle.ControlElement.CE_PushButtonLabel, option)
        color = theme.TEXT_3 if self.isEnabled() else theme.DISABLED
        chevron = pixmap('chevron-down', color, 12)
        painter.drawPixmap(self.width() - 12 - 12, (self.height() - 12) // 2, chevron)


class AffixPips(QWidget):
    """Signature detail: occupied prefix and suffix slots of the current item."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.counts = None
        self.setFixedHeight(16)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedWidth(0)

    def set_item(self, item):
        if item is None:
            self.counts = None
        else:
            self.counts = (item.prefix_count, max(item.max_prefixes, item.prefix_count),
                           item.suffix_count, max(item.max_suffixes, item.suffix_count))
            self.setToolTip(f'{item.prefix_count} of {item.max_prefixes} prefixes, {item.suffix_count} of {item.max_suffixes} suffixes')
        self.setFixedWidth(self.width_for(self.counts))
        self.update()

    @staticmethod
    def width_for(counts):
        if counts is None:
            return 0
        return 2 * (12 + 2) + (counts[1] + counts[3]) * 12 + 16

    def paintEvent(self, event):
        if self.counts is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(mono(11))
        x = 0.0
        for letter, filled, total in (('P', self.counts[0], self.counts[1]), ('S', self.counts[2], self.counts[3])):
            painter.setPen(QColor('#9ea6b6'))
            painter.drawText(QRectF(x, 0, 12, 16), Qt.AlignmentFlag.AlignCenter, letter)
            x += 14
            for index in range(total):
                circle = QRectF(x + 2, 4, 8, 8)
                if index < filled:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor('#eef0f6'))
                else:
                    painter.setPen(QPen(QColor('#9ea6b6'), 1))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(circle.adjusted(0.5, 0.5, -0.5, -0.5))
                x += 12
            x += 16


def rule_line(name='rule'):
    line = QFrame()
    line.setObjectName(name)
    line.setFixedHeight(1)
    return line


class ItemCard(QFrame):
    """The run's moment: the copied item drawn like its in-game tooltip."""
    def __init__(self):
        super().__init__()
        self.setObjectName('itemCard')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(4)
        self.name = QLabel('No item copied yet')
        self.name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name.setWordWrap(True)
        self.base = QLabel('The current item appears here after the run copies it')
        self.base.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.base.setWordWrap(True)
        self.base.setObjectName('muted')
        layout.addWidget(self.name)
        layout.addWidget(self.base)
        layout.addSpacing(8)
        layout.addWidget(rule_line('cardRule'))
        layout.addSpacing(8)
        self.mods = QLabel()
        self.mods.setTextFormat(Qt.TextFormat.RichText)
        self.mods.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.mods.setWordWrap(True)
        layout.addWidget(self.mods)
        layout.addSpacing(8)
        self.lower_rule = rule_line('cardRule')
        layout.addWidget(self.lower_rule)
        layout.addSpacing(8)
        pips_row = QHBoxLayout()
        pips_row.addStretch()
        self.pips = AffixPips()
        pips_row.addWidget(self.pips)
        pips_row.addStretch()
        layout.addLayout(pips_row)
        layout.addStretch()
        self.clear()

    def set_rarity(self, rarity):
        color = theme.RARITY.get(rarity, '#eef0f6')
        self.setProperty('rarity', rarity)
        self.style().unpolish(self)
        self.style().polish(self)
        for child in self.findChildren(QFrame):
            child.style().unpolish(child)
            child.style().polish(child)
        self.name.setStyleSheet(f"color:{color}; font-family:'{theme.HEADING_FONT}', 'Georgia'; font-size:16px; font-weight:600;")

    def clear(self, title='No item copied yet', note='The current item appears here after the run copies it'):
        self.set_rarity('')
        self.name.setStyleSheet(f"color:#d0d5e0; font-family:'{theme.HEADING_FONT}', 'Georgia'; font-size:16px; font-weight:600;")
        self.name.setText(title)
        self.base.setText(note)
        self.base.setStyleSheet('color:#9ea6b6;')
        self.mods.setText('')
        self.mods.hide()
        self.lower_rule.hide()
        self.pips.set_item(None)

    def set_item(self, item):
        self.set_rarity(item.rarity)
        color = theme.RARITY.get(item.rarity, '#eef0f6')
        self.name.setText(item.name)
        if item.base and item.base != item.name:
            self.base.setText(item.base)
            self.base.setStyleSheet(f'color:{color}; font-size:12.5px;')
        else:
            self.base.setText(item.rarity)
            self.base.setStyleSheet('color:#9ea6b6;')
        rows = []
        for mod in [m for m in item.mods if not m.enchant and not m.implicit]:
            tag = (mod.affix or '') + (f' T{mod.tier}' if mod.tier else '')
            tag_html = f'&nbsp;&nbsp;<span style="color:#8a93a5; font-family:{theme.MONO_FONT}; font-size:11px;">{escape(tag).replace(" ", "&nbsp;")}</span>' if tag else ''
            rows.append(f'<span style="color:{theme.MOD_BLUE};">{escape(mod.text)}</span>{tag_html}')
        self.mods.setText('<div style="line-height:150%;">' + '<br>'.join(rows) + '</div>' if rows else
                          '<span style="color:#8a93a5;">No explicit modifiers</span>')
        self.mods.show()
        self.lower_rule.show()
        self.pips.set_item(item)


class RuleDelegate(QStyledItemDelegate):
    """Numbers in mono, affix letters as small tags. Editing is unchanged."""
    TAGS = {'P': 'Prefix', 'S': 'Suffix', 'I': 'Implicit'}

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() > 0:
            option.font = mono(12)

    def paint(self, painter, option, index):
        value = str(index.data() or '').strip().upper()
        if index.column() != 4 or value not in self.TAGS:
            return super().paint(painter, option, index)
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        paint_tag(painter, option.rect, value)


def paint_tag(painter, rect, value, x=None):
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = mono(11)
    painter.setFont(font)
    width = QFontMetrics(font).horizontalAdvance(value) + 10
    left = rect.left() + 8 if x is None else x
    box = QRectF(left, rect.center().y() - 9 + 1, width, 18)
    edge = QColor(theme.TEXT); edge.setAlphaF(0.24)
    fill = QColor(theme.TEXT); fill.setAlphaF(0.06)
    painter.setPen(QPen(edge, 1))
    painter.setBrush(fill)
    painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
    painter.setPen(QColor(theme.TEXT_2))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, value)
    painter.restore()
    return width


class MonoDelegate(QStyledItemDelegate):
    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = set(columns)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() in self.columns:
            option.font = mono(12)


class ModResultDelegate(QStyledItemDelegate):
    """Modifier search results: the modifier text with its affix as a tag on the right."""
    def paint(self, painter, option, index):
        data = index.data(Qt.ItemDataRole.UserRole) or {}
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        affix = data.get('affix') or 'Any'
        tag_width = QFontMetrics(mono(11)).horizontalAdvance(affix) + 10
        text_rect = option.rect.adjusted(10, 0, -(tag_width + 20), 0)
        painter.save()
        painter.setPen(QColor(theme.TEXT if option.state & QStyle.StateFlag.State_Enabled else theme.DISABLED))
        painter.setFont(option.font)
        text = option.fontMetrics.elidedText(data.get('text', index.data() or ''), Qt.TextElideMode.ElideRight, text_rect.width())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
        painter.restore()
        paint_tag(painter, option.rect, affix, option.rect.right() - tag_width - 10)

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 32)


def _slot_colors():
    pos = QColor(theme.POSITIVE); pos_f = QColor(pos); pos_f.setAlpha(36); pos_e = QColor(pos); pos_e.setAlpha(120)
    acc = QColor(theme.ACCENT); acc_f = QColor(acc); acc_f.setAlpha(32)
    neg = QColor(theme.NEGATIVE); neg_f = QColor(neg); neg_f.setAlpha(36); neg_e = QColor(neg); neg_e.setAlpha(130)
    w_edge = QColor(theme.TEXT); w_edge.setAlpha(34)
    return {
        'Complete': (pos_f, pos_e, QColor(theme.POSITIVE)),
        'Current': (acc_f, acc, acc),
        'Stopped': (neg_f, neg_e, QColor(theme.NEGATIVE_TEXT)),
        'Waiting': (QColor(theme.PANEL), w_edge, QColor(theme.TEXT_3)),
    }


class SlotDelegate(QStyledItemDelegate):
    """Chain cells drawn as stash slots: waiting, current, complete or stopped."""
    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(option.rect).adjusted(3, 3, -3, -3)
        text = index.data()
        if text is None:
            e = QColor(theme.TEXT); e.setAlpha(20)
            painter.setPen(QPen(e, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            painter.restore()
            return
        colors = _slot_colors()
        fill, edge, ink = colors.get(index.data(STATE_ROLE) or 'Waiting', colors['Waiting'])
        painter.setPen(QPen(edge, 1))
        painter.setBrush(fill)
        painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.setPen(ink)
        painter.setFont(mono(12))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, str(text))
        painter.restore()


class ChainCellDelegate(QStyledItemDelegate):
    """Chain setup cells: a filled slot is an item to craft, an empty one is skipped. Click toggles."""
    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(option.rect).adjusted(3, 3, -3, -3)
        checked = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked or index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        if checked:
            e = QColor(theme.TEXT); e.setAlpha(45)
            painter.setPen(QPen(e, 1))
            painter.setBrush(QColor(theme.RAISED))
            ink = QColor(theme.TEXT if enabled else theme.DISABLED)
        else:
            e = QColor(theme.TEXT); e.setAlpha(48)
            pen = QPen(e, 1)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            ink = QColor(theme.DISABLED)
        painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        if option.state & QStyle.StateFlag.State_MouseOver and enabled:
            hov = QColor(theme.ACCENT); hov.setAlpha(150)
            painter.setPen(QPen(hov, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        painter.setPen(ink)
        painter.setFont(mono(12))
        if index.data() is not None:
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, str(index.data()))
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if index.flags() & Qt.ItemFlag.ItemIsUserCheckable and index.flags() & Qt.ItemFlag.ItemIsEnabled:
                state = index.data(Qt.ItemDataRole.CheckStateRole)
                checked = state in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
                model.setData(index, Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
                return True
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            return True
        return super().editorEvent(event, model, option, index)


class MiniItemCard(QWidget):
    """Compact view moment: the current item as a small in-game tooltip.

    Painted at a fixed height, so a new roll never resizes the compact window.
    Up to four modifier lines show, each on one line; the full text is in the
    tooltip. The affix slot pips sit in the bottom-right corner.
    """
    LINES = 4
    PAD = 12
    NAME_H = 20
    LINE_H = 18
    PIPS_H = 16

    def __init__(self, parent=None):
        super().__init__(parent)
        self.item = None
        self.title = 'No item copied yet'
        self.note = 'The current item appears here during a run'
        self.setFixedHeight(self.PAD * 2 + self.NAME_H + 6 + self.LINES * self.LINE_H + 4 + self.PIPS_H)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def sizeHint(self):
        return QSize(0, self.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def set_item(self, item):
        """Same entry point as AffixPips: None returns to the empty state."""
        self.item = item
        if item is None:
            self.title, self.note = 'Waiting for the first item copy', 'The run copies the item before each currency use'
            self.setToolTip('')
        else:
            mods = [m for m in item.mods if not m.enchant and not m.implicit]
            self.setToolTip('\n'.join([item.name] + [m.text for m in mods]))
        self.update()

    @staticmethod
    def _tag(mod):
        return ((mod.affix or '') + (f' T{mod.tier}' if mod.tier else '')).strip()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        rarity = getattr(self.item, 'rarity', '')
        edge = QColor(theme.RARITY.get(rarity, '#d4d6dc'))
        edge.setAlphaF(0.42 if self.item is not None else 0.22)
        painter.setPen(QPen(edge, 1))
        painter.setBrush(QColor('#12151d'))
        painter.drawRoundedRect(rect, 10, 10)
        left, right = self.PAD + 4, self.width() - self.PAD - 4
        width = right - left
        y = self.PAD
        name_font = QFont(theme.HEADING_FONT)
        name_font.setPixelSize(14)
        name_font.setWeight(QFont.Weight.DemiBold)
        body_font = QFont(self.font())
        body_font.setPixelSize(12)
        if self.item is None:
            painter.setFont(name_font)
            painter.setPen(QColor('#e2e6ef'))
            painter.drawText(QRectF(left, y, width, self.NAME_H), Qt.AlignmentFlag.AlignVCenter, self.title)
            painter.setFont(body_font)
            painter.setPen(QColor('#9ea6b6'))
            painter.drawText(QRectF(left, y + self.NAME_H + 6, width, self.LINE_H), Qt.AlignmentFlag.AlignVCenter,
                             QFontMetrics(body_font).elidedText(self.note, Qt.TextElideMode.ElideRight, int(width)))
            return
        item = self.item
        painter.setFont(name_font)
        painter.setPen(QColor(theme.RARITY.get(rarity, '#eef0f6')))
        name = item.name if item.base == item.name or not item.base else f'{item.name}'
        painter.drawText(QRectF(left, y, width, self.NAME_H), Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(name_font).elidedText(name, Qt.TextElideMode.ElideRight, int(width)))
        y += self.NAME_H + 6
        mods = [m for m in item.mods if not m.enchant and not m.implicit]
        shown = mods if len(mods) <= self.LINES else mods[:self.LINES - 1]
        tag_font = mono(11)
        tag_metrics = QFontMetrics(tag_font)
        body_metrics = QFontMetrics(body_font)
        if not mods:
            painter.setFont(body_font)
            painter.setPen(QColor('#9ea6b6'))
            painter.drawText(QRectF(left, y, width, self.LINE_H), Qt.AlignmentFlag.AlignVCenter, 'No explicit modifiers')
        for mod in shown:
            tag = self._tag(mod)
            tag_width = tag_metrics.horizontalAdvance(tag) + 8 if tag else 0
            painter.setFont(body_font)
            painter.setPen(QColor(theme.MOD_BLUE))
            text_value = body_metrics.elidedText(mod.text, Qt.TextElideMode.ElideRight, int(width - tag_width))
            painter.drawText(QRectF(left, y, width - tag_width, self.LINE_H), Qt.AlignmentFlag.AlignVCenter, text_value)
            if tag:
                painter.setFont(tag_font)
                painter.setPen(QColor('#8e97a8'))
                painter.drawText(QRectF(right - tag_width + 8, y, tag_width - 8, self.LINE_H),
                                 Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, tag)
            y += self.LINE_H
        if len(mods) > len(shown):
            painter.setFont(body_font)
            painter.setPen(QColor('#9ea6b6'))
            painter.drawText(QRectF(left, y, width, self.LINE_H), Qt.AlignmentFlag.AlignVCenter,
                             f'+{len(mods) - len(shown)} more, hover for all')
        # Signature: affix slot pips, bottom-right.
        counts = (item.prefix_count, max(item.max_prefixes, item.prefix_count),
                  item.suffix_count, max(item.max_suffixes, item.suffix_count))
        pips_width = AffixPips.width_for(counts) - 16
        x = right - pips_width
        py = self.height() - self.PAD - self.PIPS_H
        painter.setFont(mono(11))
        for letter, filled, total in (('P', counts[0], counts[1]), ('S', counts[2], counts[3])):
            painter.setPen(QColor('#9ea6b6'))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawText(QRectF(x, py, 12, 16), Qt.AlignmentFlag.AlignCenter, letter)
            x += 14
            for index in range(total):
                circle = QRectF(x + 2, py + 4, 8, 8)
                if index < filled:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor('#eef0f6'))
                else:
                    painter.setPen(QPen(QColor('#9ea6b6'), 1))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(circle.adjusted(0.5, 0.5, -0.5, -0.5))
                x += 12
            x += 16
        # Rarity, bottom-left, quiet.
        painter.setFont(body_font)
        painter.setPen(QColor('#9ea6b6'))
        base = item.base if item.base and item.base != item.name else item.rarity
        painter.drawText(QRectF(left, py, x - left - pips_width - 24, 16), Qt.AlignmentFlag.AlignVCenter,
                         body_metrics.elidedText(base, Qt.TextElideMode.ElideRight, int(max(0, right - pips_width - 16 - left))))


class CurrencyUsage(QWidget):
    """Currency spent this run: one large figure, the top currencies, and a list."""
    expanded_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.counts = {}
        self.total = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        self.toggle = QToolButton()
        self.toggle.setObjectName('disclosure')
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setCheckable(True)
        self.toggle.setIcon(icon('chevron-right'))
        self.toggle.setText("Currency used")
        self.toggle.setAccessibleName("Currency used; expand per-currency counts")
        self.toggle.setToolTip("Expand counts for this run. Counts record currency click attempts; an interrupted final click may be unconfirmed.")
        head.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self.top = CompactLabel('Nothing used yet', role='muted')
        head.addWidget(self.top, 1, Qt.AlignmentFlag.AlignVCenter)
        self.figure = QLabel('0')
        self.figure.setObjectName('figure')
        self.figure.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.figure, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)
        self.details = QWidget()
        self.details.setObjectName("usageDetails")
        grid = QGridLayout(self.details)
        grid.setContentsMargins(20, 4, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        self.values = {}
        self.names = {}
        for index, (key, name) in enumerate(CURRENCY_LABELS.items()):
            row, column = divmod(index, 2)
            label = QLabel(name)
            label.setObjectName('currencyName')
            value = QLabel("0")
            value.setObjectName("currencyNumber")
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(label, row, column * 3)
            grid.addWidget(value, row, column * 3 + 1)
            self.values[key] = value
            self.names[key] = label
        grid.setColumnMinimumWidth(2, 16)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(3, 1)
        note = QLabel("This run only, resets when the next run starts")
        note.setObjectName("muted")
        grid.addWidget(note, 6, 0, 1, 5)
        grid.setRowMinimumHeight(6, 24)
        layout.addWidget(self.details)
        self.details.hide()
        self.toggle.toggled.connect(self.set_expanded)
        self.update_counts({})

    def set_expanded(self, expanded):
        self.details.setVisible(expanded)
        self.layout().invalidate()
        self.layout().activate()
        self.updateGeometry()
        self.toggle.setIcon(icon('chevron-down' if expanded else 'chevron-right'))
        self.expanded_changed.emit(expanded)

    def update_counts(self, counts, total=None):
        self.counts = dict(counts)
        self.total = sum(counts.values()) if total is None else total
        self.figure.setText(f"{self.total:,}")
        used = sorted(((n, k) for k, n in counts.items() if n), reverse=True)
        self.top.setText(' · '.join(f"{currency_label(k)} {n:,}" for n, k in used[:3]) or 'Nothing used yet')
        for key, label in self.values.items():
            value = counts.get(key, 0)
            label.setText(f"{value:,}")
            # Zero counts step back so the currencies in use stand out.
            if label.property('used') != bool(value):
                label.setProperty('used', bool(value))
                label.setStyleSheet(f'color:{theme.TEXT if value else theme.DISABLED};')
                self.names[key].setStyleSheet('' if value else f'color:{theme.DISABLED};')
        self.toggle.setAccessibleDescription("; ".join(f"{currency_label(key)} used {value}" for key, value in counts.items()) or "No currency used this run")
