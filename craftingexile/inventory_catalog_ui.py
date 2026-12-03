"""Editors and inspection pages for the read-only inventory development app."""
import copy
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .inventory_catalog import (classify_snapshot, default_catalog, filters, import_recipes,
    match_item, new_product, stock_report, validate_assignment, validate_product)
from .cluster_products import enchantment_choices
from .inventory import tab_role


def label(text):
    widget = QLabel(text)
    widget.setWordWrap(True)
    return widget


def button(text, callback, primary=False):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    if primary:
        widget.setObjectName("primary")
    return widget


def table(headers):
    widget = QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.verticalHeader().hide()
    widget.setWordWrap(False)
    widget.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    return widget


def fill(widget, rows):
    widget.blockSignals(True)
    selected = widget.currentRow()
    widget.setRowCount(len(rows))
    for row, values in enumerate(rows):
        for col, value in enumerate(values):
            cell = QTableWidgetItem(str(value))
            cell.setToolTip(str(value))
            widget.setItem(row, col, cell)
    if 0 <= selected < len(rows):
        widget.selectRow(selected)
    widget.blockSignals(False)


class FilterForm(QWidget):
    def __init__(self, families=(), required=False):
        super().__init__()
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.base = QComboBox()
        self.base.addItems(["Any cluster size", "Small Cluster Jewel", "Medium Cluster Jewel", "Large Cluster Jewel"])
        self.family = QComboBox()
        self.family.setEditable(True)
        self.family.lineEdit().setReadOnly(True)
        self.extra_families = set(families)
        self.family.lineEdit().setPlaceholderText("Choose an enchantment" if required else "Any enchantment")
        self.family.setMinimumWidth(200)
        self.family.setAccessibleName("Small passive enchantment")
        self.base.currentTextChanged.connect(self.refresh_families)
        self.refresh_families()
        form.addRow("Base size", self.base)
        form.addRow("Small-passive enchantment", self.family)
        self.spins = {}
        for first, last, title in [("passives_min", "passives_max", "Passives range"),
                                   ("ilvl_min", "ilvl_max", "Item level range")]:
            row = QHBoxLayout()
            row.setSpacing(8)
            for index, key in enumerate((first, last)):
                spin = QSpinBox()
                spin.setRange(0, 100)
                spin.setMinimumWidth(86)
                spin.setMaximumWidth(110)
                spin.setSpecialValueText("Any")
                spin.setAccessibleName(title + (" minimum" if not index else " maximum"))
                self.spins[key] = spin
                if index:
                    row.addWidget(QLabel("to"))
                row.addWidget(spin)
            row.addStretch(1)
            form.addRow(title, row)

    def refresh_families(self, *_):
        current = self.family.currentText()
        base = self.base.currentText() if self.base.currentIndex() > 0 else ''
        choices = set(enchantment_choices(base))
        # Old observations may contain legacy enchants absent from today's list.
        choices.update(self.extra_families - set(enchantment_choices()))
        self.family.blockSignals(True)
        self.family.clear()
        self.family.addItems([''] + sorted(choices))
        self.family.setCurrentText(current if current in choices else '')
        self.family.blockSignals(False)

    def add_families(self, families):
        self.extra_families.update(families)
        self.refresh_families()

    def load(self, values):
        self.base.setCurrentText(values.get("base") or "Any cluster size")
        family = values.get("family", "")
        if family and self.family.findText(family) < 0:
            self.family.addItem(family)
        self.family.setCurrentText(family)
        for key, spin in self.spins.items():
            spin.setValue(values.get(key, 0))

    def value(self):
        return dict(base="" if self.base.currentIndex() == 0 else self.base.currentText(),
                    family=self.family.currentText().strip(), **{key: spin.value() for key, spin in self.spins.items()})


class CatalogPages:
    def __init__(self, host):
        self.host = host
        self.product_id = None
        self.recipe_id = None
        self.messages = []
        self.families = {r["item"]["family"] for s in host.state["snapshots"].values()
                         for r in s.get("records", []) if r.get("item") and r["item"].get("family")}
        self.pages = [("Products", self.products_page()), ("Recipes", self.recipes_page()),
                      ("Matches", self.matches_page()), ("Test item", self.test_page())]
        self.refresh()
        if self.catalog["products"]:
            self.product_table.selectRow(0)
            self.load_product(0)

    @property
    def catalog(self):
        return self.host.state["catalog"]

    def page(self, description):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        layout.addWidget(label(description))
        return page, layout

    def feedback(self, layout):
        message = label("")
        message.setFixedHeight(48)
        layout.addWidget(message)
        self.messages.append(message)

    def say(self, text):
        for message in self.messages:
            message.setText(text)
            message.setToolTip(text)

    def commit(self, message):
        saved = self.host.save()
        self.host.refresh()
        self.say(message if saved else "Changes are in memory only. Saving failed; export before closing")

    def editor_split(self, layout, listing):
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(listing)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(18, 0, 0, 0)
        editor_layout.setSpacing(12)
        scroll.setWidget(editor)
        split.addWidget(scroll)
        split.setChildrenCollapsible(False)
        split.setSizes([510, 650])
        layout.addWidget(split, 1)
        return editor_layout

    def products_page(self):
        page, layout = self.page("Define the finished jewels you want to keep. Counts use the last Results scan. A storage target of 0 means no target; listing targets are saved for later use.")
        tools = QHBoxLayout()
        tools.addWidget(button("New product", self.add_product))
        tools.addWidget(button("Remove selected product", self.remove_product))
        tools.addStretch()
        tools.addWidget(button("Save product", self.save_product, True))
        layout.addLayout(tools)
        self.product_table = table(["Product", "Observed", "Target", "Gap"])
        for col in range(1, 4):
            self.product_table.setColumnWidth(col, 80 if col == 1 else 65)
        self.product_table.currentCellChanged.connect(lambda row, *_: self.load_product(row))
        editor = self.editor_split(layout, self.product_table)
        form = QFormLayout()
        self.product_name = QLineEdit()
        form.addRow("Product name", self.product_name)
        self.notables = QPlainTextEdit()
        self.notables.setPlaceholderText("One notable name per line, for example:\nLife from Death\nBlessed Rebirth")
        self.notables.setFixedHeight(84)
        form.addRow("Required notables", self.notables)
        editor.addLayout(form)
        self.exact = QCheckBox("Reject additional notables")
        editor.addWidget(self.exact)
        editor.addWidget(label("Products must be identified, uncorrupted and not mirrored. Recipe-derived products also check the final recipe conditions."))
        self.product_filters = FilterForm(self.families)
        editor.addWidget(self.product_filters)
        targets = QFormLayout()
        self.storage_target, self.listing_target = QSpinBox(), QSpinBox()
        for spin in (self.storage_target, self.listing_target):
            spin.setRange(0, 9999)
        targets.addRow("Keep in storage", self.storage_target)
        targets.addRow("List for sale", self.listing_target)
        editor.addLayout(targets)
        editor.addStretch()
        self.feedback(layout)
        return page

    def load_product(self, index):
        if not 0 <= index < len(self.catalog["products"]):
            return
        p = self.catalog["products"][index]
        self.product_id = p["id"]
        self.product_name.setText(p["name"])
        self.notables.setPlainText("\n".join(p["notables"]))
        self.notables.setReadOnly(bool(p.get('generated_from')))
        self.exact.setChecked(p.get("exact_notables", False))
        self.product_filters.load(p["filters"])
        self.storage_target.setValue(p["storage_target"])
        self.listing_target.setValue(p["listing_target"])

    def add_product(self):
        self.product_id = None
        self.product_table.clearSelection()
        self.product_table.setCurrentCell(-1, -1)
        self.product_name.clear()
        self.notables.clear()
        self.notables.setReadOnly(False)
        self.exact.setChecked(False)
        self.product_filters.load(filters())
        self.storage_target.setValue(0)
        self.listing_target.setValue(3)
        self.product_name.setFocus()
        self.say("Enter a name and required notables, then Save product")

    def save_product(self):
        current = next((p for p in self.catalog['products'] if p['id'] == self.product_id), None)
        product = copy.deepcopy(current) if current else new_product()
        product['name'] = self.product_name.text().strip()
        if self.product_id:
            product["id"] = self.product_id
        product.update(notables=[s.strip() for s in self.notables.toPlainText().splitlines() if s.strip()],
                       exact_notables=self.exact.isChecked(), filters=self.product_filters.value(),
                       storage_target=self.storage_target.value(), listing_target=self.listing_target.value())
        try:
            validate_product(product, self.catalog["products"])
        except ValueError as exc:
            self.say(str(exc))
            return
        index = next((i for i, p in enumerate(self.catalog["products"]) if p["id"] == product["id"]), len(self.catalog["products"]))
        if index == len(self.catalog["products"]):
            self.catalog["products"].append(product)
        else:
            self.catalog["products"][index] = product
        self.product_id = product["id"]
        self.commit("Product saved. Existing copied items have been matched again")
        self.product_table.selectRow(index)

    def remove_product(self):
        if not self.product_id:
            return
        from .inventory_catalog import catalog_in_use
        reason = catalog_in_use(self.host.state)[0].get(self.product_id)
        if reason:
            self.say("This product cannot be removed now: " + reason + ". You can still edit it")
            return
        self.catalog["products"] = [p for p in self.catalog["products"] if p["id"] != self.product_id]
        for recipe in self.catalog["recipes"]:
            recipe["products"] = [pid for pid in recipe["products"] if pid != self.product_id]
            if not recipe["products"]:
                recipe["enabled"] = False
        self.add_product()
        self.commit("Product removed. Recipe assignments with no remaining products were disabled")

    def recipes_page(self):
        page, layout = self.page("Import a copy of a crafting preset, choose its base enchantment, and link every possible product. This assigns base filters only; it does not start crafting or verify currency availability.")
        tools = QHBoxLayout()
        tools.addWidget(button("Import recipe / state.json", self.import_file))
        tools.addWidget(button("Remove selected recipe", self.remove_recipe))
        tools.addStretch()
        tools.addWidget(button("Save recipe assignment", self.save_recipe, True))
        layout.addLayout(tools)
        self.recipe_table = table(["Recipe assignment", "Enabled", "Bases"])
        self.recipe_table.setColumnWidth(1, 70)
        self.recipe_table.setColumnWidth(2, 60)
        self.recipe_table.currentCellChanged.connect(lambda row, *_: self.load_recipe(row))
        editor = self.editor_split(layout, self.recipe_table)
        form = QFormLayout()
        self.recipe_name = QLineEdit()
        form.addRow("Assignment name", self.recipe_name)
        editor.addLayout(form)
        self.enabled = QCheckBox("Enable this assignment for matching")
        editor.addWidget(self.enabled)
        self.recipe_filters = FilterForm(self.families, required=True)
        editor.addWidget(self.recipe_filters)
        editor.addWidget(label("Possible products (select all accepted outcomes)"))
        self.product_choices = QListWidget()
        self.product_choices.setMinimumHeight(105)
        self.product_choices.setMaximumHeight(150)
        editor.addWidget(self.product_choices)
        editor.addWidget(label("Imported recipe copy (read only)"))
        self.recipe_json = QPlainTextEdit()
        self.recipe_json.setReadOnly(True)
        self.recipe_json.setMinimumHeight(100)
        editor.addWidget(self.recipe_json)
        editor.addStretch()
        self.feedback(layout)
        return page

    def import_document(self, document, source):
        accepted, rejected = import_recipes(document, source)
        added = []
        for recipe in accepted:
            if any(r["name"] == recipe["name"] and r["recipe"] == recipe["recipe"] for r in self.catalog["recipes"]):
                continue
            self.catalog["recipes"].append(recipe)
            added.append(recipe)
        self.commit(f"Imported {len(added)} recipe copies, disabled until assigned. {len(rejected)} rejected. Existing copies were kept")
        if rejected:
            self.recipe_json.setPlainText("Rejected recipes:\n" + "\n".join(rejected))
        elif added:
            index = len(self.catalog["recipes"]) - len(added)
            self.recipe_table.selectRow(index)
            self.load_recipe(index)
        return added, rejected

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self.host, "Import a recipe copy or saved presets", "", "JSON (*.json)")
        if not path:
            return
        try:
            self.import_document(json.loads(Path(path).read_text(encoding="utf-8")), Path(path).stem)
        except (ValueError, OSError, TypeError) as exc:
            self.say(f"Could not import recipes: {exc}")

    def load_recipe(self, index):
        if not 0 <= index < len(self.catalog["recipes"]):
            return
        recipe = self.catalog["recipes"][index]
        self.recipe_id = recipe["id"]
        self.recipe_name.setText(recipe["name"])
        self.recipe_filters.load(recipe["filters"])
        self.enabled.setChecked(recipe["enabled"])
        for row in range(self.product_choices.count()):
            item = self.product_choices.item(row)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in recipe["products"] else Qt.CheckState.Unchecked)
        self.recipe_json.setPlainText(json.dumps(recipe["recipe"], indent=2, ensure_ascii=False))

    def save_recipe(self):
        current = next((r for r in self.catalog["recipes"] if r["id"] == self.recipe_id), None)
        if not current:
            self.say("Import and select a recipe first")
            return
        draft = copy.deepcopy(current)
        draft.update(name=self.recipe_name.text().strip(), filters=self.recipe_filters.value(), enabled=self.enabled.isChecked(),
                     products=[self.product_choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.product_choices.count())
                               if self.product_choices.item(i).checkState() == Qt.CheckState.Checked])
        try:
            validate_assignment(draft, self.catalog["products"])
        except ValueError as exc:
            self.say(str(exc))
            return
        current.update(draft)
        self.commit("Recipe assignment saved. Base matches and linked products are shown on Matches")

    def remove_recipe(self):
        if not self.recipe_id:
            return
        from .inventory_catalog import catalog_in_use
        reason = catalog_in_use(self.host.state)[1].get(self.recipe_id)
        if reason:
            self.say("This recipe cannot be removed now: " + reason + ". You can still edit it")
            return
        self.catalog["recipes"] = [r for r in self.catalog["recipes"] if r["id"] != self.recipe_id]
        self.recipe_id = None
        self.recipe_table.setCurrentCell(-1, -1)
        self.recipe_name.clear()
        self.recipe_json.clear()
        self.enabled.setChecked(False)
        self.commit("Recipe assignment removed. The original crafting preset was not changed")

    def matches_page(self):
        page, layout = self.page("These results use saved observations and saved definitions. Unread cells are not confirmed empty. A gap is based on observed stock only. Matching bases may be shared by several recipes; do not add their counts together.")
        self.scan_notes = label("")
        layout.addWidget(self.scan_notes)
        self.stock_table = table(["Product", "Results", "Target", "Gap", "Listing target"])
        for col in range(1, 5):
            self.stock_table.setColumnWidth(col, 90)
        layout.addWidget(self.stock_table, 2)
        self.base_table = table(["Recipe / linked products", "Available bases", "Positions (row, column)"])
        self.base_table.setColumnWidth(1, 110)
        self.base_table.setColumnWidth(2, 220)
        layout.addWidget(self.base_table, 2)
        self.match_table = table(["Tab / cell", "Result", "Product / matching recipes"])
        self.match_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.match_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.match_table.setColumnWidth(0, 110)
        self.match_table.setColumnWidth(1, 120)
        layout.addWidget(self.match_table, 3)
        self.feedback(layout)
        return page

    def test_page(self):
        page, layout = self.page("Paste copied item text to test product definitions and imported recipe conditions. This test never changes inventory counts or sends input to the game.")
        self.test_input = QPlainTextEdit()
        self.test_input.setPlaceholderText("Paste Ctrl+C item text here")
        layout.addWidget(self.test_input, 1)
        tools = QHBoxLayout()
        tools.addWidget(button("Check item", self.check_item, True))
        tools.addWidget(button("Load Life from Death example", self.load_example))
        tools.addStretch()
        layout.addLayout(tools)
        self.test_output = QPlainTextEdit()
        self.test_output.setReadOnly(True)
        layout.addWidget(self.test_output, 1)
        self.feedback(layout)
        return page

    def load_example(self):
        self.test_input.setPlainText(LIFE_EXAMPLE)
        self.say("Loaded a test fixture based on your supplied jewel text. It is not added to stock")
        self.check_item()

    def check_item(self):
        try:
            result = match_item(self.test_input.toPlainText(), self.catalog)
            headline = "Ambiguous product match" if result["ambiguous"] else "Product: " + result["products"][0]["name"] if result["product_id"] else "No product matches"
            if result.get("excluded"):
                headline = "Unwanted outcome: " + ", ".join(result["excluded"]) + ". Excluded from product stock"
            lines = [headline, "", "Product checks:"]
            for p in result["product_checks"]:
                lines.append(p["name"] + ": " + ("; ".join(p["reasons"]) or "Matches"))
            lines += ["", "Recipe checks:"]
            for r in result["recipes"]:
                lines.append(r["name"] + ": " + ("; ".join(r["reasons"]) or "Base filters match. " + r["final_note"]))
            if not result["recipes"]:
                lines.append("No recipe copies imported")
            self.test_output.setPlainText("\n".join(lines))
        except (ValueError, TypeError, KeyError) as exc:
            self.test_output.setPlainText(str(exc))

    def refresh(self):
        families = {r["item"]["family"] for s in self.host.state["snapshots"].values()
                    for r in s.get("records", []) if r.get("item") and r["item"].get("family")}
        families |= {p["filters"]["family"] for p in self.catalog["products"] if p["filters"].get("family")}
        for editor in (self.product_filters, self.recipe_filters):
            editor.add_families(families)
        stocks, positions = stock_report(self.host.state["snapshots"], self.catalog)
        fill(self.product_table, [[p["name"], p["observed"], p["target"], p["shortfall"]] for p in stocks])
        fill(self.stock_table, [[p["name"], p["observed"], p["target"], p["shortfall"], p["listing_target"]] for p in stocks])
        fill(self.recipe_table, [[r["name"], "Yes" if r["enabled"] else "No", len(positions[r["id"]])] for r in self.catalog["recipes"]])
        selected = {self.product_choices.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.product_choices.count())
                    if self.product_choices.item(i).checkState() == Qt.CheckState.Checked}
        self.product_choices.clear()
        for product in self.catalog["products"]:
            item = QListWidgetItem(product["name"])
            item.setData(Qt.ItemDataRole.UserRole, product["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if product["id"] in selected else Qt.CheckState.Unchecked)
            self.product_choices.addItem(item)
        names = {p["id"]: p["name"] for p in self.catalog["products"]}
        fill(self.base_table, [[r["name"] + " → " + "; ".join(names.get(pid, "Missing product") for pid in r["products"]),
                               len(positions[r["id"]]), "; ".join(f"({row}, {col})" for row, col in positions[r["id"]])]
                              for r in self.catalog["recipes"]])
        rows, notes = [], []
        for tab in ("3", "4"):
            snapshot = classify_snapshot(self.host.state["snapshots"].get(tab, {}), self.catalog)
            records = snapshot.get("records", [])
            unread = sum(r["status"] == "Unread" for r in records)
            empty = sum(r["status"] == "Empty" for r in records)
            notes.append(f"{tab_role(tab)} tab: {snapshot.get('state', 'Not scanned')} · {len(records)}/144 checked · {empty} empty · {unread} unread · {snapshot.get('finished') or snapshot.get('started') or 'no timestamp'}")
            for record in records:
                if not record.get("matching"):
                    continue
                m, item = record["matching"], record["item"]
                names_for_item = [p["name"] for p in m["products"]] if tab == "4" else [r["name"] for r in m["recipes"] if not r["reasons"]]
                rows.append([f"{tab_role(tab)} / {record['row']}, {record['column']}", item["kind"], "; ".join(names_for_item) or "No match"])
        self.scan_notes.setText("\n".join(notes))
        fill(self.match_table, rows)


LIFE_EXAMPLE = '''Item Class: Jewels
Rarity: Rare
Sol Desire
Medium Cluster Jewel
--------
Item Level: 83
--------
Adds 5 Passive Skills (enchant)
1 Added Passive Skill is a Jewel Socket (enchant)
Added Small Passive Skills grant: Minions have 12% increased maximum Life (enchant)
--------
{ Prefix Modifier "Notable" (Tier: 1) }
1 Added Passive Skill is Life from Death
{ Prefix Modifier "Notable" (Tier: 1) }
1 Added Passive Skill is Blessed Rebirth
{ Suffix Modifier "of the Pupil" (Tier: 3) }
Added Small Passive Skills also grant: +2(2-3) to Intelligence
{ Suffix Modifier "of the Prism" (Tier: 2) }
Added Small Passive Skills also grant: +3% to all Elemental Resistances
'''
