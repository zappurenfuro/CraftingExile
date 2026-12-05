from __future__ import annotations

import copy
import json
import os
import sys
import threading
import time
from dataclasses import asdict, is_dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, QObject, QRect, QPoint, QEvent
from PySide6.QtGui import QColor, QPainter, QPen, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QDialog, QVBoxLayout, QHBoxLayout,
    QGridLayout, QFormLayout, QLabel, QPushButton, QComboBox, QLineEdit,
    QCheckBox, QSpinBox, QDoubleSpinBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QAbstractItemView, QListWidget, QListWidgetItem, QTabWidget,
    QPlainTextEdit, QFileDialog, QMessageBox, QInputDialog, QSplitter,
    QGroupBox, QDialogButtonBox, QProgressBar, QScrollArea, QMenu, QSizePolicy,
)

from . import __version__
from .storage import (CURRENCIES, METHODS, asset_path, data_path, load_state,
                      save_state, default_recipe, import_recipe, import_original_config, atomic_json)
from .core import parse_item, evaluate, validate_recipe, chain_points
from .windows import WindowsBackend, cursor_position, key_pressed, foreground_is_game, foreground_window
from .runner import run_craft, ReplayBackend
from .locations import LocationOverlay, location_markers


from .theme import STYLE
from .run_widgets import CurrencyUsage


def button(text, callback=None, kind=None):
    b = QPushButton(text)
    if callback: b.clicked.connect(callback)
    if kind: b.setObjectName(kind)
    # Mouse clicks do not leave a focus ring behind; keyboard focus still shows one.
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    return b


def spin(value=1, maximum=100000, minimum=0):
    s = QSpinBox(); s.setRange(minimum, maximum); s.setValue(int(value)); return s


def decimal(value=1, maximum=100000, minimum=0):
    s = QDoubleSpinBox(); s.setDecimals(3); s.setRange(minimum, maximum); s.setValue(float(value)); return s


def warn(parent, message):
    QMessageBox.warning(parent, "Crafting Exile", str(message))


class Events(QObject):
    received = Signal(dict)


class RuleTable(QTableWidget):
    def __init__(self):
        super().__init__(0, 6)
        self.setHorizontalHeaderLabels(["Mod", "Value ≥", "Tier ≤", "Weight", "Affix", "Group"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate([0, 78, 62, 65, 58, 58]):
            if i: self.setColumnWidth(i, width)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setMinimumHeight(150)
        self.setToolTip("Double-click to edit. Value supports >=, <=, >, <, = and comma-separated thresholds.\nTier 1 is best. Blank value/tier accepts any. In group mode, all rows in any one numbered group must match.")
        self.verticalHeader().setDefaultSectionSize(32)

    def set_rules(self, rules):
        self.setRowCount(0)
        for rule in rules: self.add_rule(rule)

    def add_rule(self, rule):
        i = self.rowCount(); self.insertRow(i)
        vals = [rule.get(k, default) for k, default in
                [("text", ""), ("value", ""), ("tier", ""), ("weight", 1), ("affix", ""), ("group", 1)]]
        for j, val in enumerate(vals): self.setItem(i, j, QTableWidgetItem(str(val)))

    def rules(self):
        result = []
        for i in range(self.rowCount()):
            values = [self.item(i, j).text().strip() if self.item(i,j) else "" for j in range(6)]
            if values[0]:
                result.append(dict(zip(["text","value","tier","weight","affix","group"],values)))
        return result

    def remove_selected(self):
        for row in sorted({x.row() for x in self.selectedIndexes()}, reverse=True): self.removeRow(row)

    def next_group(self):
        nums = [int(r["group"]) for r in self.rules() if str(r["group"]).isdigit()]
        return max(nums, default=0)+1


class PositionCapture(QDialog):
    picked = Signal(object)

    def __init__(self, parent, title="Set position"):
        super().__init__(parent)
        self.setWindowTitle(title); self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setModal(False); self.resize(340, 200)
        layout = QVBoxLayout(self); layout.setContentsMargins(24, 20, 24, 20); layout.setSpacing(8)
        self.count = QLabel("3"); self.count.setObjectName("countdown")
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(self.count)
        self.label = QLabel("Move the pointer to the target.\nPosition will be captured in 3 seconds.")
        self.label.setObjectName("subtitle")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter); layout.addWidget(self.label)
        layout.addSpacing(8)
        cancel = button("Cancel", self.reject); cancel.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout.addWidget(cancel)
        self.remaining=3
        self.timer=QTimer(self); self.timer.timeout.connect(self.tick); self.timer.start(1000)
        self.finished.connect(lambda _:self.timer.stop())

    def tick(self):
        self.remaining-=1
        if self.remaining<=0:
            self.timer.stop()
            self.picked.emit(list(cursor_position())); self.accept()
        else:
            self.count.setText(str(self.remaining))
            self.label.setText(f"Move the pointer to the target.\nCapturing in {self.remaining} seconds…")


class AreaOverlay(QDialog):
    selected = Signal(object)

    def __init__(self, parent):
        super().__init__(None)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint|Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        geometry = QRect()
        for screen in QApplication.screens(): geometry=geometry.united(screen.geometry())
        self.setGeometry(geometry); self.origin=None; self.end=None; self.native_origin=None

    def paintEvent(self,event):
        p=QPainter(self); p.fillRect(self.rect(), QColor(10,10,11,150))
        p.setPen(QColor("#ededed")); p.setFont(QFont("Segoe UI",16))
        p.drawText(self.rect(),Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignHCenter,
                   "\nDrag around the item grid · Escape cancels")
        if self.origin is not None and self.end is not None:
            rect=QRect(self.origin,self.end).normalized()
            p.fillRect(rect,QColor(216,189,131,40)); p.setPen(QPen(QColor("#d8bd83"),2)); p.drawRect(rect)

    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self.origin=event.position().toPoint(); self.end=self.origin
            self.native_origin=cursor_position(); self.update()

    def mouseMoveEvent(self,event):
        if self.origin is not None: self.end=event.position().toPoint(); self.update()

    def mouseReleaseEvent(self,event):
        if self.origin is None:return
        self.end=event.position().toPoint(); r=QRect(self.origin,self.end).normalized()
        if r.width()>4 and r.height()>4:
            # Qt paints in logical pixels; the input backend needs native desktop coordinates.
            end=cursor_position(); start=self.native_origin
            self.selected.emit([min(start[0],end[0]),min(start[1],end[1]),abs(end[0]-start[0]),abs(end[1]-start[1])]); self.accept()

    def keyPressEvent(self,event):
        if event.key()==Qt.Key.Key_Escape:self.reject()


class ChainDialog(QDialog):
    def __init__(self,parent,embedded=False):
        super().__init__(parent);self.owner=parent;self.dirty=False;self._loading=True;self.setWindowTitle("Chain area");self.resize(660,590)
        from .run_widgets import ChainCellDelegate
        v=QVBoxLayout(self);v.setSpacing(12)
        v.setContentsMargins(*((0,0,0,0) if embedded else (20,20,20,20)))
        note=QLabel("Each selected cell is one item. Traversal runs down each column, then moves right.")
        note.setWordWrap(True);note.setObjectName("muted");v.addWidget(note)
        grid=QGridLayout();grid.setHorizontalSpacing(8);grid.setVerticalSpacing(4);self.fields={}
        for i,k in enumerate(["left","top","width","height","columns","rows"]):
            s=spin(parent.state_data["chain_area"].get(k,1),24 if k in ("columns","rows") else 30000,
                   -30000 if k in ("left","top") else 1)
            caption=QLabel(k.title());caption.setObjectName("fieldLabel")
            self.fields[k]=s;grid.addWidget(caption,i//3*2,i%3);grid.addWidget(s,i//3*2+1,i%3)
            s.valueChanged.connect(self._mark_dirty)
            if i<3:grid.setRowMinimumHeight(1,32)
        grid.setRowMinimumHeight(2,24)
        v.addLayout(grid)
        self.buttons={}
        def keep(b):self.buttons[b.text()]=b;return b
        h=QHBoxLayout();h.setSpacing(8);h.addWidget(keep(button("Select rectangle on screen",self.select_area)));h.addWidget(keep(button("Generate grid",self.generate)));h.addStretch();v.addLayout(h)
        self.grid=QTableWidget();self.grid.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().hide();self.grid.verticalHeader().hide();self.grid.setShowGrid(False)
        self.grid.setItemDelegate(ChainCellDelegate(self.grid));self.grid.setMouseTracking(True)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setMinimumHeight(140);self.grid.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Ignored)
        v.addWidget(self.grid,1);self.summary=QLabel();self.summary.setObjectName("meta")
        if not embedded:v.addWidget(self.summary)
        select_all=keep(button("Select all",lambda:self.check_all(True),"quiet"));clear=keep(button("Clear selection",lambda:self.check_all(False),"quiet"))
        cancel=keep(button("Cancel",self.reject));save=keep(button("Save chain area",self.commit))
        if embedded:
            h=QHBoxLayout();h.setSpacing(4);h.addWidget(self.summary);h.addStretch();h.addWidget(select_all);h.addWidget(clear);v.addLayout(h)
            h=QHBoxLayout();h.setSpacing(8);h.addStretch();h.addWidget(cancel);h.addWidget(save);v.addLayout(h)
        else:
            save.setObjectName("primary")
            h=QHBoxLayout();h.setSpacing(8);h.addWidget(select_all);h.addWidget(clear);h.addStretch()
            h.addWidget(cancel);h.addWidget(save);v.addLayout(h)
        self.generate()
        existing={tuple(p) for p in parent.state_data.get("chain_positions",[])}
        if existing:
            for row in range(self.grid.rowCount()):
                for col in range(self.grid.columnCount()):
                    item=self.grid.item(row,col);item.setCheckState(Qt.CheckState.Checked if tuple(item.data(Qt.ItemDataRole.UserRole)) in existing else Qt.CheckState.Unchecked)
        self._loading=False;self.dirty=False
        self.grid.itemChanged.connect(self._grid_changed);self.update_count()

    def _mark_dirty(self,*_):
        if not self._loading:
            self.dirty=True;self.update_count()

    def _grid_changed(self,*_):
        if not self._loading:
            self.dirty=True
        self.update_count()

    def select_area(self):
        self.overlay=AreaOverlay(self)
        self.owner.active_capture=self.overlay
        self.overlay.finished.connect(lambda _:setattr(self.owner,'active_capture',None))
        def selected(values):
            for k,val in zip(["left","top","width","height"],values):self.fields[k].setValue(val)
            self.generate();self.raise_()
        self.overlay.selected.connect(selected);self.overlay.show()

    def generate(self):
        area={k:v.value() for k,v in self.fields.items()}
        try:pts=chain_points(area)
        except ValueError as e:warn(self,e);return
        self.grid.blockSignals(True);self.grid.setRowCount(area["rows"]);self.grid.setColumnCount(area["columns"])
        for i,p in enumerate(pts):
            row=i%area["rows"];col=i//area["rows"]
            cell=QTableWidgetItem(str(i+1));cell.setFlags(Qt.ItemFlag.ItemIsEnabled|Qt.ItemFlag.ItemIsUserCheckable)
            cell.setCheckState(Qt.CheckState.Checked);cell.setData(Qt.ItemDataRole.UserRole,list(p));cell.setToolTip(f"{p[0]}, {p[1]}");self.grid.setItem(row,col,cell)
        self.grid.blockSignals(False)
        if not self._loading:self.dirty=True
        self.update_count()

    def selected_points(self):
        return [self.grid.item(r,c).data(Qt.ItemDataRole.UserRole) for c in range(self.grid.columnCount()) for r in range(self.grid.rowCount()) if self.grid.item(r,c).checkState()==Qt.CheckState.Checked]

    def update_count(self):
        suffix=" · unsaved" if self.dirty else ""
        self.summary.setText(f"{len(self.selected_points())} of {self.grid.rowCount()*self.grid.columnCount()} cells selected{suffix}")

    def check_all(self,checked):
        for r in range(self.grid.rowCount()):
            for c in range(self.grid.columnCount()):self.grid.item(r,c).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def commit(self):
        current={k:v.value() for k,v in self.fields.items()}
        actual=chain_points(current)
        stored=[self.grid.item(r,c).data(Qt.ItemDataRole.UserRole) for c in range(self.grid.columnCount()) for r in range(self.grid.rowCount())]
        if [list(p) for p in actual]!=stored:
            warn(self,"Grid dimensions changed. Generate the grid before saving.");return
        pts=self.selected_points()
        if not pts:warn(self,"Select at least one item cell.");return
        self.owner.state_data["chain_area"]=current;self.owner.state_data["chain_positions"]=pts
        self.dirty=False;self.update_count()
        self.owner.persist();self.owner.update_positions();self.accept()


def build_settings_fields(settings):
    fields = {}
    for key, lo, hi in [
        ("click_delay", .01, 5),
        ("clipboard_delay", .05, 5),
        ("move_delay", .01, 5),
        ("start_delay", 0, 30),
    ]:
        fields[key] = decimal(settings[key], hi, lo)
    for key in ("max_actions", "currency_limit"):
        fields[key] = spin(settings[key], 1000000, 1)
    for key in ("start_hotkey", "chain_hotkey", "stop_hotkey"):
        w = QComboBox()
        w.addItems([f"F{i}" for i in range(1, 13)])
        w.setCurrentText(settings[key])
        fields[key] = w
    for key, label in [
        ("hold_shift", "Hold Shift to repeat the same currency"),
        ("advanced_copy", "Use Ctrl+Alt+C for item copies (otherwise Ctrl+C)"),
        ("hold_alt_currency", "Hold Alt when using Scouring, Augment, or Exalted"),
        ("random_click_position", "Randomize click location (currency and item)"),
        ("random_delay", "Randomize delays ±7%"),
        ("always_on_top", "Keep window on top"),
        ("sound", "Sound on completion"),
    ]:
        w = QCheckBox(label)
        w.setChecked(settings.get(key, False))
        fields[key] = w
    fields["hold_shift"].setToolTip("Keep the currency selected for repeated clicks, checking the item after each use. Turn off to reselect currency for every click.")
    fields["advanced_copy"].setToolTip("Leave off for Ctrl+C without Alt flashing. Enable only if your game does not include the modifier headers needed by your recipe in normal copies. The app never switches to Alt automatically.")
    radius = spin(settings.get("click_radius", 3), 8, 1)
    radius.setToolTip("Random movement up to this many pixels horizontally and vertically from each calibrated center. Calibrate near the center of the item or currency slot.")
    radius.setEnabled(fields["random_click_position"].isChecked())
    fields["random_click_position"].toggled.connect(radius.setEnabled)
    fields["click_radius"] = radius
    return fields


def commit_settings(owner, fields, parent=None):
    values = {}
    for k, w in fields.items():
        values[k] = w.isChecked() if isinstance(w, QCheckBox) else w.currentText() if isinstance(w, QComboBox) else w.value()
    keys = [values[k] for k in ("start_hotkey", "stop_hotkey", "chain_hotkey")]
    if len(set(keys)) != 3:
        warn(parent or owner, "Choose a different hotkey for each action.")
        return False
    owner.state_data["settings"].update(values)
    owner.persist()
    owner.apply_settings()
    return True


class SettingsDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent);self.owner=parent;self.setWindowTitle("Settings");self.resize(560,620)
        v=QVBoxLayout(self);f=QFormLayout();self.fields=build_settings_fields(parent.state_data["settings"])
        for key,label in [("click_delay","Action delay (seconds)"),("clipboard_delay","Clipboard delay (seconds)"),
                          ("move_delay","Post-move delay (seconds)"),("start_delay","Countdown before craft (seconds)"),
                          ("max_actions","Maximum actions per run"),("currency_limit","Overall currency limit"),
                          ("start_hotkey","Start hotkey"),("chain_hotkey","Chain craft hotkey"),("stop_hotkey","Stop hotkey")]:
            f.addRow(label,self.fields[key])
        for key in ("hold_shift","advanced_copy","hold_alt_currency","random_click_position","random_delay","always_on_top","sound"):
            f.addRow(self.fields[key])
        f.addRow("Maximum click offset (pixels)",self.fields["click_radius"])
        v.addLayout(f);note=QLabel("Escape also stops a running craft. Game input is restricted to the Path of Exile window.\nKeep your game and this app at the same Windows privilege level.")
        note.setWordWrap(True);note.setObjectName("subtitle");v.addWidget(note)
        h=QHBoxLayout();h.addStretch();h.addWidget(button("Cancel",self.reject));h.addWidget(button("Save settings",self.commit,"primary"));v.addLayout(h)

    def commit(self):
        if commit_settings(self.owner,self.fields,self):
            self.accept()


class LogDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent);self.owner=parent;self.setWindowTitle("Crafting log");self.resize(850,560)
        v=QVBoxLayout(self);v.setContentsMargins(24,20,24,20);v.setSpacing(0)
        title=QLabel("Log");title.setObjectName("title");v.addWidget(title);v.addSpacing(4)
        note=QLabel("Every message from this session. Each run is also saved under userdata\\logs.");note.setObjectName("subtitle");v.addWidget(note);v.addSpacing(20)
        h=QHBoxLayout();h.setSpacing(8);self.search=QLineEdit();self.search.setPlaceholderText("Filter")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(360);h.addWidget(self.search);h.addStretch()
        h.addWidget(button("Clear view",self.clear,"quiet"));h.addWidget(button("Save log…",self.export));v.addLayout(h);v.addSpacing(12)
        self.text=QPlainTextEdit();self.text.setObjectName("log");self.text.setReadOnly(True);v.addWidget(self.text)
        self.search.textChanged.connect(self.refresh);self.timer=QTimer(self);self.timer.timeout.connect(self._tick);self.timer.start(1000)
        self.last=None;self.offset=0;self.refresh()

    def _tick(self):
        if self.isVisible():
            self.refresh()

    def showEvent(self,event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        q=self.search.text().casefold();lines=self.owner.log_lines[self.offset:]
        content="\n".join(x for x in lines if q in x.casefold())
        if content!=self.last:self.text.setPlainText(content);self.text.verticalScrollBar().setValue(self.text.verticalScrollBar().maximum());self.last=content

    def clear(self):self.offset=len(self.owner.log_lines);self.refresh()

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,"Save log","crafting-log.txt","Text (*.txt)")
        if path:Path(path).write_text(self.text.toPlainText(),encoding="utf-8")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__();self.setWindowTitle("Crafting Exile");self._full_min_size=(980,720);self.resize(1280,820);self.setMinimumSize(*self._full_min_size)
        self.state_data=load_state();self.log_lines=[];self.running=False;self.worker=None;self.stop_event=threading.Event()
        self.events=Events();self.events.received.connect(self.on_event);self.log_file=None;self.trace_file=None;self.active_capture=None
        self.last_keys={};self.loading=False;self.current_mode="basic"
        self.location_overlays=[];self.location_currency_preview=None
        self.compact_mode=False;self.full_size=None;self.full_maximized=False;self._compact_resize_pending=False
        self.catalog=json.loads(asset_path("mod_catalog.json").read_text(encoding="utf-8"))
        self.build_ui();self.load_recipe(self.state_data["recipe"]);self.refresh_presets();self.update_positions();self.apply_settings()
        self.hotkeys=QTimer(self);self.hotkeys.timeout.connect(self.poll_hotkeys);self.hotkeys.start(70)
        self.append_log("Ready. Choose a recipe, calibrate currency positions, and set an item.")

    def build_ui(self):
        from .workspaces import build_interface
        build_interface(self)

    def show_workspace(self, index):
        if self.compact_mode:
            self.compact_btn.setChecked(False)
        self.workspace.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)
        run_view = index == 2
        if hasattr(self, "run_view") and not self.compact_mode:
            # The run bar stays on every workspace; Run shows the recipe in its own header.
            self.footer_recipe.setVisible(not run_view)
            active = self.running or self.run_view.started is not None
            self.elapsed.setVisible(active)
            self.progress.setVisible(active)
        if index == 3 and hasattr(self, "log_page"):
            self.log_page.refresh()
        if hasattr(self, 'positions_page'):
            self.location_currency_preview = self.positions_page.values(False) if index == 1 and self.positions_page.dirty else None
            self.refresh_locations()
        self.sync_tools()

    def sync_tools(self):
        for action in self.setup_actions:action.setEnabled(not self.running)
        self.location_action.setEnabled(not self.running)
        if hasattr(self, 'positions_page'):
            self.positions_page.body.setEnabled(not self.running)
            self.settings_page.setEnabled(not self.running)
            self.recipe_page.setEnabled(not self.running)

    def set_status(self,text,tone=""):
        self.status.setText(text);self.status.setProperty("tone",tone)
        self.status.style().unpolish(self.status);self.status.style().polish(self.status)
        for dot in (getattr(self,'status_dot',None),getattr(self,'compact_dot',None)):
            if dot is not None:
                dot.setProperty('tone',tone);dot.style().unpolish(dot);dot.style().polish(dot)
        if hasattr(self, 'compact_status'):
            self.compact_status.setText(text);self.compact_status.setProperty('tone', tone)
            self.compact_status.style().unpolish(self.compact_status);self.compact_status.style().polish(self.compact_status)

    def set_compact(self, enabled):
        if enabled == self.compact_mode:
            return
        self.compact_mode = enabled
        if enabled:
            self.full_maximized = self.isMaximized()
            self.full_size = self.normalGeometry().size() if self.full_maximized else self.size()
            if self.full_maximized:
                self.showNormal()
        self.workspace.setVisible(not enabled)
        self.sidebar_edge.setVisible(not enabled)
        self.compact_btn.setText("Full view" if enabled else "Compact view")
        from .workspaces import arrange_run_panel
        arrange_run_panel(self, enabled)
        self.sidebar.setVisible(not enabled)
        self.compact_recipe.setText(f"{self.preset.currentText()} · {self.title.text()}")
        self.setMinimumSize(440, 0) if enabled else self.setMinimumSize(*self._full_min_size)
        self.centralWidget().layout().activate()
        if enabled:
            self.resize_compact()
        else:
            self.show_workspace(self.workspace.currentIndex())
            self.resize(self.full_size)
            if self.full_maximized:
                self.showMaximized()
        self.keep_on_screen()

    def resize_compact(self,*_):
        if self.compact_mode and not self._compact_resize_pending:
            self._compact_resize_pending=True;QTimer.singleShot(0,self.fit_compact)

    def fit_compact(self):
        self._compact_resize_pending=False
        if not self.compact_mode:return
        # Hiding or showing the currency list posts layout requests up the
        # widget tree. Apply them before measuring, or the window keeps the
        # old height and the spare space is spread between the rows.
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        # Each parent layout caches its child's size; refresh every level from
        # the currency list up to the window so the new height is measured.
        node=self.usage
        while node is not None and node is not self:
            node.updateGeometry()
            if node.layout() is not None:node.layout().invalidate()
            node=node.parentWidget()
        central=self.centralWidget()
        central.layout().activate()
        # The window's own layout also caches the expanded minimum height.
        self.layout().invalidate()
        self.layout().activate()
        self.resize(460,self.centralWidget().sizeHint().height())
        self.keep_on_screen()

    def keep_on_screen(self):
        screen=QApplication.screenAt(self.frameGeometry().center()) or self.screen()
        available=screen.availableGeometry();frame=self.frameGeometry()
        x=max(available.left(),min(frame.left(),available.right()-frame.width()+1))
        y=max(available.top(),min(frame.top(),available.bottom()-frame.height()+1))
        self.move(x,y)

    def active_table(self):return self.rule_tabs.currentWidget()

    def switch_mode(self,mode):
        self.current_mode=mode;regal=mode=="regal"
        if hasattr(self, 'mode_select'):
            self.mode_select.setCurrentIndex(1 if regal else 0)
        self.basic_nav.setChecked(not regal);self.regal_nav.setChecked(regal)
        self.title.setText("Regal-Group" if regal else "Basic craft")
        self.subtitle.setText("Roll magic affixes, apply a Regal Orb, then check the rare result." if regal else "Roll an item until its modifiers meet your criteria.")
        self.method.setVisible(not regal);self.rare_label.setVisible(regal);self.rare_target.setVisible(regal);self.aug_before.setVisible(regal)
        self.target_label.setText("Magic weight" if regal else "Target weight")
        self.rule_tabs.setTabVisible(0,not regal)
        for i in (1,2,3):self.rule_tabs.setTabVisible(i,regal)
        self.rule_tabs.setCurrentIndex(1 if regal else 0)
        self.group_mode_changed()

    def group_mode_changed(self,*_):
        regal=self.current_mode=="regal";grouped=self.group_check.isChecked()
        previous_stage=self.rule_tabs.currentIndex()
        self.target.setEnabled(regal or not grouped)
        self.rare_target.setEnabled(not grouped)
        self.rule_tabs.setTabEnabled(2,True);self.rule_tabs.setTabEnabled(3,grouped)
        self.rule_tabs.setTabText(2,"Exalt / Annul weights" if regal and grouped else "Rare affixes")
        self.rule_tabs.setTabVisible(4,not regal and grouped)
        self.rule_tabs.setTabToolTip(2,"In Regal-Group mode, these rows supply the weight for Exalt and Annul thresholds. Rare groups decide when to stop." if regal and grouped else "Weighted conditions for the final rare item.")
        if previous_stage == 3 and not grouped:
            self.rule_tabs.setCurrentIndex(2)
        from .workspaces import update_stage
        update_stage(self)

    def recipe(self):
        r=default_recipe();r.update(mode=self.current_mode,method=self.method.currentData(),rules=self.basic_table.rules(),magic_rules=self.magic_table.rules(),rare_rules=self.rare_table.rules(),group_rules=self.group_table.rules(),target_weight=self.target.value(),magic_target_weight=self.target.value(),rare_target_weight=self.rare_target.value(),use_groups=self.group_check.isChecked(),regal_group=self.group_check.isChecked(),use_augment=self.augment.isChecked(),always_augment=self.always_augment.isChecked(),aug_before_regal=self.aug_before.isChecked(),allow_scour=self.allow_scour.isChecked(),exalt=self.exalt.isChecked(),exalt_min=self.exalt_min.value(),annul=self.annul.isChecked(),annul_min=self.annul_min.value())
        r["weight_rules"]=self.basic_weight_table.rules()
        r["exalt_affix"]=self.exalt_affix.currentData()
        r["exalt_upgrade"]=self.exalt_upgrade.isChecked()
        if self.current_mode=="regal":r["method"]="alteration"
        return r

    def load_recipe(self,r):
        self.loading=True
        idx=self.method.findData(r.get("method","alteration"))
        if idx<0:self.method.addItem("Unsupported imported method",r.get("method","unsupported"));idx=self.method.count()-1
        self.method.setCurrentIndex(idx)
        for table,key in [(self.basic_table,"rules"),(self.magic_table,"magic_rules"),(self.rare_table,"rare_rules"),(self.group_table,"group_rules")]:table.set_rules(r.get(key,[]))
        self.basic_weight_table.set_rules(r.get("weight_rules",[]))
        self.exalt_affix.setCurrentIndex(max(0,self.exalt_affix.findData(r.get("exalt_affix","any"))))
        self.target.setValue(float(r.get("magic_target_weight" if r.get("mode")=="regal" else "target_weight",1)))
        self.rare_target.setValue(float(r.get("rare_target_weight",1)));self.exalt_min.setValue(float(r.get("exalt_min",0)));self.annul_min.setValue(float(r.get("annul_min",0)))
        for w,key in [(self.group_check,"regal_group" if r.get("mode")=="regal" else "use_groups"),(self.augment,"use_augment"),(self.always_augment,"always_augment"),(self.aug_before,"aug_before_regal"),(self.allow_scour,"allow_scour"),(self.exalt,"exalt"),(self.annul,"annul"),(self.exalt_upgrade,"exalt_upgrade")]:w.setChecked(bool(r.get(key,False)))
        self.switch_mode(r.get("mode","basic"));self.loading=False

    def refresh_presets(self):
        self.preset.blockSignals(True);self.preset.clear();self.preset.addItem("Unsaved recipe",None)
        for name in sorted(self.state_data["presets"]):self.preset.addItem(name,name)
        idx=self.preset.findData(self.state_data.get("last_preset"));self.preset.setCurrentIndex(max(0,idx));self.preset.blockSignals(False)
        from .workspaces import update_summary
        update_summary(self)

    def select_preset(self,index):
        name=self.preset.itemData(index)
        if name:self.load_recipe(copy.deepcopy(self.state_data["presets"][name]));self.state_data["last_preset"]=name;self.persist()

    def save_preset(self,save_as=False):
        name=self.preset.currentData()
        if save_as or not name:
            name,ok=QInputDialog.getText(self,"Save recipe","Preset name:")
            if not ok or not name.strip():return
            name=name.strip()
        self.state_data["presets"][name]=self.recipe();self.state_data["last_preset"]=name;self.persist();self.refresh_presets();self.append_log(f"Saved preset: {name}")

    def delete_preset(self):
        name=self.preset.currentData()
        if name and QMessageBox.question(self,"Delete preset",f"Delete '{name}' from this app?")==QMessageBox.StandardButton.Yes:
            self.state_data["presets"].pop(name,None);self.state_data["last_preset"]="";self.persist();self.refresh_presets()

    def import_preset(self):
        if self.running:return
        path,_=QFileDialog.getOpenFileName(self,"Import recipe","","JSON (*.json)")
        if not path:return
        try:
            raw=json.loads(Path(path).read_text(encoding="utf-8-sig"));r=import_recipe(raw);self.load_recipe(r)
            name=Path(path).stem;self.state_data["presets"][name]=r;self.state_data["last_preset"]=name;self.persist();self.refresh_presets()
            self.append_log(f"Imported recipe: {name}")
        except (ValueError,TypeError,KeyError,OSError) as e:warn(self,e)

    def export_preset(self):
        path,_=QFileDialog.getSaveFileName(self,"Export recipe","recipe.json","JSON (*.json)")
        if path:atomic_json(path,self.recipe())

    def search_mods(self):
        query=self.search.text().casefold().split();cat=self.category.currentData();self.results.clear()
        rows=[x for x in self.catalog if (not cat or x["category"]==cat) and all(q in x["text"].casefold() for q in query)]
        for x in rows[:120]:
            item=QListWidgetItem(f"{x['text']}   [{x.get('affix') or 'Any'}]");item.setData(Qt.ItemDataRole.UserRole,x);self.results.addItem(item)
        if self.results.count():self.results.setCurrentRow(0)

    def add_search_mod(self,*_):
        item=self.results.currentItem()
        if item:
            m=item.data(Qt.ItemDataRole.UserRole);affix=m.get("affix","")
            self.active_table().add_rule({"text":m["text"],"affix":affix if affix in ("P","S","I") else "","group":self.group_number.value()})

    def add_custom(self):
        text,ok=QInputDialog.getText(self,"Custom mod","Mod text (# for a numeric roll):")
        if ok and text.strip():self.active_table().add_rule({"text":text.strip(),"group":self.group_number.value()})

    def next_group(self):self.group_number.setValue(self.active_table().next_group())

    def check_item(self):
        try:
            item=parse_item(self.item_text.toPlainText());r=self.recipe()
            key="rules" if r["mode"]=="basic" else "magic_rules" if item.rarity.lower()=="magic" else "group_rules" if r["regal_group"] else "rare_rules"
            target=r["target_weight"] if key=="rules" else r["magic_target_weight"] if key=="magic_rules" else r["rare_target_weight"]
            result=evaluate(item,r[key],target,r["use_groups"] if key=="rules" else r["regal_group"] and key=="group_rules")
            self.match_info.setText(f"{'MATCH' if result.matched else 'Not matched'} · weight {result.weight:g}/{target:g}\n{item.name} · {item.rarity}\nPrefixes {item.prefix_count} · Suffixes {item.suffix_count}\n"+"\n".join(result.details[:6]))
            from .workspaces import show_check_result
            show_check_result(self,item,result.matched)
        except Exception as e:
            self.match_info.setText(str(e))
            from .workspaces import show_check_result
            show_check_result(self,None,False)

    def set_item(self):
        self.active_capture=PositionCapture(self,"Set item position")
        self.active_capture.picked.connect(self.save_item_position);self.active_capture.finished.connect(lambda _:setattr(self,"active_capture",None));self.active_capture.show()

    def save_item_position(self,p):self.state_data["item_position"]=p;self.persist();self.update_positions();self.append_log(f"Item set to {p[0]}, {p[1]}")

    def update_positions(self):
        p=self.state_data.get("item_position");self.position_label.setText(f"Item   {p[0]}, {p[1]}" if p else "Item   not set")
        self.position_label.setText(self.position_label.text()+f"\nChain  {len(self.state_data.get('chain_positions',[]))} items")

    def import_config(self):
        path,_=QFileDialog.getOpenFileName(self,"Import Crafter config","","JSON (*.json)")
        if not path:return
        try:
            raw=json.loads(Path(path).read_text(encoding="utf-8-sig"));names=list(raw.get("User Profile",{}))
            if not names:raise ValueError("This is not a Crafter profile configuration.")
            name,ok=QInputDialog.getItem(self,"Choose profile","Profile to import:",names,max(0,names.index(raw.get("Current User Profile")) if raw.get("Current User Profile") in names else 0),False)
            if ok:
                import_original_config(self.state_data,raw,name);self.persist();self.update_positions();self.apply_settings();self.append_log(f"Imported positions from Crafter profile: {name}")
                from .workspaces import reset_settings
                reset_settings(self)
        except Exception as e:warn(self,e)

    def currency_dialog(self):
        if not self.running:self.show_workspace(1)

    def chain_dialog(self):
        if not self.running:self.show_workspace(1)

    def settings_dialog(self):
        if not self.running:self.show_workspace(4)

    def show_log(self):self.show_workspace(3)

    def show_help(self):
        QMessageBox.information(self,"Using Crafting Exile",
            "1. Set up the currency stack positions and Set item. Keep the stash open.\n"
            "2. Add mods and edit value, tier, and weight. A blank threshold accepts any roll.\n"
            "3. Use Check recipe with copied item text to confirm matching. Prefix/suffix checks need modifier headers.\n"
            "4. Start a craft, or select a Chain area and run Chain craft. Focus Path of Exile during the countdown.\n\n"
            "Regal-Group first matches Magic affixes, then applies Regal. It checks Rare affixes (weighted) or Rare groups (all rows in any one group). Allow Scouring enables failed rare-item retries.\n\n"
            "Stop with the configured stop hotkey or Escape. The run stops on unreadable items, wrong window, depleted currency, unchanged results, and limits.\n\n"
            "Supported basic methods: Alteration, Chaos, Scouring/Alchemy, Blessed, Ichor, Ember. Fossils, Essence, Harvest, Enkindling and Instilling are not implemented.\n\n"
            "This is an independent reconstruction. Core source was protected; exact original group/annul behavior could not be verified. Replay tests do not establish live-game compatibility.")

    def apply_settings(self):
        s=self.state_data["settings"];self.start_btn.setText(f"Start · {s['start_hotkey']}");self.stop_btn.setText(f"Stop · {s['stop_hotkey']}");self.chain_btn.setText(f"Chain craft · {s['chain_hotkey']}")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint,s.get("always_on_top",False))
        if self.isVisible():self.show()

    def _hotkey_target_active(self):
        s = self.state_data["settings"]
        if foreground_is_game(s.get("target_title", "Path of Exile")):
            return True
        if os.name == "nt":
            try:
                return foreground_window() == int(self.winId())
            except Exception:
                return False
        return self.isActiveWindow()

    def poll_hotkeys(self):
        s=self.state_data["settings"]
        for name in ("start_hotkey","stop_hotkey","chain_hotkey"):
            key=s[name];pressed=key_pressed(key);rising=pressed and not self.last_keys.get(key,False);self.last_keys[key]=pressed
            if rising:
                if name=="stop_hotkey":self.stop_run()
                elif (not self.running and QApplication.activeModalWidget() is None
                      and self.active_capture is None and self._hotkey_target_active()):
                    self.start_run(name=="chain_hotkey")

    def toggle_locations(self, enabled):
        self.locations_btn.setText("Hide locations" if enabled else "Show locations")
        self.refresh_locations()

    def refresh_locations(self):
        for overlay in self.location_overlays:
            overlay.close();overlay.deleteLater()
        self.location_overlays=[]
        if not self.locations_btn.isChecked() or self.running:return
        markers=location_markers(self.state_data,self.location_currency_preview)
        for screen in QApplication.screens():
            overlay=LocationOverlay(screen,markers)
            self.location_overlays.append(overlay);overlay.show();overlay.raise_()

    def start_run(self,chain=False):
        if self.running:return
        if self.positions_page.dirty:
            self.show_workspace(1)
            warn(self,'Save or discard the currency position edits before starting.');return
        if chain and getattr(self.positions_page.chain, 'dirty', False):
            self.show_workspace(1)
            warn(self,'Save or discard the chain area edits before starting.');return
        if getattr(self.settings_page, 'dirty', False):
            self.show_workspace(4)
            warn(self,'Save or discard the settings edits before starting.');return
        recipe=self.recipe();errors=validate_recipe(recipe)
        if errors:warn(self,"\n".join(errors));return
        positions=self.state_data.get("chain_positions",[]) if chain else [self.state_data.get("item_position")]
        if not positions or any(p is None for p in positions):warn(self,"Set the chain area first." if chain else "Set the item position first.");return
        self.persist();self.stop_event=threading.Event()
        backend=WindowsBackend(copy.deepcopy(self.state_data["settings"]),copy.deepcopy(self.state_data["currencies"]),positions[0],self.stop_event,lambda message:self.events.received.emit({"type":"log","message":str(message)}))
        self.launch_runner(backend,recipe,positions,False)

    def run_demo(self):
        if self.running:return
        # A known sequence exercises the same runner, parser and decision engine without input.
        from .demo import DEMO_ITEMS, DEMO_RECIPE
        self.load_recipe(copy.deepcopy(DEMO_RECIPE));self.preset.setCurrentIndex(0)
        self.stop_event=threading.Event();backend=ReplayBackend(DEMO_ITEMS)
        self.launch_runner(backend,self.recipe(),[(0,0)],True)

    def launch_runner(self,backend,recipe,positions,replay):
        self.compact_recipe.setText(f"{self.preset.currentText()} · {self.title.text()}")
        self.locations_btn.setChecked(False);self.locations_btn.setEnabled(False)
        self.running=True;self.set_status("Replay running" if replay else "Starting. Focus Path of Exile","running")
        self.save_btn.setEnabled(False);self.preset_more.setEnabled(False);self.sync_tools()
        self.start_btn.setEnabled(False);self.chain_btn.setEnabled(False);self.stop_btn.setEnabled(True);self.item_btn.setEnabled(False);self.area_btn.setEnabled(False)
        self.controls.setEnabled(False);self.editor.setEnabled(False);self.preset.setEnabled(False);self.rule_tabs.setEnabled(False);self.basic_nav.setEnabled(False);self.regal_nav.setEnabled(False)
        self.usage.update_counts({});self.progress.setRange(0,len(positions));self.progress.setValue(0)
        self.run_view.begin(positions)
        if not self.compact_mode:self.show_workspace(2)
        logdir=data_path()/"logs";logdir.mkdir(parents=True,exist_ok=True);self.log_file=logdir/(datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".log")
        self.trace_file=self.log_file.with_suffix(".jsonl")
        settings=copy.deepcopy(self.state_data["settings"])
        if replay:settings["start_delay"]=0
        self.append_trace({"type":"start","version":__version__,"replay":replay,"recipe":recipe,"settings":settings,"positions":positions})
        self.append_log("Starting replay demo. No game input." if replay else f"Starting {'chain' if len(positions)>1 else 'single-item'} craft. Overall limit: {settings['currency_limit']}.")
        def work():
            try:run_craft(backend,recipe,positions,settings,self.stop_event,self.events.received.emit)
            except Exception as e:self.events.received.emit({"type":"error","message":str(e)})
            finally:self.events.received.emit({"type":"worker_finished","replay":replay})
        self.worker=threading.Thread(target=work,daemon=True);self.worker.start()

    def stop_run(self):
        if self.running:self.stop_event.set();self.set_status("Stopping…","running")

    def on_event(self,event):
        kind=event.get("type")
        if kind in ("log","error"):
            if not event.get("log_on_done"):self.append_log(event.get("message",str(event)))
        elif kind=="item":
            raw=event.get("raw",event.get("text",event.get("item","")))
            if is_dataclass(raw):raw=raw.raw
            if isinstance(raw,dict):raw=raw.get("raw",str(raw))
            if raw:
                self.item_text.setPlainText(str(raw))
                if self.workspace.currentIndex() == 0 and self.rule_tabs.currentIndex() == 6:
                    self.check_item()
            self.append_trace({"type":"item","index":event.get("index"),"raw":str(raw),"evaluation":event.get("evaluation"),"decision":event.get("decision")})
        elif kind=="count":
            total=event.get("total",event.get("currency_used",0));counts=event.get("counts",{})
            self.usage.update_counts(counts,total)
        elif kind=="progress":
            self.progress.setValue(event.get("completed",event.get("index",0)))
            self.set_status(event.get("message",f"Item {event.get('index',1)} / {event.get('total',1)}"),"running")
        elif kind=="done":
            self.append_trace(event)
            self.set_status(event.get("status","Finished").capitalize(),event.get("status",""))
            self.compact_message.setText(event.get("message",""))
            self.usage.update_counts(event.get("counts",self.usage.counts),event.get("currency_used"))
            self.progress.setValue(event.get("completed",0))
        elif kind=="worker_finished":
            self.locations_btn.setEnabled(True)
            self.running=False;self.start_btn.setEnabled(True);self.chain_btn.setEnabled(True);self.stop_btn.setEnabled(False);self.item_btn.setEnabled(True);self.area_btn.setEnabled(True)
            self.controls.setEnabled(True);self.editor.setEnabled(True);self.preset.setEnabled(True);self.rule_tabs.setEnabled(True);self.basic_nav.setEnabled(True);self.regal_nav.setEnabled(True)
            if self.status.text().startswith(("Starting","Stopping","Replay")):self.set_status("Stopped" if self.stop_event.is_set() else "Finished")
            if self.state_data["settings"].get("sound"):QApplication.beep()
            self.save_btn.setEnabled(True);self.preset_more.setEnabled(True);self.sync_tools()
            self.log_file=None;self.trace_file=None
        self.run_view.receive(event)

    @staticmethod
    def _append_file(path, text):
        deadline = time.monotonic() + 0.25
        delay = 0.01
        while True:
            try:
                with path.open("a", encoding="utf-8") as f:
                    f.write(text)
                return
            except PermissionError:
                if time.monotonic() + delay > deadline:
                    return
                time.sleep(delay)
                delay = min(0.05, delay * 2)
            except OSError:
                return

    def append_trace(self,event):
        if self.trace_file:
            self._append_file(self.trace_file, json.dumps({"time":datetime.now().isoformat(timespec="milliseconds"),**event},ensure_ascii=False)+"\n")

    MAX_LOG_LINES = 5000

    def append_log(self,message):
        if str(message).strip():
            self.compact_message.setText(str(message))
        line=f"{datetime.now():%H:%M:%S}  {message}";self.log_lines.append(line)
        if len(self.log_lines) > self.MAX_LOG_LINES:
            trimmed = len(self.log_lines) - self.MAX_LOG_LINES
            del self.log_lines[:trimmed]
            if hasattr(self, "log_page"):
                self.log_page.offset = max(0, self.log_page.offset - trimmed)
        self.console.appendPlainText(line)
        bar=self.console.verticalScrollBar();bar.setValue(bar.maximum())
        if self.log_file:
            self._append_file(self.log_file, line+"\n")

    def persist(self):
        if not self.loading:
            self.state_data["recipe"]=self.recipe();save_state(self.state_data)
            self.refresh_locations()

    def closeEvent(self,event):
        self.stop_event.set()
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=2)
            if self.worker.is_alive():event.ignore();self.status.setText("Stopping before closing…");QTimer.singleShot(500,self.close);return
        self.locations_btn.setChecked(False)
        self.hotkeys.stop();self.persist();event.accept()
        if getattr(self,"quit_on_close",False):QApplication.instance().quit()


def main():
    app=QApplication(sys.argv);app.setApplicationName("Crafting Exile");app.setStyle("Fusion");app.setStyleSheet(STYLE)
    font=QFont("Segoe UI");font.setPixelSize(13);app.setFont(font)
    app.setWindowIcon(QIcon(str(asset_path("app.ico"))))
    window=MainWindow();window.quit_on_close=True;window.show();sys.exit(app.exec())
