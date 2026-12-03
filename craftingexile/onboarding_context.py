"""In-place setup instructions for the existing Inventory manager controls.

The guide never invokes captures, scans, transfers, or crafting. Navigation
and draft storage are the only side effects of these helpers.
"""
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QVBoxLayout, QWidget)

from .icons import icon


CONTEXT = {
    'Stash grid': (
        'Capture the two corners of your stash',
        'Press the first Capture, then hover the centre of the top-left cell during the countdown. '
        'Repeat for the bottom-right cell. Select a few cells, tick the stash confirmation, then Scan selected cells to check alignment.',
        'Capture top-left cell'),
    'Empty cells': (
        'Teach the app what an empty cell looks like',
        'Open an empty standard stash tab and clear its search. Capture empty grid, review the picture, '
        'tick the confirmation and Use this picture. Then on Stash grid, choose Check empty cells and Scan whole tab with both items and empty cells.',
        'Capture empty grid'),
    'Inventory cell': (
        'Reserve one empty inventory cell for crafting',
        'Capture the cell centre, then a clear inspection point outside the stash and inventory. '
        'Capture the empty cell picture, review it and Use this empty cell. The test moves below are optional.',
        'Capture inventory cell'),
    'Products': (
        'Define the jewel you want to keep',
        'For example, name it Life from Death + Blessed Rebirth and enter those two notable names on separate lines. '
        'Set Storage target to 1 for your first craft, then Save product. Optional base limits can stay at Any.',
        'Product name'),
    'Recipes': (
        'Connect a crafting preset to your product',
        'Import a recipe JSON or your saved state.json. Select the assignment, choose its cluster size and exact small-passive enchantment, '
        'tick the products it can make, tick Enable, then Save recipe assignment. The enchantment comes from your base item, not its notables.',
        'Import recipe'),
    'Stash tabs': (
        'Check the route from bases to finished products',
        'Follow buttons 1, 2 and 3 to capture and accept the bases, products and currency tab references. '
        'Then press 4. Check setup and scan stock. This check reads stock without moving items or spending currency.',
        'Tab positions'),
    'Merchant': (
        'Set up selling only when you need it',
        'At Faustus, open Manage Shop and select the tab you want to use for Merchant. Open Calibration and capture the shop grid and panel. '
        'Return to the guide to set your account, league, listing target and minimum price. Crafting-only setup does not need this page.',
        'Calibration'),
    'Test item': (
        'Check an item against your saved products',
        'Copy an item in Path of Exile with Ctrl+C, paste its full text below, and check it. '
        'A match confirms the saved product rules for this copied item; it does not start crafting.',
        'Item text'),
}


class GuidanceBar(QFrame):
    """A compact, keyboard-accessible instruction next to the actual workspace."""

    def __init__(self, parent=None, title='', body='', on_return=None):
        super().__init__(parent)
        self.setObjectName('setupGuidance')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        header.setSpacing(12)
        self.title = QLabel(title)
        self.title.setObjectName('section')
        self.title.setWordWrap(True)
        header.addWidget(self.title, 1)
        self.focus_button = QPushButton('Focus control')
        self.focus_button.setIcon(icon('crosshair'))
        self.focus_button.setMinimumHeight(36)
        self.focus_button.clicked.connect(self.focus_control)
        self.focus_button.hide()
        header.addWidget(self.focus_button)
        self.return_button = QPushButton('Return to guide')
        self.return_button.setIcon(icon('chevron-left'))
        self.return_button.setAccessibleName('Return to setup guide')
        self.return_button.setToolTip('Keep saved setup and unfinished product or recipe fields, then return to the guide')
        self.return_button.setMinimumHeight(36)
        if on_return is not None:
            self.return_button.clicked.connect(on_return)
        header.addWidget(self.return_button)
        layout.addLayout(header)
        self.body = QLabel(body)
        self.body.setWordWrap(True)
        self.body.setObjectName('subtitle')
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.body)
        self.target = None

    def set_context(self, title, body, target=None, action='Show control'):
        self.title.setText(title)
        self.body.setText(body)
        self.setAccessibleName(title)
        self.target = target
        self.focus_button.setAccessibleName('Focus ' + action)
        self.focus_button.setVisible(target is not None)
        self.focus_button.setEnabled(target is not None and target.isEnabled())
        self.focus_button.setToolTip('Move keyboard focus to ' + action + ' without activating it')

    def focus_control(self):
        if self.target is not None and self.target.isEnabled():
            self.target.setFocus(Qt.FocusReason.ShortcutFocusReason)


def _find_button(parent, prefix):
    return next((b for b in parent.findChildren(QPushButton)
                 if b.text().replace('&', '').startswith(prefix)), None)


def _target(manager, tab):
    if tab == 'Stash grid':
        return manager.capture_buttons[0]
    if tab == 'Empty cells':
        return manager.vision_page.capture
    if tab == 'Inventory cell':
        return _find_button(manager.transfer_page, 'Capture inventory cell')
    if tab == 'Products':
        return manager.catalog_ui.product_name
    if tab == 'Recipes':
        return _find_button(manager.navigation.currentWidget(), 'Import recipe')
    if tab == 'Stash tabs':
        return manager.refill_page.positions_button
    if tab == 'Merchant':
        return _find_button(manager.merchant_page, 'Calibration')
    if tab == 'Test item':
        return getattr(manager.catalog_ui, 'test_input', None)
    return None


def remember_catalog_drafts(manager):
    """Uncommitted form fields are kept separately from runnable definitions."""
    ui = manager.catalog_ui
    manager.state.setdefault('onboarding', {})['manager_drafts'] = {
        'product': dict(id=ui.product_id, name=ui.product_name.text(), notables=ui.notables.toPlainText(),
                        exact=ui.exact.isChecked(), filters=ui.product_filters.value(),
                        storage=ui.storage_target.value(), listed=ui.listing_target.value()),
        'recipe': dict(id=ui.recipe_id, name=ui.recipe_name.text(), filters=ui.recipe_filters.value(),
                       enabled=ui.enabled.isChecked(), products=[
                           ui.product_choices.item(i).data(Qt.ItemDataRole.UserRole)
                           for i in range(ui.product_choices.count())
                           if ui.product_choices.item(i).checkState() == Qt.CheckState.Checked]),
    }


def restore_catalog_drafts(manager):
    ui = manager.catalog_ui
    drafts = manager.state.get('onboarding', {}).get('manager_drafts', {})
    draft = drafts.get('product')
    if isinstance(draft, dict) and (draft.get('id') is None or any(
            p['id'] == draft.get('id') for p in ui.catalog['products'])):
        if draft.get('id') is None:
            ui.product_table.clearSelection()
            ui.product_table.setCurrentCell(-1, -1)
        else:
            index = next(i for i, product in enumerate(ui.catalog['products']) if product['id'] == draft['id'])
            ui.product_table.selectRow(index)
            ui.load_product(index)
        ui.product_id = draft.get('id')
        ui.product_name.setText(draft.get('name', ''))
        ui.notables.setPlainText(draft.get('notables', ''))
        ui.exact.setChecked(draft.get('exact', False))
        ui.product_filters.load(draft.get('filters', {}))
        ui.storage_target.setValue(draft.get('storage', 0))
        ui.listing_target.setValue(draft.get('listed', 0))
    draft = drafts.get('recipe')
    if isinstance(draft, dict) and draft.get('id') is not None:
        index = next((i for i, r in enumerate(ui.catalog['recipes']) if r['id'] == draft['id']), None)
        if index is not None:
            ui.recipe_table.selectRow(index)
            ui.load_recipe(index)
            ui.recipe_name.setText(draft.get('name', ''))
            ui.recipe_filters.load(draft.get('filters', {}))
            ui.enabled.setChecked(draft.get('enabled', False))
            for i in range(ui.product_choices.count()):
                item = ui.product_choices.item(i)
                item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole)
                                   in draft.get('products', []) else Qt.CheckState.Unchecked)


class ManagerGuidance(QObject):
    def __init__(self, manager, owner):
        super().__init__(manager)
        self.manager, self.owner = manager, owner
        self.bar = GuidanceBar(on_return=self.return_to_guide)
        # Keep the same tab widgets and handlers; only add a small instruction
        # above them. Taking ownership explicitly avoids Qt deleting the tabs.
        navigation = manager.takeCentralWidget()
        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        layout.addWidget(self.bar)
        # Preserve the existing controls' working height. At a small native
        # window the workspace scrolls instead of crushing the stash grid.
        navigation.setMinimumHeight(680)
        self.workspace_scroll = QScrollArea()
        self.workspace_scroll.setWidgetResizable(True)
        self.workspace_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.workspace_scroll.setWidget(navigation)
        layout.addWidget(self.workspace_scroll, 1)
        manager.setCentralWidget(wrapper)
        manager.installEventFilter(self)
        manager.navigation.currentChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.refresh_enabled)
        self.timer.start()
        self.refresh()

    def refresh(self, *_):
        manager = self.manager
        tab = manager.navigation.tabText(manager.navigation.currentIndex())
        title, body, action = CONTEXT.get(tab, (
            'This tool is optional for first setup',
            'You can return to the guide at any time. Saved setup and unfinished product and recipe fields are kept.',
            'Show control'))
        self.bar.set_context(title, body, _target(manager, tab), action)
        self.refresh_enabled()

    def refresh_enabled(self):
        busy = self.manager.busy
        self.bar.return_button.setEnabled(not busy)
        self.bar.focus_button.setEnabled(not busy and self.bar.target is not None and self.bar.target.isEnabled())

    def return_to_guide(self):
        manager = self.manager
        if manager.busy:
            return
        remember_catalog_drafts(manager)
        if not manager.save():
            self.bar.body.setText('Setup could not be saved. Keep this window open, resolve the file error shown below, then try Return to guide again.')
            return
        manager.close()
        if not manager.isVisible():
            QTimer.singleShot(0, self.owner.open_guide)

    def eventFilter(self, watched, event):
        if watched is self.manager and event.type() == QEvent.Type.Close and not self.manager.busy:
            remember_catalog_drafts(self.manager)
        return super().eventFilter(watched, event)


def install_manager_guidance(manager, owner):
    """Attach opt-in guide context and return its controller, or None."""
    progress = manager.state.get('onboarding', {})
    if not progress.get('started') or progress.get('dismissed'):
        return None
    restore_catalog_drafts(manager)
    ui = manager.catalog_ui
    ui.product_name.setPlaceholderText('Example: Life from Death + Blessed Rebirth')
    ui.product_name.setAccessibleName('Product name')
    ui.notables.setAccessibleName('Required notable names, one per line')
    ui.storage_target.setAccessibleName('Storage target in Results')
    ui.listing_target.setAccessibleName('Listing target in Merchant')
    ui.recipe_name.setPlaceholderText('Example: Minion life cluster')
    ui.recipe_filters.family.lineEdit().setPlaceholderText('Example: Minions have 12% increased maximum Life')
    ui.recipe_filters.family.setAccessibleName('Exact small-passive enchantment from the base item')
    manager.capture_buttons[0].setAccessibleName('Capture top-left stash cell centre')
    manager.capture_buttons[1].setAccessibleName('Capture bottom-right stash cell centre')
    manager.setup_guidance = ManagerGuidance(manager, owner)
    return manager.setup_guidance
