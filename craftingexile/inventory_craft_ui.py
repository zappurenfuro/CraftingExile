"""Explicit single-item crafting controls for the development build."""
import copy
import json
import re
import threading

from PySide6.QtCore import QThread, QTimer, Signal, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox,
    QCheckBox, QTableWidget, QTableWidgetItem, QHeaderView, QPlainTextEdit, QFileDialog, QSizePolicy)

from .inventory_craft import default_config, validate_config, craft_one
from .storage import CURRENCIES, atomic_json
from .inventory_transfer import phase_label


class CraftWorker(QThread):
    completed = Signal(object, str)
    message = Signal(str)

    def __init__(self, host):
        super().__init__()
        self.state = copy.deepcopy(host.state)
        self.path, self.stop_event = host.data_file, host.stop_event

    def run(self):
        error = ""
        try:
            craft_one(self.state, self.stop_event, lambda state: atomic_json(self.path, state),
                      lambda event: self.message.emit(event["message"]) if event["type"] == "log" else None)
        except Exception as exc:
            error = str(exc)
            # This also handles cleanup failures after a verified result.
            self.state["transfer_session"]["phase"] = "craft_stopped"
            self.state["transfer_session"].setdefault("craft", {})["error"] = error
            try:
                atomic_json(self.path, self.state)
            except OSError:
                error += ". Could not save the stopped state; inspect the item manually"
        self.completed.emit(self.state, error)


class CraftPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.keys = list(CURRENCIES)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.summary.setMinimumHeight(70)
        layout.addWidget(self.summary)
        self.form = QWidget()
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Total currency limit"))
        self.total = QSpinBox()
        self.total.setRange(0, 100000)
        self.total.setSpecialValueText('0 (unlimited)')
        toolbar.addWidget(self.total)
        toolbar.addWidget(QLabel("Per-currency limit 0 = disabled"))
        toolbar.addStretch()
        self.import_button = QPushButton("Import currency positions…")
        self.import_button.clicked.connect(self.import_positions)
        toolbar.addWidget(self.import_button)
        form.addLayout(toolbar)
        self.table = QTableWidget(len(self.keys), 4)
        self.table.setHorizontalHeaderLabels(["Currency", "Stack positions: x,y; x,y", "Limit", "Used / attempts"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 180)
        self.table.setColumnWidth(2, 100)
        self.table.setColumnWidth(3, 125)
        self.table.setMaximumHeight(270)
        self.spins = []
        for row, key in enumerate(self.keys):
            name = QTableWidgetItem(CURRENCIES[key][0])
            name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name)
            self.table.setItem(row, 1, QTableWidgetItem(""))
            spin = QSpinBox()
            spin.setRange(0, 100000)
            self.spins.append(spin)
            self.table.setCellWidget(row, 2, spin)
            used = QTableWidgetItem("0 / 0")
            used.setFlags(used.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, used)
        form.addWidget(self.table)
        row = QHBoxLayout()
        self.capture_button = QPushButton("Capture position for selected currency")
        self.capture_button.clicked.connect(lambda: self.begin("capture"))
        row.addWidget(self.capture_button)
        save = QPushButton("Save limits and positions")
        save.clicked.connect(self.save)
        row.addWidget(save)
        row.addStretch()
        form.addLayout(row)
        note = QLabel("Open your currency tab while crafting; keep the staged inventory cell visible. Capturing replaces the selected currency's positions. Attempts include any action that stopped before verification.")
        note.setWordWrap(True)
        form.addWidget(note)
        self.confirm = QCheckBox("Currency positions and limits are correct; the staged item is visible and the cursor holds nothing")
        self.confirm.toggled.connect(self.buttons)
        form.addWidget(self.confirm)
        self.start = QPushButton("Start one item")
        self.start.setObjectName("primary")
        self.start.clicked.connect(lambda: self.begin("craft"))
        form.addWidget(self.start, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.form)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        layout.addWidget(self.log, 1)
        bottom = QHBoxLayout()
        self.stop_button = QPushButton("Stop · F8")
        self.stop_button.clicked.connect(host.stop)
        bottom.addWidget(self.stop_button)
        self.export_button = QPushButton("Export cycle log")
        self.export_button.clicked.connect(host.transfer_page.export)
        bottom.addWidget(self.export_button)
        bottom.addStretch()
        layout.addLayout(bottom)
        self.status = QLabel("Move a base in first: on Inventory cell, tick Craft this base before storage")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(42)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.status)
        self.load_config()
        self.refresh()

    def load_config(self):
        config = self.host.state.get("craft_config", default_config())
        self.total.setValue(config["total_limit"])
        for row, key in enumerate(self.keys):
            entry = config["currencies"].get(key, {})
            self.spins[row].setValue(entry.get("limit", 0))
            self.table.item(row, 1).setText("; ".join(f"{p[0]},{p[1]}" for p in entry.get("positions", [])))

    def config(self):
        config = dict(total_limit=self.total.value(), currencies={})
        for row, key in enumerate(self.keys):
            positions = []
            for text in self.table.item(row, 1).text().split(";"):
                if not text.strip():
                    continue
                if not re.fullmatch(r"\s*-?\d+\s*,\s*-?\d+\s*", text):
                    raise ValueError(f"{CURRENCIES[key][0]}: use x,y; x,y for positions")
                positions.append([int(v.strip()) for v in text.split(",")])
            config["currencies"][key] = dict(positions=positions, limit=self.spins[row].value())
        return config

    def save(self):
        try:
            self.host.state["craft_config"] = self.config()
            if not self.host.save():
                raise ValueError("Could not save limits and positions")
            self.status.setText("Limits and positions saved in this development build.")
            return True
        except ValueError as exc:
            self.status.setText(str(exc))
            return False

    def import_positions(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import a copy of currency positions", "", "Crafting Exile state (*.json)")
        if path:
            try:
                with open(path, encoding="utf-8") as stream:
                    document = json.load(stream)
                for row, key in enumerate(self.keys):
                    positions = document["currencies"].get(key, {}).get("positions", [])
                    self.table.item(row, 1).setText("; ".join(f"{p[0]},{p[1]}" for p in positions))
                self.save()
                self.confirm.setChecked(False)
            except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
                self.status.setText(f"Could not import currency positions: {exc}")

    def refresh(self):
        session = self.host.state.get("transfer_session", {})
        products = [p["name"] for p in session.get("catalog", {}).get("products", []) if p["id"] in session.get("assignment", {}).get("products", [])]
        self.summary.setText(f"{session.get('recipe', 'No staged recipe')} · {phase_label(session.get('phase', 'idle'))}\nDesired products: " + ("; ".join(products) if products else "Stage a base in craft mode first"))
        self.summary.setToolTip(self.summary.text())
        self.form.setEnabled(not self.host.busy)
        self.stop_button.setEnabled(self.host.busy)
        self.export_button.setEnabled(not self.host.busy)
        craft = session.get("craft", {})
        if not self.host.busy:
            self.log.setPlainText("\n".join(entry["message"] for entry in craft.get("log", [])))
            self.log.moveCursor(QTextCursor.MoveOperation.End)
        for row, key in enumerate(self.keys):
            self.table.item(row, 3).setText(f"{craft.get('counts', {}).get(key, 0)} / {craft.get('attempts', {}).get(key, 0)}")
        self.buttons()

    def buttons(self):
        session = self.host.state.get("transfer_session", {})
        self.start.setEnabled(not self.host.busy and self.confirm.isChecked() and session.get("purpose") == "craft" and session.get("phase") == "staged")

    def begin(self, task):
        if self.host.busy:
            return
        try:
            if task == "craft":
                session = self.host.state.get("transfer_session", {})
                if not self.confirm.isChecked() or session.get("purpose") != "craft" or session.get("phase") != "staged":
                    raise ValueError("Stage a base in craft mode and confirm the currency setup first")
                validate_config(self.config())
            elif self.table.currentRow() < 0:
                raise ValueError("Select a currency row before capturing")
            if not self.save():
                return
            self.capture_row = self.table.currentRow()
            self.task, self.seconds = task, 5 if task == "craft" else 3
            self.host.stop_event = threading.Event()
            self.host.set_busy(True)
            self.host.navigation.setTabEnabled(self.host.navigation.indexOf(self), True)
            self.host.navigation.setCurrentWidget(self)
            self.countdown()
            self.timer.start()
        except ValueError as exc:
            self.status.setText(str(exc))

    def countdown(self):
        self.status.setText(f"{self.seconds} seconds: " + ("focus the game, open the currency tab, keep inventory visible and leave the mouse still. F8 stops." if self.task == "craft" else "hover over the selected currency stack. F8 cancels."))

    def tick(self):
        from .windows import cursor_position, foreground_is_game, key_pressed
        if key_pressed("F8") or key_pressed("ESCAPE"):
            self.host.stop()
            return
        self.seconds -= 1
        if self.seconds:
            self.countdown()
            return
        self.timer.stop()
        if self.task == "capture":
            if foreground_is_game():
                x, y = cursor_position()
                self.table.item(self.capture_row, 1).setText(f"{x},{y}")
                self.save()
            else:
                self.status.setText("Position not captured. Focus Path of Exile during the countdown.")
            self.confirm.setChecked(False)
            self.host.set_busy(False)
            return
        self.log.clear()
        self.status.setText("Crafting one item. F8 stops. No transfer starts automatically.")
        worker = CraftWorker(self.host)
        self.host.worker = worker
        worker.message.connect(self.log.appendPlainText)
        worker.completed.connect(self.completed)
        worker.finished.connect(self.host.worker_finished)
        worker.start()

    def completed(self, state, error):
        self.host.state = state
        self.confirm.setChecked(False)
        self.host.transfer_page.confirm.setChecked(False)
        session = state["transfer_session"]
        if session["phase"] == "product_ready":
            self.status.setText("Verified " + session["craft"]["product"]["name"] + ". Open your Results tab, then use Inventory cell to store it")
        else:
            self.status.setText((error or session.get("craft", {}).get("result", {}).get("message", "Craft stopped")) + ". Inspect the item in inventory; storage is disabled.")
        self.status.setToolTip(self.status.text())
        self.host.refresh()

    def cancel_countdown(self):
        if self.timer.isActive():
            self.timer.stop()
            self.host.set_busy(False)
            self.status.setText("Cancelled before crafting input.")
            return True
        return False
