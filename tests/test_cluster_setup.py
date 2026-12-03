"""First-use progress must follow actual configuration and delivered results."""
import copy
import json
import unittest

from craftingexile import cluster_setup_model as setup
from craftingexile.cluster_products import ensure_example, product_options, apply_selection
from craftingexile.onboarding import new_inventory, required_currencies
from craftingexile.storage import default_state


def selected_example():
    state = new_inventory(); main = default_state()
    example = ensure_example(main, state)
    options = product_options(example)
    apply_selection(state, example['id'], [options[0]['id']], storage_target=1)
    return state, main


class ClusterSetupTests(unittest.TestCase):
    def test_fresh_setup_has_no_fake_capture_or_recipe_success(self):
        state = new_inventory()
        for stage in setup.STAGES[:-1]:
            self.assertTrue(setup.stage_issues(state, stage), stage)
        self.assertTrue(setup.should_show(state))
        for stage in setup.STAGES: setup.select(state, stage)
        self.assertTrue(setup.ready_issues(state))
        self.assertFalse(setup.acknowledge_result(state))
        self.assertNotIn('empty_reference', state)

    def test_back_close_and_reopen_keep_incomplete_drafts(self):
        state, main = selected_example()
        progress = setup.progress(state)
        progress['draft'] = dict(account='name#', recipe_id='example',
            recipes={'example': {'filters': {'ilvl_max': 80}, 'products': {'one': {'selected': True}}}})
        setup.select(state, 'currency')
        progress['dismissed'] = True
        restored = json.loads(json.dumps(state))
        self.assertFalse(setup.should_show(restored))
        setup.reopen(restored)
        self.assertEqual(setup.progress(restored)['stage'], 'currency')
        self.assertEqual(setup.progress(restored)['draft'], progress['draft'])
        self.assertEqual(restored['catalog'], state['catalog'])

    def test_optional_sales_require_account_league_and_connection(self):
        state = new_inventory()
        state['workflow_config']['viewport'] = dict(origin=[0, 0], size=[1920, 1080], bounds=[0, 0, 1920, 1080])
        self.assertFalse(setup.stage_issues(state, 'game'))
        state['workflow_config']['sell'] = True
        issues = setup.stage_issues(state, 'game')
        self.assertEqual(len(issues), 4)
        state['workflow_config'].update(account='Exile#1234', league='Example league')
        setup.progress(state)['draft']['nearby'] = True
        setup.progress(state)['awakened'] = {'connected': True}
        self.assertFalse(setup.stage_issues(state, 'game'))
        state['workflow_config']['sell'] = False
        state['workflow_config'].update(account='', league='')
        self.assertFalse(setup.stage_issues(state, 'game'))

    def test_currency_stage_requires_each_selected_recipe_currency(self):
        state, main = selected_example()
        for key in required_currencies(state): main['currencies'][key]['positions'] = [[50, 50]]
        self.assertFalse(setup.stage_issues(state, 'currency', main['currencies']))
        main['currencies']['regal']['positions'] = []
        self.assertEqual(setup.stage_issues(state, 'currency', main['currencies']), ['Locate Regal Orb'])
        main['currencies']['regal']['positions'] = [['50', 50]]
        self.assertEqual(setup.stage_issues(state, 'currency', main['currencies']), ['Locate Regal Orb'])

    def test_window_change_invalidates_screen_contract(self):
        state = new_inventory()
        state['workflow_config']['viewport'] = dict(origin=[0, 0], size=[1920, 1080], bounds=[0, 0, 1920, 1080])
        state['empty_reference'] = dict(window_rect=[10, 10, 1930, 1090])
        self.assertIn('differs', setup.stage_issues(state, 'game')[0])

    def completed_trial(self):
        state, _ = selected_example()
        state['workflow']['session_id'] = 'real-session'
        setup.begin_trial(state)
        state['workflow']['crafts'] = 1
        setup.progress(state)['first_run']['finished'] = '2026-12-03T00:00:00Z'
        state['transfer_session'] = dict(phase='complete', raw='actual item text',
            craft={'result': {'status': 'success'}, 'product': {'name': 'Life jewel'}})
        return state

    def test_start_pause_limit_or_staged_product_cannot_complete_setup(self):
        state, _ = selected_example()
        setup.begin_trial(state)
        state['workflow']['reason'] = 'Currency limit reached'
        self.assertIsNone(setup.trial_result(state))
        state = self.completed_trial()
        for phase in ('product_ready', 'placement_pending', 'craft_stopped'):
            state['transfer_session']['phase'] = phase
            self.assertIsNone(setup.trial_result(state))
        state['transfer_session']['phase'] = 'complete'
        state['transfer_session']['craft']['result']['status'] = 'stopped'
        self.assertIsNone(setup.trial_result(state))

    def test_completed_transfer_finishes_and_stays_quiet_until_help_reopens(self):
        state = self.completed_trial()
        self.assertEqual(setup.trial_result(state)['destination'], 'Results stash')
        self.assertTrue(setup.acknowledge_result(state))
        self.assertFalse(setup.should_show(state))
        setup.reopen(state)
        self.assertTrue(setup.progress(state)['completed'])
        self.assertFalse(setup.should_show(state))

    def test_direct_listing_handoff_waits_for_delivery(self):
        state = self.completed_trial()
        state['workflow']['job'] = {'kind': 'list'}
        state['merchant_listing'] = dict(phase='staged', raw='actual item text')
        self.assertIsNone(setup.trial_result(state))
        state['workflow']['job'] = None
        state['merchant_listing']['phase'] = 'complete'
        self.assertEqual(setup.trial_result(state)['destination'], 'Merchant')
        state['workflow']['suspended_craft'] = {'kind': 'craft'}
        self.assertIsNone(setup.trial_result(state))


if __name__ == '__main__': unittest.main()
