"""Merchant tab observations, independent of crafting and storage counts."""
import copy
import threading

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap, QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QHeaderView, QSplitter,
    QPlainTextEdit, QTabWidget, QFileDialog, QProgressBar, QDialog, QCheckBox, QSizePolicy)

from .merchant import (capture_identity, capture_empty, live_scan, new_snapshot, report,
                       merchant_grid, validate_identity, decode_patch)
from .inventory_vision import decode_image
from .inventory_setup import focus_preserving_geometry
from .storage import atomic_json
from .merchant_listing import listing_summary
from .inventory_reader import copy_mode


class MerchantWorker(QThread):
    completed = Signal(object, str)
    progress = Signal(int)

    def __init__(self, host, task):
        super().__init__()
        self.config = copy.deepcopy(host.state["merchant"])
        self.catalog = copy.deepcopy(host.state["catalog"])
        self.stop, self.task = host.stop_event, task
        self.advanced_copy = copy_mode(host.state)

    def run(self):
        result, error = None, ""
        try:
            if self.task == "identity":
                result = capture_identity(self.config, self.stop)
            elif self.task == "empty":
                result = capture_empty(self.config, self.stop)
            else:
                result = new_snapshot(self.config)
                live_scan(self.config, self.catalog, self.stop, result,
                          lambda r: self.progress.emit((r["row"]-1)*12+r["column"]), advanced_copy=self.advanced_copy)
        except Exception as exc:
            error = str(exc)
        self.completed.emit(result, error)


class MerchantPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host, self.last_message = host, ""
        host.state.setdefault("merchant", dict(version=1, tab="5", grid=dict(first=[0, 0], last=[0, 0]),
            neutral=list(host.state.get("transfer_setup", {}).get("neutral", [0, 0])),
            window_rect=list(host.state.get("empty_reference", {}).get("window_rect", []))))
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        note = QLabel("Your Merchant tab. Read item positions, product matches and copied prices. Storage counts stay separate")
        note.setWordWrap(True)
        layout.addWidget(note)
        row = QHBoxLayout()
        self.scan = QPushButton("Scan Merchant tab")
        self.scan.setObjectName("primary")
        self.scan.clicked.connect(lambda: self.begin("scan"))
        self.stop = QPushButton("Stop · F8")
        self.stop.clicked.connect(host.stop)
        self.export = QPushButton("Export observations")
        self.export.clicked.connect(self.export_observations)
        self.toggle = QPushButton("Calibration")
        self.toggle.setCheckable(True)
        for button in (self.scan, self.stop, self.export, self.toggle): row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.setup = QWidget()
        form = QGridLayout(self.setup)
        form.setContentsMargins(0, 4, 0, 6)
        self.fields = {}
        config = host.state["merchant"]
        for rownum, (key, label) in enumerate((("first", "Top-left cell centre"), ("last", "Bottom-right cell centre"), ("neutral", "Inspection point"))):
            form.addWidget(QLabel(label), rownum, 0)
            values = config["grid"][key] if key != "neutral" else config["neutral"]
            self.fields[key] = []
            for axis in range(2):
                spin = QSpinBox()
                spin.setRange(-32768, 32767)
                spin.setPrefix("X " if axis == 0 else "Y ")
                spin.setAccessibleName(label + (" X" if axis == 0 else " Y"))
                spin.setValue(values[axis])
                self.fields[key].append(spin)
                form.addWidget(spin, rownum, axis+1)
            capture = QPushButton("Capture in 3 seconds")
            capture.clicked.connect(lambda checked=False, key=key: self.capture_point(key))
            form.addWidget(capture, rownum, 3)
        buttons = QHBoxLayout()
        save = QPushButton("Save positions")
        save.clicked.connect(self.save_positions)
        panel = QPushButton("Capture panel reference")
        panel.clicked.connect(lambda: self.begin("identity"))
        empty = QPushButton("Capture empty-grid reference")
        empty.clicked.connect(lambda: self.begin("empty"))
        for button in (save, panel, empty): buttons.addWidget(button)
        form.addLayout(buttons, 3, 0, 1, 4)
        hint = QLabel("Open Manage Shop at Faustus and choose your Merchant tab. Capture cell centres on that grid. The inspection point must be outside it. Confirm the panel preview before scanning")
        hint.setWordWrap(True)
        form.addWidget(hint, 4, 0, 1, 4)
        layout.addWidget(self.setup)
        self.setup.hide()
        self.toggle.toggled.connect(self.setup.setVisible)
        self.coverage = QLabel()
        self.coverage.setWordWrap(True)
        layout.addWidget(self.coverage)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.addWidget(QLabel("Merchant positions · 12 × 12"))
        self.grid = QTableWidget(12, 12)
        self.grid.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.grid.setStyleSheet("QTableWidget::item {padding:0;} QHeaderView::section {padding:0; min-height:22px;}")
        self.grid.setHorizontalHeaderLabels([str(i) for i in range(1, 13)])
        self.grid.setVerticalHeaderLabels([str(i) for i in range(1, 13)])
        self.grid.horizontalHeader().setMinimumSectionSize(20)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setMinimumSectionSize(16)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.cellClicked.connect(self.show_cell)
        ll.addWidget(self.grid, 1)
        legend = QLabel("P Product · O Other occupied cell · R Review\nE Visually empty + no copied text · ? Unread")
        legend.setWordWrap(True)
        ll.addWidget(legend)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        self.products = QTableWidget(0, 4)
        self.products.setHorizontalHeaderLabels(["Product", "Observed", "Priced", "Target"])
        self.products.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.products.verticalHeader().hide()
        self.products.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3): self.products.setColumnWidth(col, 66)
        rl.addWidget(self.products, 2)
        self.items = QTableWidget(0, 3)
        self.items.setHorizontalHeaderLabels(["Cell", "Product / item", "Copied price"])
        self.items.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.items.verticalHeader().hide()
        self.items.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.items.setColumnWidth(0, 58)
        self.items.setColumnWidth(2, 130)
        self.items.cellClicked.connect(self.show_item)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a cell to inspect its coordinates and copied item text")
        tabs = QTabWidget()
        tabs.addTab(self.items, "Items and prices")
        tabs.addTab(self.detail, "Copied item text")
        self.listing_log = QPlainTextEdit()
        self.listing_log.setReadOnly(True)
        tabs.addTab(self.listing_log, "Listing test")
        self.detail_tabs = tabs
        rl.addWidget(tabs, 3)
        split.addWidget(right)
        split.setChildrenCollapsible(False)
        split.setSizes([380, 850])
        layout.addWidget(split, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 144)
        layout.addWidget(self.progress)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(42)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.status)
        self.refresh()

    def refresh(self):
        self.setup.setEnabled(not self.host.busy)
        for button in (self.scan, self.toggle, self.export): button.setEnabled(not self.host.busy)
        self.stop.setEnabled(self.host.busy)
        snapshot = self.host.state["merchant"].get("snapshot", {})
        summary = report(snapshot, self.host.state["catalog"])
        self.records = {(r["row"], r["column"]): r for r in summary["records"]}
        for row in range(1, 13):
            for col in range(1, 13):
                record = self.records.get((row, col), {})
                item = record.get("item") or {}
                symbol = "E" if record.get("status") == "Empty" else "?" if record.get("status") == "Unread" else (
                    "P" if item.get("product_id") else "O" if item.get("kind") == "Other item cell" else "R") if record else ""
                cell = QTableWidgetItem(symbol)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                cell.setForeground(QColor("#d8bd83" if symbol == "P" else "#a1a1a6"))
                cell.setToolTip(f"Row {row}, column {col}: " + (item.get("product_name") or item.get("name") or record.get("reason", "Not checked")))
                self.grid.setItem(row-1, col-1, cell)
        self.products.setRowCount(len(summary["products"]))
        for row, product in enumerate(summary["products"]):
            for col, key in enumerate(("name", "observed", "priced", "target")):
                value = "Not scanned" if not snapshot and key in ("observed", "priced") else str(product[key])
                self.products.setItem(row, col, QTableWidgetItem(value))
        self.visible_items = [r for r in summary["records"] if r.get("raw") or r["status"] == "Unread"]
        self.items.setRowCount(len(self.visible_items))
        for row, record in enumerate(self.visible_items):
            item = record.get("item") or {}
            price = item.get("price", {})
            label = f"{price['amount']} {price['currency']}" if price.get("status") == "Copied price" else price.get("status", "Unread")
            for col, value in enumerate((f"{record['row']}, {record['column']}", item.get("product_name") or item.get("name") or record["reason"], label)):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.items.setItem(row, col, cell)
        self.coverage.setText(f"{snapshot.get('state', 'Not scanned')} · {summary['checked']}/144 cells checked · {summary['occupied_cells']} occupied cells · {summary['empty']} empty · {summary['unread']} unread")
        listing = self.host.state.get("merchant_listing", {})
        lines = [listing_summary(listing)]
        if listing:
            lines += ["", "Supervised single-item test. No scheduled pricing or merchant refill.", ""]
            lines += [f"{event['time']}  {event['message']}" for event in listing["events"]]
            if listing.get("observed_price"):
                lines += ["", "Copied price: " + listing["observed_price"].get("text", "Not copied")]
        self.listing_log.setPlainText("\n".join(lines))
        if not self.host.busy: self.progress.setValue(summary["checked"])
        self.status.setText(self.last_message or (listing_summary(listing) if listing else
            "Scanning does not move items or change prices. A missing item is not proof of a sale."))

    def show_cell(self, row, col):
        record = self.records.get((row+1, col+1))
        if record:
            self.detail.setPlainText(f"Merchant tab · Row {row+1}, column {col+1} · Screen {record['x']}, {record['y']}\n{record['status']} · {record.get('reason', '')}\nChecked {record['checked']}\n\n{record['raw']}")
            self.detail_tabs.setCurrentWidget(self.detail)

    def show_item(self, row, column):
        record = self.visible_items[row]
        self.show_cell(record["row"]-1, record["column"]-1)

    def save_positions(self):
        config = self.host.state["merchant"]
        grid = {key: [s.value() for s in self.fields[key]] for key in ("first", "last")}
        neutral = [s.value() for s in self.fields["neutral"]]
        if grid != config["grid"] or neutral != config["neutral"]:
            config.update(grid=grid, neutral=neutral)
            config.pop("identity", None)
            config.pop("empty_reference", None)
        self.host.save()
        self.last_message = "Merchant positions saved. Capture and confirm the panel reference. Stash calibration is unchanged."
        self.refresh()

    def capture_point(self, key):
        if self.host.busy: return
        self.task, self.point_key, self.seconds = "point", key, 3
        self.host.stop_event = threading.Event()
        self.host.set_busy(True)
        self.host.navigation.setTabEnabled(self.host.navigation.indexOf(self), True)
        self.status.setText("3 seconds: hover over the requested merchant cell centre or inspection point in PoE. F8 cancels")
        self.timer.start()

    def begin(self, task):
        if self.host.busy: return
        try:
            config = self.host.state["merchant"]
            merchant_grid(config)
            if task != "identity": validate_identity(config)
            focus_preserving_geometry(config["window_rect"])
            self.task, self.seconds = task, 3
            self.host.stop_event = threading.Event()
            self.last_message = ""
            self.host.set_busy(True)
            self.host.navigation.setTabEnabled(self.host.navigation.indexOf(self), True)
            self.status.setText("3 seconds: leave your Merchant tab open and the mouse still. F8 stops. No game clicks will be sent")
            self.timer.start()
        except Exception as exc:
            self.last_message = str(exc)
            self.refresh()

    def tick(self):
        from .windows import key_pressed, foreground_is_game, cursor_position
        from .inventory_capture import game_rect
        if key_pressed("F8") or key_pressed("ESCAPE"):
            self.host.stop()
            return
        self.seconds -= 1
        if self.seconds:
            self.status.setText(f"{self.seconds} seconds: keep your Merchant tab visible. F8 cancels")
            return
        self.timer.stop()
        if not foreground_is_game():
            self.last_message = "PoE is not in the foreground. Nothing started."
            self.host.set_busy(False)
            return
        if self.task == "point":
            for spin, value in zip(self.fields[self.point_key], cursor_position()): spin.setValue(value)
            config = self.host.state["merchant"]
            if config["window_rect"] != game_rect():
                config.pop("identity", None)
                config.pop("empty_reference", None)
            config["window_rect"] = game_rect()
            self.save_positions()
            self.host.set_busy(False)
            return
        worker = MerchantWorker(self.host, self.task)
        self.host.worker = worker
        worker.progress.connect(self.progress.setValue)
        worker.completed.connect(self.completed)
        worker.finished.connect(self.host.worker_finished)
        worker.finished.connect(self.after_worker)
        self.status.setText("Reading the Merchant tab. Empty cells can take longer. F8 stops")
        worker.start()

    def completed(self, result, error):
        self.last_message = error
        if self.task == "scan" and result:
            self.host.state["merchant"]["snapshot"] = result
            if result.get("reference_contradicted"):
                self.host.state["merchant"].pop("empty_reference", None)
            self.host.save()
            if not error: self.last_message = "Merchant scan saved. Item movement, listing changes and sales detection are not enabled."
        elif result and not error:
            self.pending_review = (self.task, result)
        self.refresh()

    def after_worker(self):
        pending = getattr(self, "pending_review", None)
        self.pending_review = None
        if pending and not self.host.closing:
            self.review_reference(*pending)

    def review_reference(self, task, reference):
        dialog = QDialog(self)
        dialog.setWindowTitle("Review merchant reference")
        layout = QVBoxLayout(dialog)
        text = "Merchant is open, Shop is selected, and this is the tab I want to use" if task == "identity" else "All 144 cells are empty; no tooltip or search highlight covers the grid"
        for image in ([decode_patch(reference["title"]), decode_patch(reference["tabs"])] if task == "identity" else [decode_image(reference["image"])]):
            preview = QLabel()
            preview.setPixmap(QPixmap.fromImage(image).scaled(620, 500, Qt.AspectRatioMode.KeepAspectRatio))
            layout.addWidget(preview)
        check = QCheckBox(text)
        layout.addWidget(check)
        accept = QPushButton("Use this reference")
        accept.setEnabled(False)
        check.toggled.connect(accept.setEnabled)
        accept.clicked.connect(dialog.accept)
        layout.addWidget(accept)
        if dialog.exec() == QDialog.DialogCode.Accepted and check.isChecked():
            reference["accepted"] = True
            self.host.state["merchant"]["identity" if task == "identity" else "empty_reference"] = reference
            self.host.save()
            self.last_message = "Merchant reference saved."
            self.refresh()

    def cancel_countdown(self):
        if not self.timer.isActive(): return False
        self.timer.stop()
        self.last_message = "Cancelled before reading."
        self.host.set_busy(False)
        return True

    def export_observations(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export merchant observations", "merchant-observations.json", "JSON (*.json)")
        if path:
            try:
                config = self.host.state["merchant"]
                atomic_json(path, dict(version=1, merchant=config, listing_test=self.host.state.get("merchant_listing"),
                                       report=report(config.get("snapshot", {}), self.host.state["catalog"])))
                self.last_message = "Merchant observations exported."
            except OSError as exc: self.last_message = str(exc)
            self.refresh()
