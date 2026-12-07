"""A resumable first-use workspace using the real setup and item checks."""
import copy
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QCheckBox, QPlainTextEdit, QComboBox, QFrame, QStackedWidget, QSizePolicy, QBoxLayout)

from . import onboarding as model, theme
from .icons import icon
from .workspaces import scroll
from .run_widgets import ItemCard
from .core import parse_item
from .demo import DEMO_ITEMS


def text(value='', role='subtitle'):
    label = QLabel(value)
    label.setObjectName(role)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def button(caption, callback, primary=False, glyph=None):
    control = QPushButton(caption)
    control.setMinimumHeight(32)
    control.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary: control.setObjectName('primary')
    if glyph: control.setIcon(icon(glyph, theme.ON_ACCENT if primary else theme.TEXT_2))
    control.clicked.connect(callback)
    return control


class CurrentPageStack(QStackedWidget):
    def minimumSizeHint(self):
        return self.currentWidget().minimumSizeHint() if self.currentWidget() else super().minimumSizeHint()

    def sizeHint(self):
        return self.currentWidget().sizeHint() if self.currentWidget() else super().sizeHint()


class SetupGuide(QWidget):
    """Guide navigation never sends game input or starts a worker."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.loading = False
        self.current = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 20)
        outer.setSpacing(16)
        heading = QHBoxLayout()
        heading.addWidget(text('First-use setup', 'title'), 1)
        self.later = button('Save and close', self.dismiss)
        heading.addWidget(self.later)
        outer.addLayout(heading)
        outer.addWidget(text('Check an item, choose what to craft, then connect your game. Your progress saves as you go.'))
        self.step_picker = QComboBox()
        self.step_picker.setAccessibleName('Setup step')
        self.step_picker.setMinimumHeight(40)
        self.step_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.step_picker.setMinimumContentsLength(16)
        self.step_picker.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.step_picker.activated.connect(self.jump)
        outer.addWidget(self.step_picker)
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 8, 8, 16)
        body.setSpacing(16)
        self.title = text('', 'heading'); body.addWidget(self.title)
        self.how = text(); body.addWidget(self.how)
        self.pages = CurrentPageStack(); body.addWidget(self.pages)
        self._intro()
        self._practice()
        self._configuration()
        self._finish()
        self.evidence = text('', 'status')
        self.evidence.setAccessibleName('Setup validation result')
        self.evidence.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        body.insertWidget(2, self.evidence)
        body.addStretch()
        self.scroller = scroll(self.body)
        outer.addWidget(self.scroller, 1)
        self.save_message = text('Progress saved on this computer', 'muted'); outer.addWidget(self.save_message)
        actions = QHBoxLayout(); actions.setSpacing(8)
        self.back = button('Back', self.go_back, glyph='chevron-left')
        self.skip = button('Skip selling', self.skip_optional)
        self.next = button('Continue', self.go_next, True, 'chevron-right')
        actions.addWidget(self.back); actions.addWidget(self.skip); actions.addStretch(); actions.addWidget(self.next)
        outer.addLayout(actions)
        self.draft_timer = QTimer(self); self.draft_timer.setSingleShot(True)
        self.draft_timer.setInterval(250); self.draft_timer.timeout.connect(self.save)
        self.refresh()

    @property
    def state(self): return self.owner.inventory

    @property
    def progress(self): return model.ensure_progress(self.state)

    @property
    def editable(self): return not self.owner.workflow_busy and not self.owner.running

    def _page(self):
        page = QWidget(); layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(12)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.pages.addWidget(page)
        return layout

    def _intro(self):
        layout = self._page()
        layout.addWidget(text('Start with one product', 'section'))
        layout.addWidget(text('A product describes the finished jewel you want. A recipe tells the app how to craft it. You will check both before the app uses any currency.'))
        layout.addWidget(text('First, try an item-text check here. Then keep Path of Exile open in its usual window size for calibration. No account is needed for crafting only.'))
        self.selling = QCheckBox('Include selling at Faustus (optional)')
        self.selling.setMinimumHeight(40)
        self.selling.toggled.connect(self.intro_changed)
        layout.addWidget(self.selling)
        self.defaults = QCheckBox('Use beginner limits')
        self.defaults.setMinimumHeight(40)
        self.defaults.toggled.connect(self.intro_changed)
        layout.addWidget(self.defaults)
        layout.addWidget(text('Beginner limits: 1 craft, 100 currency attempts, stable timing. You can change these later in Cluster Workflow > Limits. Selling adds shop calibration and your trade account details.'))
        layout.addWidget(text('F8 stops all crafting. Moving the mouse or pressing a key pauses the workflow. Setup never starts a run for you.', 'section'))

    def _practice(self):
        layout = self._page()
        layout.addWidget(text('Hover an item in Path of Exile and press Ctrl+C to copy it. This check uses the same parser and matching rules as crafting.'))
        tools = QHBoxLayout(); tools.setSpacing(8)
        self.example = button('Load example item', self.load_example, glyph='recipe')
        self.check = button('Check item', self.check_item, True, 'search')
        tools.addWidget(self.example); tools.addWidget(self.check); tools.addStretch(); layout.addLayout(tools)
        self.item_text = QPlainTextEdit()
        self.item_text.setAccessibleName('Copied item text')
        self.item_text.setPlaceholderText('Paste copied item text here, starting with Item Class: Jewels')
        self.item_text.setMinimumHeight(180)
        self.item_text.setTabChangesFocus(True)
        self.item_text.textChanged.connect(self.draft_changed)
        self.practice_columns = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.practice_columns.setSpacing(16)
        self.practice_columns.addWidget(self.item_text, 1)
        self.item_card = ItemCard()
        self.item_card.setMinimumHeight(180)
        self.item_card.clear('No item checked yet', 'Load the example or paste an item, then choose Check item')
        self.practice_columns.addWidget(self.item_card, 1)
        layout.addLayout(self.practice_columns)

    def _configuration(self):
        layout = self._page()
        self.where = text('', 'section'); layout.addWidget(self.where)
        self.explanation = text(); layout.addWidget(self.explanation)
        self.open_control = button('Open controls', self.open_target, True, 'chevron-right')
        layout.addWidget(self.open_control, 0, Qt.AlignmentFlag.AlignLeft)
        self.add_example = button('Add example product and recipe', self.create_example, glyph='plus')
        layout.addWidget(self.add_example, 0, Qt.AlignmentFlag.AlignLeft)
        self.example_note = text('Example: Life from Death + Blessed Rebirth, 4 to 5 passives, item level 83 or higher. Adds a real product and recipe you can edit; existing entries are kept. A failed rare result pauses for review.')
        layout.addWidget(self.example_note)
        self.recheck = button('Check saved setup', self.recheck_setup, glyph='search')
        layout.addWidget(self.recheck, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(text('Save in the editor, then return to this guide. A step is complete only when its saved configuration passes the check.'))

    def _finish(self):
        layout = self._page()
        self.finish_details = text(); layout.addWidget(self.finish_details)
        layout.addWidget(text('Before your first run', 'section'))
        layout.addWidget(text('Keep the game at the window size you calibrated. Open the stash and inventory, with nothing held on the cursor. In Cluster Workflow, review your limits and tick the cursor confirmation, then choose Resume.'))
        layout.addWidget(text('The workflow waits three seconds before taking control. It stops at a limit or when you move the mouse, press a key, or switch windows. F8 stops everything.'))
        layout.addWidget(text('Reopen this guide at any time from Help > First-use setup. Advanced recovery, selling and individual currency limits stay available in Cluster Workflow.'))

    def save(self):
        self.draft_timer.stop()
        if not self.editable: return False
        try:
            self.owner.save_inventory(self.state)
            self.save_message.setText('Progress saved on this computer')
            return True
        except OSError as exc:
            self.save_message.setText('Could not save progress. Check folder access or free space, then choose Continue to retry. ' + str(exc))
            return False

    def intro_changed(self):
        if self.loading or not self.editable: return
        self.progress['sell_choice'] = self.selling.isChecked()
        self.progress['defaults_choice'] = self.defaults.isChecked()
        self.draft_timer.start()

    def draft_changed(self):
        if self.loading or not self.editable: return
        model.update_practice_draft(self.state, self.item_text.toPlainText())
        self.item_card.clear('Text changed', 'Choose Check item to validate this text')
        self.evidence.setText('Text changed. Check this item before continuing')
        self.draft_timer.start()

    def load_example(self):
        if not self.editable: return
        self.item_text.setPlainText(DEMO_ITEMS[-1])
        self.item_text.setFocus()
        self.save()

    def check_item(self):
        if not self.editable: return
        result = model.validate_practice(self.state, self.item_text.toPlainText())
        try: self.item_card.set_item(parse_item(self.item_text.toPlainText()))
        except (ValueError, TypeError): self.item_card.clear('Could not read this item', 'Copy the full item text or load the example')
        self.save(); self.refresh()
        self.evidence.setFocus()

    def create_example(self):
        if not self.editable: return
        try:
            model.create_example_product(self.state)
            self.owner.workflow_page.load()
            self.save(); self.refresh()
        except ValueError as exc: self.evidence.setText(str(exc))

    def refresh(self):
        self.loading = True
        steps = model.guide_steps(self.state, self.owner.state_data.get('currencies'))
        progress = self.progress
        key = progress.get('step', 'intro')
        self.current = next((s for s in steps if s['key'] == key), steps[0])
        index = steps.index(self.current)
        self.step_picker.clear()
        for i, step in enumerate(steps):
            status = 'Done' if step['done'] else 'Optional' if step.get('optional') else 'To do'
            self.step_picker.addItem(f"{i+1}. {step['title']}  ({status})", step['key'])
        self.step_picker.setCurrentIndex(index)
        self.title.setText(self.current['title'])
        self.how.setText(self.current['how'])
        self.evidence.setText(self.current.get('detail', ''))
        self.evidence.setStyleSheet('color:' + (theme.POSITIVE if self.current['done'] else theme.TEXT_2))
        self.selling.setChecked(progress.get('sell_choice', self.state['workflow_config']['sell']))
        self.defaults.setChecked(progress.get('defaults_choice', self.owner.fresh_profile))
        draft = progress.get('draft', '')
        if self.item_text.toPlainText() != draft: self.item_text.setPlainText(draft)
        key = self.current['key']
        self.pages.setCurrentIndex(0 if key == 'intro' else 1 if key == 'practice' else 3 if key == 'finish' else 2)
        self.back.setEnabled(index > 0)
        self.skip.setVisible(bool(self.current.get('optional')) and key != 'finish')
        self.next.setText('Start setup' if key == 'intro' else 'Finish setup' if key == 'finish' else 'Continue')
        self.add_example.setVisible(key == 'products')
        self.example_note.setVisible(key == 'products')
        target = self.current.get('target')
        if target:
            kind, where = target
            name = 'Positions' if kind == 'workspace' else str(where)
            self.where.setText(('Inventory and recipes > ' if kind == 'manager' else 'Cluster Workflow > ' if kind == 'workflow' else '') + name)
            self.open_control.setText('Open ' + name)
        self.open_control.setEnabled(bool(target))
        examples = {
            'products': 'Name the jewel by its notables, for example Life from Death + Blessed Rebirth. Enter one notable per line. Start with a Storage target of 1.',
            'recipes': 'A recipe pairs a crafting preset with a base and product. If you added the example product, its recipe is already saved. Open Recipes to review its base and conditions.',
            'prices': 'Storage 1 means keep one finished jewel in Results. Listed 0 means do not list it. Minimum prices are needed only for products you choose to sell.',
            'currency': 'Capture only the currencies your enabled recipe can use. Click Capture first, then hover the centre of the stack during the countdown. Choose Save currencies afterwards.',
            'account': 'Use your full trade account name, for example YourName#1234. Enter the league shown in your game. Never enter a password or session cookie.',
            'check': 'This is your first stock check. It switches stash tabs and reads items, but does not move items or spend currency. If a check fails, fix the named calibration and run it again.',
        }
        self.explanation.setText(examples.get(key, 'Keep the game visible at its usual window size. Use the instructions beside the capture controls. Recalibrate if you move or resize the game.'))
        config = self.state['workflow_config']
        self.finish_details.setText(f"Saved limits: {(str(config['max_crafts']) + ' craft(s)') if config['max_crafts'] else 'unlimited crafts'}, {config['max_currency']} currency attempts. Selling is {'on' if config['sell'] else 'off'}. Finishing setup does not start crafting.")
        self.loading = False

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.practice_columns.setDirection(QBoxLayout.Direction.LeftToRight if self.width() >= 720 else QBoxLayout.Direction.TopToBottom)

    def recheck_setup(self):
        self.refresh(); self.evidence.setFocus()

    def jump(self, index):
        self.commit_navigation(lambda: model.select(self.state, self.step_picker.itemData(index)))
        self.scroller.verticalScrollBar().setValue(0)

    def go_back(self):
        self.commit_navigation(lambda: model.back(self.state))
        self.scroller.verticalScrollBar().setValue(0)

    def commit_navigation(self, action):
        if not self.editable: return False
        previous = copy.deepcopy(self.state)
        action()
        if not self.save():
            self.owner.inventory = previous
            self.refresh()
            return False
        self.refresh()
        return True

    def go_next(self):
        try:
            if self.current['key'] == 'intro':
                if not self.commit_navigation(lambda: model.begin(self.state, sell=self.selling.isChecked(), apply_defaults=self.defaults.isChecked())): return
                self.owner.workflow_page.load()
            elif self.current['key'] == 'finish':
                if self.commit_navigation(lambda: model.finish(self.state, self.owner.state_data.get('currencies'))):
                    self.owner.show_workspace(5)
                    self.owner.workflow_page.next_step.setText('Setup checked. Review the cursor confirmation before your first run')
                    self.owner.workflow_page.next_step.show()
                return
            else: self.commit_navigation(lambda: model.advance(self.state, self.owner.state_data.get('currencies')))
            self.scroller.verticalScrollBar().setValue(0)
        except ValueError as exc:
            self.evidence.setText(str(exc))
            self.evidence.setStyleSheet('color:' + theme.NEGATIVE_TEXT)
            self.evidence.setFocus()

    def skip_optional(self):
        if self.commit_navigation(lambda: model.skip_optional(self.state)):
            self.owner.workflow_page.load()

    def open_target(self):
        if not self.save(): return
        self.owner.open_setup_target(self.current['target'])
        self.owner.show_guide_context(self.current)

    def dismiss(self):
        if not self.editable: return
        self.draft_timer.stop()
        model.pause(self.state)
        if self.save(): self.owner.show_workspace(5)
