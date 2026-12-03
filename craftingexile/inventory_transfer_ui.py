"""Explicit, two-leg transfer test in the separate development application."""
import base64
import copy
import threading

from PySide6.QtCore import QThread, QTimer, Signal, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QComboBox, QCheckBox, QPlainTextEdit, QFileDialog, QSizePolicy)

from .inventory_plan import make_plan
from .inventory import tab_role
from .inventory_transfer import LiveChecks, TransferBackend, new_session, run_leg, phase_label
from .inventory_reader import ReadOnlyReader, copy_mode
from .storage import atomic_json


class TransferWorker(QThread):
    completed = Signal(object, str)

    def __init__(self, state, path, stop_event, task):
        super().__init__()
        self.state, self.path = copy.deepcopy(state), path
        self.stop_event, self.task = stop_event, task

    def run(self):
        reader = None
        error = ""
        try:
            if self.task == "reference":
                reader = ReadOnlyReader(self.stop_event, advanced_copy=copy_mode(self.state))
                self.state["transfer_setup"]["reference"] = LiveChecks(self.state, reader).capture_slot()
                atomic_json(self.path, self.state)
            else:
                session = self.state["transfer_session"]
                slot = self.state["transfer_setup"]["point"]
                source = session["source"] if self.task == 1 else session["destination"]
                cell = (source["x"], source["y"])
                route = [cell, slot] if self.task == 1 else [slot, cell]
                reader = TransferBackend(self.stop_event, route, advanced_copy=copy_mode(self.state))
                run_leg(self.state, self.task, reader, LiveChecks(self.state, reader),
                        lambda state: atomic_json(self.path, state))
        except Exception as exc:
            error = str(exc)
        finally:
            if reader:
                try:
                    reader.close()
                except Exception as exc:
                    error += " Could not release input: " + str(exc)
                    if self.task != "reference":
                        self.state["transfer_session"]["phase"] = "attention"
                        try:
                            atomic_json(self.path, self.state)
                        except OSError:
                            pass
        self.completed.emit(self.state, error)


class TransferPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.task = None
        session = host.state.get("transfer_session", {})
        if session.get("phase") in ("pickup_pending", "placement_pending"):
            session["phase"] = "attention"
            session.setdefault("events", []).append(dict(message="The application closed during a transfer. Inspect the cursor and recover the item manually"))
            host.save()
        if session.get("phase") == "crafting":
            session["phase"] = "craft_stopped"
            session.setdefault("events", []).append(dict(message="The app closed during crafting. Inspect the inventory item and currency selection before recovery"))
            host.save()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        intro = QLabel("Choose the inventory cell where bases are crafted. Below it you can test moving one base from Bases to the inventory cell and on to Results. This setup is needed once; the test moves are optional")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.form = QWidget()
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 8, 0, 0)
        self.setup_box = QWidget()
        setup = QVBoxLayout(self.setup_box)
        setup.setContentsMargins(0, 0, 0, 0)
        label = QLabel("Open the stash and your inventory together. Each button counts down before it captures. For the first, hover an empty inventory cell. For the second, hover a clear spot outside both panels where the mouse can rest (the inspection point). The third takes a picture of the empty cell, so keep the mouse away from it")
        label.setWordWrap(True)
        setup.addWidget(label)
        row = QHBoxLayout()
        for title, task in [("Capture inventory cell centre", "point"), ("Capture inspection point", "neutral"), ("Capture empty cell picture", "reference")]:
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, t=task: self.begin(t))
            row.addWidget(button)
        setup.addLayout(row)
        self.coordinates = QLabel()
        self.coordinates.setWordWrap(True)
        setup.addWidget(self.coordinates)
        preview_row = QHBoxLayout()
        self.image = QLabel("No image")
        self.image.setFixedSize(90, 90)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_row.addWidget(self.image)
        accept_column = QVBoxLayout()
        self.empty_confirm = QCheckBox("The image shows the empty inventory cell I selected")
        accept_column.addWidget(self.empty_confirm)
        self.accept_button = QPushButton("Use this empty cell")
        self.accept_button.clicked.connect(self.accept_reference)
        accept_column.addWidget(self.accept_button, alignment=Qt.AlignmentFlag.AlignLeft)
        preview_row.addLayout(accept_column)
        preview_row.addStretch()
        setup.addLayout(preview_row)
        form.addWidget(self.setup_box)
        chooser = QHBoxLayout()
        chooser.addWidget(QLabel("Work-plan item"))
        self.choice = QComboBox()
        self.choice.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.choice.currentIndexChanged.connect(self.review)
        chooser.addWidget(self.choice, 1)
        self.refresh_button = QPushButton("Refresh plan")
        self.refresh_button.clicked.connect(self.refresh)
        chooser.addWidget(self.refresh_button)
        form.addLayout(chooser)
        self.craft_mode = QCheckBox("Craft this base before storage (start separately on Craft one item)")
        form.addWidget(self.craft_mode)
        self.review_text = QPlainTextEdit()
        self.review_text.setReadOnly(True)
        form.addWidget(self.review_text, 1)
        self.confirm = QCheckBox("My Bases tab is open, the inventory is visible, and no item is held on the cursor")
        self.confirm.toggled.connect(self.buttons)
        form.addWidget(self.confirm)
        actions = QHBoxLayout()
        self.first = QPushButton("1. Move one item to inventory")
        self.second = QPushButton("2. Move staged item to Results")
        self.first.setObjectName("primary")
        self.second.setObjectName("primary")
        self.first.clicked.connect(lambda: self.begin(1))
        self.second.clicked.connect(lambda: self.begin(2))
        actions.addWidget(self.first)
        actions.addWidget(self.second)
        actions.addStretch()
        form.addLayout(actions)
        recovery_row = QHBoxLayout()
        self.recovered = QCheckBox("I recovered the item manually and the cursor is empty")
        self.reset_button = QPushButton("Clear stopped transfer")
        self.reset_button.clicked.connect(self.reset)
        recovery_row.addWidget(self.recovered)
        recovery_row.addWidget(self.reset_button)
        recovery_row.addStretch()
        form.addLayout(recovery_row)
        layout.addWidget(self.form, 1)
        bottom = QHBoxLayout()
        self.stop_button = QPushButton("Stop · F8")
        self.stop_button.clicked.connect(host.stop)
        bottom.addWidget(self.stop_button)
        self.export_button = QPushButton("Export transfer log")
        self.export_button.clicked.connect(self.export)
        bottom.addWidget(self.export_button)
        bottom.addStretch()
        layout.addLayout(bottom)
        self.status = QLabel("Set up the inventory cell, then refresh both stash scans before the first move")
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(54)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.status)
        self.refresh()

    def phase(self):
        return self.host.state.get("transfer_session", {}).get("phase", "idle")

    def locked(self):
        return self.phase() in ("staged", "attention", "pickup_pending", "placement_pending", "crafting", "craft_stopped", "product_ready")

    def refresh(self):
        self.form.setEnabled(not self.host.busy)
        self.stop_button.setEnabled(self.host.busy)
        self.export_button.setEnabled(not self.host.busy)
        self.setup_box.setEnabled(not self.locked())
        self.choice.setEnabled(not self.locked())
        self.refresh_button.setEnabled(not self.locked())
        self.craft_mode.setEnabled(not self.locked())
        if self.locked():
            self.craft_mode.setChecked(self.host.state.get("transfer_session", {}).get("purpose") == "craft")
        setup = self.host.state.get("transfer_setup", {})
        self.coordinates.setText(f"Inventory centre: {setup.get('point', 'not captured')}    Inspection point: {setup.get('neutral', 'not captured')}")
        reference = setup.get("reference", {})
        if reference.get("image"):
            image = QImage.fromData(base64.b64decode(reference["image"]), "PNG")
            self.image.setPixmap(QPixmap.fromImage(image).scaled(86, 86, Qt.AspectRatioMode.KeepAspectRatio))
        else:
            self.image.setText("No image")
        self.accept_button.setText("Empty cell accepted" if reference.get("accepted") else "Use this empty cell")
        self.accept_button.setEnabled(bool(reference) and not reference.get("accepted"))
        self.confirm.setText("My Results tab is open, the inventory is visible, and no item is held on the cursor" if self.phase() in ("staged", "product_ready") else
                             "My Bases tab is open, the inventory is visible, and no item is held on the cursor")
        if not self.locked():
            old = self.choice.currentData()
            self.choice.blockSignals(True)
            self.choice.clear()
            for job in make_plan(self.host.state)["jobs"]:
                if job["status"] == "Preview available":
                    source = job["source"]
                    self.choice.addItem(f"{job['recipe']} · Bases, row {source['row']}, column {source['column']}", job)
            if old:
                for index in range(self.choice.count()):
                    if self.choice.itemData(index)["recipe_id"] == old["recipe_id"]:
                        self.choice.setCurrentIndex(index)
            self.choice.blockSignals(False)
        attention = self.phase() in ("attention", "staged", "craft_stopped", "product_ready")
        self.recovered.setVisible(attention)
        self.reset_button.setVisible(attention)
        self.review()

    def review(self):
        session = self.host.state.get("transfer_session", {})
        job = session if self.locked() else self.choice.currentData()
        lines = [f"Transfer: {phase_label(self.phase())}"]
        if job:
            for key, name in (("source", "Source"), ("destination", "Destination")):
                loc = job[key]
                lines.append(f"{name}: {tab_role(loc['tab'])}, row {loc['row']}, column {loc['column']} ({loc['x']}, {loc['y']})")
            lines.append("Craft mode: store only a verified product after a separate crafting start." if session.get("purpose") == "craft" and self.locked() else
                         "Movement never applies currency. Choose craft mode before staging to add a separate crafting step.")
            if job.get("raw"):
                lines.extend(["", job["raw"]])
            elif job.get("source"):
                loc = job["source"]
                record = next((r for r in self.host.state["snapshots"]["3"]["records"]
                               if (r["row"], r["column"]) == (loc["row"], loc["column"])), {})
                lines.extend(["", record.get("raw", "")])
        else:
            lines.append("No available item. Run fresh whole-tab scans for Bases and Results, then check Work plan.")
        if session.get("events"):
            lines.extend(["", "Last transfer: " + session["events"][-1]["message"]])
        self.review_text.setPlainText("\n".join(lines))
        self.buttons()

    def buttons(self):
        accepted = self.host.state.get("transfer_setup", {}).get("reference", {}).get("accepted")
        enabled = not self.host.busy and self.confirm.isChecked() and bool(accepted)
        self.first.setEnabled(enabled and not self.locked() and self.choice.currentData() is not None)
        craft = self.host.state.get("transfer_session", {}).get("purpose") == "craft"
        self.second.setText("2. Move verified product to Results" if craft else "2. Move staged item to Results")
        self.second.setEnabled(enabled and self.phase() == ("product_ready" if craft else "staged"))

    def accept_reference(self):
        if not self.empty_confirm.isChecked():
            self.status.setText("Check the box beside the preview after confirming the cell is empty")
            return
        self.host.state["transfer_setup"]["reference"]["accepted"] = True
        if not self.host.save():
            self.host.state["transfer_setup"]["reference"]["accepted"] = False
        self.refresh()

    def begin(self, task):
        if self.host.busy:
            return
        try:
            if self.locked() and task != 2:
                raise ValueError("Finish the staged transfer or recover the item manually first")
            if task in (1, 2):
                if not self.confirm.isChecked():
                    raise ValueError("Confirm the open tab and empty cursor first")
                if task == 1:
                    selected = self.choice.currentData()
                    fresh = next((j for j in make_plan(self.host.state)["jobs"] if selected and j["recipe_id"] == selected["recipe_id"]), {})
                    if fresh != selected:
                        # Scan ages are not part of jobs; changes to positions or eligibility need a new review.
                        raise ValueError("The plan changed. Refresh the plan and review it again")
                    self.host.state["transfer_session"] = new_session(self.host.state, fresh)
                    if self.craft_mode.isChecked():
                        from .inventory_craft import pin_assignment
                        pin_assignment(self.host.state, self.host.state["transfer_session"], fresh["recipe_id"])
                elif self.phase() != ("product_ready" if self.host.state["transfer_session"].get("purpose") == "craft" else "staged"):
                    raise ValueError("Move the item to inventory first")
                if not self.host.save():
                    raise ValueError("Could not save the reviewed transfer. No input was sent")
            elif task == "reference":
                from .inventory_transfer import setup_geometry
                setup_geometry(self.host.state)
                if not self.host.state.get("empty_reference", {}).get("verified"):
                    raise ValueError("Finish Empty cells and its check scan first")
            self.task, self.seconds = task, 5 if task in (1, 2, "reference") else 3
            self.host.stop_event = threading.Event()
            self.host.set_busy(True)
            self.host.navigation.setTabEnabled(self.host.navigation.indexOf(self), True)
            self.host.navigation.setCurrentWidget(self)
            self.form.setEnabled(False)
            self.stop_button.setEnabled(True)
            self.countdown_text()
            self.timer.start()
        except (ValueError, KeyError) as exc:
            self.status.setText(str(exc))

    def countdown_text(self):
        if self.task in ("point", "neutral"):
            target = "empty inventory cell centre" if self.task == "point" else "clear inspection point outside both panels"
            self.status.setText(f"Capturing in {self.seconds} seconds. Hover over the {target}. F8 cancels")
        else:
            tab = "4" if self.task == 2 else "3"
            self.status.setText(f"Starting in {self.seconds} seconds. Focus the game with your {tab_role(tab)} tab and inventory open. Leave the mouse still. F8 stops")

    def tick(self):
        from .windows import cursor_position, key_pressed, foreground_is_game
        if key_pressed("F8") or key_pressed("ESCAPE"):
            self.host.stop()
            return
        self.seconds -= 1
        if self.seconds:
            self.countdown_text()
            return
        self.timer.stop()
        if self.task in ("point", "neutral"):
            if foreground_is_game():
                setup = self.host.state.setdefault("transfer_setup", {})
                setup[self.task] = list(cursor_position())
                setup.pop("reference", None)
                self.host.save()
                self.status.setText("Position captured. Capture both positions, then capture the empty cell picture")
            else:
                self.status.setText("No position captured. Focus Path of Exile during the countdown")
            self.host.set_busy(False)
            self.refresh()
            return
        worker = TransferWorker(self.host.state, self.host.data_file, self.host.stop_event, self.task)
        self.host.worker = worker
        worker.completed.connect(self.completed)
        worker.finished.connect(self.host.worker_finished)
        self.status.setText("Checking the game and the item. F8 stops. Leave the mouse still")
        worker.start()

    def completed(self, state, error):
        self.host.state = state
        self.confirm.setChecked(False)
        self.empty_confirm.setChecked(False)
        if error:
            self.status.setText(error)
            self.status.setToolTip(error)
        elif self.task == "reference":
            self.status.setText("Review the cell image, tick its confirmation box, then click Use this empty cell")
        elif self.task == 1:
            self.status.setText("Item verified in inventory. Open Craft one item to review limits and start crafting." if state["transfer_session"].get("purpose") == "craft" else
                                "Item verified in inventory. Open your Results tab, confirm it below, then start step 2.")
        else:
            self.status.setText("Item verified in Results. Rescan both tabs to update counts, then export observations and the transfer log")
        self.host.refresh()

    def cancel_countdown(self):
        if self.timer.isActive():
            self.timer.stop()
            self.status.setText("Cancelled before input")
            self.host.set_busy(False)
            return True
        return False

    def reset(self):
        if not self.recovered.isChecked() or self.host.busy:
            self.status.setText("Inspect and recover the item manually, then check the recovery box")
            return
        session = self.host.state["transfer_session"]
        session["phase"] = "recovered"
        session["events"].append(dict(message="User confirmed manual recovery and empty cursor"))
        for snapshot in self.host.state.get("snapshots", {}).values():
            snapshot["state"] = "Needs rescan after transfer"
        self.host.save()
        self.recovered.setChecked(False)
        self.confirm.setChecked(False)
        self.refresh()
        self.status.setText("Transfer cleared. Rescan both stash tabs before choosing another item")

    def export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export transfer log", "inventory-transfer-log.json", "JSON (*.json)")
        if path:
            try:
                atomic_json(path, dict(version=1, transfer=self.host.state.get("transfer_session", {})))
                self.status.setText("Transfer log exported")
            except OSError as exc:
                self.status.setText(f"Could not export: {exc}")
