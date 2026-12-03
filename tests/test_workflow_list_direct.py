"""1.0.29: steps that only cost time are skipped; every safety check stays."""
import threading
import unittest
from unittest.mock import Mock, patch

from test_workflow import state, snapshot
from test_inventory import cluster
from craftingexile.workflow import direct_listing_cell
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_market import NoCompetingOffers, RateLimited

RAW = cluster(["Life from Death", "Blessed Rebirth"])


def finished_craft():
    s = state()
    s['merchant_listing'] = {}
    s['workflow'].update(job={'kind': 'craft'}, crafts=4)
    s['workflow_config']['policies']['life']['minimum'] = '10'
    s['merchant']['snapshot'] = snapshot()
    s['transfer_session'] = dict(phase='product_ready', raw=RAW, fingerprint='f', assignment={'id': 'recipe-1'},
                                 destination=dict(tab='4', row=2, column=3, x=0, y=0), events=[])
    live = Mock()
    e = WorkflowEngine(s, threading.Event(), Mock(), live, Mock(), clock=lambda: 5000)
    e.quote = Mock(return_value={'amount': '120', 'currency': 'chaos'})
    return s, e, live


class ListFromInventoryTests(unittest.TestCase):
    def test_finished_craft_is_handed_to_a_listing_without_storing(self):
        s, e, live = finished_craft()
        self.assertTrue(e._list_from_inventory(s['workflow']['job'], s['transfer_session']))
        listing = s['merchant_listing']
        self.assertEqual(s['workflow']['job'], {'kind': 'list'})
        self.assertEqual(listing['phase'], 'staged')
        self.assertEqual(listing['product_id'], 'life')
        # The craft's reserved storage cell is the return path, not a guess.
        self.assertEqual((listing['source']['tab'], listing['source']['row'], listing['source']['column']), ('4', 2, 3))
        self.assertEqual(listing['destination']['tab'], '5')
        self.assertEqual(listing['price']['currency'], 'chaos')
        # Counted exactly once, and the craft no longer owns the item.
        self.assertEqual(s['workflow']['crafts'], 5)
        self.assertEqual(s['transfer_session']['phase'], 'complete')
        self.assertEqual(s['workflow']['refill_served'], {'recipe-1': s['workflow']['refill_turn']})
        live.transfer.assert_not_called(); live.listing_transfer.assert_not_called()

    def test_met_listing_target_stores_as_before(self):
        s, e, live = finished_craft()
        s['catalog']['products'][0]['listing_target'] = 1
        s['merchant']['snapshot'] = snapshot(RAW)  # one already listed
        self.assertFalse(e._list_from_inventory(s['workflow']['job'], s['transfer_session']))
        self.assertEqual(s['transfer_session']['phase'], 'product_ready')
        self.assertEqual(s['workflow']['crafts'], 4)
        e.quote.assert_not_called()

    def test_price_problems_store_as_before(self):
        for error in (NoCompetingOffers('none'), RateLimited('slow', retry_after=60)):
            s, e, live = finished_craft()
            e.quote.side_effect = error
            self.assertFalse(e._list_from_inventory(s['workflow']['job'], s['transfer_session']))
            self.assertEqual(s['workflow']['job'], {'kind': 'craft'})
            self.assertEqual(s['transfer_session']['phase'], 'product_ready')
            self.assertEqual(s['workflow']['crafts'], 4)

    def test_selling_off_or_counted_craft_is_not_listed_directly(self):
        s, e, live = finished_craft(); s['workflow_config']['sell'] = False
        self.assertFalse(e._list_from_inventory(s['workflow']['job'], s['transfer_session']))
        s, e, live = finished_craft(); s['workflow']['job']['counted'] = True
        self.assertFalse(e._list_from_inventory(s['workflow']['job'], s['transfer_session']))

    def test_no_free_merchant_cell_or_incomplete_scan_means_no_cell(self):
        s, e, live = finished_craft()
        product = s['catalog']['products'][0]
        self.assertEqual(direct_listing_cell(s, product), (1, 1))
        s['workflow']['listings'] = [dict(id='x', product_id='crit', cell=[1, 1], status='listed')]
        self.assertEqual(direct_listing_cell(s, product), (1, 2))  # a known listing's cell is never reused
        s['merchant']['snapshot']['state'] = 'Needs rescan after listing transfer'  # 1.0.30: set by every listing
        self.assertEqual(direct_listing_cell(s, product), (1, 2))
        s['merchant']['snapshot'] = dict(state='Scanning', records=[])
        self.assertIsNone(direct_listing_cell(s, product))

    def test_run_job_lists_instead_of_storing(self):
        s, e, live = finished_craft()
        e._run_job()
        self.assertEqual(s['workflow']['job'], {'kind': 'list'})
        live.select.assert_not_called()  # no trip to tab 4


class MerchantScanReuseTests(unittest.TestCase):
    def test_listing_scan_counts_as_the_sales_check(self):
        s, e, live = finished_craft()
        s['workflow']['listings'] = [dict(id='old', product_id='life', name='x', fingerprint='gone', cell=[3, 3],
                                          status='listed', price=dict(amount='5', currency='chaos'), listed=1, changed=1)]
        e._adopt_listing_scan(snapshot())
        self.assertEqual(e._merchant_checked, 5000)
        self.assertEqual(s['workflow']['listings'][0]['status'], 'sold')

    def test_unusable_scan_changes_nothing(self):
        s, e, live = finished_craft()
        e._adopt_listing_scan(dict(state='Scanning', records=[]))
        self.assertIsNone(e._merchant_checked)


class BackgroundBetweenCraftsTests(unittest.TestCase):
    def test_only_listings_that_must_change_are_edited_in_the_foreground(self):
        s, e, live = finished_craft()
        e.quotes_bg = Mock()
        e.scan = Mock(return_value=snapshot())
        e._background_round = Mock(return_value={'a': 'kept', 'b': 'pending', 'c': 'game'})
        e.check_prices = Mock()
        e.monitor_prices(background=True, scan=False)
        e.check_prices.assert_called_once_with(only={'c'})
        e.scan.assert_not_called()

    def test_nothing_needs_the_game_means_no_foreground_check(self):
        s, e, live = finished_craft()
        e.quotes_bg = Mock()
        e._background_round = Mock(return_value={'a': 'pending'})
        e.check_prices = Mock()
        e.monitor_prices(background=True, scan=False)
        e.check_prices.assert_not_called()

    def test_without_the_service_prices_are_checked_as_before(self):
        s, e, live = finished_craft()
        e.check_prices = Mock()
        e.monitor_prices(background=True, scan=False)
        e.check_prices.assert_called_once_with()



class ListBeforeCraftTests(unittest.TestCase):
    """1.0.34: products waiting in storage interrupt a running craft."""
    def engine(self):
        s = state()
        s['merchant_listing'] = {}
        s['merchant']['snapshot'] = snapshot()
        s['workflow_config']['policies']['life']['minimum'] = '10'
        now = [5000]
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Mock(), clock=lambda: now[0])
        return s, e, now

    def test_waiting_product_makes_the_craft_yield(self):
        s, e, now = self.engine()
        self.assertTrue(e.price_gate())
        self.assertEqual(e._yield_reason, 'listing')

    def test_no_yield_while_prices_wait_or_selling_is_off(self):
        s, e, now = self.engine()
        e._price_backoff_until = 5600
        self.assertFalse(e.listing_waiting())
        s, e, now = self.engine(); s['workflow_config']['sell'] = False
        self.assertFalse(e.listing_waiting())
        s, e, now = self.engine(); e._listing_deferred['life'] = 6000
        self.assertFalse(e.listing_waiting())

    def test_check_runs_at_most_once_a_minute(self):
        s, e, now = self.engine()
        with patch('craftingexile.workflow_engine.listing_candidates', return_value=[]) as candidates:
            e.listing_waiting(); e.listing_waiting(); now[0] += 59; e.listing_waiting()
            self.assertEqual(candidates.call_count, 1)
            now[0] += 1; e.listing_waiting()
            self.assertEqual(candidates.call_count, 2)

    def test_parked_craft_lists_first_then_resumes(self):
        s, e, now = self.engine()
        job = {'kind': 'craft'}
        s['workflow'].update(job=None, suspended_craft=job)
        s['transfer_session'] = dict(phase='parked')
        e.monitor_prices = Mock()
        e.scan = Mock(return_value=s['snapshots']['4'])
        e.quote = Mock(return_value={'amount': '120', 'currency': 'chaos'})
        e.run_job = Mock()
        e.resume_suspended()
        self.assertEqual(s['workflow']['job'], {'kind': 'list'})
        self.assertEqual(s['merchant_listing']['product_id'], 'life')
        self.assertEqual(s['workflow']['suspended_craft'], job)  # the craft stays parked meanwhile
        e.run_job.assert_called_once()
        # Nothing left to list (here: the product is deferred): the craft resumes.
        s['workflow']['job'] = None; e._listing_deferred['life'] = 9999
        e.resume_suspended()
        self.assertEqual(s['workflow']['job'], job)
        self.assertNotIn('suspended_craft', s['workflow'])

    def test_price_failure_while_parked_resumes_the_craft(self):
        s, e, now = self.engine()
        job = {'kind': 'craft'}
        s['workflow'].update(job=None, suspended_craft=job); s['transfer_session'] = dict(phase='parked')
        e.monitor_prices = Mock(); e.scan = Mock(return_value=s['snapshots']['4']); e.run_job = Mock()
        e.quote = Mock(side_effect=RateLimited('slow', retry_after=120))
        e.resume_suspended()
        self.assertEqual(s['workflow']['job'], job)
        self.assertEqual(e._price_backoff_until, 5120)
        e.run_job.assert_not_called()

if __name__ == '__main__':
    unittest.main()
