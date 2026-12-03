"""Standalone development UI; does not import the crafting window or runner."""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
import sys
import threading

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox,
    QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMainWindow,
    QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from .inventory import Grid, TABS, VERSION, tab_role, counts, new_snapshot, scan_cells
from .storage import asset_path, atomic_json
from . import theme
from .theme import STYLE
from .inventory_catalog import default_catalog, classify_snapshot

TAB_STYLE = ("QTabBar::tab { background:#232325; color:#a1a1a6; padding:7px 12px; border:0; }"
             "QTabBar::tab:selected { background:#19191b; color:#ededed; border-bottom:2px solid #d8bd83; }"
             "QTabBar::tab:hover { background:#2a2a2d; color:#ededed; }")


def dev_data_path():
    # Deliberately ignore the stable app's data-dir environment variable.
    root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return root / "inventory-dev-data" / "inventory.json"


class ScanWorker(QThread):
    observed = Signal(object)
    completed = Signal(object, str)

    def __init__(self, snapshot, stop_event, reader_factory=None, profile=None, *, advanced_copy=False):
        super().__init__()
        self.snapshot, self.stop_event = snapshot, stop_event
        self.reader_factory = reader_factory
        self.profile = profile
        self.advanced_copy = advanced_copy is True

    def run(self):
        from .inventory_reader import ReadOnlyReader
        error = ""
        reader = None
        try:
            reader = self.reader_factory(self.stop_event) if self.reader_factory else ReadOnlyReader(self.stop_event, advanced_copy=self.advanced_copy)
            self.snapshot['advanced_copy'] = self.advanced_copy
            visual = None
            if self.snapshot.get("scan_mode", "clipboard") != "clipboard":
                from .inventory_capture import capture_grid
                from .inventory_vision import compare_grid, encode_image
                grid = Grid(tuple(self.snapshot["grid"]["first"]), tuple(self.snapshot["grid"]["last"]))
                first, bounds = capture_grid(reader, grid)
                reader._wait(.2)
                second, second_bounds = capture_grid(reader, grid)
                if bounds != second_bounds:
                    raise ValueError("The game window changed between captures")
                visual = compare_grid(self.profile, first, second, grid, bounds)
                self.snapshot.update(visual_image=encode_image(second), reference_id=self.profile["id"])
            scan_cells(reader, self.snapshot, self.observed.emit, visual)
        except Exception as exc:
            error = str(exc).replace("Crafting", "Mapping").replace("crafting", "mapping")
            self.snapshot["state"] = "Interrupted"
        finally:
            if reader:
                try:
                    reader.close()
                except Exception as exc:
                    error = error + " " + str(exc)
        self.completed.emit(self.snapshot, error)


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setStretchLastSection(True)
    widget.setAlternatingRowColors(True)
    widget.setWordWrap(False)
    return widget


def put(widget, row, values):
    for col, value in enumerate(values):
        cell = QTableWidgetItem(str(value) if value is not None else "?")
        cell.setToolTip(cell.text())
        widget.setItem(row, col, cell)


class InventoryWindow(QMainWindow):
    def __init__(self, data_file=None):
        super().__init__()
        self.data_file = Path(data_file) if data_file else dev_data_path()
        self.state = {"schema": 1, "grid": {"first": [0, 0], "last": [0, 0]}, "snapshots": {}}
        load_error = ""
        if self.data_file.exists():
            try:
                data = json.loads(self.data_file.read_text(encoding="utf-8"))
                if data.get("schema") != 1 or not isinstance(data.get("snapshots"), dict):
                    raise ValueError("Unsupported inventory file")
                Grid(tuple(data["grid"]["first"]), tuple(data["grid"]["last"])).point(1, 1)
                self.state = data
            except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
                load_error = f"Could not load saved mapping: {exc}"
        self.state.setdefault("catalog", default_catalog())
        self.worker = None
        self.stop_event = threading.Event()
        self.busy = False
        self.closing = False
        self.pending = None
        self.previous_snapshot = None
        self.capture_index = None
        self.reference_pending = False
        self.seconds = 0
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.setWindowTitle(f"Crafting Exile | Inventory mapper {VERSION} (Development)")
        self.setWindowIcon(QIcon(str(asset_path("app.ico"))))
        self.setStyleSheet(theme.STYLE)
        self.resize(1280, 820)
        self.setMinimumSize(980, 720)
        root = QWidget()
        self.navigation = QTabWidget()
        self.navigation.setStyleSheet(theme.build_tab_style())
        self.navigation.addTab(root, "Stash grid")
        self.setCentralWidget(self.navigation)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel("Stash grid")
        title.setStyleSheet("font-size:20px; font-weight:600")
        heading.addWidget(title)
        self.heading_note = QLabel("Scans read item text with Ctrl+C and never click items")
        self.heading_note.setObjectName("subtitle")
        heading.addWidget(self.heading_note)
        heading.addStretch()
        self.scan_mode = QComboBox()
        for text, value in [("Read every cell", "clipboard"), ("Check empty cells", "audit"), ("Fast scan (after the check)", "fast")]:
            self.scan_mode.addItem(text, value)
        self.scan_mode.setCurrentIndex(max(0, self.scan_mode.findData(self.state.get("scan_mode", "clipboard"))))
        self.scan_mode.setToolTip("Fast scan needs an empty-tab picture on Empty cells and one passing Check empty cells scan")
        heading.addWidget(self.scan_mode)
        self.export_button = QPushButton("Export observations")
        self.export_button.clicked.connect(self.export)
        heading.addWidget(self.export_button)
        layout.addLayout(heading)
        intro = QLabel("Open the tab you use for Bases in the game. Press Capture, then within 3 seconds hover the centre of the top-left cell. Do the same for the bottom-right cell. Then scan a few selected cells to check that they line up")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        setup = QGridLayout()
        self.tab = QComboBox()
        self.tab.addItems(["Bases", "Results"])
        self.tab.currentIndexChanged.connect(self.switch_tab)
        setup.addWidget(QLabel("Stash role"), 0, 0)
        setup.addWidget(self.tab, 1, 0)
        self.coordinates = []
        self.capture_buttons = []
        for index, (key, label) in enumerate((("first", "Top-left cell centre"), ("last", "Bottom-right cell centre"))):
            column = 1 + index
            setup.addWidget(QLabel(label), 0, column)
            row = QHBoxLayout()
            spins = []
            for axis, value in zip(("X", "Y"), self.state["grid"][key]):
                spin = QSpinBox()
                spin.setRange(-32000, 32000)
                spin.setPrefix(axis + " ")
                spin.setValue(value)
                spin.setAccessibleName(label + " " + axis)
                spin.setMinimumWidth(88)
                row.addWidget(spin)
                spins.append(spin)
            self.coordinates.append(spins)
            button = QPushButton("Capture")
            button.setToolTip("Capture the mouse position after 3 seconds")
            button.clicked.connect(lambda checked=False, i=index: self.capture(i))
            row.addWidget(button)
            self.capture_buttons.append(button)
            setup.addLayout(row, 1, column)
        layout.addLayout(setup)
        self.confirm = QCheckBox("I will open my Bases tab before scanning, with no item or currency held on the cursor")
        layout.addWidget(self.confirm)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 10, 0)
        ll.setSpacing(8)
        ll.addWidget(QLabel("Stash positions · Standard 12 × 12"))
        self.grid = QTableWidget(12, 12)
        self.grid.setStyleSheet("QTableWidget::item { padding:0; } QHeaderView::section { padding:0; min-height:24px; }")
        self.grid.setHorizontalHeaderLabels([str(n) for n in range(1, 13)])
        self.grid.setVerticalHeaderLabels([str(n) for n in range(1, 13)])
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.horizontalHeader().setMinimumSectionSize(22)
        self.grid.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.grid.verticalHeader().setMinimumSectionSize(18)
        self.grid.setMinimumSize(330, 240)
        self.grid.cellClicked.connect(self.show_cell)
        ll.addWidget(self.grid, 1)
        legend = QLabel("B Base · P Product · R Needs review · E Empty\n? Could not read · Blank: not scanned yet")
        legend.setWordWrap(True)
        ll.addWidget(legend)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Select a cell or item to inspect its position and copied text")
        self.detail.setObjectName("itemText")
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        self.coverage = QLabel("No scan yet")
        self.coverage.setWordWrap(True)
        self.coverage.setMinimumHeight(38)
        rl.addWidget(self.coverage)
        self.summary = table(["Observed stock", "Count"])
        self.summary.setWordWrap(True)
        self.summary.horizontalHeader().setStretchLastSection(False)
        self.summary.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.summary.setColumnWidth(1, 55)
        rl.addWidget(self.summary, 2)
        self.explanation = QLabel("Product counts use saved definitions. Ambiguous matches are excluded. Use Recipes to assign base filters and Matches to review stock targets")
        self.explanation.setWordWrap(True)
        rl.addWidget(self.explanation)
        self.items = table(["Cell", "Type", "Item / notable combination", "Level"])
        self.items.horizontalHeader().setStretchLastSection(False)
        self.items.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.items.setColumnWidth(0, 65)
        self.items.setColumnWidth(1, 90)
        self.items.setColumnWidth(3, 55)
        self.items.cellClicked.connect(self.show_item)
        self.result_tabs = QTabWidget()
        self.result_tabs.setStyleSheet(theme.build_tab_style())
        self.result_tabs.addTab(self.items, "Items and positions")
        self.result_tabs.addTab(self.detail, "Copied item text")
        rl.addWidget(self.result_tabs, 3)
        split.addWidget(right)
        split.setSizes([390, 830])
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        self.status = QLabel(load_error or "Capture both cell centres, then scan a few selected cells to check that they line up")
        self.status.setWordWrap(True)
        self.status.setFixedHeight(42)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 144)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        footer = QHBoxLayout()
        footnote = QLabel("Each scan replaces what was saved for this tab")
        footnote.setWordWrap(True)
        footer.addWidget(footnote, 1)
        self.scan_selected = QPushButton("Scan selected cells")
        self.scan_selected.clicked.connect(lambda: self.prepare(False))
        self.scan_all = QPushButton("Scan whole tab")
        self.scan_all.setObjectName("primary")
        self.scan_all.clicked.connect(lambda: self.prepare(True))
        self.stop_button = QPushButton("Stop · F8")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop)
        for button in (self.scan_selected, self.scan_all, self.stop_button):
            footer.addWidget(button)
        layout.addLayout(footer)
        from .inventory_catalog_ui import CatalogPages
        self.catalog_ui = CatalogPages(self)
        for title, page in self.catalog_ui.pages:
            self.navigation.addTab(page, title)
        from .inventory_vision_ui import VisionPage
        self.vision_page = VisionPage(self)
        self.navigation.addTab(self.vision_page, "Empty cells")
        from .inventory_plan_ui import PlanPage
        self.plan_page = PlanPage(self)
        self.navigation.addTab(self.plan_page, "Work plan")
        from .inventory_transfer_ui import TransferPage
        self.transfer_page = TransferPage(self)
        self.navigation.addTab(self.transfer_page, "Inventory cell")
        from .inventory_craft_ui import CraftPage
        self.craft_page = CraftPage(self)
        self.navigation.addTab(self.craft_page, "Craft one item")
        from .inventory_refill_ui import RefillPage
        self.refill_page = RefillPage(self)
        self.navigation.addTab(self.refill_page, "Stash tabs")
        from .merchant_ui import MerchantPage
        self.merchant_page = MerchantPage(self)
        self.navigation.addTab(self.merchant_page, "Merchant")
        self.refresh()

    def selected_tab(self):
        return "3" if self.tab.currentIndex() == 0 else "4"

    def snapshot(self):
        return self.state["snapshots"].get(self.selected_tab(), {})

    def switch_tab(self):
        self.confirm.setChecked(False)
        self.confirm.setText(f"I will open my {tab_role(self.selected_tab())} tab before scanning, with no item or currency held on the cursor")
        self.detail.clear()
        self.grid.clearSelection()
        self.refresh()

    def set_busy(self, busy):
        self.busy = busy
        for widget in [self.tab, self.confirm, self.scan_all, self.scan_selected, self.export_button, self.scan_mode,
                       *self.capture_buttons, *(s for row in self.coordinates for s in row)]:
            widget.setEnabled(not busy)
        self.stop_button.setEnabled(busy)
        for index in range(1, self.navigation.count()):
            self.navigation.setTabEnabled(index, not busy)
        if not busy and hasattr(self, "catalog_ui"):
            self.catalog_ui.refresh()
        if not busy and hasattr(self, "plan_page"):
            self.plan_page.refresh()
        if hasattr(self, "transfer_page"):
            self.transfer_page.refresh()
        if hasattr(self, "craft_page"):
            self.craft_page.refresh()
        if hasattr(self, "refill_page"):
            self.refill_page.refresh()
        if hasattr(self, "merchant_page"):
            self.merchant_page.refresh()

    def save(self):
        self.state["scan_mode"] = self.scan_mode.currentData()
        self.state["grid"] = dict(first=[s.value() for s in self.coordinates[0]],
                                  last=[s.value() for s in self.coordinates[1]])
        try:
            atomic_json(self.data_file, self.state)
            return True
        except OSError as exc:
            self.status.setText(f"Could not save observations: {exc}. Export them before closing")
            return False

    def capture(self, index):
        self.capture_index = index
        self.seconds = 3
        self.set_busy(True)
        self.status.setText("Capturing in 3 seconds. Hover over the centre of the requested stash cell")
        self.timer.start()

    def prepare(self, whole):
        if not self.confirm.isChecked():
            self.status.setText("Confirm the stash tab above before scanning. The mapper cannot detect the selected tab name")
            return
        try:
            grid = Grid(*(tuple(s.value() for s in row) for row in self.coordinates))
            cells = [(r, c) for r in range(1, 13) for c in range(1, 13)] if whole else [
                (i.row() + 1, i.column() + 1) for i in self.grid.selectedIndexes()]
            self.pending = new_snapshot(self.selected_tab(), grid, cells)
            mode = self.scan_mode.currentData()
            profile = self.state.get("empty_reference")
            if mode != "clipboard":
                if not profile or not profile.get("accepted"):
                    raise ValueError("Open Empty cells and capture an empty-tab picture first")
                if profile["grid"] != dict(first=list(grid.first), last=list(grid.last)):
                    raise ValueError("Grid coordinates changed. Capture a new empty-grid reference")
                if mode == "fast" and not profile.get("verified"):
                    raise ValueError("Run a successful whole-tab audit before using Fast scan")
            self.pending["scan_mode"] = mode
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self.stop_event = threading.Event()
        self.seconds = 5
        self.set_busy(True)
        self.status.setText(f"Scanning in 5 seconds. Focus Path of Exile, open your {tab_role(self.selected_tab())} tab, then leave the mouse still. F8 or Escape stops")
        if mode != "clipboard":
            self.status.setText(f"Scanning in 5 seconds. Open your {tab_role(self.selected_tab())} tab in the game; keep the mouse outside the stash grid. F8 stops")
        self.timer.start()

    def tick(self):
        from .windows import cursor_position, key_pressed
        if key_pressed("F8") or key_pressed("ESCAPE"):
            self.stop()
            return
        self.seconds -= 1
        if self.seconds > 0:
            if self.reference_pending:
                self.status.setText(f"Capturing empty grid in {self.seconds} seconds. Keep an EMPTY standard tab visible and the mouse outside its grid")
            else:
                self.status.setText(f"{'Capturing' if self.capture_index is not None else 'Scanning'} in {self.seconds} seconds. Keep the required stash tab visible")
            return
        self.timer.stop()
        if self.reference_pending:
            self.reference_pending = False
            self.vision_page.start_capture()
            return
        if self.capture_index is not None:
            try:
                point = cursor_position()
                for spin, value in zip(self.coordinates[self.capture_index], point):
                    spin.setValue(value)
                self.save()
                self.status.setText(f"Captured screen position {point[0]}, {point[1]}")
            except Exception as exc:
                self.status.setText(str(exc))
            finally:
                self.capture_index = None
                self.set_busy(False)
            return
        self.previous_snapshot = copy.deepcopy(self.state["snapshots"].get(self.selected_tab()))
        self.state["snapshots"][self.selected_tab()] = copy.deepcopy(self.pending)
        from .inventory_reader import copy_mode
        self.worker = ScanWorker(self.pending, self.stop_event, profile=copy.deepcopy(self.state.get("empty_reference")),
                                 advanced_copy=copy_mode(self.state))
        self.worker.observed.connect(self.observed)
        self.worker.completed.connect(self.completed)
        self.worker.finished.connect(self.worker_finished)
        self.status.setText("Reading stash cells. Keep this tab open and leave the mouse still. F8 or Escape stops")
        self.refresh()
        self.worker.start()

    def observed(self, record):
        self.snapshot()["records"].append(record)
        self.refresh()

    def completed(self, snapshot, error):
        if error and not snapshot.get("records") and self.previous_snapshot:
            self.state["snapshots"][snapshot["tab"]] = self.previous_snapshot
            self.previous_snapshot = None
            self.refresh()
            self.status.setText(error + ". Previous observations were kept")
            self.save()
            return
        self.state["snapshots"][snapshot["tab"]] = snapshot
        self.previous_snapshot = None
        audit = snapshot.get("visual_audit")
        profile = self.state.get("empty_reference")
        if audit and profile and snapshot.get("reference_id") == profile["id"]:
            profile["verified"] = audit["passed"]
            profile["last_audit"] = audit
        if hasattr(self, "vision_page"):
            self.vision_page.refresh()
        self.refresh()
        self.status.setText(error or "Scan finished. Counts include only identified cluster stock. Unread cells may be empty or may need another scan")
        if audit and not error:
            self.status.setText(audit["note"])
        self.save()

    def worker_finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.pending = None
        self.confirm.setChecked(False)
        self.set_busy(False)
        if self.closing:
            self.close()

    def stop(self):
        self.stop_event.set()
        if hasattr(self, "merchant_page") and self.merchant_page.cancel_countdown():
            return
        if hasattr(self, "refill_page") and self.refill_page.cancel_countdown():
            return
        if hasattr(self, "craft_page") and self.craft_page.cancel_countdown():
            return
        if hasattr(self, "transfer_page") and self.transfer_page.cancel_countdown():
            return
        if self.timer.isActive():
            self.timer.stop()
            self.capture_index = None
            self.reference_pending = False
            self.pending = None
            self.set_busy(False)
            self.status.setText("Cancelled before scanning")
        elif self.worker:
            self.status.setText("Stopping and releasing copy keys")

    def refresh(self):
        snapshot = classify_snapshot(self.snapshot(), self.state["catalog"])
        records = snapshot.get("records", [])
        indexed = {(r["row"], r["column"]): r for r in records}
        for row in range(1, 13):
            for col in range(1, 13):
                record = indexed.get((row, col))
                item = record.get("item") if record else None
                symbol = {"Base": "B", "Product": "P"}.get(item["kind"], "R") if item else "E" if record and record["status"] == "Empty" else "?" if record else ""
                cell = self.grid.item(row - 1, col - 1)
                if cell is None:
                    cell = QTableWidgetItem()
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.grid.setItem(row - 1, col - 1, cell)
                cell.setText(symbol)
                cell.setForeground(QColor("#d8bd83" if symbol in ("B", "P") else "#a1a1a6"))
                cell.setToolTip(f"Row {row}, column {col}: " + ((item["group"] or item["note"]) if item else record["reason"] if record else "Not checked"))
        stock = counts(snapshot)
        self.summary.setRowCount(len(stock))
        for index, (group, count) in enumerate(sorted(stock.items())):
            positions = "; ".join(f"({r['row']}, {r['column']})" for r in records if r.get("item") and r["item"]["group"] == group)
            put(self.summary, index, [group, count])
            self.summary.item(index, 0).setToolTip(group + "\nPositions (row, column): " + positions)
        self.summary.resizeRowsToContents()
        self.visible_records = [r for r in records if r.get("item")]
        self.items.setRowCount(len(self.visible_records))
        for index, record in enumerate(self.visible_records):
            item = record["item"]
            put(self.items, index, [f"{record['row']}, {record['column']}", item["kind"],
                                   " + ".join(item["notables"]) or item["base"], item["item_level"]])
        unread = sum(r["status"] == "Unread" for r in records)
        empty = sum(r["status"] == "Empty" for r in records)
        reviewed = len(self.visible_records) - sum(stock.values())
        stamp = snapshot.get("finished") or snapshot.get("started") or ""
        if stamp:
            from datetime import datetime
            stamp = datetime.fromisoformat(stamp).astimezone().strftime("%d %b %H:%M:%S")
        self.coverage.setText(f"{sum(stock.values())} counted · {reviewed} review/other · {empty} empty · {unread} unread · {144-len(records)} unchecked\n"
                              f"{snapshot.get('state', 'No scan yet')}{' · '+stamp if stamp else ''} · Observations, not live stock")
        self.progress.setRange(0, len(snapshot.get("selected", [])) or 144)
        self.progress.setValue(len(records))
        if hasattr(self, "catalog_ui") and not self.busy:
            self.catalog_ui.refresh()
        if hasattr(self, "plan_page") and not self.busy:
            self.plan_page.refresh()

    def show_cell(self, row, col):
        self.result_tabs.setCurrentIndex(1)
        snapshot = classify_snapshot(self.snapshot(), self.state["catalog"])
        record = next((r for r in snapshot.get("records", []) if (r["row"], r["column"]) == (row + 1, col + 1)), None)
        if not record:
            self.detail.setPlainText(f"{tab_role(self.selected_tab())} · Row {row+1}, column {col+1}\nNot checked")
            return
        item = record.get("item")
        self.detail.setPlainText(f"{tab_role(self.selected_tab())} · Row {row+1}, column {col+1} · Screen {record['x']}, {record['y']}\n"
                                 f"{item['note'] if item else record['reason']}\nChecked {record['checked']}\n\n{record['raw']}")

    def show_item(self, index, column):
        record = self.visible_records[index]
        self.grid.setCurrentCell(record["row"] - 1, record["column"] - 1)
        self.show_cell(record["row"] - 1, record["column"] - 1)

    def export_to(self, path):
        path = Path(path)
        if path.suffix.lower() == ".csv":
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["tab", "row", "column", "screen_x", "screen_y", "checked_utc", "status", "kind", "group", "counted", "family", "passives", "item_level", "note", "raw"])
                for tab, saved in self.state["snapshots"].items():
                    snapshot = classify_snapshot(saved, self.state["catalog"])
                    for record in snapshot["records"]:
                        item = record.get("item") or {}
                        writer.writerow([tab, record["row"], record["column"], record["x"], record["y"], record["checked"], record["status"], item.get("kind", ""), item.get("group", ""), item.get("counted", False), item.get("family", ""), item.get("passives", ""), item.get("item_level", ""), item.get("note", record["reason"]), record["raw"]])
        else:
            exported = copy.deepcopy(self.state)
            exported["classified_snapshots"] = {tab: classify_snapshot(s, self.state["catalog"])
                                                for tab, s in self.state["snapshots"].items()}
            from .inventory_plan import make_plan
            exported["work_plan"] = make_plan(self.state)
            atomic_json(path, exported)

    def export(self):
        path, selected = QFileDialog.getSaveFileName(self, "Export both stash observations", "inventory-observations.json", "JSON (*.json);;CSV (*.csv)")
        if path:
            if not Path(path).suffix:
                path += ".csv" if selected.startswith("CSV") else ".json"
            try:
                self.export_to(path)
                self.status.setText(f"Exported observations to {path}")
            except OSError as exc:
                self.status.setText(f"Could not export: {exc}")

    def closeEvent(self, event):
        if hasattr(self, "merchant_page"):
            self.merchant_page.timer.stop()
        if hasattr(self, "refill_page"):
            self.refill_page.timer.stop()
        if hasattr(self, "craft_page"):
            self.craft_page.timer.stop()
        if hasattr(self, "transfer_page"):
            self.transfer_page.timer.stop()
        if self.worker is not None:
            self.closing = True
            self.stop()
            event.ignore()
        else:
            self.timer.stop()
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Crafting Exile Inventory Dev")
    app.setStyle("Fusion")
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    app.setFont(font)
    window = InventoryWindow()
    if "--merchant" in sys.argv:
        window.navigation.setCurrentWidget(window.merchant_page)
    window.show()
    return app.exec()
