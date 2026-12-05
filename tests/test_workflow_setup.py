import copy
import json
import unittest
from pathlib import Path

from craftingexile.workflow_setup import setup_steps, progress, flow_counts

# A real calibrated journal kept only in the local build folder; never committed.
SEED = Path(__file__).resolve().parents[1] / 'build/workflow-seed/workflow-data/inventory.json'
NEEDS_SEED = unittest.skipUnless(SEED.exists(), 'local workflow seed journal not present')


def blank():
    return {'schema': 1, 'grid': {'first': [0, 0], 'last': [0, 0]}, 'snapshots': {},
            'catalog': {'version': 1, 'products': [], 'recipes': [], 'excluded_outcomes': []}}


class SetupChecklistTests(unittest.TestCase):
    def test_a_new_install_starts_at_step_one_with_nothing_done(self):
        steps = setup_steps(blank())
        done, total, following = progress(steps)
        self.assertEqual((done, total), (0, 11))
        self.assertEqual(following['key'], 'grid')
        self.assertEqual([s['number'] for s in steps], list(range(1, 12)))

    def test_steps_follow_setup_order_and_name_real_places(self):
        keys = [s['key'] for s in setup_steps(blank())]
        self.assertEqual(keys, ['grid', 'empty', 'cell', 'currency', 'products', 'recipes',
                                'tabs', 'check', 'merchant', 'prices', 'account'])
        targets = {s['target'] for s in setup_steps(blank())}
        self.assertIn(('workspace', 1), targets)
        self.assertIn(('workflow', 'Products'), targets)

    def test_selling_off_marks_merchant_and_account_not_needed(self):
        state = blank(); setup_steps(state)
        state['workflow_config']['sell'] = False
        steps = {s['key']: s for s in setup_steps(state)}
        self.assertTrue(steps['merchant']['done']); self.assertTrue(steps['account']['done'])
        self.assertIn('selling is off', steps['account']['detail'])

    def test_saved_reference_without_check_scan_explains_the_last_part(self):
        state = blank(); state['empty_reference'] = {'accepted': True, 'verified': False}
        step = next(s for s in setup_steps(state) if s['key'] == 'empty')
        self.assertFalse(step['done']); self.assertIn('Check empty cells', step['detail'])

    def test_tabs_captured_for_another_window_size_ask_for_a_new_capture(self):
        state = blank(); state['grid'] = {'first': [10, 10], 'last': [500, 500]}
        state['empty_reference'] = {'accepted': True, 'verified': True, 'window_rect': [0, 0, 1920, 1080]}
        ref = dict(accepted=True, grid=state['grid'], window_rect=[0, 0, 1280, 720])
        state['refill_tabs'] = {k: dict(ref) for k in ('3', '4', 'currency')}
        step = next(s for s in setup_steps(state) if s['key'] == 'tabs')
        self.assertFalse(step['done']); self.assertIn('different window size', step['detail'])

    def test_currency_positions_from_the_positions_page_count(self):
        step = next(s for s in setup_steps(blank(), {'chaos': {'positions': [[1, 2]]}, 'regal': {'positions': []}})
                    if s['key'] == 'currency')
        self.assertTrue(step['done']); self.assertEqual(step['detail'], '1 of 2 currencies placed')

    def assert_read_only(self, state):
        from craftingexile.workflow import initialize
        initialize(state)  # The window does this at startup; only defaults are added.
        before = copy.deepcopy(state)
        setup_steps(state); flow_counts(state)
        for key in ('grid', 'empty_reference', 'catalog', 'refill_tabs', 'merchant', 'transfer_setup', 'workflow'):
            self.assertEqual(state.get(key), before.get(key))

    def test_reading_the_checklist_never_changes_a_test_setup(self):
        from test_workflow import state
        self.assert_read_only(state())

    @NEEDS_SEED
    def test_reading_the_checklist_never_changes_setup_or_journal(self):
        self.assert_read_only(json.loads(SEED.read_text(encoding='utf-8')))

    @NEEDS_SEED
    def test_a_calibrated_setup_shows_screen_and_craft_steps_done(self):
        steps = {s['key']: s for s in setup_steps(json.loads(SEED.read_text(encoding='utf-8')))}
        for key in ('grid', 'empty', 'cell', 'currency', 'products', 'recipes', 'tabs', 'check', 'merchant'):
            self.assertTrue(steps[key]['done'], key)

    def test_flow_counts_mark_where_the_current_job_is(self):
        state = blank(); setup_steps(state)
        state['snapshots'] = {'3': {'records': [{'raw': 'x'}, {'raw': ''}]}, '4': {'records': [{'raw': 'y'}]}}
        state['workflow']['job'] = {'kind': 'reprice'}
        state['workflow']['listings'] = [{'status': 'listed'}, {'status': 'sold'}]
        self.assertEqual(flow_counts(state), dict(bases=1, stored=1, listed=1, active='shop'))


if __name__ == '__main__':
    unittest.main()
