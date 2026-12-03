"""Click-through calibration markers. This module never sends input."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from .storage import CURRENCIES


def location_markers(state, currencies=None):
    """Group coincident locations so the dot still has every applicable label."""
    points = {}
    def add(position, label):
        if not isinstance(position, (list, tuple)) or len(position) != 2:
            return
        if any(isinstance(v, bool) or not isinstance(v, int) for v in position):
            return
        points.setdefault(tuple(position), []).append(label)
    for key, (name, _) in CURRENCIES.items():
        positions = (state.get("currencies", {}) if currencies is None else currencies).get(key, {}).get("positions", [])
        for index, position in enumerate(positions):
            add(position, f"{name} {index + 1}" if len(positions) > 1 else name)
    add(state.get("item_position"), "Item")
    for index, position in enumerate(state.get("chain_positions", [])):
        add(position, f"Chain {index + 1}")
    return [(position, " / ".join(labels)) for position, labels in points.items()]


class LocationOverlay(QWidget):
    def __init__(self, screen, markers):
        super().__init__(None)
        self.setWindowTitle("Crafting Exile location markers")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.WindowTransparentForInput
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet("background: transparent;")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self.markers = markers
        self._screen_to_client = None
        if QApplication.platformName() == "windows":
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._screen_to_client = self._user32.ScreenToClient
            self._screen_to_client.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
            self._screen_to_client.restype = wintypes.BOOL

    def local_point(self, position):
        if self._screen_to_client is not None:
            # Captures are native screen pixels; Qt paints logical pixels.
            # Convert against this monitor's actual HWND, including negative
            # desktop coordinates and monitors with different scaling factors.
            point = wintypes.POINT(*position)
            if not self._screen_to_client(int(self.winId()), ctypes.byref(point)):
                return None
            scale = self.devicePixelRatioF()
            return QPointF(point.x / scale, point.y / scale)
        return QPointF(position[0] - self.x(), position[1] - self.y())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        occupied = []
        layout = []
        for position, label in self.markers:
            point = self.local_point(position)
            if point is None or not QRectF(self.rect()).contains(point):
                continue
            width = min(painter.fontMetrics().horizontalAdvance(label) + 12, self.width() - 8)
            x = min(max(4, point.x() + 10), self.width() - width - 4)
            y = min(max(4, point.y() - 11), self.height() - 26)
            box = QRectF(x, y, width, 22)
            while any(box.intersects(other) for other in occupied) and box.bottom() + 24 < self.height():
                box.translate(0, 24)
            occupied.append(box)
            layout.append((point, box, label, width))
        # Draw connectors first and dots last so a crowded label never hides
        # the exact calibrated point.
        painter.setPen(QPen(QColor(255, 90, 105, 170), 1))
        for point, box, _, _ in layout:
            painter.drawLine(point, QPointF(box.left(), box.center().y()))
        for point, box, label, width in layout:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(25, 12, 17, 220))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor("#ffb7bc"))
            text = painter.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(width - 12))
            painter.drawText(box.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter, text)
        painter.setPen(QPen(QColor("#ffffff"), 1.5))
        painter.setBrush(QColor("#ff303d"))
        for point, _, _, _ in layout:
            painter.drawEllipse(point, 5, 5)
