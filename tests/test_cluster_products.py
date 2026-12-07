import copy
import os
import threading
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from craftingexile.cluster_products import (EXAMPLE_NAME, apply_selection, enchantment_choices,
    ensure_example, example_recipe, product_options, remove_assignment)
from craftingexile.core import Decision, decide, parse_item
from craftingexile.inventory_catalog import (filter_mismatches, filters, match_item,
    stock_report, validate_filters)
from craftingexile.inventory_catalog_ui import FilterForm, LIFE_EXAMPLE
from craftingexile.inventory_craft import craft_one, pin_assignment, product_decision
from craftingexile.storage import default_recipe
from test_inventory import cluster
from test_inventory_catalog import snapshot
from test_inventory_craft import Factory, MAGIC, NORMAL, craft_state, notable


def setup(recipe=None):
    state, inventory = {}, {}
    assignment = ensure_example(state, inventory)
    if recipe:
        assignment['recipe'] = recipe
    options = product_options(assignment)
    products = apply_selection(inventory, assignment['id'], [o['id'] for o in options])
    return state, inventory, inventory['catalog']['recipes'][0], products


def rule(name, weight=1, affix='P', **kwargs):
    return dict(text='1 Added Passive Skill is ' + name, weight=weight, affix=affix, **kwargs)


class ClusterProductTests(unittest.TestCase):
    def test_original_example_is_seeded_without_changing_existing_data(self):
        state = {'presets': {'Mine': {'kept': True}}, 'recipe': {'keep': True}}
        inventory = {'catalog': {'products': [{'id': 'saved'}], 'recipes': []}}
        first = ensure_example(state, inventory)
        self.assertIs(first, ensure_example(state, inventory))
        self.assertEqual(len(inventory['catalog']['recipes']), 1)
        self.assertEqual(state['recipe'], {'keep': True})
        self.assertEqual(inventory['catalog']['products'], [{'id': 'saved'}])
        self.assertFalse(first['enabled'])
        self.assertEqual(first['name'], EXAMPLE_NAME)
        self.assertTrue(first['recipe']['allow_scour'])
        self.assertTrue(first['recipe']['exalt'])
        self.assertEqual(first['recipe']['exalt_affix'], 'P')
        self.assertEqual(first['recipe']['rare_target_weight'], 2)
        first['recipe']['rare_rules'].clear()
        self.assertEqual(len(state['presets'][EXAMPLE_NAME]['rare_rules']), 2)

    def test_minion_life_has_one_product_and_all_final_conditions_match(self):
        _, inventory, assignment, products = setup()
        self.assertEqual(products[0]['notables'], ['Blessed Rebirth', 'Life from Death'])
        self.assertEqual(len(products), 1)
        found = match_item(LIFE_EXAMPLE, inventory['catalog'])
        self.assertEqual(found['product_id'], products[0]['id'])
        self.assertTrue(found['recipes'][0]['final_match'])
        missing = LIFE_EXAMPLE.replace('1 Added Passive Skill is Blessed Rebirth', '1 Added Passive Skill is Renewal')
        self.assertIsNone(match_item(missing, inventory['catalog'])['product_id'])

    def test_crit_generates_three_valid_pairs_not_a_three_prefix_product(self):
        recipe = example_recipe()
        recipe['rare_rules'] = [rule('Pressure Points', 2), rule('Overwhelming Malice'),
                                rule('Quick Getaway'), rule('Basics of Pain')]
        recipe['rare_target_weight'] = 3
        options = product_options(recipe)
        self.assertEqual([o['notables'] for o in options], [
            ['Pressure Points', 'Overwhelming Malice'], ['Pressure Points', 'Quick Getaway'],
            ['Pressure Points', 'Basics of Pain']])
        self.assertTrue(all(o['weight'] == 3 for o in options))
        recipe['rare_target_weight'] = 2.5
        self.assertEqual(len(product_options(recipe)), 3)

    def test_duplicates_do_not_inflate_weight_and_negative_weights_fail(self):
        recipe = example_recipe()
        recipe['rare_rules'] = [rule('Blessed Rebirth'), rule('Blessed Rebirth', 50)]
        with self.assertRaisesRegex(ValueError, 'No final notable combination'):
            product_options(recipe)
        recipe['rare_rules'] = [rule('Blessed Rebirth', -1)]
        with self.assertRaisesRegex(ValueError, 'negative'):
            product_options(recipe)

    def test_rule_case_and_spacing_follow_the_shared_evaluator(self):
        recipe = example_recipe()
        recipe['rare_rules'][0]['text'] = '  1 added  passive skill is blessed rebirth '
        _, inventory, _, products = setup(recipe)
        self.assertEqual(products[0]['notables'], ['Blessed Rebirth', 'Life from Death'])
        self.assertEqual(match_item(LIFE_EXAMPLE, inventory['catalog'])['product_id'], products[0]['id'])

    def test_groups_ignore_recovery_weights_and_preserve_alternatives(self):
        recipe = example_recipe()
        recipe.update(regal_group=True, rare_target_weight=999, group_rules=[
            rule('Blessed Rebirth', group=1), rule('Life from Death', group=1),
            rule('Pressure Points', group=2), rule('Quick Getaway', group=2)])
        options = product_options(recipe)
        self.assertEqual(len(options), 2)
        self.assertEqual(options[0]['notables'], ['Blessed Rebirth', 'Life from Death'])

    def test_generated_products_recheck_tier_and_value_metadata(self):
        recipe = example_recipe()
        recipe['rare_rules'][0].update(tier='1')
        _, inventory, _, products = setup(recipe)
        self.assertEqual(match_item(LIFE_EXAMPLE, inventory['catalog'])['product_id'], products[0]['id'])
        worse = LIFE_EXAMPLE.replace('{ Prefix Modifier "Notable" (Tier: 1) }', '{ Prefix Modifier "Notable" (Tier: 2) }')
        self.assertIsNone(match_item(worse, inventory['catalog'])['product_id'])
        plain = cluster(['Life from Death', 'Blessed Rebirth'])
        self.assertIsNone(match_item(plain, inventory['catalog'])['product_id'])
        # Fixed notable text has no numeric placeholder. Preserve the core
        # evaluator's rejection instead of treating its leading 1 as a roll.
        recipe['rare_rules'][0]['value'] = '1'
        with self.assertRaisesRegex(ValueError, 'No final notable combination'):
            product_options(recipe)

    def test_tier_alternatives_are_not_accidentally_all_required(self):
        recipe = example_recipe()
        recipe.update(rare_rules=[rule('Blessed Rebirth', tier='<=2'), rule('Blessed Rebirth', tier='1')],
                      rare_target_weight=1)
        _, inventory, _, products = setup(recipe)
        text = cluster(rarity='Rare', extra=notable('Blessed Rebirth').replace('Tier: 1', 'Tier: 2'))
        self.assertEqual(match_item(text, inventory['catalog'])['product_id'], products[0]['id'])

    def test_magic_product_can_be_crafted_verified_and_counted(self):
        recipe = default_recipe()
        recipe.update(rules=[rule('Life from Death')], use_augment=False)
        _, inventory, assignment, products = setup(recipe)
        self.assertEqual(products[0]['rarity'], 'Magic')
        state = craft_state()
        state['catalog'] = inventory['catalog']
        pin_assignment(state, state['transfer_session'], assignment['id'])
        factory = Factory([NORMAL, MAGIC])
        result = craft_one(state, threading.Event(), lambda s: None,
                           backend_factory=factory, preflight=lambda s, b: None)
        self.assertEqual(result['status'], 'success')
        self.assertEqual([a[0] for a in factory.backend.actions], ['transmutation'])
        self.assertEqual(state['transfer_session']['phase'], 'product_ready')
        stock, _ = stock_report({'4': snapshot('4', [MAGIC])}, inventory['catalog'])
        self.assertEqual(stock[0]['observed'], 1)
        self.assertIsNone(match_item(MAGIC.replace('Rarity: Magic', 'Rarity: Rare'), inventory['catalog'])['product_id'])

    def test_generated_product_cannot_override_edited_recipe_final_condition(self):
        _, inventory, assignment, _ = setup()
        session = {'assignment': copy.deepcopy(assignment), 'catalog': inventory['catalog']}
        session['assignment']['recipe']['rare_target_weight'] = 99
        decision = decide(parse_item(LIFE_EXAMPLE), session['assignment']['recipe'])
        self.assertNotEqual(product_decision(session, LIFE_EXAMPLE, decision).action, 'success')

    def test_overlap_within_one_recipe_counts_once_and_is_stable(self):
        recipe = example_recipe()
        recipe['rare_target_weight'] = 1
        _, inventory, _, products = setup(recipe)
        first = match_item(LIFE_EXAMPLE, inventory['catalog'])
        inventory['catalog']['products'].reverse()
        second = match_item(LIFE_EXAMPLE, inventory['catalog'])
        self.assertFalse(first['ambiguous'])
        self.assertEqual(first['product_id'], second['product_id'])
        stock, _ = stock_report({'4': snapshot('4', [LIFE_EXAMPLE])}, inventory['catalog'])
        self.assertEqual(sum(p['observed'] for p in stock), 1)

    def test_apply_is_atomic_and_keeps_other_enabled_entries(self):
        _, inventory, assignment, products = setup()
        other = copy.deepcopy(assignment)
        other.update(id='other', enabled=True)
        inventory['catalog']['recipes'].append(other)
        before = copy.deepcopy(inventory)
        with self.assertRaises(ValueError):
            apply_selection(inventory, assignment['id'], ['missing'])
        self.assertEqual(inventory, before)
        apply_selection(inventory, assignment['id'], assignment['selected_option_ids'])
        self.assertEqual(len(inventory['catalog']['recipes']), 2)
        self.assertTrue(inventory['catalog']['recipes'][1]['enabled'])
        self.assertEqual(len(inventory['catalog']['products']), 1)
        self.assertEqual(inventory['catalog']['products'][0]['id'], products[0]['id'])

    def test_explicit_removal_preserves_old_targets_without_planning_or_listing_them(self):
        from craftingexile.inventory_plan import make_plan
        from craftingexile.workflow import initialize
        from test_inventory_plan import state_for_plan, AT
        _, inventory, first, old_products = setup()
        initialize(inventory)
        old_products[0].update(storage_target=3, listing_target=2)
        old_id = old_products[0]['id']
        second = copy.deepcopy(first)
        second.update(id='second', name='Another Minion Life recipe', products=[], selected_option_ids=[], enabled=False)
        inventory['catalog']['recipes'].append(second)
        remove_assignment(inventory, first['id'])
        selected = apply_selection(inventory, second['id'], [o['id'] for o in product_options(second)])
        archived = next(p for p in inventory['catalog']['products'] if p['id'] == old_id)
        self.assertEqual(archived['cluster_saved_targets'], dict(storage_target=3, listing_target=2))
        self.assertEqual((archived['storage_target'], archived['listing_target']), (0, 0))
        self.assertFalse(inventory['workflow_config']['policies'][old_id]['enabled'])
        matching = match_item(LIFE_EXAMPLE, inventory['catalog'])
        self.assertFalse(matching['ambiguous'])
        self.assertEqual(matching['product_id'], selected[0]['id'])
        state = state_for_plan(1)
        state.update(catalog=inventory['catalog'], workflow_config=inventory['workflow_config'])
        plan = make_plan(state, AT)
        self.assertEqual(plan['unassigned'], [])
        self.assertEqual([job['recipe_id'] for job in plan['jobs']], ['second'])
        self.assertEqual(plan['jobs'][0]['status'], 'Preview available')

    def test_multiple_recipes_keep_targets_currencies_and_distinct_planner_jobs(self):
        from craftingexile.onboarding import required_currencies
        from craftingexile.workflow import initialize
        from craftingexile.inventory import identify
        from craftingexile.inventory_plan import make_plan
        from test_inventory_plan import state_for_plan, AT
        _, inventory, first, products = setup()
        initialize(inventory)
        products[0].update(storage_target=3, listing_target=2)
        old_id = products[0]['id']
        recipe = default_recipe()
        recipe.update(method='chaos', rules=[rule('Pressure Points'), rule('Quick Getaway')], target_weight=2)
        second = dict(id='crit', name='Critical jewels', recipe=recipe, filters=filters(), products=[], enabled=False)
        second['filters'].update(family='15% increased Critical Strike Chance', passives_min=4, passives_max=5,
                                 ilvl_min=68, ilvl_max=100)
        inventory['catalog']['recipes'].append(second)
        selected = apply_selection(inventory, 'crit', [o['id'] for o in product_options(second)], storage_target=2)
        self.assertTrue(all(r['enabled'] for r in inventory['catalog']['recipes']))
        kept = next(p for p in inventory['catalog']['products'] if p['id'] == old_id)
        self.assertEqual((kept['storage_target'], kept['listing_target']), (3, 2))
        self.assertIn('regal', required_currencies(inventory)); self.assertIn('chaos', required_currencies(inventory))
        state = state_for_plan(2); state.update(catalog=inventory['catalog'], workflow_config=inventory['workflow_config'])
        record = state['snapshots']['3']['records'][1]
        record['raw'] = cluster(rarity='Normal', family='15% increased Critical Strike Chance')
        record['item'] = identify(record['raw'], '3')
        plan = make_plan(state, AT)
        self.assertEqual({j['recipe_id'] for j in plan['jobs']}, {first['id'], 'crit'})
        self.assertTrue(all(j['status'] == 'Preview available' for j in plan['jobs']))
        self.assertNotEqual(plan['jobs'][0]['destination'], plan['jobs'][1]['destination'])
        apply_selection(inventory, first['id'], first['selected_option_ids'], storage_target=4)
        self.assertEqual(next(p for p in inventory['catalog']['products'] if p['id'] == selected[0]['id'])['storage_target'], 2)

    def test_overlapping_recipe_products_are_rejected_atomically(self):
        _, inventory, first, products = setup()
        second = copy.deepcopy(first)
        second.update(id='duplicate', name='Duplicate result', products=[], selected_option_ids=[], enabled=False)
        inventory['catalog']['recipes'].append(second)
        before = copy.deepcopy(inventory)
        with self.assertRaisesRegex(ValueError, 'could match both'):
            apply_selection(inventory, second['id'], [o['id'] for o in product_options(second)])
        self.assertEqual(inventory, before)
        second['filters']['ilvl_min'] = 84
        inventory['catalog']['recipes'][0]['filters']['ilvl_max'] = 83
        inventory['catalog']['products'][0]['filters']['ilvl_max'] = 83
        apply_selection(inventory, second['id'], [o['id'] for o in product_options(second)])
        self.assertEqual(len([r for r in inventory['catalog']['recipes'] if r['enabled']]), 2)

    def test_paused_craft_blocks_recipe_removal_until_discarded_but_active_listing_allows_disable(self):
        from craftingexile.workflow import initialize
        # Active listing in Merchant tab: disabling the recipe is allowed, zeroes targets,
        # and keeps the product's repricing policy enabled so existing listings keep selling.
        _, inventory, first, products = setup(); initialize(inventory)
        inventory['workflow']['listings'] = [dict(status='listed', product_id=products[0]['id'])]
        remove_assignment(inventory, first['id'])
        self.assertFalse(next(r for r in inventory['catalog']['recipes'] if r['id'] == first['id'])['enabled'])
        prod = next(p for p in inventory['catalog']['products'] if p['id'] == products[0]['id'])
        self.assertEqual((prod['storage_target'], prod['listing_target']), (0, 0))
        self.assertTrue(inventory['workflow_config']['policies'][products[0]['id']]['enabled'])

        # Paused craft still blocks removal until finished or discarded.
        _, inventory, first, products = setup(); initialize(inventory)
        inventory['workflow']['job'] = {'kind': 'craft'}
        inventory['transfer_session'] = {'assignment': copy.deepcopy(first)}
        before = copy.deepcopy(inventory)
        with self.assertRaisesRegex(ValueError, 'paused craft'):
            remove_assignment(inventory, first['id'])
        self.assertEqual(inventory, before)

    def test_discard_unfinished_job_clears_stuck_suspended_craft_and_unlocks_recipe_removal(self):
        import os, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from craftingexile.cluster_window import ClusterWindow
        from craftingexile.workflow import initialize

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch('craftingexile.storage.data_path', return_value=root / 'userdata'):
                win = ClusterWindow(root / 'workflow-data' / 'inventory.json')
                try:
                    initialize(win.inventory)
                    recipe = win.inventory['catalog']['recipes'][0]
                    recipe['enabled'] = True
                    win.inventory['workflow']['suspended_craft'] = {'kind': 'craft', 'recipe': recipe['name']}
                    win.inventory['transfer_session'] = {
                        'phase': 'parked',
                        'recipe': recipe['name'],
                        'assignment': copy.deepcopy(recipe),
                        'events': [],
                    }
                    win.inventory.setdefault('snapshots', {})['3'] = {'state': 'Scan finished', 'records': []}
                    win.workflow_page.load()
                    self.assertFalse(win.workflow_page.discard_craft.isHidden())
                    self.assertTrue(win.workflow_page.discard_craft.isEnabled())
                    self.assertFalse(win.workflow_page.new_session.isEnabled())

                    # Removing recipe is blocked while suspended craft exists
                    with self.assertRaisesRegex(ValueError, 'paused craft'):
                        remove_assignment(win.inventory, recipe['id'])

                    # Discarding clears suspended craft, marks bases tab for rescan, and unlocks removal
                    self.assertTrue(win.discard_unfinished_job(confirm=False))
                    self.assertIsNone(win.inventory['workflow']['job'])
                    self.assertIsNone(win.inventory['workflow']['suspended_craft'])
                    self.assertEqual(win.inventory['transfer_session']['phase'], 'idle')
                    self.assertEqual(win.inventory['snapshots']['3']['state'], 'Needs rescan after transfer')
                    self.assertTrue(win.workflow_page.discard_craft.isHidden())
                    self.assertTrue(win.workflow_page.new_session.isEnabled())

                    remove_assignment(win.inventory, recipe['id'])
                    updated = next(r for r in win.inventory['catalog']['recipes'] if r['id'] == recipe['id'])
                    self.assertFalse(updated['enabled'])
                finally:
                    win.close()

    def test_inline_overview_recipe_toggle_disables_and_restores_saved_targets(self):
        import os, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from craftingexile.cluster_products import restore_assignment
        from craftingexile.cluster_window import ClusterWindow
        from craftingexile.workflow import initialize

        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch('craftingexile.storage.data_path', return_value=root / 'userdata'):
                win = ClusterWindow(root / 'workflow-data' / 'inventory.json')
                try:
                    initialize(win.inventory)
                    recipe = win.inventory['catalog']['recipes'][0]
                    options = product_options(recipe)
                    selected = apply_selection(win.inventory, recipe['id'], [options[0]['id']],
                                               storage_target=2, listing_target=3, enabled=True)
                    pid = selected[0]['id']
                    win.cluster_overview.refresh()
                    win.cluster_overview._toggle_recipe(recipe['id'], False)
                    r_off = next(r for r in win.inventory['catalog']['recipes'] if r['id'] == recipe['id'])
                    p_off = next(p for p in win.inventory['catalog']['products'] if p['id'] == pid)
                    self.assertFalse(r_off['enabled'])
                    self.assertEqual((p_off['storage_target'], p_off['listing_target']), (0, 0))

                    win.cluster_overview._toggle_recipe(recipe['id'], True)
                    r_on = next(r for r in win.inventory['catalog']['recipes'] if r['id'] == recipe['id'])
                    p_on = next(p for p in win.inventory['catalog']['products'] if p['id'] == pid)
                    self.assertTrue(r_on['enabled'])
                    self.assertEqual((p_on['storage_target'], p_on['listing_target']), (2, 3))
                    # Direct helper rejects unknown recipe cleanly
                    with self.assertRaises(ValueError):
                        restore_assignment(win.inventory, 'missing-id')
                finally:
                    win.close(); win.deleteLater(); app.processEvents()

    def test_ranges_validate_and_enforce_upper_item_level(self):
        value = filters()
        value.update(ilvl_min=68, ilvl_max=82)
        validate_filters(value)
        from craftingexile.inventory import identify
        self.assertIn('Item level is too high', filter_mismatches(identify(LIFE_EXAMPLE, '3'), value))
        value.update(ilvl_min=84, ilvl_max=83)
        with self.assertRaisesRegex(ValueError, 'Minimum item level'):
            validate_filters(value)

    def test_non_notable_conditions_are_explained_instead_of_guessed(self):
        recipe = example_recipe()
        recipe['rare_rules'] = [dict(text='open prefix', value='1')]
        with self.assertRaisesRegex(ValueError, 'Automatic products need named cluster notables'):
            product_options(recipe)

    def test_generated_trade_query_uses_final_rarity_and_keeps_existing_level_pricing(self):
        from craftingexile.workflow_market import product_query
        recipe = default_recipe()
        recipe.update(rules=[rule('Life from Death')], use_augment=False)
        _, _, _, products = setup(recipe)
        product = products[0]
        entries = [dict(id='explicit.notable', text='1 Added Passive Skill is Life from Death', type='explicit'),
                   dict(id='enchant.family', text='Added Small Passive Skills grant: ' + product['filters']['family'], type='enchant'),
                   dict(id='enchant.count', text='Adds # Passive Skills', type='enchant')]
        saved = dict(query=dict(stats=[], filters=dict(type_filters=dict(disabled=True,
                     filters=dict(rarity=dict(option='rare'))))))
        query = product_query(product, {'currency': 'chaos'}, entries, MAGIC, saved)['query']
        self.assertEqual(query['filters']['type_filters'], dict(disabled=False, filters=dict(rarity=dict(option='magic'))))
        self.assertEqual(query['filters']['misc_filters']['filters']['ilvl'], dict(min=1))


class ClusterFilterUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_fresh_dropdown_follows_size_and_roundtrips_range(self):
        form = FilterForm(required=True)
        form.load(dict(base='Medium Cluster Jewel', family='Minions have 12% increased maximum Life',
                       passives_min=4, passives_max=5, ilvl_min=68, ilvl_max=84))
        self.assertEqual(form.value()['ilvl_max'], 84)
        self.assertGreater(form.family.count(), 10)
        self.assertTrue(form.family.lineEdit().isReadOnly())
        form.base.setCurrentText('Small Cluster Jewel')
        self.assertEqual(form.family.findText('Minions have 12% increased maximum Life'), -1)
        self.assertGreaterEqual(form.family.findText('4% increased maximum Life'), 0)
        self.assertEqual(form.family.currentText(), '')
        form.deleteLater()

    def test_legacy_enchantment_remains_selectable(self):
        form = FilterForm()
        form.load(dict(base='Medium Cluster Jewel', family='Old enchantment'))
        self.assertEqual(form.value()['family'], 'Old enchantment')
        form.deleteLater()


if __name__ == '__main__':
    unittest.main()
