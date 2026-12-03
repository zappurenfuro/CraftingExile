"""Visual, resumable calibration backed by the existing guarded game readers.

Pixels in the picker are a real captured frame. Clicks in this widget never
click the game. Workers use detached state; the GUI accepts and saves evidence.
"""
from __future__ import annotations

import base64
import copy
import ctypes
import threading
from ctypes import wintypes as W

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QWidget, QFrame, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
                              QGridLayout, QSizePolicy, QBoxLayout)

from . import theme
from .icons import icon
from .inventory import Grid, now, new_snapshot, scan_cells
from .inventory_vision import encode_image, reference_profile, compare_grid, grid_rect
from .storage import CURRENCIES


SUPPORTED_SIZE = [1920, 1080]
GUARD_KEYS = ('grid', 'empty_reference', 'transfer_setup', 'refill_setup', 'refill_tabs',
              'craft_config', 'refill_config', 'catalog', 'merchant', 'workflow_config')


def calibration(state):
    return state.setdefault('cluster_setup', {}).setdefault('calibration', {})


def valid_point(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(type(n) is int for n in value)


def validate_viewport(viewport):
    """The current OCR/search regions use an unscaled 1920 by 1080 monitor."""
    if not isinstance(viewport, dict) or viewport.get('size') != SUPPORTED_SIZE:
        raise ValueError('Set the game monitor to 1920 × 1080 in Windows Display settings, then check again. Other resolutions are not supported yet.')
    origin, bounds = viewport.get('origin'), viewport.get('bounds')
    if not valid_point(origin) or not isinstance(bounds, list) or len(bounds) != 4 or any(type(x) is not int for x in bounds):
        raise ValueError('Check the game window again to record its actual screen position.')
    x, y = origin; left, top, right, bottom = bounds
    if not (abs(left-x) <= 16 and abs(top-y) <= 16 and abs(right-(x+1920)) <= 16
            and y+1000 <= bottom <= y+1096):
        raise ValueError('Use Windowed Fullscreen in Path of Exile, or maximize its window on the 1920 × 1080 monitor. Keep it there, then check again.')
    return viewport


def inventory_region(viewport):
    """Conservative bounds around the lower-right grid at the supported size.

    This rejects obvious ground/equipment clicks. The user still reviews the
    actual empty-cell image; this rectangle does not identify inventory pixels.
    """
    x, y = viewport['origin']
    return [x+1275, y+575, 640, 310]


def validate_inventory_point(point, grid, viewport):
    grid = Grid(tuple(grid['first']), tuple(grid['last'])); grid.validate()
    x, y, width, height = inventory_region(viewport)
    half_x = (grid.last[0]-grid.first[0])/22
    half_y = (grid.last[1]-grid.first[1])/22
    if not (x+half_x <= point[0] <= x+width-half_x and y+half_y <= point[1] <= y+height-half_y):
        raise ValueError('Choose an empty cell in the lower-right inventory grid. Click its centre, away from equipment and the ground.')


def detect_viewport(api=None):
    """Detect physical monitor coordinates; never copy another user's bounds."""
    from .inventory_setup import WindowFocus
    api = api or WindowFocus()
    windows = api.candidates()
    if len(windows) != 1:
        raise ValueError('Open one Path of Exile window, then check again.')
    hwnd = windows[0]
    bounds, maximized, minimized = api.geometry(hwnd)
    if minimized:
        raise ValueError('Restore Path of Exile and maximize its window, then check again.')
    if hasattr(api, 'monitor'):
        monitor = api.monitor(hwnd)  # Injected physical geometry for tests.
    else:
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]
        user = api.user
        user.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]; user.MonitorFromWindow.restype = W.HANDLE
        user.GetMonitorInfoW.argtypes = [W.HANDLE, ctypes.POINTER(MonitorInfo)]; user.GetMonitorInfoW.restype = W.BOOL
        info = MonitorInfo(); info.size = ctypes.sizeof(info)
        handle = user.MonitorFromWindow(hwnd, 0)
        if not handle or not user.GetMonitorInfoW(handle, ctypes.byref(info)):
            raise ValueError('Windows could not identify the game monitor. Move the game fully onto one monitor, then retry.')
        monitor = [info.monitor.left, info.monitor.top, info.monitor.right, info.monitor.bottom]
    viewport = dict(origin=monitor[:2], size=[monitor[2]-monitor[0], monitor[3]-monitor[1]],
                    bounds=list(bounds), detected=now())
    validate_viewport(viewport)
    return viewport


def capture_screen(viewport, stop):
    from .workflow_capture import DesktopCapture
    from .inventory_reader import ReadOnlyReader
    from .inventory_capture import game_rect
    from .windows import foreground_window, window_under_point
    validate_viewport(viewport)
    reader = ReadOnlyReader(stop); capture = DesktopCapture(viewport, stop)
    try:
        reader._check()
        if game_rect() != viewport['bounds']:
            raise ValueError('The game moved or changed size. Check the game window again.')
        hwnd = foreground_window(); left, top, right, bottom = viewport['bounds']
        # Check visible game coverage before accepting a frame, including overlays.
        ox, oy = viewport['origin']
        left, top, right, bottom = max(left, ox), max(top, oy), min(right, ox+1920), min(bottom, oy+1080)
        for row in range(8):
            for column in range(12):
                point = (round(left+(column+.5)*(right-left)/12), round(top+(row+.5)*(bottom-top)/8))
                if window_under_point(point) != hwnd:
                    raise ValueError('Another window covers the game. Close the overlay and take the picture again.')
        image = capture((*viewport['origin'], *viewport['size']))
        reader._check()
        if game_rect() != viewport['bounds']:
            raise ValueError('The game moved during capture. Take the picture again.')
        return dict(image=encode_image(image), viewport=copy.deepcopy(viewport))
    finally:
        capture.close(); reader.close()


def guard_inputs(state):
    return {key: copy.deepcopy(state.get(key)) for key in GUARD_KEYS}


def _complete_snapshot(snapshot, require_empty=False):
    records = snapshot.get('records') or []
    expected = {(row, column) for row in range(1, 13) for column in range(1, 13)}
    if (snapshot.get('state') != 'Scan finished' or len(records) != 144
            or {(r.get('row'), r.get('column')) for r in records} != expected
            or any(r.get('status') not in ('Read', 'Empty') for r in records)
            or require_empty and any(r.get('status') != 'Empty' for r in records)):
        raise ValueError('Some cells contain an item or could not be checked. Clear the tab and search, then scan again.' if require_empty else
                         'Some cells could not be read. Keep the full tab visible, then scan again.')


def calibration_issues(state, kind, state_data=None, required=None):
    saved = calibration(state); viewport = state.get('workflow_config', {}).get('viewport') or {}
    try: validate_viewport(viewport)
    except (TypeError, ValueError) as exc: return [str(exc)]
    if kind == 'game':
        return [] if saved.get('window_checked') == viewport else ['Check the game window to confirm this screen position.']
    bounds = viewport['bounds']; grid = state.get('grid'); issues = []
    if kind == 'currency':
        if required is None:
            from .onboarding import required_currencies
            required = required_currencies(state)
        source = (state_data or {}).get('currencies', (state.get('craft_config') or {}).get('currencies', {}))
        if not required: return ['Choose a recipe first.']
        for key in required:
            evidence = saved.get('currencies', {}).get(key, {})
            positions = source.get(key, {}).get('positions', [])
            if (not valid_point(evidence.get('point')) or evidence['point'] not in positions
                    or evidence.get('window_rect') != bounds or type(evidence.get('count')) is not int
                    or evidence['count'] <= 0 or evidence.get('name') != CURRENCIES[key][0] or not evidence.get('checked')):
                issues.append('Locate and check ' + CURRENCIES[key][0] + '.')
        return issues
    if kind == 'merchant':
        from .merchant import validate_identity
        config = state.get('merchant', {})
        try: validate_identity(config)
        except (ValueError, TypeError, KeyError): issues.append('Record the Merchant title and your selected Shop tab.')
        ref = config.get('empty_reference') or {}
        if not (ref.get('accepted') and ref.get('scope') == 'merchant:5' and ref.get('grid') == config.get('grid') and ref.get('window_rect') == bounds):
            issues.append('Scan and confirm the empty merchant tab.')
        return issues
    if kind == 'stock':
        if not state.get('empty_reference', {}).get('verified'): issues.append('Load at least one base, leave one cell empty, then check the grid.')
        try:
            from .cluster_stock import validate_stock_result
            validate_stock_result(state, state)
        except (ValueError, TypeError, KeyError): issues.append('Check both stash tabs and the empty crafting cell.')
        if state.get('workflow_config', {}).get('sell'):
            try: _complete_snapshot(state.get('merchant', {}).get('snapshot', {}))
            except ValueError: issues.append('Open your Merchant tab and check it.')
        return issues
    if kind != 'stash': return ['Unknown calibration page.']
    profile = state.get('empty_reference') or {}
    if not (profile.get('accepted') and profile.get('grid') == grid and profile.get('window_rect') == bounds):
        issues.append('Scan and confirm the empty Bases tab.')
    for role, name in (('3', 'Bases'), ('4', 'Results')):
        ref = saved.get('empty_tabs', {}).get(role, {})
        if not (ref.get('accepted') and ref.get('grid') == grid and ref.get('window_rect') == bounds):
            issues.append('Scan the empty ' + name + ' tab.')
    transfer = state.get('transfer_setup') or {}; slot = transfer.get('reference') or {}
    if not (slot.get('accepted') and slot.get('point') == transfer.get('point')
            and slot.get('neutral') == transfer.get('neutral') and slot.get('grid') == grid and slot.get('window_rect') == bounds):
        issues.append('Check the empty crafting cell and pointer resting spot.')
    elif valid_point(transfer.get('point')):
        try: validate_inventory_point(transfer['point'], grid, viewport)
        except (ValueError, KeyError, TypeError) as exc: issues.append(str(exc))
    refs = state.get('refill_tabs') or {}
    if set(refs) != {'3', '4', 'currency'} or any(not ref.get('accepted') or ref.get('grid') != grid or ref.get('window_rect') != bounds for ref in refs.values()):
        issues.append('Record the selected Bases, Results and Currency tab names.')
    return issues


def perform_calibration(state, task, stop, emit=lambda message: None, point=None):
    """No item transfers or currency spending; only reads and verified tab clicks."""
    from .inventory_reader import ReadOnlyReader, copy_mode
    from .inventory_capture import capture_grid, game_rect
    from .inventory_transfer import LiveChecks
    from .cluster_stock import perform_task
    from .inventory_setup import focus_preserving_geometry
    viewport = state.get('workflow_config', {}).get('viewport')
    if task == 'window':
        viewport = detect_viewport()
        focus_preserving_geometry(viewport['bounds'], stop=stop)
        return capture_screen(viewport, stop)
    validate_viewport(viewport)
    # The UI requests focus while handling the user's click. Verify the actual
    # handoff here, after the countdown, before any capture or desktop input.
    focus_preserving_geometry(viewport['bounds'], stop=stop)
    if game_rect() != viewport['bounds']:
        raise ValueError('The game moved or changed size. Check the game window again.')
    if task == 'screen': return capture_screen(viewport, stop)
    if task.startswith('tab_') or task in ('slot', 'audit', 'stock'):
        scratch = copy.deepcopy(state)
        return perform_task(scratch, task, stop, emit, point)
    if task.startswith('currency:'):
        from .windows import WindowsBackend
        key = task.split(':', 1)[1]; reader = ReadOnlyReader(stop, advanced_copy=copy_mode(state))
        try:
            raw = reader.read(point); count = WindowsBackend._stack_count(raw, key)
            if count <= 0: raise ValueError('This stack is empty. Add ' + CURRENCIES[key][0] + ' and check it again.')
            reader._move(tuple(state['transfer_setup']['neutral'])); reader._wait(.2)
            if game_rect() != viewport['bounds']: raise ValueError('The game moved during the currency check. Capture again.')
            return {'currency': key, 'evidence': dict(point=list(point), window_rect=viewport['bounds'],
                    name=CURRENCIES[key][0], count=count, checked=now())}
        finally: reader.close()
    if task.startswith('empty_'):
        role = task.split('_', 1)[1]
        grid = Grid(tuple(state['grid']['first']), tuple(state['grid']['last']))
        reader = ReadOnlyReader(stop, advanced_copy=copy_mode(state))
        try:
            reader._move(tuple(state['transfer_setup']['neutral'])); reader._wait(.25)
            first, bounds = capture_grid(reader, grid); reader._wait(.2)
            second, other_bounds = capture_grid(reader, grid)
            if bounds != other_bounds or bounds != viewport['bounds']: raise ValueError('The game moved during the scan. Capture again.')
            candidate = reference_profile(first, grid, bounds)
            temporary = dict(candidate, accepted=True)
            visual = compare_grid(temporary, first, second, grid, bounds)
            if role == '4':
                shared = compare_grid(state['empty_reference'], first, second, grid, bounds)
                if not all(cell['empty_candidate'] for cell in shared.values()):
                    raise ValueError('Results does not match the saved empty grid. Use the same standard 12 × 12 tab type and clear its search, then retry.')
            snapshot = new_snapshot(role, grid, [(r, c) for r in range(1, 13) for c in range(1, 13)])
            snapshot.update(scan_mode='empty calibration', reference_id=candidate['id'], advanced_copy=copy_mode(state))
            scan_cells(reader, snapshot, lambda r: emit(f"Checking empty cell {(r['row']-1)*12+r['column']} of 144"), visual)
            _complete_snapshot(snapshot, require_empty=True)
            return {'candidate': candidate, 'empty_snapshot': snapshot}
        finally: reader.close()
    from . import merchant
    config = state.get('merchant') or {}
    if task == 'merchant_identity': return {'candidate': merchant.capture_identity(config, stop)}
    if task == 'merchant_empty':
        candidate = merchant.capture_empty(config, stop)
        scratch = copy.deepcopy(config); scratch['empty_reference'] = dict(candidate, accepted=True)
        snapshot = merchant.live_scan(scratch, state['catalog'], stop, advanced_copy=copy_mode(state), emit=lambda r: emit(f"Checking merchant cell {(r['row']-1)*12+r['column']} of 144"))
        _complete_snapshot(snapshot, require_empty=True)
        return {'candidate': candidate, 'empty_snapshot': snapshot}
    if task == 'merchant_stock':
        snapshot = merchant.live_scan(config, state['catalog'], stop, advanced_copy=copy_mode(state), emit=lambda r: emit(f"Checking merchant cell {(r['row']-1)*12+r['column']} of 144"))
        _complete_snapshot(snapshot)
        return {'merchant_snapshot': snapshot}
    raise ValueError('Unknown calibration operation.')


class CalibrationWorker(QThread):
    completed = Signal(object, str)
    message = Signal(str)

    def __init__(self, state, task, stop, point=None, backend=perform_calibration):
        super().__init__(); self.state = copy.deepcopy(state)
        self.task, self.stop, self.point, self.backend = task, stop, point, backend

    def run(self):
        try: self.completed.emit(self.backend(self.state, self.task, self.stop, self.message.emit, self.point), '')
        except Exception as exc: self.completed.emit(None, str(exc))


class ScreenshotPicker(QWidget):
    """Fit-to-view screenshot with physical coordinates and keyboard fine tuning."""
    picked = Signal(object)

    def __init__(self):
        super().__init__(); self.image = QImage(); self.origin = [0, 0]; self.point = None; self.markers = []
        self.named_markers = []; self.grid_anchor = None
        self.interactive = True; self.zoom = 1; self.hover = None; self.highlight = None
        self.view_region = None
        self.setMinimumHeight(210); self.setMinimumWidth(180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus); self.setMouseTracking(True)
        self.setAccessibleName('Game screenshot. Click a location; arrow keys move one pixel, Shift moves ten.')

    def set_frame(self, encoded, origin=(0, 0), interactive=True):
        self.image = QImage.fromData(base64.b64decode(encoded, validate=True), 'PNG') if encoded else QImage()
        if encoded and self.image.isNull(): raise ValueError('The picture could not be opened. Capture again.')
        self.origin = list(origin); self.interactive = interactive; self.point = None; self.update()

    def target_rect(self):
        if self.image.isNull(): return QRectF()
        source = self.source_rect()
        scale = min(self.width()/source.width(), self.height()/source.height())
        return QRectF((self.width()-source.width()*scale)/2, (self.height()-source.height()*scale)/2,
                      source.width()*scale, source.height()*scale)

    def source_rect(self):
        full = QRectF(self.image.rect())
        if self.view_region:
            x, y, width, height = self.view_region
            cropped = QRectF(x-self.origin[0], y-self.origin[1], width, height).intersected(full)
            if not cropped.isEmpty(): return cropped
        return full

    def screen_point(self, position):
        target = self.target_rect()
        if self.image.isNull() or not target.contains(position): return None
        source = self.source_rect()
        return [self.origin[0]+int(source.x())+min(int(source.width())-1, int((position.x()-target.x())*source.width()/target.width())),
                self.origin[1]+int(source.y())+min(int(source.height())-1, int((position.y()-target.y())*source.height()/target.height()))]

    def select(self, point):
        self.point = list(point); self.picked.emit(self.point); self.update()

    def mousePressEvent(self, event):
        point = self.screen_point(event.position())
        if self.interactive and event.button() == Qt.MouseButton.LeftButton and point:
            self.setFocus(); self.select(point)

    def mouseMoveEvent(self, event):
        self.hover = self.screen_point(event.position()); self.update()

    def leaveEvent(self, event): self.hover = None; self.update()

    def keyPressEvent(self, event):
        directions = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if self.interactive and not self.image.isNull() and event.key() in directions:
            source = self.source_rect()
            left, top = self.origin[0]+int(source.x()), self.origin[1]+int(source.y())
            initial = ([self.highlight[0]+self.highlight[2]//2, self.highlight[1]+self.highlight[3]//2]
                       if self.highlight else [left+int(source.width())//2, top+int(source.height())//2])
            point = self.point or initial
            dx, dy = directions[event.key()]; step = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.select([min(max(point[0]+dx*step, left), left+int(source.width())-1),
                         min(max(point[1]+dy*step, top), top+int(source.height())-1)])
            event.accept(); return
        super().keyPressEvent(event)

    def _to_canvas(self, point, target, source_view):
        return QPointF(
            target.x() + (point[0] - self.origin[0] - source_view.x()) * target.width() / source_view.width(),
            target.y() + (point[1] - self.origin[1] - source_view.y()) * target.height() / source_view.height(),
        )

    def _draw_crosshair(self, p, pos, color_hex, label_text=''):
        p.setPen(QPen(QColor('#0a0a0b'), 4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(pos, 8, 8)
        p.drawLine(pos + QPointF(-14, 0), pos + QPointF(-5, 0))
        p.drawLine(pos + QPointF(5, 0), pos + QPointF(14, 0))
        p.drawLine(pos + QPointF(0, -14), pos + QPointF(0, -5))
        p.drawLine(pos + QPointF(0, 5), pos + QPointF(0, 14))
        p.setPen(QPen(QColor(color_hex), 2))
        p.drawEllipse(pos, 8, 8)
        p.drawLine(pos + QPointF(-13, 0), pos + QPointF(-5, 0))
        p.drawLine(pos + QPointF(5, 0), pos + QPointF(13, 0))
        p.drawLine(pos + QPointF(0, -13), pos + QPointF(0, -5))
        p.drawLine(pos + QPointF(0, 5), pos + QPointF(0, 13))
        if label_text:
            font = QFont(theme.UI_FONT); font.setPixelSize(11); font.setWeight(QFont.Weight.DemiBold)
            p.setFont(font)
            metrics = p.fontMetrics()
            w = metrics.horizontalAdvance(label_text) + 12
            h = 18
            bx = min(max(pos.x() + 12, 6), max(6, self.width() - w - 6))
            by = max(6, pos.y() - h - 6)
            box = QRectF(bx, by, w, h)
            p.setPen(QPen(QColor(color_hex), 1))
            p.setBrush(QColor(15, 17, 23, 235))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor('#eef0f6'))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, label_text)

    def paintEvent(self, event):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor('#14171f'))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        if self.image.isNull():
            inner = QRectF(self.rect().adjusted(12, 12, -12, -12))
            p.setPen(QPen(QColor(214, 217, 222, 65), 1.2, Qt.PenStyle.DashLine))
            p.setBrush(QColor(24, 28, 38, 175))
            p.drawRoundedRect(inner, 8, 8)
            cx, cy = inner.center().x(), inner.center().y() - 22
            p.setPen(QPen(QColor('#c6cdd5'), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 12, 12)
            p.drawLine(QPointF(cx - 18, cy), QPointF(cx - 8, cy))
            p.drawLine(QPointF(cx + 8, cy), QPointF(cx + 18, cy))
            p.drawLine(QPointF(cx, cy - 18), QPointF(cx, cy - 8))
            p.drawLine(QPointF(cx, cy + 8), QPointF(cx, cy + 18))
            title_font = QFont(theme.HEADING_FONT); title_font.setPixelSize(14); title_font.setWeight(QFont.Weight.DemiBold)
            p.setFont(title_font); p.setPen(QColor('#eef0f6'))
            p.drawText(QRectF(inner.left() + 20, cy + 20, inner.width() - 40, 22),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, 'No game picture yet')
            sub_font = QFont(theme.UI_FONT); sub_font.setPixelSize(12)
            p.setFont(sub_font); p.setPen(QColor('#9ea6b6'))
            p.drawText(QRectF(inner.left() + 20, cy + 44, inner.width() - 40, 44),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                       'Open the requested panel in Path of Exile, then click Take picture below.')
            return
        target = self.target_rect(); source_view = self.source_rect()
        p.drawImage(target, self.image, source_view)
        if self.highlight:
            x, y, width, height = self.highlight
            sx, sy = target.width()/source_view.width(), target.height()/source_view.height()
            region = QRectF(target.x()+(x-self.origin[0]-source_view.x())*sx,
                            target.y()+(y-self.origin[1]-source_view.y())*sy, width*sx, height*sy)
            tint = QColor(theme.ACCENT); tint.setAlpha(28)
            p.setBrush(tint); p.setPen(QPen(QColor(theme.ACCENT), 1.5, Qt.PenStyle.DashLine)); p.drawRect(region)
        # Live 12x12 grid preview when calibrating the bottom-right corner.
        preview_end = self.point or self.hover
        if self.interactive and self.grid_anchor and preview_end:
            ax, ay = self.grid_anchor
            ex, ey = preview_end
            if ex - ax >= 110 and ey - ay >= 110:
                dx = (ex - ax) / 11.0; dy = (ey - ay) / 11.0
                left = ax - dx / 2.0; top = ay - dy / 2.0
                grid_pen = QPen(QColor(216, 189, 131, 130), 1, Qt.PenStyle.DashLine)
                p.setPen(grid_pen)
                for i in range(13):
                    gx = left + i * dx; gy = top + i * dy
                    p.drawLine(self._to_canvas((gx, top), target, source_view),
                               self._to_canvas((gx, top + 12 * dy), target, source_view))
                    p.drawLine(self._to_canvas((left, gy), target, source_view),
                               self._to_canvas((left + 12 * dx, gy), target, source_view))
        for point, marker_label, color_hex in self.named_markers:
            self._draw_crosshair(p, self._to_canvas(point, target, source_view), color_hex, marker_label)
        for point in self.markers:
            self._draw_crosshair(p, self._to_canvas(point, target, source_view), theme.POSITIVE)
        if self.point:
            self._draw_crosshair(p, self._to_canvas(self.point, target, source_view), theme.ACCENT)
        # A genuine pixel crop helps target a cell centre without a separate editor.
        focus = self.hover or self.point
        if self.interactive and focus and self.width() >= 260:
            x, y = focus[0]-self.origin[0], focus[1]-self.origin[1]
            source = QRectF(max(0, min(x-24, self.image.width()-48)), max(0, min(y-24, self.image.height()-48)), 48, 48)
            loupe = QRectF(self.width()-132, 12, 120, 120)
            p.setPen(QPen(QColor('#0a0a0b'), 4)); p.drawRect(loupe)
            p.drawImage(loupe, self.image, source); p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.ACCENT), 2)); p.drawRect(loupe)
            centre = QPointF(loupe.x()+(x-source.x())*2.5, loupe.y()+(y-source.y())*2.5)
            p.drawLine(centre+QPointF(-8, 0), centre+QPointF(8, 0)); p.drawLine(centre+QPointF(0, -8), centre+QPointF(0, 8))
        # Bottom-left live coordinate and keyboard hint HUD pill.
        if self.interactive and self.width() >= 280:
            if self.point:
                hud = f'Selected: {self.point[0]}, {self.point[1]}  ·  Arrow keys: 1px  ·  Shift: 10px'
            elif self.hover:
                hud = f'Cursor: {self.hover[0]}, {self.hover[1]}  ·  Click to select'
            else:
                hud = 'Click the target in the picture  ·  Arrow keys fine-tune'
            hud_font = QFont(theme.MONO_FONT); hud_font.setPixelSize(11)
            p.setFont(hud_font)
            hw = min(self.width() - 24, p.fontMetrics().horizontalAdvance(hud) + 18)
            pill = QRectF(10, self.height() - 32, hw, 22)
            p.setPen(QPen(QColor(237, 237, 237, 40), 1))
            p.setBrush(QColor(15, 15, 16, 215))
            p.drawRoundedRect(pill, 5, 5)
            p.setPen(QColor(theme.ACCENT if self.point else theme.TEXT_2))
            p.drawText(pill.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, hud)
        if self.hasFocus():
            p.setPen(QPen(QColor(theme.ACCENT), 2)); p.setBrush(Qt.BrushStyle.NoBrush); p.drawRect(self.rect().adjusted(1, 1, -2, -2))


STASH_STEPS = ('first', 'last', 'point', 'neutral', 'empty_3', 'slot', 'tab_3', 'empty_4', 'tab_4', 'tab_currency', 'done')
MERCHANT_STEPS = ('merchant_first', 'merchant_last', 'merchant_neutral', 'merchant_identity', 'merchant_empty', 'done')
COPY = {
    'window': ('Check the game window', 'Use Windowed Fullscreen, or maximize a window on a 1920 × 1080 monitor.', 'Check game window'),
    'first': ('Click the first Bases cell', 'Open an empty standard Bases tab and your empty inventory. Click the centre of the top-left stash cell in the picture.', 'Save first corner'),
    'last': ('Click the last Bases cell', 'Click the centre of the bottom-right cell of the same 12 × 12 stash grid.', 'Save last corner'),
    'point': ('Choose the crafting cell', 'Click one empty inventory cell. Each base will be crafted here.', 'Save crafting cell'),
    'neutral': ('Choose a clear resting spot', 'Click bare ground inside the game, away from the stash and inventory cells.', 'Save resting spot'),
    'empty_3': ('Record the empty Bases tab', 'Leave all 144 cells empty and clear the stash search. The check copies each cell; it moves no items.', 'Scan empty Bases'),
    'slot': ('Check the crafting cell', 'Keep the stash and empty inventory visible. The app checks the cell you chose.', 'Check empty cell'),
    'tab_3': ('Click your Bases tab', 'Open the tab for bases in PoE. Click its name in the picture; the check reads the selected tab live.', 'Check Bases tab'),
    'empty_4': ('Record the empty Results tab', 'Open Results and leave all 144 cells empty. Use a standard 12 × 12 tab.', 'Scan empty Results'),
    'tab_4': ('Click your Results tab', 'Open the tab for finished items in PoE. Click its name in the picture; the check reads the selected tab live.', 'Check Results tab'),
    'tab_currency': ('Click your Currency tab', 'Open your currency tab in PoE. Click its name in the picture; the check reads the selected tab live.', 'Check Currency tab'),
    'merchant_first': ('Click the first merchant cell', 'Open Faustus → Manage Shop → Shop and choose an empty tab. Click its top-left cell centre.', 'Save first corner'),
    'merchant_last': ('Click the last merchant cell', 'Click the bottom-right cell centre of the empty merchant grid.', 'Save last corner'),
    'merchant_neutral': ('Choose a clear resting spot', 'Click bare ground outside the merchant grid and inventory.', 'Save resting spot'),
    'merchant_identity': ('Record your Merchant tab', 'Keep the Merchant title, Shop, and your selected tab visible.', 'Record merchant panel'),
    'merchant_empty': ('Record the empty merchant tab', 'Keep every cell empty. This checks all 144 cells without listing or moving items.', 'Scan empty merchant'),
    'audit': ('Check the loaded Bases tab', 'Add at least one matching base and leave one cell empty. Open Bases; the app will read all 144 cells.', 'Check loaded grid'),
    'stock': ('Check the complete stash route', 'Leave your inventory empty. This switches between the saved tabs and reads stock without moving items.', 'Check stash route'),
    'merchant_stock': ('Check your Merchant tab', 'Open Faustus → Manage Shop → Shop and select your saved Merchant tab.', 'Check merchant stock'),
    'done': ('Saved and checked', 'You can continue. Use Back to review any position.', 'Checked'),
}


SHORT_LABELS = {
    'first': '1 First cell',
    'last': '2 Last cell',
    'point': '3 Craft cell',
    'neutral': '4 Rest spot',
    'empty_3': '5 Empty Bases',
    'slot': '6 Check cell',
    'tab_3': '7 Bases tab',
    'empty_4': '8 Empty Results',
    'tab_4': '9 Results tab',
    'tab_currency': '10 Currency tab',
    'merchant_first': '1 First cell',
    'merchant_last': '2 Last cell',
    'merchant_neutral': '3 Rest spot',
    'merchant_identity': '4 Panel check',
    'merchant_empty': '5 Empty scan',
    'audit': '1 Loaded Bases',
    'stock': '2 Full stash route',
    'merchant_stock': '3 Merchant tab',
}

CURRENCY_SHORT = {
    'transmutation': 'Transmutation',
    'alteration': 'Alteration',
    'augmentation': 'Augmentation',
    'regal': 'Regal',
    'scouring': 'Scouring',
    'alchemy': 'Alchemy',
    'chaos': 'Chaos',
    'exalted': 'Exalted',
    'annulment': 'Annulment',
}


def _set_prop(widget, name, value):
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    style = widget.style()
    if style:
        style.unpolish(widget)
        style.polish(widget)


def _set_role(widget, role):
    if widget.objectName() == role:
        return
    widget.setObjectName(role)
    style = widget.style()
    if style:
        style.unpolish(widget)
        style.polish(widget)


def _label(text='', role='subtitle'):
    label = QLabel(text); label.setWordWrap(True); label.setTextFormat(Qt.TextFormat.PlainText); label.setObjectName(role)
    return label


class _StatusLabel(QLabel):
    def __init__(self):
        super().__init__('')
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName('status')
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(str(text or '').strip()))


class StepChipStrip(QWidget):
    """Compact wrapping strip of sub-step status chips."""
    def __init__(self):
        super().__init__()
        self._items = []
        self._columns = 2
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(6)
        self._grid.setVerticalSpacing(6)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Maximum)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return hint.__class__(0, hint.height())

    def set_items(self, items):
        if items == self._items:
            return
        self._items = list(items)
        self._rebuild()

    def _target_cols(self):
        n = len(self._items)
        if n <= 3: return max(1, n)
        w = self.width() if self.isVisible() else 800
        if n == 6: return 6 if w >= 720 else 3
        if n == 4: return 4 if w >= 560 else 2
        return max(2, min(5, max(1, w // 140)))

    def _rebuild(self):
        while self._grid.count():
            entry = self._grid.takeAt(0)
            w = entry.widget()
            if w:
                w.hide(); w.setParent(None); w.deleteLater()
        if not self._items:
            self.hide(); return
        cols = self._target_cols()
        self._columns = cols
        for idx, (text, state, tip) in enumerate(self._items):
            prefix = '✓ ' if state == 'done' else ''
            chip = QLabel(prefix + text)
            chip.setObjectName('substepChip')
            chip.setTextFormat(Qt.TextFormat.PlainText)
            chip.setProperty('state', state)
            chip.setMinimumWidth(0)
            if tip:
                chip.setToolTip(tip)
            self._grid.addWidget(chip, idx // cols, idx % cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._items and self._target_cols() != self._columns:
            self._rebuild()


class ClusterCalibration(QWidget):
    """Drop-in stage widget. Owner supplies inventory, state_data, cluster_save.

    `close_pending` cancels and returns True while a worker is still unwinding.
    No screenshot, queued operation, or unaccepted candidate counts as readiness.
    """
    def __init__(self, owner, kind='game', *, backend=perform_calibration):
        super().__init__(); self.owner, self.kind, self.backend = owner, kind, backend
        self.required = None; self.worker = None; self.stop = threading.Event(); self.remaining = 0
        self.task = None; self.pending_result = None; self.pending_error = ''; self.frame = None; self.candidate = None
        self.guard = None; self.point = None; self._loading = False
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if kind == 'game': self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.card = QFrame(); self.card.setObjectName('setupCard')
        outer.addWidget(self.card)
        layout = QVBoxLayout(self.card); layout.setContentsMargins(16, 14, 16, 14); layout.setSpacing(10)
        heading = QHBoxLayout(); heading.setSpacing(8)
        self.step_badge = _label('', 'badge'); self.step_badge.setWordWrap(False)
        heading.addWidget(self.step_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title = _label('', 'heading'); heading.addWidget(self.title, 1)
        self.state_badge = _label('', 'badge'); self.state_badge.setWordWrap(False)
        heading.addWidget(self.state_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.currency_icon = QLabel(); self.currency_icon.setFixedSize(40, 40); heading.addWidget(self.currency_icon)
        layout.addLayout(heading)
        self.substeps_bar = StepChipStrip(); layout.addWidget(self.substeps_bar)
        self.instruction = _label(); layout.addWidget(self.instruction)
        self.picture_hint = _label('', 'muted'); layout.addWidget(self.picture_hint)
        self.picker = ScreenshotPicker(); self.picker.picked.connect(self.picked); layout.addWidget(self.picker, 1)
        self.status = _StatusLabel(); self.status.setAccessibleName('Calibration result'); layout.addWidget(self.status)
        actions = QBoxLayout(QBoxLayout.Direction.LeftToRight); actions.setSpacing(8); self.actions = actions
        self.back = QPushButton('Previous step'); self.back.setIcon(icon('chevron-left')); self.back.clicked.connect(self.go_back)
        self.back.setToolTip('Go back to the previous calibration step')
        self.capture = QPushButton('Take picture'); self.capture.setIcon(icon('positions')); self.capture.clicked.connect(self.recapture)
        self.primary = QPushButton(); self.primary.setObjectName('primary'); self.primary.clicked.connect(self.act)
        self.cancel_button = QPushButton('Cancel'); self.cancel_button.setObjectName('stop'); self.cancel_button.clicked.connect(self.cancel)
        self._actions_spacer = QWidget(); self._actions_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        for button in (self.back, self.capture, self.primary, self.cancel_button):
            button.setMinimumHeight(34)
        actions.addWidget(self.back)
        actions.addWidget(self.capture)
        actions.addWidget(self._actions_spacer, 1)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.primary)
        layout.addLayout(actions)
        self.timer = QTimer(self); self.timer.setInterval(1000); self.timer.timeout.connect(self.tick)
        self.stop_timer = QTimer(self); self.stop_timer.setInterval(70); self.stop_timer.timeout.connect(self.check_stop)
        self.refresh()

    @property
    def state(self): return self.owner.inventory

    @property
    def saved(self): return calibration(self.state)

    @property
    def busy(self): return self.worker is not None or self.remaining > 0

    @property
    def ready(self): return not self.issues()

    def issues(self): return calibration_issues(self.state, self.kind, getattr(self.owner, 'state_data', None), self.required)

    def _picture_cache(self):
        # Screen pictures are session-only aids, not calibration evidence or
        # shipped profile data. Different panels keep separate full frames.
        cache = getattr(self.owner, '_cluster_picture_cache', None)
        if cache is None:
            cache = {}; self.owner._cluster_picture_cache = cache
        return cache

    def _sync_picture(self):
        viewport = self.state.get('workflow_config', {}).get('viewport') or {}
        def matches(frame):
            captured = (frame or {}).get('viewport') or {}
            return bool(frame and frame.get('image') and viewport and
                        all(captured.get(key) == viewport.get(key) for key in ('origin', 'size', 'bounds')))
        cache = self._picture_cache()
        for key in tuple(cache):
            if not matches(cache[key]): del cache[key]
        if self.frame and not matches(self.frame):
            self.frame = None; self.point = None
            if self.candidate is None: self._show_frame()
        if self.frame is None:
            cached = cache.get(self.kind)
            if cached is None and self.kind == 'stash': cached = cache.get('game')
            if cached is not None:
                self.frame = copy.deepcopy(cached)
                if self.candidate is None: self._show_frame()
        if self.frame:
            # A repeated window check can update only the observation timestamp.
            # Identical physical geometry still uses the same picture correctly.
            self.frame['viewport'] = copy.deepcopy(viewport)

    def _remember_picture(self, result):
        self.frame = copy.deepcopy(result)
        self._picture_cache()[self.kind] = copy.deepcopy(result)

    def set_required_currencies(self, keys):
        old = self.required
        self.required = [key for key in CURRENCIES if key in keys]
        if old is not None and old != self.required and self.step == 'done' and not self.busy:
            for key in self.required:
                if calibration_issues(self.state, 'currency', getattr(self.owner, 'state_data', None), [key]):
                    self.saved.setdefault('steps', {})['currency'] = 'currency:' + key; break
        self.refresh()

    def steps(self):
        if self.kind == 'game': return ('window', 'done')
        if self.kind == 'stash': return STASH_STEPS
        if self.kind == 'merchant': return MERCHANT_STEPS
        if self.kind == 'stock': return ('audit', 'stock') + (('merchant_stock',) if self.state.get('workflow_config', {}).get('sell') else ()) + ('done',)
        if self.kind == 'currency':
            from .onboarding import required_currencies
            keys = self.required if self.required is not None else required_currencies(self.state)
            return tuple('currency:' + key for key in CURRENCIES if key in keys) + ('done',)
        raise ValueError('Unknown calibration kind')

    @property
    def step(self):
        steps = self.steps(); value = self.saved.get('steps', {}).get(self.kind, steps[0])
        return value if value in steps else steps[0]

    def _next(self):
        steps = self.steps(); self.saved.setdefault('steps', {})[self.kind] = steps[min(steps.index(self.step)+1, len(steps)-1)]

    def _changed(self):
        callback = getattr(self.owner, 'cluster_changed', None)
        if callback: callback()

    def _allowed(self):
        if self.busy or getattr(self.owner, 'running', False) or getattr(self.owner, 'workflow_busy', False): return False
        active = getattr(self.owner, 'active_capture', None)
        if active is not None and active is not self: return False
        flow = self.state.get('workflow') or {}
        if flow.get('job') or flow.get('suspended_craft') or flow.get('status') in ('starting', 'running', 'waiting', 'pausing'):
            self.status.setText('Pause and finish or recover the current item before changing calibration.'); return False
        from .inventory_refill import SAFE_PHASES
        if self.state.get('transfer_session', {}).get('phase') not in SAFE_PHASES:
            self.status.setText('Finish or recover the inventory item before changing calibration.'); return False
        if self.state.get('merchant_listing', {}).get('phase') not in (None, 'complete', 'returned', 'sold', 'skipped'):
            self.status.setText('Finish or recover the merchant item before changing calibration.'); return False
        return True

    def _commit(self, change):
        before = copy.deepcopy(self.state); main_before = copy.deepcopy(getattr(self.owner, 'state_data', {}))
        try:
            change()
            save = getattr(self.owner, 'cluster_save', None)
            if not save or save() is False: raise ValueError('Setup could not be saved. Your previous positions were kept; try again.')
        except Exception as exc:
            self.state.clear(); self.state.update(before)
            if hasattr(self.owner, 'state_data'): self.owner.state_data.clear(); self.owner.state_data.update(main_before)
            self.refresh(); self.status.setText(str(exc)); return False
        self.refresh(); self._changed(); return True

    def _substep_items(self, step):
        steps = [s for s in self.steps() if s != 'done']
        if self.kind == 'game' or not steps:
            return []
        current_idx = len(steps) if step == 'done' else steps.index(step)
        items = []
        for idx, s in enumerate(steps):
            if s.startswith('currency:'):
                key = s.split(':', 1)[1]
                ev = self.saved.get('currencies', {}).get(key, {})
                done = idx < current_idx or (bool(ev.get('checked')) and (ev.get('count') or 0) > 0)
                state = 'active' if idx == current_idx else ('done' if done else 'pending')
                short = CURRENCY_SHORT.get(key, CURRENCIES[key][0])
                text = f"{short} ({ev['count']})" if state == 'done' and ev.get('count') else short
                items.append((text, state, CURRENCIES[key][0]))
            else:
                state = 'done' if idx < current_idx else ('active' if idx == current_idx else 'pending')
                items.append((SHORT_LABELS.get(s, s), state, COPY.get(s, (s,))[0]))
        return items

    def _saved_markers(self, step):
        markers = []
        if self.kind == 'stash' and step in ('last', 'point', 'neutral'):
            first = (self.state.get('grid') or {}).get('first')
            if valid_point(first) and first != [0, 0]:
                markers.append((first, 'First', theme.POSITIVE))
            if step in ('point', 'neutral'):
                last = (self.state.get('grid') or {}).get('last')
                if valid_point(last) and last != [0, 0]:
                    markers.append((last, 'Last', theme.POSITIVE))
            if step == 'neutral':
                pt = (self.state.get('transfer_setup') or {}).get('point')
                if valid_point(pt):
                    markers.append((pt, 'Craft', theme.POSITIVE))
        elif self.kind == 'merchant' and step in ('merchant_last', 'merchant_neutral'):
            mgrid = (self.state.get('merchant') or {}).get('grid') or {}
            first = mgrid.get('first')
            if valid_point(first) and first != [0, 0]:
                markers.append((first, 'First', theme.POSITIVE))
            if step == 'merchant_neutral':
                last = mgrid.get('last')
                if valid_point(last) and last != [0, 0]:
                    markers.append((last, 'Last', theme.POSITIVE))
        elif self.kind == 'currency':
            for key, ev in (self.saved.get('currencies') or {}).items():
                if ev.get('checked') and valid_point(ev.get('point')) and step != 'currency:' + key:
                    markers.append((ev['point'], CURRENCY_SHORT.get(key, key), theme.POSITIVE))
        return markers

    def refresh(self):
        if self._loading: return
        self._loading = True
        try:
            self._sync_picture()
            step = self.step
            steps = [s for s in self.steps() if s != 'done']
            no_recipe_currency = (self.kind == 'currency' and not steps)
            if step.startswith('currency:'):
                key = step.split(':', 1)[1]; title = 'Locate ' + CURRENCIES[key][0]
                instruction = ('Click the centre of this stack in the picture, then check it.' if self.frame else
                               'Put the required currencies in your currency tab. Take one picture, then click this stack.')
                action = 'Check this currency'
            elif no_recipe_currency:
                title = 'Choose a recipe first'
                instruction = 'Go back to Recipes and select at least one finished product so the app knows which currencies you need.'
                action = 'Checked'
            else: title, instruction, action = COPY[step]
            self.title.setText(title); self.instruction.setText(instruction)
            reviewing = self.candidate is not None
            if reviewing:
                if step.startswith('tab_'):
                    role = {'tab_3': 'Bases', 'tab_4': 'Results', 'tab_currency': 'Currency'}[step]
                    self.instruction.setText(f'Is your {role} tab selected in this picture?')
                    action = 'Use this tab'
                else:
                    self.instruction.setText('Confirm this is the requested empty area, with no tooltip or search highlight.' if step != 'merchant_identity' else
                                             'Confirm the title says Merchant, Shop is selected, and your chosen tab is open.')
                    action = 'Use this picture'
            active = self.busy; point_step = step in ('first', 'last', 'point', 'neutral', 'merchant_first', 'merchant_last', 'merchant_neutral') or step.startswith(('tab_', 'currency:'))
            self.primary.setText(action); self.primary.setEnabled(not active and step != 'done' and
                (reviewing or not point_step or self.point is not None))
            locked = getattr(self.owner, 'running', False) or getattr(self.owner, 'workflow_busy', False) or getattr(self.owner, 'active_capture', None) not in (None, self)
            if locked: self.primary.setEnabled(False)
            self.back.setEnabled(not active and self.steps().index(step) > 0)
            self.back.setVisible(self.steps().index(step) > 0)
            self.capture.setVisible(point_step or reviewing)
            self.capture.setText('Retake picture' if self.frame or reviewing else 'Take picture')
            self.capture.setToolTip('Optional: replace this picture if the panel or positions changed.'
                                    if self.frame or reviewing else 'Capture the panel once, then reuse its picture for the next positions.')
            # Highlight Take picture as the primary CTA until a picture exists.
            need_picture_first = point_step and not reviewing and not self.frame
            _set_role(self.capture, 'primary' if need_picture_first else '')
            self.capture.setIcon(icon('positions', theme.ON_ACCENT, theme.ON_ACCENT) if need_picture_first else icon('positions'))
            _set_role(self.primary, '' if (need_picture_first or step == 'done') else 'primary')
            self.picture_hint.setVisible(point_step and not reviewing)
            if self.frame:
                if step.startswith('tab_'):
                    hint = 'Use this tab row. Retake only if the tab names moved.'
                elif self.kind == 'currency':
                    hint = 'One picture covers all stacks. Retake only if you move or add a stack.'
                elif self.kind == 'stash':
                    hint = 'Use this picture if stash and inventory are visible. Retake only if the panel changed.'
                else:
                    hint = 'Use this picture for the next positions. Retake only if the panel changed.'
            else:
                hint = 'One picture is enough for this panel’s positions.'
            self.picture_hint.setText(hint)
            self.capture.setEnabled(not active and not locked)
            self.cancel_button.setVisible(active); self.picker.setEnabled(not active)
            self.picker.interactive = point_step and not reviewing
            viewport = self.state.get('workflow_config', {}).get('viewport') or {}
            self.picker.highlight = inventory_region(viewport) if step == 'point' and valid_point(viewport.get('origin')) else None
            self.picker.view_region = None
            self.picker.grid_anchor = None
            if not reviewing:
                if step == 'last':
                    first = (self.state.get('grid') or {}).get('first')
                    if valid_point(first) and first != [0, 0]: self.picker.grid_anchor = first
                elif step == 'merchant_last':
                    first = ((self.state.get('merchant') or {}).get('grid') or {}).get('first')
                    if valid_point(first) and first != [0, 0]: self.picker.grid_anchor = first
            self.picker.named_markers = [] if reviewing else self._saved_markers(step)
            self.picker.point = list(self.point) if (self.point and not reviewing) else None
            if step.startswith('tab_') and not reviewing:
                from .inventory_refill import tab_name_region
                try:
                    x, y, width, height = tab_name_region(self.state)
                    self.picker.highlight = [x, y, width, height]
                    self.picker.view_region = [x-16, y-40, width+32, height+120]
                except (ValueError, KeyError, TypeError): pass
            self.picker.setAccessibleName('Enlarged stash tab row. Click a tab name; arrow keys adjust the position.'
                if step.startswith('tab_') and not reviewing else 'Game screenshot. Click a location; arrow keys move one pixel, Shift moves ten.')
            self.picker.update()
            self.picker.setVisible((self.kind not in ('game', 'stock') and not no_recipe_currency) or reviewing or self.frame is not None)
            self.substeps_bar.set_items(self._substep_items(step))
            eff_w = self.width() if self.isVisible() else 800
            self.substeps_bar.setVisible(eff_w >= 520 and bool(self.substeps_bar._items))
            # Update compact step & status badges and card border tone.
            if self.kind == 'game':
                self.step_badge.setVisible(False)
            elif steps:
                self.step_badge.setVisible(True)
                unit = 'Orb' if self.kind == 'currency' else ('Check' if self.kind == 'stock' else 'Step')
                if step == 'done':
                    self.step_badge.setText(f'{len(steps)} of {len(steps)} done')
                    _set_prop(self.step_badge, 'tone', 'success')
                else:
                    self.step_badge.setText(f'{unit} {steps.index(step) + 1} of {len(steps)}')
                    _set_prop(self.step_badge, 'tone', 'active')
            else:
                self.step_badge.setVisible(False)
            issues = self.issues()
            if active:
                badge_text, badge_tone, card_tone = 'Checking...', 'active', 'accent'
            elif reviewing:
                badge_text, badge_tone, card_tone = 'Review picture', 'active', 'accent'
            elif no_recipe_currency:
                badge_text, badge_tone, card_tone = 'Needs recipe', 'error', ''
            elif step == 'done' and not issues:
                badge_text, badge_tone, card_tone = 'Verified', 'success', 'success'
            elif need_picture_first:
                badge_text, badge_tone, card_tone = 'Take picture first', 'active', ''
            elif point_step and self.point is None:
                badge_text, badge_tone, card_tone = 'Click on picture', 'active', ''
            elif point_step and self.point is not None:
                badge_text, badge_tone, card_tone = 'Ready to save', 'success', 'accent'
            else:
                badge_text, badge_tone, card_tone = 'Action needed', 'active', ''
            self.state_badge.setText(badge_text)
            _set_prop(self.state_badge, 'tone', badge_tone)
            _set_prop(self.card, 'tone', card_tone)
            self.currency_icon.hide()
            if step.startswith('currency:'):
                evidence = self.saved.get('currencies', {}).get(step.split(':', 1)[1], {})
                if evidence.get('image'):
                    pixmap = QPixmap(); pixmap.loadFromData(base64.b64decode(evidence['image']), 'PNG')
                    self.currency_icon.setPixmap(pixmap.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatio)); self.currency_icon.show()
            if step == 'done': self.status.setText(issues[0] if issues else 'Saved. No crafting has started.')
            self.status.setVisible(bool(self.status.text().strip()))
        finally: self._loading = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 520
        self.actions.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self._actions_spacer.setVisible(not narrow)
        self.substeps_bar.setVisible((not narrow) and bool(self.substeps_bar._items))
        self.picker.setMinimumHeight(190 if narrow else 245)

    def recapture(self):
        if not self._allowed(): return
        if self.candidate is not None:
            task = self.candidate['task']; self.point = self.candidate['result']['candidate'].get('point')
            self.candidate = None; self._show_frame(); self.refresh(); self.begin(task)
        else: self.begin('screen')

    def picked(self, point):
        if self.busy: return
        if self.step.startswith('tab_'):
            try: self._check_tab_point(point)
            except (ValueError, KeyError, TypeError):
                self.point = None; self.picker.point = None; self.refresh()
                self.status.setText('Click the tab name inside the gold box above the item grid.'); return
            self.point = point; self.status.setText('Tab name selected. Check it to continue.'); self.refresh(); return
        self.point = point; self.status.setText(f'Chosen position: {point[0]}, {point[1]} · arrow keys fine-tune it'); self.refresh()

    def _check_tab_point(self, point):
        from .inventory_refill import header_rect, tab_name_region
        x, y, width, height = tab_name_region(self.state)
        if not x <= point[0] < x+width or not y <= point[1] < y+height:
            raise ValueError('Click the tab name inside the gold box above the item grid.')
        return header_rect(self.state, point)

    def go_back(self):
        if not self._allowed(): return
        steps = self.steps(); index = steps.index(self.step)
        if not index: return
        self.candidate = None; self.point = None
        self._commit(lambda: self.saved.setdefault('steps', {}).__setitem__(self.kind, steps[index-1]))
        self._show_frame()

    def _show_frame(self):
        if self.frame: self.picker.set_frame(self.frame['image'], self.frame['viewport']['origin'])
        else: self.picker.set_frame(None)

    def act(self):
        if not self._allowed(): return
        if self.candidate is not None: self.accept_candidate(); return
        step = self.step
        if step in ('first', 'last', 'point', 'neutral', 'merchant_first', 'merchant_last', 'merchant_neutral'):
            self.store_point(step, self.point); return
        self.begin(step)

    def store_point(self, step, point):
        if not self._allowed(): return False
        if not valid_point(point) or not self.frame:
            self.status.setText('Take a picture and click the requested location first.'); return False
        bounds = self.frame['viewport']['bounds']; viewport = self.state.get('workflow_config', {}).get('viewport')
        if self.frame['viewport'] != viewport:
            self.status.setText('This picture belongs to an older game position. Take a new picture.'); return False
        if not bounds[0] <= point[0] < bounds[2] or not bounds[1] <= point[1] < bounds[3]:
            self.status.setText('Choose a position inside the game window.'); return False
        def change():
            if step in ('first', 'last'):
                grid = self.state.setdefault('grid', {'first': [0, 0], 'last': [0, 0]})
                grid[step] = list(point)
                if step == 'last': Grid(tuple(grid['first']), tuple(grid['last'])).validate()
                for key in ('empty_reference', 'refill_tabs', 'refill_setup', 'setup_audit'): self.state.pop(key, None)
                self.state.setdefault('transfer_setup', {}).pop('reference', None); self.saved.pop('empty_tabs', None)
            elif step in ('point', 'neutral'):
                if step == 'point': validate_inventory_point(point, self.state['grid'], viewport)
                setup = self.state.setdefault('transfer_setup', {}); setup[step] = list(point); setup.pop('reference', None)
                if step == 'neutral':
                    from .inventory_transfer import setup_geometry
                    setup_geometry(self.state)
                self.state.pop('setup_audit', None)
            else:
                key = step[len('merchant_'):]; merchant = self.state.setdefault('merchant', {})
                merchant.update(tab='5', window_rect=bounds)
                if key in ('first', 'last'):
                    merchant.setdefault('grid', {'first': [0, 0], 'last': [0, 0]})[key] = list(point)
                    if key == 'last': Grid(tuple(merchant['grid']['first']), tuple(merchant['grid']['last'])).validate()
                else:
                    merchant['neutral'] = list(point)
                    from .merchant import merchant_grid
                    merchant_grid(merchant)
                for field in ('identity', 'empty_reference', 'snapshot'): merchant.pop(field, None)
            self._next()
        success = self._commit(change)
        if success:
            self.point = None; self.picker.point = None; self.status.setText('Position saved.'); self.refresh()
        return success

    def begin(self, task):
        if not self._allowed() or task == 'done': return
        try:
            viewport = (detect_viewport() if task == 'window' else
                        validate_viewport(self.state.get('workflow_config', {}).get('viewport')))
            if task.startswith(('tab_', 'currency:')) and not valid_point(self.point):
                raise ValueError('Take a picture and choose the requested location first.')
            if task.startswith(('tab_', 'currency:')):
                if not self.frame or self.frame['viewport'] != viewport:
                    raise ValueError('Take a new picture for this game position, then choose the location.')
                left, top, right, bottom = viewport['bounds']
                if not left <= self.point[0] < right or not top <= self.point[1] < bottom:
                    raise ValueError('Choose a position inside the game window.')
                if task.startswith('tab_'):
                    self._check_tab_point(self.point)
            access = getattr(self.owner, 'ensure_game_access', None)
            if access is not None and not access(): return
            from .inventory_setup import focus_preserving_geometry
            self.status.setText('Switching to PoE…')
            focus_preserving_geometry(viewport['bounds'])
            self.task, self.remaining = task, 1
            self.stop = threading.Event()
            self.guard = guard_inputs(self.state); self.currency_guard = copy.deepcopy(getattr(self.owner, 'state_data', {}).get('currencies'))
            self.owner.active_capture = self
            self.timer.start(250); self.stop_timer.start(); self.refresh()
            self._countdown_message(); self._changed()
        except Exception as exc: self.status.setText(str(exc))

    def _countdown_message(self):
        self.status.setText('PoE is ready. Starting the check… F8 cancels.')

    def tick(self):
        if self.stop.is_set(): self.cancel(); return
        if self.remaining <= 0: return
        self.remaining -= 1
        if self.remaining > 0:
            self._countdown_message(); return
        self.timer.stop()
        self.worker = CalibrationWorker(self.state, self.task, self.stop, self.point, self.backend)
        self.worker.message.connect(self.status.setText); self.worker.completed.connect(self._completed)
        self.worker.finished.connect(self._finished); self.refresh(); self.status.setText('Checking… Keep the game visible. F8 stops.'); self.worker.start()

    def check_stop(self):
        from .windows import key_pressed
        if key_pressed('F8') or key_pressed('ESCAPE'): self.cancel()

    def _completed(self, result, error): self.pending_result, self.pending_error = result, error

    def _release(self):
        self.timer.stop(); self.stop_timer.stop(); self.remaining = 0
        if getattr(self.owner, 'active_capture', None) is self: self.owner.active_capture = None

    def _finished(self):
        worker, self.worker = self.worker, None
        if worker: worker.deleteLater()
        result, error = self.pending_result, self.pending_error; self.pending_result, self.pending_error = None, ''
        self._release()
        if self.stop.is_set(): self.refresh(); self.status.setText('Cancelled. Saved positions were kept.'); self._changed(); return
        if error or result is None:
            self.refresh(); self.status.setText(error or 'No result returned. Try again.'); self._changed()
            self._notify('Setup needs attention', self.status.text(), failed=True); return
        if guard_inputs(self.state) != self.guard or getattr(self.owner, 'state_data', {}).get('currencies') != self.currency_guard:
            self.refresh(); self.status.setText('Setup changed during the check. Retake the picture or run the check again.'); self._changed()
            self._notify('Setup needs attention', self.status.text(), failed=True); return
        applied = self.apply_result(self.task, result)
        if applied is False or (self.task == 'audit' and not (result.get('snapshot', {}).get('visual_audit') or {}).get('passed')):
            self._notify('Setup needs attention', self.status.text(), failed=True); return
        if self.task in ('window', 'screen'):
            title, message = 'Your picture is ready', 'Return to setup to choose the marked positions.'
        elif self.candidate is not None:
            title, message = 'Setup check finished', 'Return to setup to review and confirm the picture.'
        else:
            title, message = 'Setup check saved', 'Return to setup for the next step.'
        self._notify(title, message)

    def _notify(self, title, message, *, failed=False):
        callback = getattr(self.owner, 'cluster_notify', None)
        if callback: callback(title, message, failed=failed)

    def apply_result(self, task, result):
        try: return self._apply_result(task, result)
        except Exception as exc:
            self.candidate = None; self.refresh(); self.status.setText(str(exc)); self._changed()
            return False

    def _apply_result(self, task, result):
        if task in ('window', 'screen'):
            validate_viewport(result['viewport'])
            image = QImage.fromData(base64.b64decode(result['image'], validate=True), 'PNG')
            if image.isNull() or [image.width(), image.height()] != SUPPORTED_SIZE:
                raise ValueError('The game picture is incomplete. Keep the 1920 × 1080 game monitor visible and try again.')
            def change():
                old = self.state.setdefault('workflow_config', {}).get('viewport')
                viewport = copy.deepcopy(result['viewport'])
                # Ignore capture timestamps when deciding whether coordinates changed.
                changed = old and any(old.get(key) != viewport.get(key) for key in ('origin', 'size', 'bounds'))
                self.state['workflow_config']['viewport'] = viewport
                self.saved['window_checked'] = copy.deepcopy(viewport)
                if changed:
                    for key in ('empty_reference', 'refill_tabs', 'refill_setup', 'setup_audit'): self.state.pop(key, None)
                    self.state.setdefault('transfer_setup', {}).pop('reference', None)
                    for key in ('empty_tabs', 'currencies'): self.saved.pop(key, None)
                    for key in ('identity', 'empty_reference', 'snapshot'): self.state.setdefault('merchant', {}).pop(key, None)
                    self.state['workflow_config'].pop('navigation_anchors', None)
                    self.saved.setdefault('steps', {}).update(stash='first', merchant='merchant_first', stock='audit')
                    self.saved['steps'].pop('currency', None)
                if task == 'window': self._next()
            if self._commit(change):
                self._remember_picture(result); self.point = None; self._show_frame(); self.refresh()
                self.status.setText('Game window checked: 1920 × 1080.' if task == 'window' else 'Picture captured. Click the requested location.')
                return True
            return False
        if 'candidate' in result:
            self.candidate = dict(task=task, result=copy.deepcopy(result), guard=guard_inputs(self.state))
            candidate = result['candidate']
            if task == 'merchant_identity':
                images = [QImage.fromData(base64.b64decode(candidate[key]['image']), 'PNG') for key in ('title', 'tabs')]
                combined = QImage(max(i.width() for i in images), sum(i.height() for i in images)+12, QImage.Format.Format_RGB32)
                combined.fill(QColor(theme.SIDE)); painter = QPainter(combined); y = 0
                for image in images: painter.drawImage(0, y, image); y += image.height()+12
                painter.end(); encoded = encode_image(combined)
            else: encoded = candidate['image']
            self.picker.set_frame(encoded, interactive=False); self.point = None; self.refresh(); self.status.setText('Review the captured picture before saving.'); self._changed(); return True
        def change():
            if task.startswith('currency:'):
                key = result['currency']; evidence = copy.deepcopy(result['evidence'])
                if key != task.split(':', 1)[1] or evidence.get('window_rect') != self.state['workflow_config']['viewport']['bounds'] or not valid_point(evidence.get('point')) or evidence.get('count', 0) <= 0:
                    raise ValueError('The currency check did not match this position. Try again.')
                for data in (self.owner.state_data, self.state.setdefault('craft_config', {})):
                    config = data.setdefault('currencies', {}).setdefault(key, {'positions': [], 'limit': 0})
                    old = [p for p in config.get('positions', []) if valid_point(p)]
                    config['positions'] = [evidence['point']] + [p for p in old[1:] if p != evidence['point']]
                if self.frame:
                    image = QImage.fromData(base64.b64decode(self.frame['image']), 'PNG'); origin = self.frame['viewport']['origin']
                    evidence['image'] = encode_image(image.copy(evidence['point'][0]-origin[0]-24, evidence['point'][1]-origin[1]-24, 48, 48))
                self.saved.setdefault('currencies', {})[key] = evidence; self._next()
            elif task == 'audit':
                snapshot = copy.deepcopy(result['snapshot']); audit = snapshot.get('visual_audit') or {}
                self.state.setdefault('snapshots', {})['3'] = snapshot
                self.state['empty_reference'].update(verified=bool(audit.get('passed')), last_audit=audit)
                self.state.pop('setup_audit', None)
                if audit.get('passed'): self._next()
            elif task == 'stock':
                from .cluster_stock import validate_stock_result
                validate_stock_result(result, self.state)
                self.state['snapshots'] = copy.deepcopy(result['snapshots']); self.state['setup_audit'] = copy.deepcopy(result['setup_audit']); self._next()
            elif task == 'merchant_stock':
                _complete_snapshot(result['merchant_snapshot']); self.state['merchant']['snapshot'] = copy.deepcopy(result['merchant_snapshot']); self._next()
            else: raise ValueError('Unexpected check result.')
        if self._commit(change):
            self.point = None; self.picker.point = None; self.refresh()
            self.status.setText((result.get('snapshot', {}).get('visual_audit') or {}).get('note', 'Checked and saved.'))
            return True
        return False

    def accept_candidate(self):
        if not self._allowed() or not self.candidate: return
        pending = self.candidate; task = pending['task']; candidate = copy.deepcopy(pending['result']['candidate'])
        def change():
            if pending['guard'] != guard_inputs(self.state): raise ValueError('The setup changed. Capture this picture again.')
            expected_grid = self.state['merchant']['grid'] if task.startswith('merchant_') else self.state['grid']
            if candidate.get('grid') != expected_grid or candidate.get('window_rect') != self.state['workflow_config']['viewport']['bounds']:
                raise ValueError('This picture does not match the current game position. Capture again.')
            candidate['accepted'] = True
            if task.startswith('empty_'):
                role = task.split('_', 1)[1]; _complete_snapshot(pending['result']['empty_snapshot'], require_empty=True)
                self.saved.setdefault('empty_tabs', {})[role] = candidate
                if role == '3': self.state['empty_reference'] = copy.deepcopy(candidate)
                self.state.pop('setup_audit', None)
            elif task == 'slot':
                setup = self.state['transfer_setup']
                if candidate.get('point') != setup.get('point') or candidate.get('neutral') != setup.get('neutral'): raise ValueError('The inventory position changed. Capture again.')
                setup['reference'] = candidate; self.state.pop('setup_audit', None)
            elif task.startswith('tab_'):
                from .inventory_refill import decode_header, selected_tab
                role = task[4:]; refs = copy.deepcopy(self.state.get('refill_tabs') or {}); refs[role] = candidate
                if selected_tab((decode_header(candidate), decode_header(candidate)), refs) != role: raise ValueError('This selected tab looks the same as another tab. Capture it again.')
                self.state['refill_tabs'] = refs
                self.state['refill_setup'] = dict(points={key: ref['point'] for key, ref in refs.items()}, grid=copy.deepcopy(self.state['grid']), window_rect=candidate['window_rect'])
                self.state.pop('setup_audit', None)
            elif task == 'merchant_identity': self.state['merchant']['identity'] = candidate
            elif task == 'merchant_empty':
                _complete_snapshot(pending['result']['empty_snapshot'], require_empty=True)
                self.state['merchant']['empty_reference'] = candidate
            else: raise ValueError('Unknown picture type.')
            self._next()
        if self._commit(change):
            self.candidate = None; self.point = None; self._show_frame(); self.refresh(); self.status.setText('Picture checked and saved.'); self._changed()

    def cancel(self):
        self.stop.set(); self.timer.stop(); self.remaining = 0
        if self.worker is not None: self.status.setText('Stopping and releasing copy keys…'); return
        self._release(); self.refresh(); self.status.setText('Cancelled. Saved positions were kept.'); self._changed()

    def close_pending(self):
        if self.busy: self.cancel()
        return self.busy
