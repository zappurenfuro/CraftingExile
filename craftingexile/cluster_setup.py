"""Six-stage first-use coordinator on the original charcoal and brass surface."""
from __future__ import annotations

import copy
import threading
import uuid

from PySide6.QtCore import Qt, Signal, QThread, QTimer, QSize
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QFormLayout, QLabel, QPushButton, QCheckBox, QLineEdit, QComboBox, QSpinBox,
    QScrollArea, QStackedWidget, QFrame, QSizePolicy, QBoxLayout)

from . import cluster_setup_model as model
from .cluster_calibration import ClusterCalibration, CURRENCY_SHORT, _set_prop, _set_role
from .cluster_products import ensure_example, product_options, apply_selection, remove_assignment
from .core import parse_item
from .icons import icon
from .inventory_catalog import filters, validate_filters
from .inventory_catalog_ui import FilterForm, LIFE_EXAMPLE
from .onboarding import required_currencies
from .run_widgets import ItemCard, FlowLayout, apply_tone
from .storage import CURRENCIES
from .workflow import initialize


STAGE_SHORT = ('Game', 'Recipes', 'Spaces', 'Currency', 'Stock', 'First craft')


def label(text='', role=None):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    if role: result.setObjectName(role)
    return result


def pill(text='', role='badge', tone=None):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setObjectName(role)
    result.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    if tone: result.setProperty('tone', tone)
    return result


def button(text, callback, role=None, glyph=None):
    result = QPushButton(text)
    if role: result.setObjectName(role)
    if glyph: result.setIcon(icon(glyph))
    result.clicked.connect(callback)
    return result


def rule():
    result = QFrame(); result.setObjectName('rule'); result.setFixedHeight(1)
    return result


def panel(spacing=12):
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return widget, layout


def card(spacing=10, margins=(16, 14, 16, 14)):
    frame = QFrame(); frame.setObjectName('setupCard')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


class SetupStepper(QFrame):
    """Interactive 6-stage progress rail that adapts to wide and narrow widths."""
    selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName('stepperBar')
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._compact = False
        self._states = ['upcoming'] * len(model.STAGES)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 5, 6, 5)
        layout.setSpacing(4)
        self.buttons = []
        for idx, (stage, short) in enumerate(zip(model.STAGES, STAGE_SHORT)):
            btn = QPushButton(f'{idx + 1}  {short}')
            btn.setObjectName('stageStep')
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumWidth(0)
            btn.setToolTip(f'Step {idx + 1}: {model.TITLES[idx]}')
            btn.setAccessibleName(f'Step {idx + 1}: {model.TITLES[idx]}')
            btn.clicked.connect(lambda _=False, s=stage: self.selected.emit(s))
            layout.addWidget(btn, 1)
            self.buttons.append(btn)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def update_states(self, current_index, done_flags, locked=False):
        self._states = []
        for idx, btn in enumerate(self.buttons):
            if idx == current_index:
                state = 'active'
            elif done_flags[idx]:
                state = 'done'
            else:
                state = 'upcoming'
            self._states.append(state)
            _set_prop(btn, 'state', state)
            # Allow jumping to any completed stage or the current stage; block skipping ahead.
            can_click = (not locked) and (idx == current_index or done_flags[idx] or idx < current_index)
            btn.setEnabled(can_click)
            tip = f'Step {idx + 1}: {model.TITLES[idx]}'
            if state == 'done': tip += ' (Completed - click to review)'
            elif state == 'active': tip += ' (Current step)'
            else: tip += ' (Complete previous steps first)'
            btn.setToolTip(tip)
        self._apply_labels()

    def _apply_labels(self):
        for idx, (btn, short, state) in enumerate(zip(self.buttons, STAGE_SHORT, self._states)):
            mark = '✓' if state == 'done' else str(idx + 1)
            btn.setText(mark if self._compact else f'{mark}  {short}')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 640
        if compact != self._compact:
            self._compact = compact
            self._apply_labels()


class _FeedbackLabel(QLabel):
    def __init__(self):
        super().__init__('')
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName('status')
        self.hide()

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(str(text or '').strip()))


class CurrentPageStack(QStackedWidget):
    """Hidden stages must not force their size onto the current one."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(self.updateGeometry)

    def sizeHint(self):
        return self.currentWidget().sizeHint() if self.currentWidget() else QSize(0, 0)

    def minimumSizeHint(self):
        return self.currentWidget().minimumSizeHint() if self.currentWidget() else QSize(0, 0)

    def hasHeightForWidth(self):
        return bool(self.currentWidget() and self.currentWidget().hasHeightForWidth())

    def heightForWidth(self, width):
        return self.currentWidget().heightForWidth(width) if self.hasHeightForWidth() else self.sizeHint().height()


class ConnectionCheck(QThread):
    checked = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stop = threading.Event()

    def run(self):
        try:
            from .workflow_market import MarketClient
            client = MarketClient(self.stop)
            client.connect()
            self.checked.emit(True, 'Awakened PoE Trade is connected')
        except Exception as exc:
            self.checked.emit(False, str(exc) or 'Open Awakened PoE Trade, then try again')


class ProductChoice(QFrame):
    edited = Signal()

    def __init__(self, option, saved, sell):
        super().__init__()
        self.setObjectName('setupCard')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.option = option
        layout = QVBoxLayout(self); layout.setContentsMargins(14, 12, 14, 12); layout.setSpacing(8)
        self.check = QCheckBox(); self.check.setChecked(bool(saved.get('selected')))
        self.check.setAccessibleName('Keep ' + option['name'])
        self.check.setToolTip(option.get('note', ''))
        title = QHBoxLayout(); title.setSpacing(8)
        title.addWidget(self.check, 0, Qt.AlignmentFlag.AlignTop)
        self.name = label(option['name'], 'section')
        self.name.setBuddy(self.check)
        self.name.mousePressEvent = lambda event: self.check.toggle()
        title.addWidget(self.name, 1)
        rarity_pill = pill(option['rarity'], 'specPill')
        title.addWidget(rarity_pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(title)
        layout.addWidget(label(f"Weight {float(option['weight']):g} · recipe target {float(option['target']):g}", 'muted'))
        self.controls = QWidget(); form = QGridLayout(self.controls); self.form = form
        form.setContentsMargins(22, 2, 0, 0); form.setHorizontalSpacing(10); form.setVerticalSpacing(8)
        self.storage = QSpinBox(); self.storage.setRange(1, 144); self.storage.setValue(saved.get('storage', 1))
        self.storage.setMaximumWidth(88)
        self.storage.setAccessibleName(option['name'] + ': target in storage')
        self.storage_label = label('Storage', 'fieldLabel'); self.storage_label.setWordWrap(False)
        form.addWidget(self.storage_label, 0, 0); form.addWidget(self.storage, 0, 1)
        self.listing = QSpinBox(); self.listing.setRange(0, 144); self.listing.setValue(saved.get('listing', 2 if sell else 0))
        self.listing.setMaximumWidth(88)
        self.listing.setAccessibleName(option['name'] + ': target for sale')
        self.sales_label = label('For sale', 'fieldLabel'); self.sales_label.setWordWrap(False)
        form.addWidget(self.sales_label, 0, 2); form.addWidget(self.listing, 0, 3)
        self.minimum = QLineEdit(str(saved.get('minimum', ''))); self.minimum.setPlaceholderText('e.g. 50')
        self.minimum.setMaximumWidth(110)
        self.minimum.setAccessibleName(option['name'] + ': minimum selling price')
        self.currency = QComboBox(); self.currency.addItems(['Chaos', 'Divine'])
        self.currency.setMaximumWidth(104)
        self.currency.setCurrentText(str(saved.get('currency', 'chaos')).capitalize())
        self.currency.setAccessibleName(option['name'] + ': price currency')
        self.price_label = label('Min. price', 'fieldLabel'); self.price_label.setWordWrap(False)
        form.addWidget(self.price_label, 1, 0); form.addWidget(self.minimum, 1, 1, 1, 2); form.addWidget(self.currency, 1, 3)
        form.setColumnStretch(4, 1)
        layout.addWidget(self.controls)
        self.set_selling(sell)
        self.check.toggled.connect(self.update_enabled)
        self.check.toggled.connect(self.edited)
        self.storage.valueChanged.connect(self.edited); self.listing.valueChanged.connect(self.edited)
        self.minimum.textEdited.connect(self.edited); self.currency.currentIndexChanged.connect(self.edited)
        self.update_enabled()

    def update_enabled(self, *_):
        checked = self.check.isChecked()
        self.controls.setEnabled(checked)
        _set_prop(self, 'tone', 'accent' if checked else '')

    def set_selling(self, sell):
        for widget in (self.sales_label, self.listing, self.price_label, self.minimum, self.currency): widget.setVisible(sell)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() < 460:
            self.form.addWidget(self.sales_label, 1, 0); self.form.addWidget(self.listing, 1, 1)
            self.form.addWidget(self.price_label, 2, 0); self.form.addWidget(self.minimum, 2, 1)
            self.form.addWidget(self.currency, 3, 1)
        else:
            self.form.addWidget(self.sales_label, 0, 2); self.form.addWidget(self.listing, 0, 3)
            self.form.addWidget(self.price_label, 1, 0); self.form.addWidget(self.minimum, 1, 1, 1, 2)
            self.form.addWidget(self.currency, 1, 3)

    def value(self):
        return dict(selected=self.check.isChecked(), storage=self.storage.value(), listing=self.listing.value(),
                    minimum=self.minimum.text().strip(), currency=self.currency.currentText().lower())


class ClusterSetup(QWidget):
    changed = Signal()

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName('clusterSetup')
        self._loading = True; self._saving = False; self._connection = None
        self._review_stash = False
        self._recipe_signature = None; self._loaded_recipe = None; self.product_rows = []
        self._configured_signature = None
        self.calibrations = []
        initialize(self.state)
        self.example = ensure_example(owner.state_data, self.state)
        self.saved = model.progress(self.state)
        self.saved['draft'].setdefault('recipe_id', self.example['id'])
        self.debounce = QTimer(self); self.debounce.setSingleShot(True); self.debounce.setInterval(200)
        self.debounce.timeout.connect(self.save)
        layout = QVBoxLayout(self); layout.setContentsMargins(22, 16, 22, 16); layout.setSpacing(10)
        top = QHBoxLayout(); top.setSpacing(10)
        self.header_title = label('Cluster Workflow', 'title'); self.header_title.setWordWrap(False)
        top.addWidget(self.header_title)
        self.setup_mode_badge = pill('First-time setup', 'badge', 'active')
        top.addWidget(self.setup_mode_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch()
        self.progress_text = pill('', 'badge'); top.addWidget(self.progress_text, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        self.stepper = SetupStepper()
        self.stepper.selected.connect(self.jump_to_stage)
        layout.addWidget(self.stepper)
        stage_head = QVBoxLayout(); stage_head.setContentsMargins(0, 2, 0, 0); stage_head.setSpacing(2)
        self.step_title = label('', 'heading'); stage_head.addWidget(self.step_title)
        self.step_hint = label('', 'subtitle'); stage_head.addWidget(self.step_hint)
        layout.addLayout(stage_head)
        layout.addWidget(rule())
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stack = CurrentPageStack(); self.scroll.setWidget(self.stack); layout.addWidget(self.scroll, 1)
        self.stack.addWidget(self.game_page())
        self.stack.addWidget(self.recipe_page())
        self.stack.addWidget(self.spaces_page())
        self.stack.addWidget(self.currency_page())
        self.stack.addWidget(self.stock_page())
        self.stack.addWidget(self.trial_page())
        self.feedback = _FeedbackLabel(); self.feedback.setAccessibleName('Setup feedback')
        layout.addWidget(self.feedback)
        layout.addWidget(rule())
        bottom = QHBoxLayout(); bottom.setSpacing(10); self.footer = bottom
        self.back_btn = button('Back', self.back, glyph='chevron-left'); bottom.addWidget(self.back_btn)
        self.close_btn = button('Save and close', self.pause, 'quiet'); bottom.addWidget(self.close_btn)
        self._footer_spacer = QWidget(); self._footer_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        bottom.addWidget(self._footer_spacer, 1)
        self.footer_ready = pill('', 'badge'); self.footer_ready.hide()
        bottom.addWidget(self.footer_ready, 0, Qt.AlignmentFlag.AlignVCenter)
        self.next_btn = button('Continue', self.next, 'primary'); self.next_btn.setMinimumHeight(34)
        self.back_btn.setMinimumHeight(34); self.close_btn.setMinimumHeight(34)
        bottom.addWidget(self.next_btn)
        layout.addLayout(bottom)
        self._loading = False
        self._load_saved()
        self.refresh()

    @property
    def state(self): return self.owner.inventory

    @property
    def busy(self): return any(c.busy for c in self.calibrations) or bool(self._connection and self._connection.isRunning())

    @property
    def should_show(self): return model.should_show(self.state)

    def calibration(self, kind):
        widget = ClusterCalibration(self.owner, kind=kind)
        self.calibrations.append(widget)
        return widget

    def game_page(self):
        page, layout = panel(spacing=12)
        self.game_calibration = self.calibration('game'); layout.addWidget(self.game_calibration)
        prep_card, prep = card(spacing=8)
        prep.addWidget(label('What to prepare in Path of Exile', 'section'))
        self.preparation = label('You will need 2 empty standard stash tabs, 1 currency tab and an empty inventory.', 'subtitle')
        prep.addWidget(self.preparation)
        tags_row = FlowLayout(hspacing=6, vspacing=6)
        for text in ('1920 × 1080', '2 empty 12×12 tabs', '1 currency tab', 'Empty inventory'):
            tags_row.addWidget(pill(text, 'specPill'))
        self.merchant_prep_pill = pill('1 empty merchant tab', 'specPill'); self.merchant_prep_pill.hide()
        tags_row.addWidget(self.merchant_prep_pill)
        prep.addLayout(tags_row)
        layout.addWidget(prep_card)

        sell_card, sell_layout = card(spacing=10)
        sell_head = QHBoxLayout(); sell_head.setSpacing(8)
        self.sell = QCheckBox('Sell finished jewels with Faustus')
        self.sell.setToolTip('Optional. You can craft and store jewels without selling')
        sell_head.addWidget(self.sell, 1)
        sell_head.addWidget(pill('Optional', 'badge'))
        sell_layout.addLayout(sell_head)
        self.sales_box, sales = panel(spacing=10)
        sales.addWidget(rule())
        self.nearby = QCheckBox('Faustus and stash are within reach')
        self.nearby.setAccessibleName('Faustus and stash are within reach without walking')
        sales.addWidget(self.nearby)
        sales.addWidget(label('Both should open without your character walking.', 'muted'))
        form = QFormLayout(); form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.account = QLineEdit(); self.account.setPlaceholderText('YourName#1234'); self.account.setMinimumWidth(220); self.account.setMaximumWidth(280)
        self.account.setAccessibleName('Path of Exile account and tag')
        self.league = QLineEdit(); self.league.setPlaceholderText('Your current league'); self.league.setMinimumWidth(220); self.league.setMaximumWidth(280)
        self.league.setAccessibleName('Path of Exile league')
        form.addRow(label('Account', 'fieldLabel'), self.account); form.addRow(label('League', 'fieldLabel'), self.league); sales.addLayout(form)
        sales.addWidget(label('Install and open Awakened PoE Trade so the app can check selling prices.', 'muted'))
        checkrow = QHBoxLayout(); checkrow.setSpacing(8); self.connection_row = checkrow
        self.apt_btn = button('Check Awakened connection', self.check_awakened, glyph='search')
        checkrow.addWidget(self.apt_btn)
        checkrow.addWidget(button('Get Awakened PoE Trade', lambda: QDesktopServices.openUrl(
            QUrl('https://snosme.github.io/awakened-poe-trade/download')), 'quiet'))
        checkrow.addStretch(); sales.addLayout(checkrow)
        self.apt_status = label('', 'status'); sales.addWidget(self.apt_status)
        sell_layout.addWidget(self.sales_box)
        layout.addWidget(sell_card); layout.addStretch()
        self.sell.toggled.connect(self._selling_changed)
        self.nearby.toggled.connect(self.draft_changed)
        self.account.textEdited.connect(self.draft_changed); self.league.textEdited.connect(self.draft_changed)
        return page

    def recipe_page(self):
        page, layout = panel(spacing=12)
        self.recipe_parts = CurrentPageStack(); layout.addWidget(self.recipe_parts)
        choose, base = panel(spacing=12)
        self.configured_box, self.configured_layout = card(spacing=8); base.addWidget(self.configured_box)
        picker_card, pcard = card(spacing=10)
        pcard.addWidget(label('Recipe & base filters', 'section'))
        row = QHBoxLayout(); row.setSpacing(10); self.recipe_picker_row = row
        self.recipe_combo = QComboBox(); self.recipe_combo.setMinimumWidth(0)
        self.recipe_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.recipe_combo.setMinimumContentsLength(15)
        self.recipe_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.recipe_combo.setAccessibleName('Recipe for this workflow')
        row.addWidget(self.recipe_combo, 1)
        row.addWidget(button('Add or edit recipe', self.open_recipes, 'quiet', 'recipe'))
        pcard.addLayout(row)
        self.filter_intro = label('Choose the bases this recipe is allowed to use.', 'subtitle'); pcard.addWidget(self.filter_intro)
        self.filters = FilterForm((), required=True)
        for spin in self.filters.spins.values(): spin.setMaximumWidth(110)
        pcard.addWidget(self.filters)
        self.filter_hint = label('Match these values to the cluster jewels you intend to buy or already own.', 'muted'); pcard.addWidget(self.filter_hint)
        self.recipe_currencies_preview = label('', 'meta'); pcard.addWidget(self.recipe_currencies_preview)
        base.addWidget(picker_card)
        self.recipe_note = label('', 'muted')
        self.example_item = ItemCard(); self.example_item.set_item(parse_item(LIFE_EXAMPLE))
        self.example_item.setMinimumHeight(210)
        base.addStretch()
        self.recipe_parts.addWidget(choose)
        products, output = panel(spacing=12)
        prod_head = QHBoxLayout(); prod_head.setSpacing(8)
        self.product_recipe_name = label('', 'section'); prod_head.addWidget(self.product_recipe_name, 1)
        prod_head.addWidget(pill('Step 2b · Targets', 'badge', 'active'))
        output.addLayout(prod_head)
        self.outcome_note = label('', 'subtitle'); output.addWidget(self.outcome_note)
        self.product_list, self.product_layout = panel(spacing=10)
        self.products_body = QHBoxLayout(); self.products_body.setSpacing(18)
        self.products_body.addWidget(self.product_list, 5, Qt.AlignmentFlag.AlignTop)
        self.example_panel, example_layout = card(spacing=10)
        example_layout.addWidget(label('Example target', 'section'))
        example_layout.addWidget(self.example_item)
        example_layout.addWidget(self.recipe_note)
        self.products_body.addWidget(self.example_panel, 6, Qt.AlignmentFlag.AlignTop)
        output.addLayout(self.products_body)
        more_card, more_layout = card(spacing=8, margins=(14, 10, 14, 10))
        more_row = QHBoxLayout(); more_row.setSpacing(12); self.more_recipe_row = more_row
        self.target_help = label('', 'muted'); more_row.addWidget(self.target_help, 1)
        self.add_another = button('Save and add another recipe', self.add_another_recipe, None, 'plus')
        more_row.addWidget(self.add_another, 0, Qt.AlignmentFlag.AlignVCenter)
        more_layout.addLayout(more_row)
        output.addWidget(more_card)
        output.addStretch(); self.recipe_parts.addWidget(products)
        self.recipe_combo.currentIndexChanged.connect(self.recipe_changed)
        self.filters.base.currentIndexChanged.connect(self.draft_changed)
        self.filters.family.currentIndexChanged.connect(self.draft_changed)
        for spin in self.filters.spins.values(): spin.valueChanged.connect(self.draft_changed)
        return page

    def spaces_page(self):
        page, layout = panel(spacing=10)
        self.space_actions = QFrame(); self.space_actions.setObjectName('setupCard')
        _set_prop(self.space_actions, 'tone', 'success')
        actions = QHBoxLayout(self.space_actions)
        actions.setContentsMargins(14, 10, 14, 10); actions.setSpacing(8)
        self.space_summary = label('✓ Stash spaces saved', 'section'); actions.addWidget(self.space_summary)
        actions.addStretch()
        self.review_stash = button('Review stash spaces', self.toggle_stash_review, 'quiet')
        actions.addWidget(self.review_stash)
        self.skip_sales = button('Skip auto-selling', self.skip_selling, 'quiet')
        actions.addWidget(self.skip_sales)
        layout.addWidget(self.space_actions)
        self.stash_calibration = self.calibration('stash'); layout.addWidget(self.stash_calibration, 1)
        self.merchant_calibration = self.calibration('merchant'); layout.addWidget(self.merchant_calibration, 1)
        return page

    def currency_page(self):
        page, layout = panel(spacing=10)
        self.currency_calibration = self.calibration('currency'); layout.addWidget(self.currency_calibration)
        layout.addStretch()
        return page

    def stock_page(self):
        page, layout = panel(spacing=12)
        bases_card, bases = card(spacing=6)
        bhead = QHBoxLayout(); bhead.setSpacing(8)
        bhead.addWidget(label('What to place in your Bases tab', 'section'), 1)
        bhead.addWidget(pill('Leave Results empty', 'badge'))
        bases.addLayout(bhead)
        self.base_summary = label('', 'subtitle'); bases.addWidget(self.base_summary)
        bases.addWidget(label('Keep at least one cell free in Bases so the grid check can verify empty cells.', 'muted'))
        layout.addWidget(bases_card)
        self.stock_calibration = self.calibration('stock'); layout.addWidget(self.stock_calibration)
        layout.addStretch(); return page

    def trial_page(self):
        page, layout = panel(spacing=12)
        self.trial_overview_card, overview = card(spacing=10)
        thead = QHBoxLayout(); thead.setSpacing(8)
        self.result_title = label('Make one finished jewel', 'section'); thead.addWidget(self.result_title, 1)
        self.trial_badge = pill('Ready to test', 'badge', 'active'); thead.addWidget(self.trial_badge)
        overview.addLayout(thead)
        route = FlowLayout(hspacing=6, vspacing=6); self.route_row = route
        route.addWidget(pill('Bases tab', 'routeNode'))
        route.addWidget(pill('→', 'routeArrow'))
        route.addWidget(pill('Inventory craft', 'routeNode'))
        route.addWidget(pill('→', 'routeArrow'))
        route.addWidget(pill('Results tab', 'routeNode'))
        self.route_sell_arrow = pill('→', 'routeArrow')
        self.route_sell_node = pill('Faustus shop', 'routeNode')
        route.addWidget(self.route_sell_arrow); route.addWidget(self.route_sell_node)
        overview.addLayout(route)
        self.run_summary = label('', 'subtitle'); overview.addWidget(self.run_summary)
        self.run_item = ItemCard(); self.run_item.setMinimumHeight(230); overview.addWidget(self.run_item)
        self.run_item.hide()
        layout.addWidget(self.trial_overview_card)

        self.recovery_box, recovery = card(spacing=8)
        _set_prop(self.recovery_box, 'tone', 'accent')
        recovery.addWidget(label('Action required before starting a new craft', 'section'))
        self.recovery_note = label('', 'subtitle'); recovery.addWidget(self.recovery_note)
        self.recovery_button = button('Review unfinished craft', self.review_recovery, glyph='eye')
        recovery.addWidget(self.recovery_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.recovery_box); self.recovery_box.hide()

        self.trial_controls_card, controls = card(spacing=10)
        controls.addWidget(label('Spending limit & pre-flight check', 'section'))
        limits = QFormLayout(); limits.setSpacing(8)
        limits.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.budget = QSpinBox(); self.budget.setRange(1, 100000); self.budget.setValue(100)
        self.budget.setMinimumWidth(150); self.budget.setMaximumWidth(180)
        self.budget.setSuffix(' attempts'); self.budget.setAccessibleName('Maximum currency attempts for the first craft')
        limits.addRow(label('Currency limit', 'fieldLabel'), self.budget); controls.addLayout(limits)
        controls.addWidget(label('Stops after one completed craft or when this attempt limit is reached.', 'muted'))
        controls.addWidget(rule())
        self.cursor = QCheckBox('Nothing is held on the game cursor'); controls.addWidget(self.cursor)
        f8_row = QHBoxLayout(); f8_row.setSpacing(6)
        f8_row.addWidget(pill('F8', 'kbd'))
        f8_row.addWidget(label('After Start, release the mouse and keys. Press F8 anytime to pause immediately.', 'muted'), 1)
        controls.addLayout(f8_row)
        layout.addWidget(self.trial_controls_card)
        layout.addStretch(); self.budget.valueChanged.connect(self.draft_changed)
        return page

    def _load_saved(self):
        self._loading = True
        self.saved = model.progress(self.state); draft = self.saved['draft']; config = self.state['workflow_config']
        self.sell.setChecked(bool(config['sell'])); self.nearby.setChecked(bool(draft.get('nearby')))
        self.account.setText(draft.get('account', config.get('account', '')))
        self.league.setText(draft.get('league', config.get('league', '')))
        self.budget.setValue(draft.get('budget', 100))
        self._rebuild_recipes()
        self.recipe_parts.setCurrentIndex(int(bool(draft.get('recipe_part'))))
        self._loading = False
        self._selling_changed()

    def _rebuild_recipes(self):
        recipes = self.state['catalog']['recipes']
        presets = self.owner.state_data.get('presets') or {}
        signature = [(r['id'], r['name']) for r in recipes] + [('preset:' + n, n) for n in presets]
        current = self.saved['draft'].get('recipe_id')
        if signature != self._recipe_signature:
            self.recipe_combo.blockSignals(True); self.recipe_combo.clear()
            self.recipe_combo.addItem('Choose a recipe', None)
            for assignment in recipes: self.recipe_combo.addItem(assignment['name'], assignment['id'])
            existing_names = {r['name'] for r in recipes}
            for name in presets:
                if name not in existing_names: self.recipe_combo.addItem(name, 'preset:' + name)
            self._recipe_signature = signature
            self.recipe_combo.setCurrentIndex(max(0, self.recipe_combo.findData(current)))
            self.recipe_combo.blockSignals(False)
        elif self.recipe_combo.currentData() != current:
            index = self.recipe_combo.findData(current)
            if index >= 0:
                self.recipe_combo.blockSignals(True); self.recipe_combo.setCurrentIndex(index); self.recipe_combo.blockSignals(False)
        if self._loaded_recipe != self.recipe_combo.currentData(): self.recipe_changed()

    def assignment(self):
        key = self.recipe_combo.currentData()
        return next((r for r in self.state['catalog']['recipes'] if r['id'] == key), None)

    def recipe_changed(self, *_):
        key = self.recipe_combo.currentData()
        self.filters.setEnabled(bool(key))
        for widget in (self.filters, self.filter_intro, self.filter_hint): widget.setVisible(bool(key))
        if not key:
            self._loaded_recipe = None
            self.saved['draft']['recipe_id'] = None
            self.draft_changed()
            if not self._loading and hasattr(self, 'next_btn'): self.refresh()
            return
        if str(key).startswith('preset:'):
            name = key[7:]
            raw = copy.deepcopy(self.owner.state_data['presets'][name])
            assignment = dict(id=uuid.uuid4().hex, name=name, recipe=raw, filters=filters(),
                              products=[], enabled=False, source='Saved recipe')
            self.state['catalog']['recipes'].append(assignment)
            self.saved['draft']['recipe_id'] = assignment['id']
            self._recipe_signature = None; self._rebuild_recipes(); return
        assignment = self.assignment()
        if not assignment: return
        self.recipe_combo.setToolTip(assignment['name'])
        self.product_recipe_name.setText(assignment['name'])
        was_loading = self._loading
        self._loading = True
        self._loaded_recipe = key; self.saved['draft']['recipe_id'] = key
        recipe_drafts = self.saved['draft'].setdefault('recipes', {})
        draft = recipe_drafts.setdefault(key, {})
        self.filters.load(draft.get('filters', assignment.get('filters') or filters()))
        self.example_panel.setVisible(bool(assignment.get('cluster_example') or key == self.example['id']))
        self.recipe_note.setText('The two notables are required. Other modifiers may vary.')
        preview = copy.deepcopy(assignment)
        preview['filters'] = self.filters.value()
        self._render_products(preview, draft)
        self._loading = was_loading
        self.draft_changed()
        if not was_loading and hasattr(self, 'next_btn'): self.refresh()

    def _render_products(self, assignment, draft):
        while self.product_layout.count():
            item = self.product_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide(); widget.setParent(None); widget.deleteLater()
        self.product_rows = []
        try: options = product_options(assignment)
        except ValueError as exc:
            self.outcome_note.setText(str(exc)); return
        self.outcome_note.setText('These combinations meet the recipe’s final result. Other modifiers may vary.')
        selected = set(assignment.get('selected_option_ids', []))
        product_by_option = {p.get('source_option_id'): p for p in self.state['catalog']['products']
                             if p.get('generated_from') == assignment['id']}
        policies = self.state['workflow_config']['policies']
        for option in options:
            product = product_by_option.get(option['id']) or {}
            targets = product.get('cluster_saved_targets') or product
            policy = policies.get(product.get('id')) or {}
            default = dict(selected=option['id'] in selected or
                           (assignment['id'] == self.example['id'] and len(options) == 1 and not selected), storage=targets.get('storage_target', 1),
                           listing=targets.get('listing_target', 2 if self.sell.isChecked() else 0),
                           minimum=policy.get('minimum', ''), currency=policy.get('currency', 'chaos'))
            row = ProductChoice(option, (draft.get('products') or {}).get(option['id'], default), self.sell.isChecked())
            row.edited.connect(self.draft_changed); self.product_rows.append(row)
            self.product_layout.addWidget(row)

    def _selling_changed(self, *_):
        selling = self.sell.isChecked()
        self.sales_box.setVisible(selling)
        self.merchant_prep_pill.setVisible(selling)
        self.merchant_calibration.setVisible(selling and self.stash_calibration.ready and not self._review_stash)
        self.preparation.setText('You will need 2 empty standard stash tabs, 1 currency tab, an empty inventory'
                                 + (' and 1 empty merchant tab.' if selling else '.'))
        for row in self.product_rows: row.set_selling(selling)
        self.target_help.setText('Storage 1 + For sale 2: keep 2 listed and refill storage to 1 spare. The spare may be used to replace a sale.'
                                if selling else 'Storage 1: craft until one finished jewel is ready in Results.')
        self.draft_changed()

    def draft_changed(self, *_):
        if self._loading: return
        self._capture_draft()
        self.debounce.start()

    def _capture_draft(self):
        saved = model.progress(self.state); draft = saved['draft']; config = self.state['workflow_config']
        config.update(sell=self.sell.isChecked(), reprice=self.sell.isChecked(), refill=True,
                      account=self.account.text().strip(), league=self.league.text().strip())
        draft.update(account=self.account.text(), league=self.league.text(), nearby=self.nearby.isChecked(),
                     budget=self.budget.value(), recipe_id=self.recipe_combo.currentData(), recipe_part=self.recipe_parts.currentIndex())
        assignment = self.assignment()
        if assignment:
            draft.setdefault('recipes', {})[assignment['id']] = dict(filters=self.filters.value(),
                products={row.option['id']: row.value() for row in self.product_rows})

    def save(self):
        if self._saving: return True
        self.debounce.stop()
        self._capture_draft()
        self._saving = True
        try:
            callback = getattr(self.owner, 'cluster_save', None)
            if callback:
                result = callback()
                if result is False: raise RuntimeError('Could not save setup. Keep the app open and try again')
            else:
                self.owner.save_inventory(self.state)
            return True
        except Exception as exc:
            self.say(str(exc), error=True); return False
        finally: self._saving = False

    def say(self, text, error=False):
        self.feedback.setText(text)
        apply_tone(self.feedback, 'error' if error else 'success')

    def _update_recipe_currencies_preview(self, assignment):
        if not assignment:
            self.recipe_currencies_preview.hide(); return
        scratch = {'catalog': {'recipes': [dict(assignment, enabled=True)]}}
        keys = required_currencies(scratch)
        if not keys:
            self.recipe_currencies_preview.hide(); return
        names = [CURRENCY_SHORT.get(k, CURRENCIES[k][0]) for k in keys if k in CURRENCIES]
        self.recipe_currencies_preview.setText('Currencies used: ' + ' · '.join(names))
        self.recipe_currencies_preview.show()

    def jump_to_stage(self, target_stage):
        if self.busy or target_stage not in model.STAGES: return
        active = bool(getattr(self.owner, 'workflow_busy', False) or getattr(self.owner, 'running', False))
        if active: return
        if target_stage == self.saved['stage']: return
        previous_stage = self.saved['stage']
        previous_part = self.recipe_parts.currentIndex()
        self._capture_draft()
        if not self.save(): return
        model.select(self.state, target_stage)
        if target_stage == 'recipe':
            self.recipe_parts.setCurrentIndex(0)
            self.saved['draft']['recipe_part'] = 0
        if not self.save():
            model.progress(self.state)['stage'] = previous_stage
            self.recipe_parts.setCurrentIndex(previous_part)
            model.progress(self.state)['draft']['recipe_part'] = previous_part
            self.refresh(); return
        self.say(''); self.refresh(); self.scroll.verticalScrollBar().setValue(0)

    def refresh(self):
        if self._saving: return
        self.saved = model.progress(self.state)
        self._rebuild_recipes()
        self._refresh_configured_recipes()
        stage = self.saved['stage']; index = model.STAGES.index(stage)
        self.stack.setCurrentIndex(index)
        done_setup = bool(self.saved.get('completed'))
        self.setup_mode_badge.setText('Setup review' if done_setup else 'First-time setup')
        _set_prop(self.setup_mode_badge, 'tone', 'success' if done_setup else 'active')
        self.progress_text.setText(f'Step {index + 1} of 6')
        self.step_title.setText(model.TITLES[index])
        hints = ('Confirm your Path of Exile window and optional auto-selling before calibrating.',
                 'Pick a recipe and the cluster jewel bases it is allowed to roll.',
                 'Show the app your empty stash grids, crafting slot, and tab headers.',
                 'Verify each orb stack needed by your recipes in your Currency tab.',
                 'Load bases into your Bases tab and verify the full stash route.',
                 'Run one bounded craft to verify the complete loop end to end.')
        self.step_hint.setText(hints[index])
        if stage == 'recipe' and self.recipe_parts.currentIndex() == 1:
            self.step_title.setText('Choose finished products')
            self.step_hint.setText('Tick the results to keep and set how many to store or list.')
        self.back_btn.setEnabled(index > 0 or self.recipe_parts.currentIndex() > 0)
        self.currency_calibration.set_required_currencies(required_currencies(self.state))
        stash_done = self.stash_calibration.ready
        merchant_mode = self.sell.isChecked() and stash_done
        self.stash_calibration.setVisible(not merchant_mode or self._review_stash)
        self.merchant_calibration.setVisible(merchant_mode and not self._review_stash)
        self.space_actions.setVisible(merchant_mode)
        self.review_stash.setText('Back to merchant' if self._review_stash else 'Review stash spaces')
        for calibration in self.calibrations: calibration.refresh()
        assignment = self.assignment()
        self._update_recipe_currencies_preview(assignment)
        summaries = []
        for configured in self.state['catalog']['recipes']:
            if not configured.get('enabled'): continue
            f = configured.get('filters') or {}
            summaries.append(f"{configured['name']}  ·  {f.get('base') or 'Cluster jewels'}  ·  {f.get('passives_min') or 'Any'}–{f.get('passives_max') or 'Any'} passives  ·  ilvl {f.get('ilvl_min') or 'Any'}–{f.get('ilvl_max') or 'Any'}" + (f"\n{f.get('family')}" if f.get('family') else ''))
        self.base_summary.setText('\n\n'.join(summaries) if summaries else 'No enabled recipes yet. Go back to Recipes to add one.')
        apt = self.saved.get('awakened') or {}
        self.apt_status.setText(apt.get('message', ''))
        self.apt_status.setVisible(bool(apt.get('message', '').strip()))
        apply_tone(self.apt_status, 'success' if apt.get('connected') else 'error')
        result = model.trial_result(self.state) or self.saved.get('result')
        self.route_sell_arrow.setVisible(self.sell.isChecked())
        self.route_sell_node.setVisible(self.sell.isChecked())
        if result:
            self.result_title.setText('Your first jewel is ready')
            self.trial_badge.setText('Completed')
            _set_prop(self.trial_badge, 'tone', 'success')
            _set_prop(self.trial_overview_card, 'tone', 'success')
            self.run_summary.setText(result['name'] + '  ·  Verified in ' + result['destination'])
            try: self.run_item.set_item(parse_item(result['raw'])); self.run_item.show()
            except ValueError: self.run_item.hide()
        else:
            self.result_title.setText('Make one finished jewel')
            self.trial_badge.setText('Ready to test')
            _set_prop(self.trial_badge, 'tone', 'active')
            _set_prop(self.trial_overview_card, 'tone', '')
            reason = (self.state.get('workflow') or {}).get('reason', '') if self.saved['first_run'] else ''
            self.run_summary.setText(reason)
            self.run_summary.setVisible(bool(reason.strip()))
            self.run_item.hide()
        if result:
            self.run_summary.setVisible(True)
        self.trial_controls_card.setVisible(not bool(result))
        self.cursor.setVisible(not bool(result)); self.budget.setEnabled(not bool(result))
        self.next_btn.setText('Finish setup' if stage == 'trial' and result else
                              'Start one craft' if stage == 'trial' else
                              'Continue setup' if stage == 'recipe' and not assignment and self.configured_recipes() else
                              'Choose finished products' if stage == 'recipe' and self.recipe_parts.currentIndex() == 0 else 'Continue')
        active = bool(getattr(self.owner, 'workflow_busy', False) or getattr(self.owner, 'running', False))
        for control in (self.sell, self.sales_box, self.recipe_parts, self.cursor):
            control.setEnabled(not active and not self.busy)
        self.budget.setEnabled(not active and not self.busy and not bool(result))
        self.next_btn.setEnabled(not active and not self.busy)
        self.back_btn.setEnabled(self.back_btn.isEnabled() and not active and not self.busy)
        self.close_btn.setEnabled(not self.busy)
        self.skip_sales.setEnabled(not active and not self.busy)
        self.review_stash.setEnabled(not active and not self.busy)
        flow = self.state.get('workflow') or {}
        pending = bool(flow.get('job') or flow.get('suspended_craft'))
        spent = sum(flow.get('attempts', {}).values())
        exhausted = bool(self.saved['first_run'] and spent >= self.budget.value())
        self.recovery_box.setVisible(stage == 'trial' and not result and (pending or exhausted))
        self.recovery_button.setEnabled(not active and not self.busy)
        if pending:
            self.recovery_button.setText('Review unfinished craft')
            self.recovery_note.setText('Your unfinished item is saved. Clear the cursor before Resume. Use Check recovery first if an item move was interrupted.')
            if stage == 'trial' and not result: self.next_btn.setEnabled(False)
        elif exhausted:
            self.recovery_button.setText('Review session limits')
            self.recovery_note.setText(f'{spent} currency attempts used. Review usage and limits before continuing, or start a new session from the workflow.')
            if stage == 'trial' and not result: self.next_btn.setEnabled(False)
        # Update 6-stage interactive stepper and single-primary-CTA footer hierarchy.
        done_flags = [
            not self.current_issues(s) if s != 'trial' else bool(result)
            for s in model.STAGES
        ]
        self.stepper.update_states(index, done_flags, locked=active or self.busy)
        in_stage_incomplete = stage in ('game', 'spaces', 'currency', 'stock') and not done_flags[index]
        _set_role(self.next_btn, '' if in_stage_incomplete else 'primary')
        if stage in ('game', 'spaces', 'currency', 'stock') and self.width() >= 620:
            self.footer_ready.setVisible(True)
            if done_flags[index]:
                self.footer_ready.setText('✓ Ready to continue')
                _set_prop(self.footer_ready, 'tone', 'success')
            else:
                self.footer_ready.setText('Complete step above')
                _set_prop(self.footer_ready, 'tone', '')
        else:
            self.footer_ready.setVisible(False)

    def current_issues(self, stage):
        widgets = {'game': [self.game_calibration], 'spaces': [self.stash_calibration] +
                   ([self.merchant_calibration] if self.sell.isChecked() else []),
                   'currency': [self.currency_calibration], 'stock': [self.stock_calibration]}
        errors = []
        for widget in widgets.get(stage, []): errors.extend(widget.issues())
        errors.extend(model.stage_issues(self.state, stage, self.owner.state_data.get('currencies')))
        return list(dict.fromkeys(errors))

    def commit_recipe(self):
        assignment = self.assignment()
        if not assignment: raise ValueError('Choose a recipe')
        values = self.filters.value(); validate_filters(values, require_family=True)
        choices = [row for row in self.product_rows if row.check.isChecked()]
        if not choices: raise ValueError('Tick at least one finished product')
        from .merchant_listing import price_spec
        for row in choices:
            values_row = row.value()
            if self.sell.isChecked() and values_row['listing']:
                try: price_spec(values_row['minimum'], values_row['currency'])
                except ValueError: raise ValueError('Enter a minimum selling price for ' + row.option['name'])
        products = apply_selection(self.state, assignment['id'], [r.option['id'] for r in choices], filters=values,
                                   storage_target=1, listing_target=0, enabled=True)
        initialize(self.state)
        selections = {r.option['id']: r.value() for r in choices}
        for product in products:
            value = selections[product['source_option_id']]
            product.update(storage_target=value['storage'], listing_target=value['listing'] if self.sell.isChecked() else 0)
            self.state['workflow_config']['policies'][product['id']].update(enabled=True, minimum=value['minimum'], currency=value['currency'])

    def configured_recipes(self):
        return [r for r in self.state['catalog']['recipes'] if r.get('enabled')]

    def _refresh_configured_recipes(self):
        recipes = self.configured_recipes()
        signature = [(r['id'], r['name'], len(r.get('products', [])), repr(r.get('filters'))) for r in recipes]
        self.configured_box.setVisible(bool(recipes))
        if signature == self._configured_signature: return
        self._configured_signature = signature
        while self.configured_layout.count():
            entry = self.configured_layout.takeAt(0)
            widget = entry.widget()
            if widget: widget.hide(); widget.setParent(None); widget.deleteLater()
        self.configured_layout.addWidget(label(f'Recipes in this workflow · {len(recipes)}', 'section'))
        for recipe in recipes:
            row = QWidget(); layout = QHBoxLayout(row); layout.setContentsMargins(0, 2, 0, 2); layout.setSpacing(8)
            f = recipe.get('filters') or {}
            info = QVBoxLayout(); info.setContentsMargins(0, 0, 0, 0); info.setSpacing(2)
            name = label(recipe['name'], 'section'); name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            info.addWidget(name)
            pcount = len(recipe.get('products') or [])
            meta_txt = f"{f.get('base') or 'Cluster'} · {f.get('passives_min') or 'Any'}–{f.get('passives_max') or 'Any'} passives · ilvl {f.get('ilvl_min') or 'Any'}–{f.get('ilvl_max') or 'Any'} · {pcount} product{'s' if pcount != 1 else ''}"
            info.addWidget(label(meta_txt, 'muted'))
            layout.addLayout(info, 1)
            edit = button('Edit', lambda _=False, rid=recipe['id']: self.edit_configured_recipe(rid), 'quiet')
            edit.setAccessibleName('Edit ' + recipe['name']); layout.addWidget(edit)
            remove = button('Remove', lambda _=False, rid=recipe['id']: self.remove_configured_recipe(rid), 'quiet')
            remove.setAccessibleName('Remove ' + recipe['name'] + ' from this workflow'); layout.addWidget(remove)
            self.configured_layout.addWidget(row)

    def _recipe_controls_locked(self):
        return self.busy or bool(getattr(self.owner, 'workflow_busy', False) or getattr(self.owner, 'running', False))

    def edit_configured_recipe(self, assignment_id):
        if self._recipe_controls_locked() or not self.save(): return
        self.saved['draft'].update(recipe_id=assignment_id, recipe_part=0)
        self.recipe_parts.setCurrentIndex(0); self._rebuild_recipes(); self.refresh()
        if self.save(): self.filters.setFocus(Qt.FocusReason.OtherFocusReason)

    def add_another_recipe(self):
        if self._recipe_controls_locked(): return
        before = copy.deepcopy((self.state['catalog'], self.state['workflow_config']))
        try:
            self.commit_recipe()
            if not self.save():
                self.state['catalog'], self.state['workflow_config'] = before
                self.refresh(); return
        except (ValueError, TypeError, KeyError) as exc:
            self.say(str(exc), error=True); return
        self.recipe_parts.setCurrentIndex(0)
        self.saved['draft'].update(recipe_id=None, recipe_part=0)
        self.recipe_combo.setCurrentIndex(0); self._rebuild_recipes(); self.refresh()
        if not self.save(): return
        self.say('Recipe added. Choose another, or continue setup.')
        self.scroll.verticalScrollBar().setValue(0); self.recipe_combo.setFocus(Qt.FocusReason.OtherFocusReason)

    def remove_configured_recipe(self, assignment_id):
        if self._recipe_controls_locked(): return
        before = copy.deepcopy((self.state['catalog'], self.state['workflow_config']))
        try:
            remove_assignment(self.state, assignment_id)
            if not self.save():
                self.state['catalog'], self.state['workflow_config'] = before
                self.refresh(); return
        except (ValueError, TypeError, KeyError) as exc:
            self.say(str(exc), error=True); return
        if self.recipe_combo.currentData() == assignment_id:
            self.recipe_parts.setCurrentIndex(0); self.saved['draft'].update(recipe_id=None, recipe_part=0)
            self.recipe_combo.setCurrentIndex(0)
        self.refresh()
        if self.save(): self.say('Removed from this workflow. The recipe and its settings are kept.')

    def next(self):
        if self.busy: return
        self._capture_draft()
        stage = self.saved['stage']
        try:
            if stage == 'recipe' and self.recipe_parts.currentIndex() == 0 and self.assignment() is not None:
                validate_filters(self.filters.value(), require_family=True)
                assignment = copy.deepcopy(self.assignment())
                if not assignment: raise ValueError('Choose a recipe')
                assignment['filters'] = self.filters.value()
                draft = self.saved['draft']['recipes'].get(assignment['id'], {})
                self._render_products(assignment, draft)
                if not self.product_rows: raise ValueError(self.outcome_note.text())
                self.recipe_parts.setCurrentIndex(1); self.saved['draft']['recipe_part'] = 1
                if not self.save():
                    self.recipe_parts.setCurrentIndex(0)
                    model.progress(self.state)['draft']['recipe_part'] = 0
                    self.refresh(); return
                self.say(''); self.refresh(); self.scroll.verticalScrollBar().setValue(0); return
            if stage == 'recipe' and self.assignment() is not None: self.commit_recipe()
            errors = self.current_issues(stage)
            if stage == 'trial' and (model.trial_result(self.state) or self.saved.get('result')):
                before = {key: copy.deepcopy(self.saved.get(key)) for key in ('completed', 'dismissed', 'result')}
                if not self.saved.get('completed'): model.acknowledge_result(self.state)
                if not self.save():
                    saved = model.progress(self.state)
                    for key, value in before.items():
                        if value is None: saved.pop(key, None)
                        else: saved[key] = value
                    self.refresh(); return
                self.leave(); return
            if errors: raise ValueError(errors[0])
            if stage == 'trial':
                if not self.cursor.isChecked(): raise ValueError('Clear the game cursor, then tick the checkbox')
                self.state['workflow_config']['max_currency'] = self.budget.value()
                self.state['workflow_config']['max_crafts'] = max(1, self.state['workflow'].get('crafts', 0) + 1)
                if not self.save(): return
                callback = getattr(self.owner, 'cluster_start', None)
                if callback is None: raise ValueError('The workflow runner is unavailable')
                self.cursor.setChecked(False)
                callback(); return
            if not self.save(): return
            model.select(self.state, model.STAGES[model.STAGES.index(stage) + 1])
            if not self.save():
                model.progress(self.state)['stage'] = stage
                self.refresh(); return
            self.say(''); self.refresh(); self.scroll.verticalScrollBar().setValue(0)
            self.next_btn.setFocus(Qt.FocusReason.OtherFocusReason)
        except (ValueError, TypeError, KeyError) as exc: self.say(str(exc), error=True)

    def back(self):
        if self.busy: return
        previous_stage = self.saved['stage']
        previous_part = self.recipe_parts.currentIndex()
        if self.saved['stage'] == 'recipe' and self.recipe_parts.currentIndex() == 1:
            self.recipe_parts.setCurrentIndex(0)
        else:
            index = model.STAGES.index(self.saved['stage'])
            model.select(self.state, model.STAGES[max(0, index - 1)])
        if not self.save():
            model.progress(self.state)['stage'] = previous_stage
            self.recipe_parts.setCurrentIndex(previous_part)
            model.progress(self.state)['draft']['recipe_part'] = previous_part
            self.refresh(); return
        self.say(''); self.refresh(); self.scroll.verticalScrollBar().setValue(0)

    def pause(self):
        if self.busy: return
        previous = self.saved['dismissed']
        self.saved['dismissed'] = True
        if self.save(): self.leave()
        else: model.progress(self.state)['dismissed'] = previous

    def leave(self):
        callback = getattr(self.owner, 'cluster_leave_setup', None)
        if callback: callback()

    def reopen(self):
        model.reopen(self.state); self._load_saved(); self.refresh(); self.save()

    def open_recipes(self):
        if not self.save(): return
        callback = getattr(self.owner, 'cluster_open_recipes', None)
        if callback: callback()
        else: self.say('The recipe editor is unavailable', error=True)

    def toggle_stash_review(self):
        if self.busy: return
        self._review_stash = not self._review_stash
        self.refresh()

    def skip_selling(self):
        if self.busy: return
        self.sell.setChecked(False)
        self._review_stash = False
        if self.save():
            self.refresh(); self.say('Auto-selling skipped. Your merchant details are saved.')

    def review_recovery(self):
        if self.busy or not self.save(): return
        flow = self.state.get('workflow') or {}
        opener = getattr(self.owner, 'cluster_open_recovery', None)
        if opener: opener()
        else: self.leave()
        page = getattr(self.owner, 'workflow_page', None)
        if page is None: return
        if flow.get('job') or flow.get('suspended_craft'):
            page.recovery.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            page.tabs.setCurrentWidget(page.limits_page)

    def check_awakened(self):
        if self.busy: return
        self.apt_btn.setEnabled(False); self.apt_status.setText('Checking the local connection…')
        self._connection = ConnectionCheck(self)
        self._connection.checked.connect(self._awakened_checked)
        self._connection.finished.connect(self._awakened_finished)
        self._connection.start()
        self.refresh()
        self.apt_status.setText('Checking the local connection…')

    def _awakened_checked(self, connected, message):
        self.saved['awakened'] = dict(connected=connected, message=message)
        self.apt_status.setText(message); apply_tone(self.apt_status, 'success' if connected else 'error')
        self.save()

    def _awakened_finished(self):
        self.apt_btn.setEnabled(True)
        self._connection.deleteLater(); self._connection = None; self.refresh()

    def cancel(self):
        self.debounce.stop()
        for calibration in self.calibrations: calibration.cancel()
        if self._connection: self._connection.stop.set()

    def close_pending(self):
        self.cancel()
        return self.busy

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 620
        if hasattr(self, 'footer'):
            direction = QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
            self.footer.setDirection(direction)
            self._footer_spacer.setVisible(not narrow)
            if narrow:
                self.footer_ready.setVisible(False)
            elif self.saved['stage'] in ('game', 'spaces', 'currency', 'stock'):
                self.footer_ready.setVisible(True)
            self.connection_row.setDirection(direction)
            self.recipe_picker_row.setDirection(direction)
            self.more_recipe_row.setDirection(direction)
            self.space_actions.layout().setDirection(direction)
            self.products_body.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < 850 else QBoxLayout.Direction.LeftToRight)
            self.filters.layout().setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows if self.width() < 540
                                                   else QFormLayout.RowWrapPolicy.DontWrapRows)
            self.stack.updateGeometry(); self.recipe_parts.updateGeometry()
