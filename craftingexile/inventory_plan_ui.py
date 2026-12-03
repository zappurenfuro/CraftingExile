from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .inventory_catalog_ui import table, fill
from .inventory_plan import make_plan
from .inventory import tab_role
from .storage import atomic_json


def cell(value):
    return f"{tab_role(value['tab'])} · ({value['row']}, {value['column']})" if value else "Not proposed"


class PlanPage(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.plan = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        description = QLabel("Preview the next craft attempt for each stock shortage. This page only reads saved observations. It does not move items, spend currency or start crafting.")
        description.setWordWrap(True)
        layout.addWidget(description)
        tools = QHBoxLayout()
        refresh = QPushButton("Refresh work plan")
        refresh.setObjectName("primary")
        refresh.clicked.connect(self.refresh)
        tools.addWidget(refresh)
        export = QPushButton("Export work plan")
        export.clicked.connect(self.export)
        tools.addWidget(export)
        tools.addStretch()
        layout.addLayout(tools)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.jobs = table(["Recipe / requested stock", "Bases", "Next base", "Storage candidate", "Status"])
        for index, width in [(1, 55), (2, 135), (3, 145), (4, 135)]:
            self.jobs.setColumnWidth(index, width)
        self.jobs.currentCellChanged.connect(lambda row, *_: self.show_job(row))
        layout.addWidget(self.jobs, 2)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        layout.addWidget(self.detail, 3)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setFixedHeight(48)
        layout.addWidget(self.message)
        self.refresh()

    def refresh(self):
        self.plan = make_plan(self.host.state)
        rows = []
        for job in self.plan["jobs"]:
            demand = "; ".join(f"{p['name']} × {p['shortfall']}" for p in job["needs"])
            rows.append([job["recipe"] + " · " + demand, job["observed_bases"], cell(job["source"]), cell(job["destination"]), job["status"]])
        fill(self.jobs, rows)
        self.summary.setText(f"{len(rows)} recipe plans · {len(self.plan['protected'])} finished/ambiguous items protected in Bases · {len(self.plan['unassigned'])} shortages without an enabled recipe\nCalculated {self.plan['generated']}. Scans older than 10 minutes require a rescan")
        self.message.setText("Refresh after changing scans or definitions. Proposed cells are not reserved in the game; a successful craft is not guaranteed")
        if rows:
            row = max(0, self.jobs.currentRow())
            self.jobs.selectRow(row)
            self.show_job(row)
        else:
            self.detail.setPlainText("No recipe attempts proposed.\n\n" + self.general_details())

    def general_details(self):
        lines = list(self.plan["warnings"])
        lines += [f"No enabled recipe: {p['name']} (shortfall {p['shortfall']})" for p in self.plan["unassigned"]]
        lines += [f"Protected {cell(p['position'])}: {', '.join(p['products'])}" for p in self.plan["protected"]]
        lines += [f"Excluded base {cell(p['position'])} / {p['recipe']}: {p['reason']}" for p in self.plan["rejected_bases"]]
        lines += ["", *self.plan["notes"]]
        return "\n".join(lines)

    def show_job(self, row):
        if not self.plan or not 0 <= row < len(self.plan["jobs"]):
            return
        job = self.plan["jobs"][row]
        lines = [job["recipe"], "", "Requested products:"]
        lines += [f"{p['name']}: {p['observed']} observed / target {p['target']}; shortfall {p['shortfall']}" for p in job["needs"]]
        lines += ["", "Proposed next base: " + cell(job["source"]), "Candidate result storage: " + cell(job["destination"])]
        if job["first_action"]:
            lines += ["First recipe decision (not executed): " + job["first_action"], job["first_action_reason"]]
        lines += ["", "Checks:", *(job["issues"] or ["Snapshot checks passed. Live source and destination checks have not been performed"]), "", self.general_details()]
        self.detail.setPlainText("\n".join(lines))

    def export(self):
        self.refresh()
        path, _ = QFileDialog.getSaveFileName(self.host, "Export read-only work plan", "inventory-work-plan.json", "JSON (*.json)")
        if path:
            try:
                if not Path(path).suffix:
                    path += ".json"
                atomic_json(path, self.plan)
                self.message.setText("Exported the read-only work plan")
            except OSError as exc:
                self.message.setText(str(exc))
