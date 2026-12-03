"""A first-craft trial stops after placement, including the merchant handoff."""
import threading
import unittest
from unittest.mock import Mock, patch

from test_workflow import state
from craftingexile.workflow_engine import WorkflowEngine


class ClusterTrialTests(unittest.TestCase):
    def engine(self):
        value = state()
        value['workflow_config'].update(sell=False, refill=True)
        value['workflow'].update(crafts=1, job=None)
        value['transfer_session'] = {'phase': 'complete'}
        value['cluster_setup'] = {'first_run': {'active': True, 'crafts_before': 0}}
        engine = WorkflowEngine(value, threading.Event(), Mock(), Mock(), Mock())
        return value, engine

    def test_completed_trial_stops_before_further_scans_or_clicks(self):
        value, engine = self.engine()
        engine.cycle = Mock(side_effect=AssertionError('A completed trial must stop'))
        with patch('craftingexile.workflow_engine.validate_refill') as validate:
            engine.run()
        validate.assert_not_called()
        engine.cycle.assert_not_called()
        self.assertFalse(value['cluster_setup']['first_run']['active'])
        self.assertTrue(value['cluster_setup']['first_run']['finished'])
        self.assertIn('First craft finished', value['workflow']['reason'])

    def test_merchant_handoff_finishes_listing_before_stopping(self):
        value, engine = self.engine()
        value['workflow']['job'] = {'kind': 'list'}
        value['merchant_listing'] = {'phase': 'staged'}
        def place():
            value['merchant_listing']['phase'] = 'complete'
            value['workflow']['job'] = None
        engine.run_job = Mock(side_effect=place)
        engine.run()
        engine.run_job.assert_called_once()
        self.assertTrue(value['cluster_setup']['first_run'].get('finished'))

    def test_interrupted_craft_does_not_report_success(self):
        value, engine = self.engine()
        value['workflow']['job'] = {'kind': 'craft'}
        value['transfer_session']['phase'] = 'craft_stopped'
        engine.run_job = Mock(side_effect=RuntimeError('Currency limit reached'))
        engine._retryable = Mock(return_value=False)
        engine.run()
        self.assertNotIn('finished', value['cluster_setup']['first_run'])
        self.assertEqual(value['workflow']['reason'], 'Currency limit reached')

    def test_previous_session_craft_does_not_finish_new_trial(self):
        value, engine = self.engine()
        value['cluster_setup']['first_run']['crafts_before'] = 1
        engine.cycle = Mock(side_effect=RuntimeError('No new craft'))
        engine._retryable = Mock(return_value=False)
        with patch('craftingexile.workflow_engine.validate_refill'):
            engine.run()
        self.assertNotIn('finished', value['cluster_setup']['first_run'])


if __name__ == '__main__': unittest.main()
