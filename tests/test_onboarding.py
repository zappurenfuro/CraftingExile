"""First-use progress and readiness, using saved evidence and the real parser."""
import copy
import json
import unittest

from craftingexile.onboarding import (EXAMPLE_ITEM, advance, back, begin, create_example_product,
    ensure_progress, finish, guide_steps, new_inventory, pause, reopen, required_currencies,
    select, should_show, skip_optional, update_practice_draft, validate_practice)
from craftingexile.inventory_catalog import match_item, validate_assignment, validate_product


def ready_state():
    state = new_inventory()
    begin(state)
    validate_practice(state, EXAMPLE_ITEM)
    create_example_product(state)
    grid = dict(first=[100, 200], last=[650, 750])
    bounds = [0, 0, 1920, 1080]
    state['grid'] = grid
    state['empty_reference'] = dict(id='test-reference', accepted=True, verified=True,
                                    grid=copy.deepcopy(grid), window_rect=bounds)
    state['transfer_setup'] = dict(point=[1200, 600], neutral=[900, 100], reference=dict(
        accepted=True, point=[1200, 600], neutral=[900, 100], grid=copy.deepcopy(grid), window_rect=bounds))
    state['refill_tabs'] = {key: dict(accepted=True, grid=copy.deepcopy(grid), window_rect=bounds)
                            for key in ('3', '4', 'currency')}
    state['setup_audit'] = dict(finished='2026-12-02T00:00:00Z', window_rect=bounds, staging_empty=True)
    for tab in ('3', '4'):
        state['snapshots'][tab] = dict(state='Scan finished', grid=copy.deepcopy(grid),
            reference_id='test-reference', records=[dict(row=r, column=c, status='Empty', raw='')
                for r in range(1, 13) for c in range(1, 13)])
    for currency in required_currencies(state):
        state['craft_config']['currencies'][currency]['positions'] = [[1000, 200]]
    return state


class OnboardingTests(unittest.TestCase):
    def steps(self, state, currencies=None):
        return {step['key']: step for step in guide_steps(state, currencies)}

    def test_new_profile_is_uncalibrated_and_has_small_bounded_defaults(self):
        state = new_inventory()
        config = state['workflow_config']
        self.assertEqual((config['max_crafts'], config['max_currency']), (1, 100))
        self.assertEqual(state['craft_config']['total_limit'], 100)
        self.assertFalse(config['sell']); self.assertFalse(config['reprice'])
        self.assertEqual((config['account'], config['league']), ('', ''))
        self.assertFalse(state['catalog']['products']); self.assertFalse(state['catalog']['recipes'])
        self.assertFalse(any(c['positions'] for c in state['craft_config']['currencies'].values()))
        self.assertTrue(should_show(state))
        self.assertFalse(self.steps(state)['finish']['done'])

    def test_opening_and_reopening_never_reset_existing_configuration(self):
        state = ready_state()
        state['workflow_config'].update(max_crafts=23, max_currency=9000, account='Name#1234')
        expected = copy.deepcopy(state['workflow_config'])
        ensure_progress(state); pause(state); reopen(state); guide_steps(state)
        self.assertEqual(state['workflow_config'], expected)

    def test_defaults_only_apply_after_explicit_opt_in(self):
        state = new_inventory()
        state['workflow_config'].update(max_crafts=12, max_currency=800)
        begin(state, sell=False)
        self.assertEqual(state['workflow_config']['max_crafts'], 12)
        begin(state, apply_defaults=True)
        self.assertEqual((state['workflow_config']['max_crafts'], state['workflow_config']['max_currency']), (1, 100))
        self.assertEqual(state['craft_config']['total_limit'], 100)

    def test_practice_has_real_parse_errors_and_matching_feedback(self):
        state = new_inventory()
        result = validate_practice(state, 'not an item')
        self.assertFalse(result['valid']); self.assertIn('Paste the complete', result['message'])
        result = validate_practice(state, EXAMPLE_ITEM.replace('Life from Death', 'Other Notable'))
        self.assertTrue(result['valid']); self.assertFalse(result['matched'])
        result = validate_practice(state, EXAMPLE_ITEM)
        self.assertTrue(result['matched']); self.assertEqual(result['weight'], 1)
        self.assertTrue(self.steps(state)['practice']['done'])
        update_practice_draft(state, 'edited')
        self.assertFalse(self.steps(state)['practice']['done'])

    def test_draft_and_current_step_survive_save_close_and_resume(self):
        state = new_inventory(); begin(state)
        validate_practice(state, EXAMPLE_ITEM)
        advance(state)
        self.assertEqual(ensure_progress(state)['step'], 'products')
        pause(state)
        restored = json.loads(json.dumps(state))
        self.assertFalse(should_show(restored))
        reopened = reopen(restored)
        self.assertEqual(reopened['step'], 'products')
        self.assertEqual(reopened['draft'], EXAMPLE_ITEM)
        self.assertTrue(reopened['practice']['matched'])
        back(restored)
        self.assertEqual(ensure_progress(restored)['step'], 'practice')

    def test_navigating_cannot_complete_missing_calibration(self):
        state = new_inventory(); begin(state)
        select(state, 'grid')
        with self.assertRaisesRegex(ValueError, 'Capture'):
            advance(state)
        select(state, 'finish')
        with self.assertRaises(ValueError): finish(state)
        self.assertFalse(ensure_progress(state)['completed'])

    def test_example_creates_real_valid_entries_without_spending_or_duplicates(self):
        state = new_inventory()
        before = copy.deepcopy(state['workflow'])
        first = create_example_product(state)
        second = create_example_product(state)
        self.assertTrue(first['created']); self.assertFalse(second['created'])
        self.assertEqual(len(state['catalog']['products']), 1)
        self.assertEqual(len(state['catalog']['recipes']), 1)
        self.assertEqual((first['product']['storage_target'], first['product']['listing_target']), (1, 0))
        self.assertFalse(first['recipe']['recipe']['allow_scour'])
        self.assertEqual(before, state['workflow'])
        self.assertFalse(state['workflow_config']['sell'])
        validate_product(first['product']); validate_assignment(first['recipe'], state['catalog']['products'])
        from craftingexile.inventory_catalog_ui import LIFE_EXAMPLE
        result = match_item(LIFE_EXAMPLE, state['catalog'])
        self.assertEqual(result['product_id'], first['product']['id'])
        self.assertTrue(result['recipes'][0]['final_match'])

    def test_existing_user_product_is_not_overwritten(self):
        state = new_inventory()
        created = create_example_product(state)
        created['recipe'].pop('onboarding_example')
        created['product']['storage_target'] = 7
        before = copy.deepcopy(state)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            create_example_product(state)
        self.assertEqual(state, before)

    def test_currency_check_requires_every_enabled_recipe_currency(self):
        state = new_inventory(); create_example_product(state)
        self.assertEqual(required_currencies(state), ['transmutation', 'alteration', 'augmentation', 'regal'])
        currencies = {'alteration': {'positions': [[300, 400]]}}
        step = self.steps(state, currencies)['currency']
        self.assertFalse(step['done']); self.assertIn('Regal Orb', step['detail'])
        currencies.update({k: {'positions': [[300, 400]]} for k in required_currencies(state)})
        self.assertTrue(self.steps(state, currencies)['currency']['done'])
        currencies['regal']['positions'] = [['300', 400]]
        self.assertFalse(self.steps(state, currencies)['currency']['done'])

    def test_invalid_grid_and_stale_references_do_not_claim_success(self):
        state = ready_state()
        state['grid'] = dict(first=[100, 100], last=[101, 102])
        steps = self.steps(state)
        self.assertFalse(steps['grid']['done']); self.assertFalse(steps['empty']['done'])
        self.assertFalse(steps['cell']['done']); self.assertFalse(steps['check']['done'])

    def test_changed_or_partial_scans_require_new_setup_check(self):
        for change in ('reference', 'status', 'duplicate', 'partial'):
            with self.subTest(change=change):
                state = ready_state()
                snapshot = state['snapshots']['3']
                if change == 'reference': snapshot['reference_id'] = 'older-reference'
                if change == 'status': snapshot['records'][0]['status'] = 'Unread'
                if change == 'duplicate': snapshot['records'][1] = copy.deepcopy(snapshot['records'][0])
                if change == 'partial': snapshot['records'].pop()
                self.assertFalse(self.steps(state)['check']['done'])
                with self.assertRaises(ValueError): finish(state)

    def test_product_link_and_storage_target_are_required_for_crafting_only(self):
        state = ready_state()
        state['catalog']['products'][0].update(storage_target=0, listing_target=3)
        self.assertFalse(self.steps(state)['prices']['done'])
        state['catalog']['products'][0]['storage_target'] = 1
        state['catalog']['recipes'][0]['products'] = ['deleted-product']
        self.assertFalse(self.steps(state)['recipes']['done'])
        self.assertFalse(self.steps(state)['prices']['done'])

    def test_optional_sales_can_be_skipped_without_losing_other_setup(self):
        state = ready_state()
        state['workflow_config'].update(sell=True, reprice=True)
        select(state, 'merchant')
        expected = copy.deepcopy(state['grid'])
        skip_optional(state)
        self.assertFalse(state['workflow_config']['sell'])
        self.assertFalse(state['workflow_config']['reprice'])
        self.assertEqual(state['grid'], expected)
        self.assertTrue(self.steps(state)['finish']['done'])
        select(state, 'grid')
        with self.assertRaisesRegex(ValueError, 'Only selling'):
            skip_optional(state)

    def test_completion_is_saved_and_does_not_reappear(self):
        state = ready_state()
        self.assertTrue(self.steps(state)['finish']['done'])
        finish(state)
        saved = json.loads(json.dumps(state))
        self.assertTrue(ensure_progress(saved)['completed'])
        self.assertFalse(should_show(saved))
        reopened = reopen(saved)
        self.assertFalse(reopened['dismissed']); self.assertTrue(reopened['completed'])
        self.assertFalse(should_show(saved))


if __name__ == '__main__':
    unittest.main()
