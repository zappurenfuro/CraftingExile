"""One start/stop workspace for bounded storage refill."""
import base64
import copy
import threading
import time

from PySide6.QtCore import QThread, QTimer, Signal, Qt
from PySide6.QtGui import QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QCheckBox, QSpinBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QPlainTextEdit, QFileDialog, QApplication, QSizePolicy, QDialog, QGridLayout, QDialogButtonBox)

from .inventory_catalog import stock_report
from .inventory_refill import TAB_NAMES, validate_refill, run_refill, capture_tab_reference
from .storage import atomic_json, CURRENCIES
from .windows import BackendError
from .craftlog import currency_label


class RefillWorker(QThread):
    completed = Signal(object, str)
    message = Signal(str)
    progress = Signal(object)

    def __init__(self, host, task):
        super().__init__()
        self.state, self.path = copy.deepcopy(host.state), host.data_file
        self.stop, self.task, self.last_emit = host.stop_event, task, 0

    def persist(self, state):
        atomic_json(self.path, state)
        if time.monotonic() - self.last_emit >= .4:
            run = state.get("refill_run", {})
            self.progress.emit(dict(phase=run.get("phase", ""), stored=len(run.get("cycles", [])),
                                    attempts=sum(run.get("attempts", {}).values())))
            self.last_emit = time.monotonic()

    def run(self):
        try:
            if self.task == "run":
                run_refill(self.state, self.stop, self.persist, self.message.emit)
                self.completed.emit(self.state, "")
            elif self.task == "setup":
                from .inventory_setup import capture_setup
                refs = capture_setup(self.state, self.stop, self.message.emit)
                self.state["refill_tabs"] = refs
                self.persist(self.state)
                self.completed.emit(self.state, "")
            elif self.task == "stock":
                from .inventory_setup import scan_stock
                scan_stock(self.state, self.stop, self.persist, self.message.emit)
                self.completed.emit(self.state, "")
            else:
                key, point = self.task
                self.completed.emit(dict(key=key, reference=capture_tab_reference(self.state, key, point, self.stop)), "")
        except Exception as exc:
            self.completed.emit(self.state if self.task in ("run", "setup", "stock") else None, str(exc))


class RefillPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host, self.candidate = host, None
        self.last_error = ""
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        if host.state.get("refill_run", {}).get("status") == "running":
            host.state["refill_run"].update(status="stopped", phase="App closed during refill. Inspect the inventory item and cursor before starting again")
            host.save()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        intro = QLabel("Assign your own tabs to Bases, Results and Currency by clicking their names. Their names and order in PoE can be anything. Open the stash, record and review each tab picture, then run the final check. Start storage refill further down is an optional manual run")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.form = QWidget()
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        steps = QHBoxLayout()
        self.positions_button = QPushButton("1. Tab positions...")
        self.positions_button.clicked.connect(self.edit_tab_positions)
        steps.addWidget(self.positions_button)
        self.setup_button = QPushButton("2. Capture all three tabs")
        self.setup_button.clicked.connect(lambda: self.begin("setup"))
        steps.addWidget(self.setup_button)
        self.scan_button = QPushButton("4. Check setup and scan stock")
        self.scan_button.clicked.connect(lambda: self.begin("stock"))
        steps.addWidget(self.scan_button)
        steps.addStretch()
        form.addLayout(steps)
        row = QHBoxLayout()
        row.addWidget(QLabel("Review tab"))
        self.tab_choice = QComboBox()
        for key, name in TAB_NAMES.items():
            self.tab_choice.addItem(name, key)
        self.tab_choice.currentIndexChanged.connect(self.preview)
        row.addWidget(self.tab_choice)
        self.capture = QPushButton("Capture selected tab")
        self.capture.clicked.connect(lambda: self.begin("capture"))
        row.addWidget(self.capture)
        self.clear = QPushButton("Clear tab references")
        self.clear.clicked.connect(self.clear_tabs)
        row.addWidget(self.clear)
        row.addStretch()
        form.addLayout(row)
        setup_note = QLabel("Step 3: pick each tab in Review tab, check that its preview shows that tab selected, tick the box and press Use this tab reference. To redo one tab: select it in the game, press Capture selected tab and hover its name during the 5-second countdown")
        setup_note.setWordWrap(True)
        form.addWidget(setup_note)
        self.image = QLabel("Capture the selected bases, products and currency tabs once")
        self.image.setFixedHeight(50)
        self.image.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        form.addWidget(self.image)
        row = QHBoxLayout()
        self.accept_check = QCheckBox("The preview shows this tab selected")
        row.addWidget(self.accept_check)
        self.accept = QPushButton("3. Use this tab reference")
        self.accept.clicked.connect(self.accept_reference)
        row.addWidget(self.accept)
        self.tab_status = QLabel()
        row.addWidget(self.tab_status, 1)
        form.addLayout(row)
        self.stock = QTableWidget(0, 4)
        self.stock.setHorizontalHeaderLabels(["Product", "Observed", "Storage target", "Needed"])
        self.stock.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.stock.verticalHeader().hide()
        self.stock.setMaximumHeight(210)
        self.stock.setMinimumHeight(130)
        self.target_spins = {}
        form.addWidget(self.stock)
        row = QHBoxLayout()
        row.addWidget(QLabel("Maximum items this run"))
        self.maximum = QSpinBox()
        self.maximum.setRange(1, 100)
        self.maximum.setValue(host.state.get("refill_config", {}).get("max_items", 3))
        row.addWidget(self.maximum)
        save = QPushButton("Save targets and item limit")
        save.clicked.connect(self.save)
        row.addWidget(save)
        currency = QPushButton("Edit currency limits")
        currency.clicked.connect(lambda: host.navigation.setCurrentWidget(host.craft_page))
        row.addWidget(currency)
        row.addStretch()
        form.addLayout(row)
        self.budget = QLabel()
        self.budget.setWordWrap(True)
        self.budget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.budget.setMinimumHeight(34)
        form.addWidget(self.budget)
        self.confirm = QCheckBox("Stash and inventory are visible; the staging cell and cursor are empty; I reviewed the targets and run limits")
        self.confirm.toggled.connect(self.buttons)
        form.addWidget(self.confirm)
        layout.addWidget(self.form)
        row = QHBoxLayout()
        self.start = QPushButton("Start storage refill")
        self.start.setObjectName("primary")
        self.start.clicked.connect(lambda: self.begin("run"))
        self.stop_button = QPushButton("Stop · F8")
        self.stop_button.clicked.connect(host.stop)
        self.export_button = QPushButton("Export refill log")
        self.export_button.clicked.connect(self.export)
        row.addWidget(self.start)
        row.addWidget(self.stop_button)
        row.addWidget(self.export_button)
        row.addStretch()
        layout.addLayout(row)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        layout.addWidget(self.log, 1)
        self.status = QLabel("No automatic selling. Refill uses your existing product definitions and assigned recipes")
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.status.setMinimumHeight(40)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self):
        self.form.setEnabled(not self.host.busy)
        self.stop_button.setEnabled(self.host.busy)
        self.export_button.setEnabled(not self.host.busy)
        if not self.host.busy:
            report, _ = stock_report(self.host.state.get("snapshots", {}), self.host.state["catalog"])
            for spin in self.target_spins.values():
                spin.hide()
            self.stock.setRowCount(len(report))
            self.target_spins = {}
            for row, product in enumerate(report):
                for column, text in ((0, product["name"]), (1, product["observed"]), (3, product["shortfall"])):
                    item = QTableWidgetItem(str(text))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.stock.setItem(row, column, item)
                spin = self.stock.cellWidget(row, 2)
                if spin is None:
                    spin = QSpinBox()
                    spin.setRange(0, 9999)
                    self.stock.setCellWidget(row, 2, spin)
                spin.setValue(product["target"])
                spin.show()
                self.target_spins[product["id"]] = spin
            run = self.host.state.get("refill_run", {})
            self.log.setPlainText("\n".join(e["message"] for e in run.get("log", [])))
            self.log.moveCursor(QTextCursor.MoveOperation.End)
            if run:
                self.status.setText(f"{len(run.get('cycles', []))} stored · {sum(run.get('attempts', {}).values())} currency attempts · {run['phase']}")
        config = self.host.state.get("craft_config", {})
        limits = ", ".join(f"{currency_label(k)} {e['limit']}" for k, e in config.get("currencies", {}).items() if e.get("limit"))
        self.budget.setText(f"Whole-run currency limit: {config.get('total_limit', 'not set')}. {limits or 'Set currency limits on Craft one item'}. Limits do not reset between items.")
        self.budget.setToolTip(self.budget.text())
        refs = self.host.state.get("refill_tabs", {})
        self.tab_status.setText(" · ".join(f"{name}: {'ready' if refs.get(key, {}).get('accepted') else 'missing'}" for key, name in TAB_NAMES.items()))
        self.preview()
        self.buttons()
        if self.candidate:
            self.status.setText("Check which tab is selected in the preview, tick the box, then click Use this tab reference")
        if self.last_error:
            self.status.setText(self.last_error)
            self.status.setToolTip(self.last_error)

    def preview(self):
        key = self.tab_choice.currentData()
        candidate = self.candidate if self.candidate and self.candidate["key"] == key else None
        reference = candidate["reference"] if candidate else self.host.state.get("refill_tabs", {}).get(key)
        self.accept.setEnabled(reference is not None and not reference.get("accepted", False))
        self.accept_check.setChecked(False)
        if reference:
            image = QImage.fromData(base64.b64decode(reference["image"]), "PNG")
            self.image.setPixmap(QPixmap.fromImage(image).scaled(900, 48, Qt.AspectRatioMode.KeepAspectRatio))
        else:
            self.image.setText("No reference for this selected tab yet")

    def buttons(self):
        self.start.setEnabled(not self.host.busy and self.confirm.isChecked())

    def save(self):
        for product in self.host.state["catalog"]["products"]:
            if product["id"] in self.target_spins:
                product["storage_target"] = self.target_spins[product["id"]].value()
        self.host.state["refill_config"] = dict(max_items=self.maximum.value())
        if not self.host.save():
            self.status.setText("Could not save refill settings. No run was started")
            return False
        self.status.setText("Storage targets and item limit saved")
        return True

    def accept_reference(self):
        key = self.tab_choice.currentData()
        candidate = self.candidate if self.candidate and self.candidate["key"] == key else None
        reference = candidate["reference"] if candidate else self.host.state.get("refill_tabs", {}).get(key)
        if not reference or not self.accept_check.isChecked():
            self.status.setText("Check the preview and its confirmation box first")
            return
        refs = self.host.state.setdefault("refill_tabs", {})
        previous = copy.deepcopy(refs.get(key))
        refs[key] = dict(reference, accepted=True)
        if not self.host.save():
            if previous is None:
                refs.pop(key)
            else:
                refs[key] = previous
            self.status.setText("Could not save this tab reference")
            return
        self.candidate = None
        self.accept_check.setChecked(False)
        self.confirm.setChecked(False)
        self.refresh()

    def edit_tab_positions(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Stash tab label positions")
        layout = QGridLayout(dialog)
        note = QLabel("Positions of the tabs assigned to Bases, Results and Currency. Keep their names visible on the same row; the click heights do not need to be identical. These positions do not change the stash grid calibration")
        note.setWordWrap(True)
        layout.addWidget(note, 0, 0, 1, 3)
        points = self.host.state.get("refill_setup", {}).get("points", {})
        fields = {}
        for row, (key, name) in enumerate(TAB_NAMES.items(), 1):
            layout.addWidget(QLabel(name), row, 0)
            fields[key] = []
            for axis in range(2):
                spin = QSpinBox()
                spin.setRange(-32768, 32767)
                spin.setPrefix("X " if axis == 0 else "Y ")
                spin.setValue(points.get(key, [0, 0])[axis])
                fields[key].append(spin)
                layout.addWidget(spin, row, axis + 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons, 4, 0, 1, 3)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        from .inventory_setup import validate_setup
        setup = dict(points={k: [s.value() for s in spins] for k, spins in fields.items()},
                     grid=copy.deepcopy(self.host.state["grid"]),
                     window_rect=copy.deepcopy(self.host.state.get("empty_reference", {}).get("window_rect")))
        proposed = dict(self.host.state, refill_setup=setup)
        try:
            validate_setup(proposed)
            self.host.state["refill_setup"] = setup
            self.host.save()
            self.status.setText("Tab positions saved. Capture all three tabs, then review each preview")
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))

    def clear_tabs(self):
        self.host.state.pop("refill_tabs", None)
        self.candidate = None
        self.host.save()
        self.confirm.setChecked(False)
        self.refresh()

    def begin(self, task):
        if self.host.busy:
            return
        try:
            if not self.save():
                return
            if task in ("run", "stock"):
                if task == "run" and not self.confirm.isChecked():
                    raise ValueError("Confirm the empty staging cell, cursor and run limits first")
                validate_refill(self.host.state)
                self.candidate = None
            elif task == "setup":
                from .inventory_setup import validate_setup
                validate_setup(self.host.state)
                self.candidate = None
            else:
                from .inventory_transfer import setup_geometry
                setup_geometry(self.host.state)
            if task in ("run", "stock", "setup"):
                from .inventory_setup import focus_preserving_geometry
                focus_preserving_geometry(self.host.state["empty_reference"]["window_rect"])
            self.task, self.key, self.seconds = task, self.tab_choice.currentData(), 5
            self.last_error = ""
            self.host.stop_event = threading.Event()
            self.host.set_busy(True)
            self.host.navigation.setTabEnabled(self.host.navigation.indexOf(self), True)
            self.host.navigation.setCurrentWidget(self)
            self.countdown()
            self.timer.start()
        except (ValueError, KeyError, BackendError) as exc:
            self.status.setText(str(exc))

    def countdown(self):
        if self.task in ("setup", "stock"):
            self.status.setText(f"{self.seconds} seconds: keep stash and inventory open; leave the mouse still. F8 stops. No item transfers or currency use")
            return
        self.status.setText(f"{self.seconds} seconds: " + ("focus Path of Exile with stash and inventory open. Leave the mouse still; F8 stops." if self.task == "run" else
                            f"select {TAB_NAMES[self.key]} in the game and hover over its tab name. The cursor will move away to capture the row."))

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
        if not foreground_is_game():
            self.host.set_busy(False)
            self.status.setText("Focus Path of Exile during the countdown. Nothing started")
            return
        worker = RefillWorker(self.host, self.task if self.task in ("run", "setup", "stock") else (self.key, cursor_position()))
        self.host.worker = worker
        worker.message.connect(self.log.appendPlainText)
        worker.progress.connect(self.progress)
        worker.completed.connect(self.completed)
        worker.finished.connect(self.host.worker_finished)
        self.log.clear()
        self.status.setText("Running. F8 stops; no recovery clicks are performed after a failure")
        worker.start()

    def progress(self, update):
        self.status.setText(f"{update['stored']} stored · {update['attempts']} currency attempts · {update['phase']}")

    def completed(self, result, error):
        self.last_error = error
        if self.task in ("run", "setup", "stock"):
            self.host.state = result
            self.confirm.setChecked(False)
            self.host.refresh()
            QApplication.beep()
            if self.task == "setup" and not error:
                self.tab_choice.setCurrentIndex(0)
                self.status.setText("All three captured. Review each tab preview and click Use this tab reference")
            elif self.task == "stock" and not error:
                self.status.setText("Setup checked. Both stash tabs scanned; no items moved or currency used")
        elif result:
            self.candidate = result
            self.accept_check.setChecked(False)
            self.status.setText("Check which tab is selected in the preview, tick the box, then click Use this tab reference")
        if error:
            self.status.setText(error)
            self.status.setToolTip(error)
        self.preview()

    def cancel_countdown(self):
        if self.timer.isActive():
            self.timer.stop()
            self.host.set_busy(False)
            self.status.setText("Cancelled before input")
            return True
        return False

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export refill run", "inventory-refill-log.json", "JSON (*.json)")
        if path:
            try:
                atomic_json(path, dict(version=1, run=self.host.state.get("refill_run", {}),
                                       active_item=self.host.state.get("transfer_session", {})))
                self.status.setText("Refill log exported")
            except OSError as exc:
                self.status.setText(f"Could not export: {exc}")
