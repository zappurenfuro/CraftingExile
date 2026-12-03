import threading

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .inventory import Grid
from .inventory_vision import decode_image, reference_profile


class ReferenceWorker(QThread):
    captured = Signal(object, str)

    def __init__(self, grid, stop_event):
        super().__init__()
        self.grid, self.stop_event = grid, stop_event

    def run(self):
        from .inventory_capture import capture_grid
        from .inventory_reader import ReadOnlyReader
        reader = ReadOnlyReader(self.stop_event)
        try:
            image, bounds = capture_grid(reader, self.grid)
            self.captured.emit(reference_profile(image, self.grid, bounds), "")
        except Exception as exc:
            self.captured.emit(None, str(exc))
        finally:
            reader.close()


class VisionPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.candidate = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        for text in ["Empty cells", "Open any completely empty standard stash tab with the same grid layout as Bases. Clear the stash search and keep the mouse outside the grid so no tooltip covers it. Then press Capture empty grid"]:
            widget = QLabel(text)
            widget.setWordWrap(True)
            layout.addWidget(widget)
        tools = QHBoxLayout()
        self.capture = QPushButton("Capture empty grid (5 seconds)")
        self.capture.clicked.connect(self.prepare)
        tools.addWidget(self.capture)
        self.accept = QPushButton("Use this picture")
        self.accept.setObjectName("primary")
        self.accept.clicked.connect(self.accept_reference)
        self.accept.setEnabled(False)
        tools.addWidget(self.accept)
        discard = QPushButton("Remove picture")
        discard.clicked.connect(self.remove_reference)
        tools.addWidget(discard)
        tools.addStretch()
        layout.addLayout(tools)
        self.confirm = QCheckBox("I checked the preview: all 144 cells are empty, with no tooltip or search highlight")
        self.confirm.toggled.connect(lambda checked: self.accept.setEnabled(checked and self.candidate is not None))
        layout.addWidget(self.confirm)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(42)
        layout.addWidget(self.info)
        previews = QHBoxLayout()
        self.reference_preview = QLabel("No reference captured")
        self.scan_preview = QLabel("No visual scan yet")
        for title, preview in [("Empty-tab picture", self.reference_preview), ("Last scan", self.scan_preview)]:
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            preview.setMinimumSize(300, 300)
            column.addWidget(preview, 1)
            previews.addLayout(column, 1)
        layout.addLayout(previews, 1)
        help_text = QLabel("After you use the picture: go back to Stash grid, choose Check empty cells, and scan a whole tab that has at least one item and one empty cell. When that check passes, Fast scan is available. Capture a new picture after changing the game resolution or UI scale")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.refresh()

    def prepare(self):
        try:
            grid = Grid(*(tuple(s.value() for s in row) for row in self.host.coordinates))
            grid.validate()
        except ValueError as exc:
            self.info.setText(str(exc))
            return
        self.capture_grid = grid
        self.host.reference_pending = True
        self.host.stop_event = threading.Event()
        self.host.seconds = 5
        self.host.navigation.setCurrentIndex(0)
        self.host.set_busy(True)
        self.host.status.setText("Capturing in 5 seconds. Open an EMPTY standard stash tab; keep the mouse outside the grid. F8 cancels")
        self.host.timer.start()

    def start_capture(self):
        worker = ReferenceWorker(self.capture_grid, self.host.stop_event)
        self.host.worker = worker
        worker.captured.connect(self.on_captured)
        worker.finished.connect(self.host.worker_finished)
        worker.finished.connect(lambda: self.host.navigation.setCurrentWidget(self))
        worker.start()

    def on_captured(self, profile, error):
        if error:
            self.info.setText(error)
            self.host.status.setText(error)
            return
        self.candidate = profile
        self.confirm.setChecked(False)
        self.accept.setEnabled(False)
        self.refresh()
        self.info.setText("Review the captured grid below. If every cell is empty, tick the checkbox and click Use this picture")
        self.host.status.setText("Capture finished. Check the picture on Empty cells and confirm it")

    def accept_reference(self):
        if not self.candidate or not self.confirm.isChecked():
            return
        self.candidate["accepted"] = True
        self.host.state["empty_reference"] = self.candidate
        self.candidate = None
        self.confirm.setChecked(False)
        self.accept.setEnabled(False)
        self.host.scan_mode.setCurrentIndex(self.host.scan_mode.findData("audit"))
        self.host.save()
        self.refresh()

    def remove_reference(self):
        self.candidate = None
        self.host.state.pop("empty_reference", None)
        self.confirm.setChecked(False)
        self.host.scan_mode.setCurrentIndex(0)
        self.host.save()
        self.refresh()

    def show_image(self, widget, encoded):
        try:
            image = decode_image(encoded)
            widget.setPixmap(QPixmap.fromImage(image).scaled(400, 400, Qt.AspectRatioMode.KeepAspectRatio,
                                                             Qt.TransformationMode.SmoothTransformation))
        except (ValueError, TypeError):
            widget.clear()
            widget.setText("Capture unavailable")

    def refresh(self):
        profile = self.candidate or self.host.state.get("empty_reference")
        if profile:
            self.show_image(self.reference_preview, profile["image"])
            self.info.setText("Reference audited. Fast scan is available" if profile.get("verified") else
                              "Reference saved. Run a whole-tab audit before using Fast scan" if profile.get("accepted") else "Preview awaiting confirmation")
            if profile.get("last_audit"):
                self.info.setText(profile["last_audit"]["note"])
        else:
            self.reference_preview.clear()
            self.reference_preview.setText("No reference captured")
            self.info.setText("Capture an empty grid, review the preview, then confirm it")
        snapshots = [s for s in self.host.state.get("snapshots", {}).values() if s.get("visual_image")]
        if snapshots:
            latest = max(snapshots, key=lambda s: s.get("started", ""))
            self.show_image(self.scan_preview, latest["visual_image"])
