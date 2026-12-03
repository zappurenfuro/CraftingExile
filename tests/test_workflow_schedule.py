import copy
import threading
import unittest
from unittest.mock import Mock, patch

from test_workflow import state, snapshot
from craftingexile.workflow import record_listing, startup
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_schedule import deadline, due_listings, next_wake, listing_view, countdown


class ListingScheduleTests(unittest.TestCase):
    def setup_engine(self):
        s=state(); s['workflow']['job']=None
        row=record_listing(s,s['merchant_listing'],0)
        s['workflow_config']['policies'][row['product_id']].update(enabled=True,minimum='1',currency=row['price']['currency'])
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock(),clock=lambda:1000)
        e.quote=Mock(return_value={'amount':'999'})
        return s,row,e

    def test_paused_clock_expires_and_survives_startup(self):
        s,row,e=self.setup_engine()
        view=listing_view(s)[0]
        self.assertEqual(countdown(view,840,False),'01:00')
        self.assertEqual(countdown(view,900,False),'Due on resume')
        startup(s)
        self.assertEqual(deadline(row),900)
        self.assertEqual(due_listings(s,1000),[row])

    def test_independent_deadlines_and_earliest_wake(self):
        s,row,e=self.setup_engine()
        other=copy.deepcopy(row); other.update(id='other',changed=300,price_checked=300)
        s['workflow']['listings'].append(other)
        self.assertEqual(due_listings(s,1000),[row])
        e.check_prices()
        self.assertEqual(deadline(row),1900)
        self.assertEqual(deadline(other),1200)
        self.assertEqual(next_wake(s,1000),1200)
        e.quote.assert_called_once()

    def test_no_price_change_completes_check_without_game_edit(self):
        s,row,e=self.setup_engine(); old=copy.deepcopy(row['price'])
        e.check_prices(); e.check_prices()
        self.assertEqual(row['price'],old)
        self.assertEqual(row['changed'],0)
        self.assertEqual(row['price_checked'],1000)
        self.assertIn('Kept price',row['check_result'])
        e.live.reprice.assert_not_called(); e.quote.assert_called_once()

    def test_failed_check_keeps_original_deadline(self):
        s,row,e=self.setup_engine(); e.quote.side_effect=RuntimeError('No results')
        with self.assertRaisesRegex(RuntimeError,'No results'):e.check_prices()
        self.assertEqual(deadline(row),900)
        self.assertEqual(row['check_state'],'failed')
        self.assertIn('No results',row['check_result'])

    def test_verified_price_edit_starts_new_interval(self):
        s,row,e=self.setup_engine(); e.quote.return_value={'amount':row['price']['amount']}
        e.live.reprice.side_effect=lambda session,persist:session.update(phase='complete')
        e.check_prices()
        e.live.reprice.assert_called_once()
        self.assertIsNone(s['workflow']['job'])
        self.assertEqual(deadline(row),1900)
        self.assertIn('Updated',row['check_result'])

    def test_restart_and_reobserve_do_not_reset_deadline(self):
        s,row,e=self.setup_engine(); s['workflow_config']['sell']=False
        e.prepare_restart(); record_listing(s,s['merchant_listing'],600)
        self.assertEqual(deadline(row),900)

    def test_disabled_and_sold_entries_do_not_wake_worker(self):
        s,row,e=self.setup_engine(); row['status']='sold'
        self.assertEqual(due_listings(s,1000),[])
        self.assertEqual(listing_view(s),[])
        row['status']='listed';s['workflow_config']['reprice']=False
        self.assertEqual(next_wake(s,1000),1900)
        self.assertEqual(countdown(listing_view(s)[0],1000,True),'Checks off')

    def empty_cycle(self,issues=None):
        s,row,e=self.setup_engine()
        e.scan=Mock(return_value=snapshot())
        plan={'stock':[{'shortfall':1}],'unassigned':[], 'jobs':[{'status':'Needs attention', 'issues':issues or ['No eligible observed base for these products']}]}
        return s,row,e,plan

    def test_empty_bases_continue_monitoring_and_notify_once(self):
        s,row,e,plan=self.empty_cycle()
        with patch('craftingexile.workflow_engine.reconcile'),patch('craftingexile.workflow_engine.listing_candidates',return_value=[]),patch('craftingexile.workflow_engine.make_plan',return_value=plan):
            self.assertFalse(e.cycle());self.assertFalse(e.cycle())
        self.assertEqual(row['price_checked'],1000)
        self.assertEqual(s['workflow']['status'],'running')
        self.assertEqual(sum('No eligible bases in Bases' in x['message'] for x in s['workflow']['events']),1)
        e.live.craft.assert_not_called();e.live.transfer.assert_not_called()

    def test_empty_bases_do_not_hide_invalid_storage_calibration(self):
        s,row,e,plan=self.empty_cycle(['No eligible observed base for these products','Grid does not match'])
        with patch('craftingexile.workflow_engine.reconcile'),patch('craftingexile.workflow_engine.listing_candidates',return_value=[]),patch('craftingexile.workflow_engine.make_plan',return_value=plan):
            with self.assertRaisesRegex(RuntimeError,'Grid does not match'):e.cycle()

    def test_due_price_checked_before_storage_navigation(self):
        s,row,e,plan=self.empty_cycle(); calls=[]
        e.quote.side_effect=lambda *a:calls.append('price') or {'amount':'999'}
        e.live.stash.side_effect=lambda:calls.append('stash')
        with patch('craftingexile.workflow_engine.reconcile'),patch('craftingexile.workflow_engine.listing_candidates',return_value=[]),patch('craftingexile.workflow_engine.make_plan',return_value=plan): e.cycle()
        self.assertLess(calls.index('price'),calls.index('stash'))

    def test_worker_waits_for_earliest_listing_not_full_interval(self):
        s,row,e=self.setup_engine()
        s['workflow_config']['account']='tester'
        for policy in s['workflow_config']['policies'].values(): policy['minimum']='1'
        row.update(price_checked=400,changed=400)
        e.cycle=Mock(return_value=False)
        e.stop=Mock();e.stop.is_set.return_value=False;e.stop.wait.return_value=True
        with patch('craftingexile.workflow_engine.validate_refill'):e.run()
        e.stop.wait.assert_called_once_with(300)
        self.assertEqual(s['workflow']['next_cycle'],1300)
