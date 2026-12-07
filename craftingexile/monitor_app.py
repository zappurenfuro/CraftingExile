"""Standalone viewer. No workflow controls, input hooks or source-file writes.

Earnings lead the screen: what the workflow has sold, in Chaos and Divine,
how it grew, and what sells. Status, listings and activity sit around it.
Everything comes from the public status feed published by the Duo app.
"""
import json
import math
import sys
import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QVariantAnimation, QEasingCurve
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QLinearGradient, QFontMetrics
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFrame, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QScrollArea,
    QSizePolicy)

from .monitor_feed import default_feed, connection, open_shared_text
from .workflow_schedule import countdown

# Flat dark graphite workbench palette shared with Crafting Exile 1.5.
# Gold belongs to Chaos, silver to Divine, and green only to a live feed.
PAGE, DEEP, CARD, RAISED = '#131518', '#101214', '#1a1d21', '#21252b'
TEXT, TEXT2, MUTED = '#e6e8ec', '#9aa2ae', '#6d7582'
HAIR = '#262a31'
CHAOS, DIVINE = '#c8a258', '#b8c4d4'
LIVE, STALE = '#4ea879', '#d49a42'
UI = ['Plus Jakarta Sans', 'Segoe UI Variable Text', 'Segoe UI']
FIGURE = ['JetBrains Mono', 'Plus Jakarta Sans', 'Segoe UI']
MONO = ['JetBrains Mono', 'Cascadia Mono', 'Consolas']
UNIT = {'chaos': 'c', 'divine': 'div'}
INK = {'chaos': CHAOS, 'divine': DIVINE}

STYLE = f'''
QWidget {{ background: {PAGE}; color: {TEXT}; }}
QMainWindow, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {PAGE}; border: none; }}
QFrame#card {{ background: {CARD}; border: 1px solid {HAIR}; border-radius: 6px; }}
QFrame#card QLabel, QFrame#card QWidget#plain {{ background: transparent; border: none; }}
QFrame#rule {{ background: {HAIR}; border: none; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#secondary {{ color: {TEXT2}; }}
QLabel#heading {{ color: {TEXT}; }}
QLabel#dot {{ border-radius: 4px; }}
QTabWidget::pane {{ border: none; background: {CARD}; }}
QTabBar, QStackedWidget {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {MUTED}; padding: 8px 0; margin-right: 22px; border-bottom: 2px solid transparent; font-size: 13px; }}
QTabBar::tab:hover {{ color: {TEXT2}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {CHAOS}; font-weight: 600; }}
QTableWidget {{ background: transparent; border: none; gridline-color: transparent; color: {TEXT};
    selection-background-color: {RAISED}; selection-color: {TEXT}; outline: none; }}
QTableWidget::item {{ padding: 0 8px; border-bottom: 1px solid {HAIR}; }}
QTableWidget::item:hover {{ background: {RAISED}; }}
QHeaderView, QHeaderView::section {{ background: transparent; color: {MUTED}; border: none;
    border-bottom: 1px solid {HAIR}; padding: 0 8px; font-size: 12px; font-weight: 600; }}
QScrollBar:vertical {{ background: transparent; width: 7px; margin: 4px 0; }}
QScrollBar::handle:vertical {{ background: {RAISED}; border-radius: 3px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: #313742; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {HAIR}; padding: 4px 8px; }}
'''


def font(families, px, weight=400):
    f = QFont(); f.setFamilies(families); f.setPixelSize(px); f.setWeight(QFont.Weight(weight))
    f.setStyleStrategy(QFont.PreferAntialias)
    return f


def label(text='', name=None, size=None, families=None, weight=400, color=None):
    widget = QLabel(text); widget.setTextFormat(Qt.PlainText)
    if name: widget.setObjectName(name)
    if name == 'heading' and not size: size, weight = 15, 500
    widget.setFont(font(families or UI, size or 14, weight))
    if color: widget.setStyleSheet(f'color: {color}; background: transparent;')
    widget.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return widget


def card(margins=(24, 24, 24, 24), spacing=16, layout=QVBoxLayout):
    frame = QFrame(); frame.setObjectName('card')
    box = layout(frame); box.setContentsMargins(*margins); box.setSpacing(spacing)
    return frame, box


def local(value):
    try:
        return datetime.fromtimestamp(value) if isinstance(value, (int, float)) else datetime.fromisoformat(value).astimezone()
    except (ValueError, TypeError, OSError):
        return None


def local_time(value):
    dt = local(value)
    return dt.strftime('%H:%M:%S') if dt else '-'


def amount_of(price):
    """'70 chaos' -> (Decimal('70'), 'chaos'). Unknown text -> (None, None)."""
    try:
        value, currency = str(price).split()
        number = Decimal(value)
        return (number, currency) if number.is_finite() else (None, None)
    except (ValueError, InvalidOperation):
        return None, None


def figure(value):
    value = Decimal(value)
    if value == value.to_integral_value():
        return f'{int(value):,}'
    return f'{value:,.2f}'.rstrip('0').rstrip('.')


def money_html(value, currency, size, unit_size=None, color=TEXT, sign=''):
    """Tabular numeric figure with its currency unit in muted ink."""
    unit = UNIT.get(currency, currency)
    unit_size = unit_size or max(12, round(size * .40))
    return (f'<span style="font-family:JetBrains Mono,Cascadia Mono,Consolas; font-weight:600; font-size:{size}px; color:{color};">{sign}{figure(value)}</span>'
            f'<span style="font-family:JetBrains Mono,Cascadia Mono,Consolas; font-size:{unit_size}px; color:{INK.get(currency, MUTED)};">'
            f'&#8202;{unit}</span>')


def price_text(price):
    value, currency = amount_of(price)
    return f'{figure(value)} {UNIT.get(currency, currency)}' if value is not None else str(price)


def compact(value):
    value = float(value)
    for limit, suffix in ((1e6, 'm'), (1e3, 'k')):
        if abs(value) >= limit:
            text = f'{value / limit:.1f}'.rstrip('0').rstrip('.')
            return text + suffix
    return f'{value:,.0f}'


class Sales:
    """Earnings from every recorded sale (the feed's ledger, Workflow 1.0.38+),
    or from the latest 200 sales when an older workflow sends no ledger."""

    def __init__(self, flow, now):
        self.rows = []
        ledger = flow.get('sales_ledger')
        self.complete = isinstance(ledger, dict) and isinstance(ledger.get('rows'), list)
        if self.complete:
            names = ledger.get('products') or []
            for row in ledger['rows']:
                try:
                    when, product, amount, currency = row
                    value = Decimal(str(amount)); when = datetime.fromtimestamp(float(when)).astimezone()
                    name = names[int(product)]
                except (ValueError, TypeError, IndexError, InvalidOperation, OverflowError, OSError):
                    continue
                if not value.is_finite(): continue
                self.rows.append(dict(time=when, product=str(name), value=value, currency=str(currency)))
        else:
            for sale in flow.get('sales', []):
                value, currency = amount_of(sale.get('price'))
                when = local(sale.get('time'))
                if value is None or when is None:
                    continue
                self.rows.append(dict(time=when, product=sale.get('product', 'Item'), value=value, currency=currency))
        self.rows.sort(key=lambda r: r['time'])
        self.totals = {}
        for currency, text in flow.get('recorded_sales', {}).items():
            try: self.totals[currency] = Decimal(text)
            except InvalidOperation: pass
        for row in self.rows:  # A feed without totals still adds up.
            if not flow.get('recorded_sales'):
                self.totals[row['currency']] = self.totals.get(row['currency'], Decimal(0)) + row['value']
        self.count = max(int(flow.get('sold_count', 0) or 0), len(self.rows))
        midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).astimezone()
        hour_ago = datetime.fromtimestamp(now - 3600).astimezone()
        self.today = self.window(midnight, None)
        self.yesterday = self.window(midnight - timedelta(days=1), midnight)
        self.last_hour = self.window(hour_ago, None)

    def window(self, start, end):
        rows = [r for r in self.rows if r['time'] >= start and (end is None or r['time'] < end)]
        sums = {}
        for r in rows:
            sums[r['currency']] = sums.get(r['currency'], Decimal(0)) + r['value']
        return dict(count=len(rows), sums=sums)

    def series(self, currency):
        """Cumulative (time, total) for one currency, ending at its all-time total."""
        rows = [r for r in self.rows if r['currency'] == currency]
        total = self.totals.get(currency, sum((r['value'] for r in rows), Decimal(0)))
        running = total - sum((r['value'] for r in rows), Decimal(0))  # Sales older than the feed's window
        points = []
        for r in rows:
            running += r['value']
            points.append((r['time'].timestamp(), float(running)))
        return float(total - sum((r['value'] for r in rows), Decimal(0))), points

    def by_product(self):
        groups = {}
        for r in self.rows:
            key = (r['product'], r['currency'])
            entry = groups.setdefault(key, dict(product=r['product'], currency=r['currency'], value=Decimal(0), count=0))
            entry['value'] += r['value']; entry['count'] += 1
        return sorted(groups.values(), key=lambda e: (e['currency'] != 'chaos', -e['value']))


class EarningsChart(QWidget):
    """Cumulative earnings: Chaos rises above the time line, Divine mirrors below.

    Each half has its own scale, so the two currencies are never mixed.
    """

    def __init__(self):
        super().__init__(); self.setObjectName('plain')
        self.setMinimumHeight(300); self.setMouseTracking(True)
        self.sales = None; self.span = None; self.hover = None
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_sales(self, sales, now):
        self.sales = sales
        times = [r['time'].timestamp() for r in sales.rows]
        if times:
            start = min(times); end = max(now, times[-1])
            pad = max(600, (end - start) * .02)
            self.span = (start - pad, end)
        else:
            self.span = None
        self.update()

    def leaveEvent(self, event):
        self.hover = None; self.update()

    def mouseMoveEvent(self, event):
        self.hover = event.position().x(); self.update()

    def plot(self):
        return QRectF(56, 16, max(10, self.width() - 56 - 96), max(10, self.height() - 16 - 32))

    def x_of(self, t, r):
        start, end = self.span
        return r.left() + (t - start) / max(1, end - start) * r.width()

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = self.plot(); mid = r.center().y()
        if not self.sales or not self.span:
            p.setPen(QColor(MUTED)); p.setFont(font(UI, 14))
            p.drawText(self.rect(), Qt.AlignCenter, 'Earnings appear here as sales are recorded')
            return
        hair = QColor(239, 233, 222, 20)
        p.setFont(font(MONO, 11))
        # Time grid: day boundaries labelled with the weekday, six-hour marks between.
        start, end = self.span
        first = datetime.fromtimestamp(start).replace(minute=0, second=0, microsecond=0)
        days = (end - start) / 86400
        step = 6 if days <= 4 else 24 if days <= 16 else 72 if days <= 48 else 168
        tick = first + timedelta(hours=(-first.hour) % step)
        while tick.timestamp() <= end:
            x = self.x_of(tick.timestamp(), r)
            day = tick.hour == 0
            p.setPen(QPen(QColor(239, 233, 222, 34 if day else 14), 1))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            p.setPen(QColor(TEXT2 if day else MUTED))
            text = tick.strftime('%a %d') if day else tick.strftime('%H:%M')
            p.drawText(QRectF(x - 40, r.bottom() + 8, 80, 16), Qt.AlignHCenter | Qt.AlignTop, text)
            tick += timedelta(hours=step)
        halves = ((r.top() + 4, mid - 4, 'chaos', -1), (mid + 4, r.bottom() - 4, 'divine', 1))
        readout = []
        for top, bottom, currency, direction in halves:
            base, points = self.sales.series(currency)
            height = bottom - top
            peak = max([v for _, v in points] + [base, 1e-9])
            ink = QColor(INK[currency])
            def y_of(v):
                return (mid - 4) - v / peak * height if direction < 0 else (mid + 4) + v / peak * height
            # Scale: half and full mark of this currency, labelled at the left.
            for share in (.5, 1):
                y = y_of(peak * share)
                p.setPen(QPen(hair, 1, Qt.DashLine)); p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(0, y - 8, 48, 16), Qt.AlignRight | Qt.AlignVCenter, compact(peak * share))
            p.setPen(QColor(TEXT2)); p.setFont(font(UI, 12))
            name = 'Chaos' if currency == 'chaos' else 'Divine'
            p.drawText(QRectF(r.left() + 8, top if direction < 0 else bottom - 16, 120, 16),
                       Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setFont(font(MONO, 11))
            # Step line: each sale lifts the total at the moment it was detected.
            path = QPainterPath(QPointF(r.left(), y_of(base)))
            x_prev, y_prev = r.left(), y_of(base)
            for t, v in points:
                x = self.x_of(t, r); y = y_of(v)
                path.lineTo(x, y_prev); path.lineTo(x, y); x_prev, y_prev = x, y
            path.lineTo(r.right(), y_prev)
            area = QPainterPath(path); area.lineTo(r.right(), y_of(0)); area.lineTo(r.left(), y_of(0)); area.closeSubpath()
            fade = QLinearGradient(0, y_of(peak), 0, y_of(0))
            strong, clear = QColor(ink), QColor(ink)
            strong.setAlpha(56 if currency == 'chaos' else 40); clear.setAlpha(0)
            fade.setColorAt(0, strong); fade.setColorAt(1, clear)
            p.fillPath(area, fade)
            p.setBrush(Qt.NoBrush); p.setPen(QPen(ink, 2)); p.drawPath(path)
            # End value, set like everywhere else: figure plus currency.
            p.setBrush(ink); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(r.right(), y_prev), 3, 3)
            total = self.sales.totals.get(currency, Decimal(0))
            p.setFont(font(FIGURE, 15)); p.setPen(QColor(TEXT))
            p.drawText(QRectF(r.right() + 12, y_prev - 10, 84, 20), Qt.AlignLeft | Qt.AlignVCenter,
                       figure(total) + ' ' + UNIT[currency])
            p.setFont(font(MONO, 11))
            if self.hover is not None and r.left() <= self.hover <= r.right():
                t = self.span[0] + (self.hover - r.left()) / r.width() * (self.span[1] - self.span[0])
                value = base
                for when, v in points:
                    if when <= t: value = v
                readout.append((currency, value, y_of(value)))
        p.setPen(QPen(QColor(239, 233, 222, 40), 1)); p.drawLine(QPointF(r.left(), mid), QPointF(r.right(), mid))
        if readout:
            x = self.hover
            p.setPen(QPen(QColor(239, 233, 222, 60), 1)); p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            for currency, value, y in readout:
                p.setBrush(QColor(INK[currency])); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(x, y), 3.5, 3.5)
            t = self.span[0] + (x - r.left()) / r.width() * (self.span[1] - self.span[0])
            lines = [datetime.fromtimestamp(t).strftime('%a %d %b, %H:%M')] + \
                    [f'{figure(Decimal(str(round(v, 2))))} {UNIT[c]}' for c, v, _ in readout]
            box = QRectF(0, 0, 168, 20 + 18 * len(lines))
            box.moveTopLeft(QPointF(x + 12 if x + 180 < self.width() else x - 180, r.top()))
            p.setBrush(QColor(RAISED)); p.setPen(QPen(QColor(239, 233, 222, 26), 1)); p.drawRoundedRect(box, 8, 8)
            p.setFont(font(MONO, 12))
            for i, line in enumerate(lines):
                p.setPen(QColor(TEXT2 if i == 0 else INK[readout[i - 1][0]]))
                p.drawText(QRectF(box.left() + 12, box.top() + 10 + 18 * i, box.width() - 24, 18), Qt.AlignLeft | Qt.AlignVCenter, line)
        p.end()


class ProductList(QWidget):
    """Earnings per product, a ranked list with thin bars in each currency's ink."""
    ROW = 48

    def __init__(self):
        super().__init__(); self.setObjectName('plain'); self.entries = []

    def set_entries(self, entries):
        self.entries = entries
        self.setFixedHeight(max(self.ROW, self.ROW * len(entries)))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        if not self.entries:
            p.setPen(QColor(MUTED)); p.setFont(font(UI, 13))
            p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, 'No sales recorded yet')
            return
        peaks = {}
        for e in self.entries:
            peaks[e['currency']] = max(peaks.get(e['currency'], Decimal(0)), e['value'])
        w = self.width() - 16  # Room for the scrollbar
        for i, e in enumerate(self.entries):
            top = i * self.ROW
            value_text = figure(e['value']); unit = UNIT.get(e['currency'], e['currency'])
            p.setFont(font(FIGURE, 15)); fm = QFontMetrics(p.font())
            unit_font = font(MONO, 12); um = QFontMetrics(unit_font)
            unit_w = um.horizontalAdvance(unit) + 4
            value_w = fm.horizontalAdvance(value_text)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(w - unit_w - value_w, top + 4, value_w, 22), Qt.AlignRight | Qt.AlignVCenter, value_text)
            p.setFont(unit_font); p.setPen(QColor(INK.get(e['currency'], MUTED)))
            p.drawText(QRectF(w - unit_w + 4, top + 6, unit_w, 22), Qt.AlignLeft | Qt.AlignVCenter, unit)
            p.setFont(font(UI, 14)); p.setPen(QColor(TEXT))
            name_w = w - unit_w - value_w - 96
            name = QFontMetrics(p.font()).elidedText(e['product'], Qt.ElideRight, int(name_w))
            p.drawText(QRectF(0, top + 4, name_w, 22), Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setFont(font(MONO, 12)); p.setPen(QColor(MUTED))
            p.drawText(QRectF(name_w, top + 4, 80, 22), Qt.AlignRight | Qt.AlignVCenter, f'{e["count"]} sold')
            track = QRectF(0, top + 32, w, 3)
            p.setPen(Qt.NoPen); p.setBrush(QColor(RAISED)); p.drawRoundedRect(track, 1.5, 1.5)
            share = float(e['value'] / peaks[e['currency']]) if peaks[e['currency']] else 0
            bar = QRectF(0, top + 32, max(3, w * share), 3)
            p.setBrush(QColor(INK.get(e['currency'], MUTED))); p.drawRoundedRect(bar, 1.5, 1.5)
        p.end()


class ShopGrid(QWidget):
    """The first rows of Faustus shop tab 5; listed slots carry Chaos gold.
    The workflow fills the tab from the top, so three rows show the shop and
    leave the room to the listing list."""
    ROWS = 3

    def __init__(self):
        super().__init__(); self.setObjectName('plain'); self.cells = {}
        self.setFixedHeight(self.ROWS * 16 + (self.ROWS - 1) * 4); self.setMouseTracking(True)

    def set_listings(self, listings):
        self.cells = {}
        for row in listings:
            try: self.cells[(int(row['cell'][0]), int(row['cell'][1]))] = row
            except (KeyError, TypeError, ValueError, IndexError): pass
        self.update()

    def geometry_for(self):
        size = min(16, (self.width() - 11 * 4) / 12)
        return size, (self.width() - (12 * size + 11 * 4)) / 2

    def mouseMoveEvent(self, event):
        size, left = self.geometry_for(); pos = event.position()
        col = int((pos.x() - left) // (size + 4)) + 1; row = int(pos.y() // (size + 4)) + 1
        entry = self.cells.get((row, col))
        self.setToolTip(f"{entry['product']}\n{entry['price']} · R{row} C{col}" if entry else '')

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        size, left = self.geometry_for()
        gold = QColor(CHAOS); fill = QColor(CHAOS); fill.setAlpha(64)
        for row in range(1, self.ROWS + 1):
            for col in range(1, 13):
                cell = QRectF(left + (col - 1) * (size + 4), (row - 1) * (size + 4), size, size)
                if (row, col) in self.cells:
                    p.setBrush(fill); p.setPen(QPen(gold, 1))
                else:
                    p.setBrush(QColor(RAISED)); p.setPen(Qt.NoPen)
                p.drawRoundedRect(cell.adjusted(.5, .5, -.5, -.5), 3, 3)
        p.end()


class MonitorWindow(QMainWindow):
    def __init__(self, feed=None):
        super().__init__()
        self.feed = feed or default_feed(); self.payload = None; self.table_rows = {}
        self.shown_total = None
        self.setWindowTitle('Crafting Exile Monitor')
        self.resize(1440, 940); self.setMinimumSize(1280, 720)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame)
        self.setCentralWidget(scroll)
        body = QWidget(); scroll.setWidget(body)
        page = QVBoxLayout(body); page.setContentsMargins(32, 24, 32, 32); page.setSpacing(24)

        # Top bar: name on the left, the workflow's state on the right.
        top = QHBoxLayout(); top.setSpacing(12)
        top.addWidget(label('Crafting Exile', size=18, weight=600))
        top.addWidget(label('Monitor', 'muted', size=18))
        top.addStretch()
        self.dot = QLabel(); self.dot.setObjectName('dot'); self.dot.setFixedSize(8, 8)
        top.addWidget(self.dot)
        self.status = label('Waiting for first snapshot', size=14, weight=500)
        top.addWidget(self.status)
        self.reason = label('', 'secondary', size=14); self.reason.setMaximumWidth(520)
        top.addWidget(self.reason)
        page.addLayout(top)
        self.connection_label = label('Waiting for Duo', 'muted', size=12, families=MONO)

        # Earnings hero.
        hero, hero_box = card((32, 32, 32, 28), 0, QHBoxLayout)
        left = QVBoxLayout(); left.setSpacing(0)
        left.addWidget(label('Earned from recorded sales', 'secondary', size=14))
        left.addSpacing(12)
        self.chaos_total = QLabel(); self.chaos_total.setTextFormat(Qt.RichText)
        self.divine_total = QLabel(); self.divine_total.setTextFormat(Qt.RichText)
        left.addWidget(self.chaos_total); left.addSpacing(4); left.addWidget(self.divine_total)
        left.addSpacing(12)
        self.sales_count = label('', 'muted', size=13); left.addWidget(self.sales_count)
        left.addStretch()
        rule = QFrame(); rule.setObjectName('rule'); rule.setFixedHeight(1); left.addWidget(rule); left.addSpacing(20)
        stats = QGridLayout(); stats.setHorizontalSpacing(32); stats.setVerticalSpacing(4)
        self.windows = {}
        for col, (key, name) in enumerate((('today', 'Today'), ('last_hour', 'Last hour'), ('yesterday', 'Yesterday'))):
            stats.addWidget(label(name, 'secondary', size=13), 0, col)
            value = QLabel(); value.setTextFormat(Qt.RichText); value.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            value.setMinimumHeight(52); stats.addWidget(value, 1, col)
            meta = label('', 'muted', size=12, families=MONO); stats.addWidget(meta, 2, col)
            self.windows[key] = (value, meta)
        left.addLayout(stats)
        left_widget = QWidget(); left_widget.setObjectName('plain'); left_widget.setLayout(left)
        left_widget.setFixedWidth(400)
        hero_box.addWidget(left_widget); hero_box.addSpacing(32)
        self.chart = EarningsChart(); hero_box.addWidget(self.chart, 1)
        hero.setMinimumHeight(380)
        page.addWidget(hero)

        # Recent sales, earnings by product, the shop.
        row = QHBoxLayout(); row.setSpacing(24); row.setContentsMargins(0, 0, 0, 0)
        ledger, ledger_box = card((24, 20, 24, 16), 12)
        head = QHBoxLayout(); head.addWidget(label('Recent sales', 'heading')); head.addStretch()
        self.ledger_meta = label('', 'muted', size=12, families=MONO); head.addWidget(self.ledger_meta)
        ledger_box.addLayout(head)
        self.sales = self.table(['Time', 'Product', 'Price', ''], 36)
        self.sales.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for col in (0, 2, 3): self.sales.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.align_header(self.sales, (2,))
        ledger_box.addWidget(self.sales)
        row.addWidget(ledger, 5)

        products, products_box = card((24, 20, 24, 20), 16)
        head = QHBoxLayout(); head.addWidget(label('By product', 'heading')); head.addStretch()
        self.products_meta = label('', 'muted', size=12, families=MONO); head.addWidget(self.products_meta)
        products_box.addLayout(head)
        self.products = ProductList()
        products_scroll = QScrollArea(); products_scroll.setWidgetResizable(True); products_scroll.setFrameShape(QFrame.NoFrame)
        products_scroll.setStyleSheet('background: transparent;'); products_scroll.setWidget(self.products)
        products_box.addWidget(products_scroll, 1)
        row.addWidget(products, 4)

        shop, shop_box = card((24, 20, 24, 16), 16)
        head = QHBoxLayout(); head.addWidget(label('Merchant', 'heading')); head.addStretch()
        self.shop_meta = label('', 'muted', size=12, families=MONO); head.addWidget(self.shop_meta)
        shop_box.addLayout(head)
        self.grid = ShopGrid(); shop_box.addWidget(self.grid)
        self.listings = self.table(['Listing', 'Price', 'Slot', 'Next check', 'Last result'], 32)
        self.listings.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 3): self.listings.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.listings.setColumnHidden(2, True); self.listings.setColumnHidden(4, True)  # Slot is the grid; result is a tooltip
        self.align_header(self.listings, (1, 3))
        shop_box.addWidget(self.listings)
        shop.setFixedWidth(360)
        row.addWidget(shop)
        lower = QWidget(); lower.setObjectName('plain'); lower.setLayout(row); lower.setMinimumHeight(420)
        page.addWidget(lower)

        # What the stash holds at its last scan: finished products and bases.
        storage, storage_box = card((24, 20, 24, 16), 16)
        head = QHBoxLayout(); head.addWidget(label('Storage', 'heading')); head.addStretch()
        self.storage_meta = label('', 'muted', size=12, families=MONO); head.addWidget(self.storage_meta)
        storage_box.addLayout(head)
        halves = QHBoxLayout(); halves.setSpacing(32)
        stock_col = QVBoxLayout(); stock_col.setSpacing(8)
        stock_head = QHBoxLayout(); stock_head.addWidget(label('Results', 'secondary', size=13)); stock_head.addStretch()
        self.stock_meta = label('', 'muted', size=12, families=MONO); stock_head.addWidget(self.stock_meta)
        stock_col.addLayout(stock_head)
        self.stock = self.table(['Product', 'In storage', 'Listed'], 32)
        self.stock.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2): self.stock.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.align_header(self.stock, (1, 2))
        stock_col.addWidget(self.stock)
        base_col = QVBoxLayout(); base_col.setSpacing(8)
        base_head = QHBoxLayout(); base_head.addWidget(label('Bases', 'secondary', size=13)); base_head.addStretch()
        self.base_meta = label('', 'muted', size=12, families=MONO); base_head.addWidget(self.base_meta)
        base_col.addLayout(base_head)
        self.bases = self.table(['Recipe', 'Bases that fit'], 32)
        self.bases.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.bases.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.align_header(self.bases, (1,))
        base_col.addWidget(self.bases)
        halves.addLayout(stock_col, 3); halves.addLayout(base_col, 2)
        storage_box.addLayout(halves, 1)
        storage.setMinimumHeight(468)  # Room for ten products without scrolling
        page.addWidget(storage)

        # The workflow itself: counters, then activity and currency use.
        work, work_box = card((24, 20, 24, 16), 16)
        counters = QHBoxLayout(); counters.setSpacing(48)
        self.metrics = []
        for name in ('Crafts completed', 'Listed now', 'Recorded sold', 'Currency used'):
            box = QVBoxLayout(); box.setSpacing(4)
            box.addWidget(label(name, 'secondary', size=13))
            value = label('-', size=24, families=FIGURE); box.addWidget(value)
            self.metrics.append(value); counters.addLayout(box)
        counters.addStretch()
        self.recipe = label('', 'secondary', size=13); self.recipe.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        counters.addWidget(self.recipe)
        work_box.addLayout(counters)
        self.tabs = QTabWidget()
        self.activity = self.table(['Time', 'Event'], 32, self.tabs, 'Activity')
        self.activity.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.currency = self.table(['Currency', 'Confirmed used', 'Attempted'], 32, self.tabs, 'Currency')
        self.currency.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.align_header(self.currency, (1, 2))
        self.recipe_costs = self.table(
            ['Recipe', 'Crafts', 'Avg time', 'Alts/craft', 'Augs/craft', 'Reg/craft', 'Scour/craft', 'Ex/craft', 'Orbs/craft'],
            32, self.tabs, 'By recipe',
        )
        self.recipe_costs.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, 9):
            self.recipe_costs.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.align_header(self.recipe_costs, tuple(range(1, 9)))
        self.tabs.setMinimumHeight(260)
        work_box.addWidget(self.tabs)
        page.addWidget(work)

        foot = QHBoxLayout(); foot.addWidget(self.connection_label); foot.addStretch()
        self.footer = label('Read only · no workflow controls', 'muted', size=12, families=MONO)
        foot.addWidget(self.footer); page.addLayout(foot)

        self.tween = QVariantAnimation(self); self.tween.setDuration(700)
        self.tween.setEasingCurve(QEasingCurve.OutCubic)
        self.tween.valueChanged.connect(lambda v: self.set_chaos_total(Decimal(str(round(v, 2)))))
        self.timer = QTimer(self); self.timer.timeout.connect(self.refresh); self.timer.start(1000); self.refresh()

    def table(self, headers, row_height, tabs=None, title=None):
        table = QTableWidget(0, len(headers)); table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setShowGrid(False); table.verticalHeader().hide(); table.setFocusPolicy(Qt.NoFocus)
        table.verticalHeader().setDefaultSectionSize(row_height)
        table.horizontalHeader().setFixedHeight(32)
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        table.horizontalHeader().setHighlightSections(False)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        table.setWordWrap(False)
        if tabs is not None: tabs.addTab(table, title)
        return table

    @staticmethod
    def align_header(table, columns):
        for col in columns:
            item = table.horizontalHeaderItem(col)
            if item: item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def rows(self, table, rows, styles=None):
        rows = rows or [['No entries yet'] + [''] * (table.columnCount() - 1)]
        key = (tuple(map(tuple, rows)), tuple(map(tuple, styles or [])))
        if self.table_rows.get(table) == key: return
        self.table_rows[table] = key
        scroll = table.verticalScrollBar().value()
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                item = QTableWidgetItem(str(value)); item.setToolTip(str(value))
                style = styles[r][c] if styles and r < len(styles) and c < len(styles[r]) else None
                if style:
                    color, family, size, align = style
                    if color: item.setForeground(QColor(color))
                    if family: item.setFont(font(family, size))
                    if align: item.setTextAlignment(align)
                table.setItem(r, c, item)
        table.verticalScrollBar().setValue(scroll)

    def set_chaos_total(self, value):
        self.chaos_total.setText(money_html(value, 'chaos', 64, 26, CHAOS))

    def show_totals(self, sales):
        chaos = sales.totals.get('chaos', Decimal(0))
        if self.shown_total is None or chaos < self.shown_total:
            self.set_chaos_total(chaos)
        elif chaos > self.shown_total:  # A new sale: count up to the new total.
            self.tween.stop(); self.tween.setStartValue(float(self.shown_total)); self.tween.setEndValue(float(chaos)); self.tween.start()
        self.shown_total = chaos
        self.divine_total.setText(money_html(sales.totals.get('divine', Decimal(0)), 'divine', 40, 18, TEXT))

    def show_window(self, key, window):
        value, meta = self.windows[key]
        sizes = {'chaos': (24, 13), 'divine': (17, 12)}
        parts = [money_html(window['sums'][c], c, *sizes[c], TEXT, '+') for c in ('chaos', 'divine') if c in window['sums']]
        value.setText('<br>'.join(parts) if parts else f'<span style="font-family:Bahnschrift; font-size:24px; color:{MUTED};">0</span>')
        meta.setText(f"{window['count']} sale{'s' if window['count'] != 1 else ''}")

    def show_storage(self, storage, listings):
        right = Qt.AlignRight | Qt.AlignVCenter; left = Qt.AlignLeft | Qt.AlignVCenter
        if not isinstance(storage, dict):
            note = 'Shown once the workflow publishes storage (Workflow 1.0.31 or later)'
            self.rows(self.stock, [[note, '', '']], [[(MUTED, UI, 13, left), None, None]])
            self.rows(self.bases, [['', '']]); self.storage_meta.setText(''); self.stock_meta.setText(''); self.base_meta.setText('')
            return
        listed = {}
        for row in listings: listed[row.get('product')] = listed.get(row.get('product'), 0) + 1
        products = [p for p in storage.get('products', []) if p.get('stored') or p.get('target') or listed.get(p.get('name'))]
        products.sort(key=lambda p: (-int(p.get('stored') or 0), str(p.get('name'))))
        rows, styles = [], []
        for p in products:
            stored, target = int(p.get('stored') or 0), int(p.get('target') or 0)
            count, goal = listed.get(p.get('name'), 0), int(p.get('listing_target') or 0)
            rows.append([p.get('name', ''), f'{stored} / {target}', f'{count} / {goal}'])
            styles.append([(TEXT, UI, 13, left), (TEXT if stored else MUTED, MONO, 12, right), (TEXT if count else MUTED, MONO, 12, right)])
        self.rows(self.stock, rows or [['Nothing stored', '', '']], styles or [[(MUTED, UI, 13, left), None, None]])
        other = int(storage.get('other') or 0)
        self.stock_meta.setText(f"{sum(int(p.get('stored') or 0) for p in products)} stored" +
                                (f' · {other} other' if other else '') + f" · {int(storage.get('free') or 0)} free")
        recipes = [r for r in storage.get('recipes', []) if r.get('enabled') or r.get('bases')]
        recipes.sort(key=lambda r: (not r.get('enabled'), -int(r.get('bases') or 0), str(r.get('name'))))
        self.rows(self.bases, [[r.get('name', ''), str(int(r.get('bases') or 0))] for r in recipes] or [['No bases', '']],
                  [[(TEXT if r.get('enabled') else MUTED, UI, 13, left),
                    (TEXT if r.get('bases') and r.get('enabled') else MUTED, MONO, 12, right)] for r in recipes] or None)
        self.base_meta.setText(f"{int(storage.get('bases') or 0)} bases · {int(storage.get('base_free') or 0)} free")
        checked = storage.get('checked')
        self.storage_meta.setText('Last scan ' + local_time(checked) if checked else '')

    @staticmethod
    def _format_duration(seconds):
        seconds = max(0.0, float(seconds or 0.0))
        if seconds < 60:
            return f'{seconds:.0f}s'
        mins = seconds / 60.0
        if mins < 60:
            return f'{mins:.1f}m'
        return f'{mins / 60.0:.1f}h'

    def show_recipe_costs(self, recipe_stats):
        right = Qt.AlignRight | Qt.AlignVCenter; left = Qt.AlignLeft | Qt.AlignVCenter
        if not isinstance(recipe_stats, list) or not recipe_stats:
            note = 'Per-recipe currency and craft time appear here after the next completed craft'
            self.rows(self.recipe_costs, [[note] + [''] * 8], [[(MUTED, UI, 13, left)] + [None] * 8])
            return
        rows, styles, tips = [], [], []
        for entry in recipe_stats:
            crafts = int(entry.get('crafts') or 0)
            if crafts <= 0:
                continue
            c = entry.get('counts') or {}
            secs = float(entry.get('seconds') or 0.0)
            tot_orbs = sum(int(v or 0) for v in c.values())
            avg = lambda k: f"{int(c.get(k, 0)) / crafts:.1f}" if c.get(k, 0) else '-'
            rows.append([
                str(entry.get('name') or entry.get('id') or 'Recipe'),
                f'{crafts:,}',
                self._format_duration(secs / crafts) if secs > 0 else '-',
                avg('alteration'),
                avg('augmentation'),
                avg('regal'),
                avg('scouring'),
                avg('exalted'),
                f'{tot_orbs / crafts:.1f}' if tot_orbs else '-',
            ])
            styles.append([
                (TEXT, UI, 13, left),
                (TEXT, MONO, 12, right),
                (TEXT2, MONO, 12, right),
                (CHAOS if c.get('alteration') else MUTED, MONO, 12, right),
                (TEXT2 if c.get('augmentation') else MUTED, MONO, 12, right),
                (TEXT2 if c.get('regal') else MUTED, MONO, 12, right),
                (TEXT2 if c.get('scouring') else MUTED, MONO, 12, right),
                (DIVINE if c.get('exalted') else MUTED, MONO, 12, right),
                (TEXT if tot_orbs else MUTED, MONO, 12, right),
            ])
            totals_txt = ', '.join(f"{k.title()}: {int(v):,}" for k, v in sorted(c.items(), key=lambda x: -int(x[1])))
            prods = entry.get('products') or {}
            hits_txt = ', '.join(f"{k} ({int(v)}x)" for k, v in sorted(prods.items(), key=lambda x: -int(x[1])))
            tip = f"{entry.get('name', '')}\nCompleted: {crafts:,} · Craft time: {self._format_duration(secs)}"
            if totals_txt:
                tip += f"\nTotals: {totals_txt}"
            if hits_txt:
                tip += f"\nCrafted hits: {hits_txt}"
            tips.append(tip)
        if not rows:
            note = 'Per-recipe currency and craft time appear here after the next completed craft'
            self.rows(self.recipe_costs, [[note] + [''] * 8], [[(MUTED, UI, 13, left)] + [None] * 8])
            return
        self.rows(self.recipe_costs, rows, styles)
        for r, tip in enumerate(tips):
            item = self.recipe_costs.item(r, 0)
            if item:
                item.setToolTip(tip)

    def refresh(self):
        read_error = False
        try:
            with open_shared_text(self.feed) as stream:
                payload = json.load(stream)
            if not isinstance(payload, dict) or payload.get('schema') != 1: raise ValueError('Unsupported feed')
            if payload.get('workflow') is not None and not isinstance(payload['workflow'], dict): raise ValueError('Invalid snapshot')
            self.payload = payload
        except (OSError, ValueError): read_error = True
        now = time.time(); message, live = connection(self.payload, now)
        if read_error: message = 'Feed unavailable · showing last snapshot' if self.payload else 'Waiting for Duo reader'; live = False
        self.connection_label.setText(message)
        self.dot.setStyleSheet(f'background: {LIVE if live else STALE}; border-radius: 4px;')
        if not self.payload or not self.payload.get('workflow'):
            self.status.setText('Waiting for Duo'); return
        flow = self.payload['workflow']; active = live and flow.get('status') in ('starting', 'running', 'waiting', 'pausing')
        status = str(flow.get('status', 'unknown')).capitalize()
        self.status.setText(status if live else 'Last known: ' + status.lower())
        reason = self.payload.get('error') or flow.get('reason') or ''
        self.reason.setText(QFontMetrics(self.reason.font()).elidedText(reason, Qt.ElideRight, 520))
        self.reason.setToolTip(reason)

        sales = Sales(flow, now)
        self.show_totals(sales)
        first = sales.rows[0]['time'].strftime('%d %b, %H:%M') if sales.rows else None
        self.sales_count.setText(f'{sales.count:,} sales' + (f' since {first}' if first and sales.count == len(sales.rows) else ''))
        for key in ('today', 'last_hour', 'yesterday'): self.show_window(key, getattr(sales, key))
        self.chart.set_sales(sales, now)
        self.products.set_entries(sales.by_product())
        if sales.rows:
            self.products_meta.setText(('since ' if sales.complete else 'last 200 · since ')
                                       + sales.rows[0]['time'].strftime('%d %b'))

        recent = list(reversed(sales.rows))[:200]
        right = Qt.AlignRight | Qt.AlignVCenter; left = Qt.AlignLeft | Qt.AlignVCenter
        self.rows(self.sales, [[r['time'].strftime('%d %b %H:%M') if r['time'].date() != datetime.now().date() else r['time'].strftime('%H:%M'),
                                r['product'], figure(r['value']), UNIT.get(r['currency'], r['currency'])] for r in recent],
                  [[(MUTED, MONO, 12, left), (TEXT, UI, 14, left), (TEXT, FIGURE, 15, right),
                    (INK.get(r['currency'], MUTED), MONO, 12, left)] for r in recent])
        self.ledger_meta.setText(f'{len(recent)} shown' if sales.count > len(recent) else '')

        listings = flow.get('listings', [])
        self.grid.set_listings(listings)
        below = sum(1 for r in listings if isinstance(r.get('cell'), list) and r['cell'] and r['cell'][0] > ShopGrid.ROWS)
        self.shop_meta.setText(f'{len(listings)} of 144 listed' + (f' · {below} below row {ShopGrid.ROWS}' if below else ''))
        self.show_storage(flow.get('storage'), listings)
        self.rows(self.listings, [[r['product'], price_text(r['price']), 'R' + str(r['cell'][0]) + ' C' + str(r['cell'][1]),
                                   countdown(r, now, active) if live else 'Feed unavailable', r['result']] for r in listings],
                  [[(TEXT, UI, 13, left), (TEXT2, MONO, 12, right), None, (MUTED, MONO, 12, right), None] for _ in listings])
        for r, entry in enumerate(listings):
            item = self.listings.item(r, 0)
            if item: item.setToolTip(entry['product'] + '\n' + entry.get('result', ''))

        counts = flow.get('counts', {}); attempts = flow.get('attempts', {})
        values = [flow.get('crafts', 0), len(listings), flow.get('sold_count', 0), sum(counts.values())]
        for widget, value in zip(self.metrics, values): widget.setText(f'{value:,}')
        self.recipe.setText('Recipe · ' + (flow.get('recipe') or 'none selected'))
        events = [e for e in reversed(flow.get('events', [])) if str(e.get('message', '')).strip()]
        self.rows(self.activity, [[local_time(e['time']), e['message']] for e in events],
                  [[(MUTED, MONO, 12, left), (TEXT2, UI, 13, left)] for _ in events])
        keys = sorted(set(counts) | set(attempts))
        self.rows(self.currency, [[k.replace('_', ' ').title(), f'{counts.get(k, 0):,}', f'{attempts.get(k, 0):,}'] for k in keys],
                  [[(TEXT, UI, 13, left), (TEXT, MONO, 12, right), (TEXT2, MONO, 12, right)] for _ in keys])
        self.show_recipe_costs(flow.get('recipe_stats'))
        profile = str(self.payload.get('profile') or '').strip()
        parts = [str(self.payload.get('source_build', 'Duo'))]
        if profile: parts.append(profile)
        parts.append('saved ' + local_time(self.payload.get('source_saved_at')))
        parts.append('read only')
        self.footer.setText(' · '.join(parts))


def main(feed=None):
    app = QApplication(sys.argv); app.setApplicationName('Crafting Exile Monitor'); app.setStyle('Fusion'); app.setStyleSheet(STYLE)
    try:
        from . import theme
        theme.load_bundled_fonts()
    except Exception:
        pass
    app.setFont(font(UI, 13))
    from pathlib import Path
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
    app.setWindowIcon(QIcon(str(root / 'assets' / 'app.ico')))
    window = MonitorWindow(feed)
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(1440, screen.width() - 64), min(940, screen.height() - 64))
    window.move(screen.center() - window.rect().center())
    window.show(); return app.exec()
