"""Native control tests; no capture backend or game input is invoked."""
import copy
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QFormLayout

from craftingexile.cluster_setup import ClusterSetup
from craftingexile.onboarding import new_inventory
from craftingexile.storage import default_state
from craftingexile.theme import STYLE


class Owner:
    def __init__(self):
        self.inventory = new_inventory(); self.state_data = default_state()
        self.workflow_busy = False; self.running = False; self.active_capture = None
        self.saved = None; self.starts = 0; self.left = False

    def cluster_save(self):
        self.saved = copy.deepcopy(self.inventory)
        return True

    def cluster_changed(self): pass
    def cluster_leave_setup(self): self.left = True
    def cluster_start(self): self.starts += 1


class ClusterSetupUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        existing = QApplication.instance()
        cls.app = existing or QApplication([])
        if existing is None: cls.app.setStyle('Fusion')
        for name in ('segoeui.ttf', 'segoeuib.ttf', 'seguisb.ttf', 'consola.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + name)
        cls.font = QFont('Segoe UI'); cls.font.setPixelSize(13)

    def setUp(self):
        self.owner = Owner(); self.host = QMainWindow()
        # Do not repolish unrelated windows left by another test suite.
        self.host.setStyleSheet(STYLE); self.host.setFont(self.font)
        self.widget = ClusterSetup(self.owner); self.host.setCentralWidget(self.widget)
        self.host.resize(920, 900); self.host.show(); self.app.processEvents()

    def tearDown(self):
        self.widget.cancel(); self.host.close(); self.host.deleteLater(); self.app.processEvents()

    def recipe(self):
        self.widget.saved['stage'] = 'recipe'; self.widget.refresh(); self.app.processEvents()

    def test_actual_controls_commit_example_without_starting_a_run(self):
        self.recipe()
        self.assertEqual(self.widget.recipe_combo.currentText(), 'Ex: Medium Cluster: Minion Life')
        self.widget.next(); self.app.processEvents()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertTrue(self.widget.product_rows[0].check.isChecked())
        self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertEqual(len(self.owner.inventory['catalog']['products']), 1)
        self.assertEqual(self.owner.starts, 0)

    def test_keyboard_unchecking_requires_an_actual_product_choice(self):
        self.recipe(); self.widget.next(); self.app.processEvents()
        check = self.widget.product_rows[0].check; check.setFocus()
        QTest.keyClick(check, Qt.Key.Key_Space)
        self.assertFalse(check.isChecked())
        self.widget.next()
        self.assertIn('Tick at least one', self.widget.feedback.text())
        self.assertEqual(self.widget.saved['stage'], 'recipe')

    def add_second_recipe(self):
        from craftingexile.storage import default_recipe
        recipe = default_recipe()
        recipe.update(method='chaos', rules=[{'text': '1 Added Passive Skill is Pressure Points', 'weight': 1},
                                             {'text': '1 Added Passive Skill is Quick Getaway', 'weight': 1}],
                      target_weight=2)
        self.owner.state_data['presets']['Critical jewels'] = recipe
        self.widget.refresh()
        self.widget.recipe_combo.setCurrentIndex(self.widget.recipe_combo.findData('preset:Critical jewels'))
        self.widget.filters.family.setCurrentText('15% increased Critical Strike Chance')
        self.widget.next(); self.app.processEvents()
        self.widget.product_rows[0].check.setChecked(True)
        self.widget.product_rows[0].storage.setValue(2)
        second_id = self.widget.assignment()['id']
        self.widget.add_another_recipe(); self.app.processEvents()
        return second_id

    def test_multiple_recipes_resume_with_independent_products_and_targets(self):
        from craftingexile.onboarding import required_currencies
        self.recipe(); self.widget.next()
        first_id = self.widget.assignment()['id']
        self.widget.product_rows[0].storage.setValue(3)
        self.widget.add_another_recipe(); self.app.processEvents()
        self.assertEqual(self.widget.saved['stage'], 'recipe')
        self.assertIsNone(self.widget.assignment())
        self.assertEqual(self.widget.next_btn.text(), 'Continue setup')
        second_id = self.add_second_recipe()
        self.assertEqual(len(self.widget.configured_recipes()), 2)
        self.assertIn('chaos', required_currencies(self.owner.inventory))
        self.assertIn('regal', required_currencies(self.owner.inventory))
        self.owner.inventory = json.loads(json.dumps(self.owner.saved))
        old = self.widget
        self.widget = ClusterSetup(self.owner); self.host.setCentralWidget(self.widget)
        old.deleteLater(); self.app.processEvents()
        self.assertEqual({r['id'] for r in self.widget.configured_recipes()}, {first_id, second_id})
        self.assertIsNone(self.widget.assignment())
        products = {p['generated_from']: p for p in self.owner.inventory['catalog']['products']}
        self.assertEqual(products[first_id]['storage_target'], 3)
        self.assertEqual(products[second_id]['storage_target'], 2)
        self.widget.edit_configured_recipe(first_id); self.widget.next()
        self.assertEqual(self.widget.product_rows[0].storage.value(), 3)
        self.widget.product_rows[0].storage.setValue(4)
        self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertEqual(len(self.widget.configured_recipes()), 2)
        self.assertEqual(next(p for p in self.owner.inventory['catalog']['products'] if p['generated_from'] == second_id)['storage_target'], 2)

    def test_remove_one_recipe_keeps_other_and_continue_does_not_reenable_it(self):
        self.recipe(); self.widget.next(); self.widget.add_another_recipe()
        first_id = self.widget.configured_recipes()[0]['id']
        second_id = self.add_second_recipe()
        self.widget.remove_configured_recipe(second_id)
        self.assertEqual([r['id'] for r in self.widget.configured_recipes()], [first_id])
        self.assertEqual(next(p for p in self.owner.inventory['catalog']['products'] if p['generated_from'] == second_id)['storage_target'], 0)
        self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertEqual([r['id'] for r in self.widget.configured_recipes()], [first_id])

    def test_add_recipe_save_failure_keeps_editor_and_does_not_enable_it(self):
        self.recipe(); self.widget.next()
        with patch.object(self.owner, 'cluster_save', return_value=False):
            self.widget.add_another_recipe()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertEqual(self.widget.configured_recipes(), [])
        self.assertIn('Could not save', self.widget.feedback.text())

    def test_changed_base_recalculates_outcomes_before_product_page(self):
        self.recipe()
        self.widget.filters.base.setCurrentText('Small Cluster Jewel')
        self.widget.filters.family.setCurrentText('4% increased maximum Life')
        self.widget.next()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 0)
        self.assertIn('No final notable combination', self.widget.feedback.text())

    def test_saved_partial_input_resumes_without_validation_or_data_loss(self):
        self.widget.sell.setChecked(True); self.widget.account.setText('Unfinished#')
        self.widget.league.setText(''); self.widget.pause()
        self.assertTrue(self.owner.left)
        self.assertEqual(self.owner.saved['cluster_setup']['draft']['account'], 'Unfinished#')
        self.assertFalse(self.widget.should_show)
        self.widget.reopen()
        self.assertEqual(self.widget.account.text(), 'Unfinished#')
        self.assertTrue(self.widget.should_show)

    def test_product_page_restart_uses_uncommitted_base_filters_and_keeps_selection(self):
        from craftingexile.inventory_catalog import filters
        from craftingexile.storage import default_recipe
        rules = [dict(text='1 Added Passive Skill is ' + name, affix=affix, weight=1)
                 for name, affix in [('Renewal', 'P'), ('Rotten Claws', 'P'), ('Vicious Bite', 'S')]]
        recipe = default_recipe()
        recipe.update(mode='regal', magic_rules=copy.deepcopy(rules[:2]),
                      rare_rules=rules, rare_target_weight=3)
        assignment = dict(id='large-draft', name='Large minion example', recipe=recipe,
                          filters=filters(), products=[], enabled=False)
        self.owner.inventory['catalog']['recipes'].append(assignment)
        self.widget.saved['draft']['recipe_id'] = assignment['id']
        self.recipe()
        self.widget.filters.base.setCurrentText('Large Cluster Jewel')
        self.widget.filters.family.setCurrentText('Minions deal 10% increased Damage')
        self.widget.next()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertEqual(len(self.widget.product_rows), 1)
        self.widget.product_rows[0].check.setChecked(True)
        self.widget.product_rows[0].storage.setValue(2)
        self.widget.pause()
        self.assertEqual(assignment['filters']['base'], 'Medium Cluster Jewel')
        # Recreate the widgets from saved data, before the user commits the
        # recipe. The product preview must use the Large draft, not Medium.
        old = self.host.takeCentralWidget(); old.cancel(); old.deleteLater()
        self.owner.inventory = copy.deepcopy(self.owner.saved)
        self.widget = ClusterSetup(self.owner); self.host.setCentralWidget(self.widget)
        self.widget.reopen(); self.app.processEvents()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertEqual(self.widget.filters.value()['base'], 'Large Cluster Jewel')
        self.assertEqual(len(self.widget.product_rows), 1)
        self.assertTrue(self.widget.product_rows[0].check.isChecked())
        self.assertEqual(self.widget.product_rows[0].storage.value(), 2)
        self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertEqual(self.widget.assignment()['filters']['base'], 'Large Cluster Jewel')

    def test_hidden_stages_do_not_force_first_stage_to_scroll(self):
        self.app.processEvents()
        self.assertEqual(self.widget.scroll.verticalScrollBar().maximum(), 0)

    def test_narrow_controls_wrap_and_remain_keyboard_reachable(self):
        self.recipe(); self.host.resize(440, 820); self.app.processEvents()
        self.assertEqual(self.widget.filters.layout().rowWrapPolicy(), QFormLayout.RowWrapPolicy.WrapAllRows)
        self.assertLessEqual(self.widget.next_btn.geometry().right(), self.widget.width())
        self.widget.next_btn.setFocus(); QTest.keyClick(self.widget.next_btn, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertLessEqual(self.widget.product_rows[0].width(), self.widget.scroll.viewport().width())

    def test_optional_merchant_is_revealed_after_stash_and_skip_keeps_details(self):
        from tests.test_cluster_calibration import complete_calibration
        from craftingexile.onboarding import required_currencies
        self.widget.sell.setChecked(True); self.widget.account.setText('Example#1234')
        self.widget.league.setText('Example league')
        self.recipe(); self.widget.next()
        row = self.widget.product_rows[0]; row.listing.setValue(2); row.minimum.setText('50')
        self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertFalse(self.widget.merchant_calibration.isVisible())
        widgets = complete_calibration(self.owner, required_currencies(self.owner.inventory))
        try:
            self.widget.refresh(); self.app.processEvents()
            self.assertFalse(self.widget.stash_calibration.isVisible())
            self.assertTrue(self.widget.merchant_calibration.isVisible())
            merchant = copy.deepcopy(self.owner.inventory['merchant'])
            self.widget.skip_selling()
            self.assertFalse(self.owner.inventory['workflow_config']['sell'])
            self.assertEqual(self.owner.inventory['merchant'], merchant)
            self.assertEqual(self.owner.inventory['workflow_config']['account'], 'Example#1234')
            self.assertFalse(self.widget.merchant_calibration.isVisible())
        finally:
            for widget in widgets: widget.cancel(); widget.close(); widget.deleteLater()

    def test_interrupted_trial_routes_to_recovery_without_starting_another(self):
        self.widget.saved.update(stage='trial', first_run={'started': True, 'crafts_before': 0})
        self.owner.inventory['workflow']['job'] = {'kind': 'craft'}
        self.owner.inventory['workflow']['reason'] = 'Currency limit reached'
        self.widget.refresh(); self.app.processEvents()
        self.assertTrue(self.widget.recovery_button.isVisible())
        self.assertEqual(self.widget.recovery_button.text(), 'Review unfinished craft')
        self.assertFalse(self.widget.next_btn.isEnabled())
        self.widget.review_recovery()
        self.assertTrue(self.owner.left)
        self.assertEqual(self.owner.starts, 0)
        self.assertFalse(self.widget.saved['completed'])

    def test_exhausted_session_without_an_item_explains_limit_review(self):
        self.widget.saved.update(stage='trial', first_run={'started': True, 'crafts_before': 0})
        self.owner.inventory['workflow']['attempts'] = {'alteration': 100}
        self.widget.refresh(); self.app.processEvents()
        self.assertEqual(self.widget.recovery_button.text(), 'Review session limits')
        self.assertIn('100 currency attempts used', self.widget.recovery_note.text())
        self.assertFalse(self.widget.next_btn.isEnabled())
        self.assertFalse(self.widget.saved['completed'])

    def test_failed_navigation_save_keeps_stage_drafts_and_error(self):
        self.recipe()
        with patch.object(self.owner, 'cluster_save', return_value=False):
            self.widget.next()
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 0)
        self.assertEqual(self.widget.saved['draft']['recipe_part'], 0)
        self.assertIn('Could not save', self.widget.feedback.text())
        self.widget.next()
        with patch.object(self.owner, 'cluster_save', side_effect=[True, False]):
            self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'recipe')
        self.assertEqual(self.widget.recipe_parts.currentIndex(), 1)
        self.assertIn('Could not save', self.widget.feedback.text())
        self.assertTrue(self.widget.saved['draft']['recipes'])

    def test_failed_back_and_close_keep_the_current_page_visible(self):
        self.widget.saved['stage'] = 'currency'; self.widget.refresh()
        with patch.object(self.owner, 'cluster_save', return_value=False):
            self.widget.back()
            self.assertEqual(self.widget.saved['stage'], 'currency')
            self.widget.pause()
        self.assertFalse(self.widget.saved['dismissed'])
        self.assertFalse(self.owner.left)
        self.assertIn('Could not save', self.widget.feedback.text())

    def test_failed_finish_save_cannot_hide_or_complete_guidance(self):
        from craftingexile import cluster_setup_model as model
        from craftingexile.inventory_catalog_ui import LIFE_EXAMPLE
        state = self.owner.inventory
        state['workflow']['session_id'] = 'fixture-session'
        model.begin_trial(state)
        self.widget.saved['first_run']['finished'] = 'injected test result'
        state['workflow']['crafts'] = 1
        state['transfer_session'] = dict(phase='complete', raw=LIFE_EXAMPLE,
            craft={'result': {'status': 'success'}, 'product': {'name': 'Example target'}})
        self.widget.refresh()
        with patch.object(self.owner, 'cluster_save', return_value=False):
            self.widget.next()
        self.assertFalse(self.owner.left)
        self.assertFalse(self.widget.saved['completed'])
        self.assertFalse(self.widget.saved['dismissed'])
        self.assertNotIn('result', self.widget.saved)
        self.assertIn('Could not save', self.widget.feedback.text())

    def test_stepper_navigation_single_primary_cta_and_substep_chips(self):
        from PySide6.QtWidgets import QLabel, QPushButton, QCheckBox
        from tests.test_cluster_calibration import VIEWPORT, picture
        # Fresh Stage 1: in-stage Check game window is primary; footer Continue is secondary.
        self.assertEqual(self.widget.game_calibration.primary.objectName(), 'primary')
        self.assertEqual(self.widget.next_btn.objectName(), '')
        self.assertEqual(self.widget.stepper.buttons[0].property('state'), 'active')
        self.assertFalse(self.widget.stepper.buttons[2].isEnabled())
        # Complete game window check -> footer Continue illuminates as primary!
        self.widget.game_calibration.apply_result('window', {'viewport': copy.deepcopy(VIEWPORT), 'image': picture()})
        self.widget.refresh()
        self.assertEqual(self.widget.next_btn.objectName(), 'primary')
        self.assertIn('Ready to continue', self.widget.footer_ready.text())
        # Commit example recipe and advance to Spaces -> stepper marks Game & Recipes done and clickable.
        self.recipe(); self.widget.next(); self.widget.next()
        self.assertEqual(self.widget.saved['stage'], 'spaces')
        self.assertEqual(self.widget.stepper.buttons[0].property('state'), 'done')
        self.assertEqual(self.widget.stepper.buttons[1].property('state'), 'done')
        self.assertTrue(self.widget.stepper.buttons[0].isEnabled())
        self.assertEqual(len(self.widget.stash_calibration.substeps_bar._items), 10)
        # Jumping back via stepper saves safely and lands on Game.
        self.widget.jump_to_stage('game')
        self.assertEqual(self.widget.saved['stage'], 'game')
        # Zero em dashes across all setup controls.
        for cls in (QLabel, QPushButton, QCheckBox):
            for widget in self.widget.findChildren(cls):
                self.assertNotIn('\u2014', widget.text())


if __name__ == '__main__': unittest.main()
