"""1.0.25: errors that have a safe fallback no longer pause the workflow."""
import copy
import threading
import unittest
from unittest.mock import Mock, patch

from test_workflow import state
from test_inventory_listing import state_for_listing, World
from craftingexile.merchant_listing import transfer_one, new_listing
from craftingexile.workflow import record_listing, listing_candidates, initialize
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_vision import ObservationError
from craftingexile.windows import BackendError, CraftCancelled


def merchant_records(occupied=()):
    return [dict(row=r, column=c, status='Read' if (r, c) in occupied else 'Empty',
                 raw='x' if (r, c) in occupied else '', item=None)
            for r in range(1, 13) for c in range(1, 13)]


class ListingDestinationTests(unittest.TestCase):
    def test_candidates_skip_cells_of_known_listings_and_count_them(self):
        s = state(); s['workflow']['job'] = None
        row = record_listing(s, s['merchant_listing'], 0)  # listed in its own cell
        s['merchant']['snapshot'] = dict(state='Scan finished', records=merchant_records())  # stale: shows it empty
        product = next(p for p in s['catalog']['products'] if p['id'] == row['product_id'])
        product['listing_target'] = 5
        for candidate in listing_candidates(s):
            self.assertNotEqual((candidate['destination']['row'], candidate['destination']['column']), tuple(row['cell']))
        product['listing_target'] = 1  # one listed already meets the target, even if the scan missed it
        self.assertFalse([c for c in listing_candidates(s) if c['product']['id'] == product['id']])

    def test_taken_merchant_cell_is_replaced_by_a_free_one(self):
        s = state(); s['workflow']['job'] = None
        listed = record_listing(s, s['merchant_listing'], 0)
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Mock())
        session = copy.deepcopy(s['merchant_listing'])
        session['destination'].update(row=listed['cell'][0], column=listed['cell'][1])
        e._ensure_free_destination(session, dict(records=merchant_records({(1, 1)})))
        new = (session['destination']['row'], session['destination']['column'])
        self.assertNotIn(new, {(1, 1), tuple(listed['cell'])})
        self.assertIn('listing in', s['workflow']['events'][-1]['message'])

    def test_product_returns_to_storage_with_a_verified_return_leg(self):
        s = state_for_listing(); world = World(s)
        transfer_one(s, 'stage', world, world, world.save)
        transfer_one(s, 'return', world, world, world.save)
        self.assertEqual(s['merchant_listing']['phase'], 'returned')
        self.assertEqual(world.items, {tuple(s['merchant_listing']['source']['point']): world.raw})
        self.assertIsNone(world.held)
        s['snapshots']['4']['state'] = 'Scan finished'  # the next cycle rescans storage
        new_listing(s, 1, 1, '2.5', 'divine')  # a returned session does not block the next listing


class StashCellTests(unittest.TestCase):
    def engine(self, phase, key, tab):
        s = state(); s['workflow']['job'] = {'kind': 'craft'}
        s['transfer_session'] = dict(phase=phase, source=dict(tab='3', row=1, column=1, x=10, y=10),
                                     destination=dict(tab='4', row=1, column=1, x=10, y=10))
        s['snapshots'][tab] = dict(records=[dict(row=1, column=1, x=10, y=10, status='Empty', visual={'empty_candidate': True}),
                                            dict(row=1, column=2, x=20, y=10, status='Read'),
                                            dict(row=1, column=3, x=30, y=10, status='Empty', visual={'empty_candidate': True})])
        live = Mock()
        return s, live, WorkflowEngine(s, threading.Event(), Mock(), live, Mock())

    def test_taken_park_cell_uses_another_verified_cell(self):
        s, live, e = self.engine('price_pause', 'source', '3')
        def transfer(leg, persist):
            if s['transfer_session']['source']['column'] == 1:
                raise BackendError('The destination contains an item (Jewel). No placement was attempted')
            s['transfer_session']['phase'] = 'parked'
        live.transfer.side_effect = transfer
        e._transfer_to_free_cell('park', '3', 'source', 'price_pause')
        self.assertEqual(s['transfer_session']['source']['column'], 3)
        self.assertEqual(s['transfer_session']['phase'], 'parked')

    def stale(self, taken, columns=12, source=3):
        """Tab 3 scanned with row 1 empty; ``taken`` cells were filled by hand since."""
        s = state(); s['workflow']['job'] = {'kind': 'craft'}
        s['transfer_session'] = dict(phase='price_pause', source=dict(tab='3', row=1, column=source, x=source * 10, y=10),
                                     destination=dict(tab='4', row=1, column=1, x=10, y=10))
        s['snapshots']['3'] = dict(records=[dict(row=1, column=c, x=c * 10, y=10, status='Empty',
                                                 visual={'empty_candidate': True}) for c in range(1, columns + 1)])
        live = Mock(); tried = []
        def transfer(leg, persist):
            column = s['transfer_session']['source']['column']; tried.append(column)
            if column in taken:
                raise BackendError('The destination contains an item (Spirit Desire). No placement was attempted')
            s['transfer_session']['phase'] = 'parked'
        live.transfer.side_effect = transfer
        return s, live, WorkflowEngine(s, threading.Event(), Mock(), live, Mock()), tried

    def test_bases_added_top_left_since_the_scan_do_not_stop_the_park(self):
        # 2 Dec: bases added by hand filled R1 C1-C3 (C3 was the craft's own cell); 1.0.35 tried C3, C1, C2 and paused.
        s, live, e, tried = self.stale(taken={1, 2, 3})
        e._transfer_to_free_cell('park', '3', 'source', 'price_pause')
        self.assertEqual(tried, [3, 12])  # Far end first, away from where Ctrl+click fills.
        self.assertEqual(s['transfer_session']['phase'], 'parked')
        self.assertEqual(s['transfer_session']['source']['column'], 12)
        records = {r['column']: r for r in s['snapshots']['3']['records']}
        self.assertFalse(records[3]['visual']['empty_candidate']); self.assertIn('Spirit Desire', records[3]['taken'])
        live.scan_cache.invalidate.assert_called_once_with('3', 1, 3)

    def test_more_than_three_taken_cells_are_skipped(self):
        s, live, e, tried = self.stale(taken={3, 12, 11, 10, 9, 8})
        e._transfer_to_free_cell('park', '3', 'source', 'price_pause')
        self.assertEqual(tried, [3, 12, 11, 10, 9, 8, 7])
        self.assertEqual(s['transfer_session']['phase'], 'parked')
        marked = sorted(r['column'] for r in s['snapshots']['3']['records'] if not r['visual']['empty_candidate'])
        self.assertEqual(marked, [3, 8, 9, 10, 11, 12])

    def test_taken_marks_last_into_the_next_resume(self):
        s, live, e, tried = self.stale(taken=set(range(1, 13)) - {1}, columns=12)
        with self.assertRaises(BackendError):
            e._transfer_to_free_cell('park', '3', 'source', 'price_pause')
        self.assertEqual(len(tried), WorkflowEngine.FREE_CELL_TRIES)
        self.assertEqual(s['transfer_session']['phase'], 'price_pause')  # Nothing moved; the item stays in inventory.
        first = list(tried); tried.clear()
        e._transfer_to_free_cell('park', '3', 'source', 'price_pause')  # Next Resume.
        self.assertTrue(set(tried[1:]).isdisjoint(first))  # Known-taken cells are not tried again.
        self.assertEqual(s['transfer_session']['source']['column'], 1)
        self.assertEqual(s['transfer_session']['phase'], 'parked')

    def test_storage_planner_skips_cells_found_taken(self):
        s, live, e, tried = self.stale(taken={3})
        e._transfer_to_free_cell('park', '3', 'source', 'price_pause')
        candidates = [r for r in s['snapshots']['3']['records']
                      if r['status'] == 'Empty' and r.get('visual', {}).get('empty_candidate')]
        self.assertNotIn(3, [r['column'] for r in candidates])  # The inventory_plan destination filter.
        self.assertTrue(all(r['status'] in ('Read', 'Empty') for r in s['snapshots']['3']['records']))

    def test_after_a_click_nothing_is_rerouted(self):
        s, live, e = self.engine('product_ready', 'destination', '4')
        def transfer(leg, persist):
            s['transfer_session']['phase'] = 'attention'
            raise BackendError('The destination contains an item. No placement was attempted')
        live.transfer.side_effect = transfer
        with self.assertRaises(BackendError):
            e._transfer_to_free_cell(2, '4', 'destination', 'product_ready')
        live.transfer.assert_called_once()


class RetryTests(unittest.TestCase):
    def engine(self):
        s = state(); s['workflow']['job'] = None
        s['workflow_config'].update(account='me')
        for policy in s['workflow_config']['policies'].values(): policy['minimum'] = '1'
        stop = threading.Event()
        e = WorkflowEngine(s, stop, Mock(), Mock(), Mock())
        e.TRANSIENT_RETRY_DELAYS = (0, 0, 0)
        return s, stop, e

    def run_with(self, e, stop, outcomes):
        calls = []
        def cycle():
            calls.append(1)
            outcome = outcomes.pop(0) if outcomes else 'stop'
            if outcome == 'stop': stop.set(); return False
            if isinstance(outcome, BaseException): raise outcome
            return outcome
        e.cycle = cycle
        with patch('craftingexile.workflow_engine.validate_refill'), patch('craftingexile.workflow_engine.settings_issues', return_value=[]):
            e.run()
        return calls

    def test_screen_errors_are_retried_without_pausing(self):
        s, stop, e = self.engine()
        calls = self.run_with(e, stop, [ObservationError('Merchant panel covered'), BackendError('Clipboard busy'), 'stop'])
        self.assertEqual(len(calls), 3)
        self.assertNotEqual(s['workflow']['reason'], 'Clipboard busy')
        self.assertEqual(sum('Trying again' in x['message'] for x in s['workflow']['events']), 2)

    def test_persistent_errors_still_pause_after_three_tries(self):
        s, stop, e = self.engine()
        error = ObservationError('Panel never appears')
        self.run_with(e, stop, [error] * 5)
        self.assertEqual(s['workflow']['status'], 'paused')
        self.assertEqual(s['workflow']['reason'], 'Panel never appears')

    def test_input_and_held_items_pause_immediately(self):
        s, stop, e = self.engine()
        self.run_with(e, stop, [CraftCancelled('Mouse moved')])
        self.assertEqual(s['workflow']['reason'], 'Mouse moved')
        s, stop, e = self.engine()
        s['workflow']['job'] = {'kind': 'craft'}; s['transfer_session'] = dict(phase='placement_pending')
        e.run_job = Mock(side_effect=BackendError('Item may be held'))
        with patch('craftingexile.workflow_engine.validate_refill'), patch('craftingexile.workflow_engine.settings_issues', return_value=[]):
            e.run()
        e.run_job.assert_called_once()
        self.assertEqual(s['workflow']['reason'], 'Item may be held')


class StackRereadTests(unittest.TestCase):
    def test_unreadable_stack_is_read_again_before_giving_up(self):
        from test_windows import FakeWindows
        from craftingexile import windows
        fake = FakeWindows(); logs = []
        backend = windows.WindowsBackend({'hold_shift': True, 'stop_hotkey': 'F8', 'clipboard_timeout': .01},
                                         {'alteration': {'positions': [(10, 20)]}}, (100, 200), threading.Event(), logs.append)
        misses = [3]  # every chord of the first read (one copy plus two quick resends)
        original = fake.copy
        def copy_item():
            if fake.position == (10, 20) and misses[0]:
                misses[0] -= 1; return  # the game ignores the first stack read
            original()
        with patch('craftingexile.windows._api', return_value=fake), \
                patch('craftingexile.windows.foreground_is_game', return_value=True), \
                patch.object(backend, '_clipboard_clear', side_effect=fake.clear), \
                patch.object(backend, '_clipboard_text', side_effect=lambda: fake.clipboard), \
                patch.object(backend, '_wait', side_effect=lambda *a, **k: backend._check()), \
                patch.object(fake, 'copy', side_effect=copy_item):
            backend.apply_currency('alteration')
        self.assertEqual(sum('checking again' in line for line in logs), 1)
        self.assertEqual(sum(1 for e in fake.events if e[0] == 'mouse' and e[1:3] == ('left', True)), 1)


if __name__ == '__main__':
    unittest.main()


class ListingSoldBeforeUpdateTests(unittest.TestCase):
    def setup(self):
        from craftingexile.workflow_vision import ListingGone
        s = state(); s['workflow']['job'] = None
        s['workflow_config'].update(account='me')
        listing = record_listing(s, s['merchant_listing'], 0)
        policy = s['workflow_config']['policies'][listing['product_id']]
        policy.update(enabled=True, minimum='1', currency=listing['price']['currency'])
        live = Mock()
        live.scan_merchant.return_value = dict(state='Scan finished', records=merchant_records())  # the shop no longer has it
        e = WorkflowEngine(s, threading.Event(), Mock(), live, Mock(), clock=lambda: 2000)
        e.quote = Mock(return_value={'amount': '0.5' if listing['price']['currency'] == 'divine' else '1'})
        return s, listing, live, e, ListingGone

    def test_sold_listing_ends_the_update_and_records_the_sale(self):
        s, listing, live, e, ListingGone = self.setup()
        live.reprice.side_effect = ListingGone('The listing is no longer in merchant tab 5 row 1, column 1')
        e.check_prices()
        self.assertEqual(listing['status'], 'sold')
        self.assertEqual(listing['check_result'], 'Sold before its price update')
        self.assertIsNone(s['workflow']['job'])
        self.assertEqual(s['merchant_listing']['phase'], 'sold')
        self.assertEqual(len(s['workflow']['sales']), 1)
        live.price_dialog.assert_not_called()

    def test_recovery_that_finds_it_gone_does_the_same(self):
        s, listing, live, e, ListingGone = self.setup()
        s['workflow']['job'] = {'kind': 'reprice'}
        s['merchant_listing'].update(phase='dialog_pending')
        live.recover.side_effect = ListingGone('The listing to update is neither in merchant tab 5 nor in inventory')
        e.run_job()
        self.assertIsNone(s['workflow']['job'])
        self.assertEqual(listing['status'], 'sold')
        live.reprice.assert_not_called()

    def test_a_new_listing_that_vanishes_still_stops(self):
        s, listing, live, e, ListingGone = self.setup()
        s['workflow']['job'] = {'kind': 'list'}
        s['merchant_listing'].update(phase='dialog_pending')
        live.recover.side_effect = ListingGone('gone')
        with self.assertRaises(ListingGone):
            e.run_job()


class PriceOutageTests(unittest.TestCase):
    """1.0.27: trade lookup and the in-game check both failing delays prices only."""
    def engine(self, overlay_error):
        from craftingexile.workflow_market import MarketUnavailable
        s = state(); s['workflow']['job'] = None
        s['workflow_config'].update(account='me')
        market = Mock(); market.search.side_effect = MarketUnavailable('Trade returned HTTP 405')
        live = Mock(); live.price_point.return_value = (10, 10)
        e = WorkflowEngine(s, threading.Event(), Mock(), live, market, clock=lambda: 5000)
        product = s['catalog']['products'][0]
        patcher = patch('craftingexile.workflow_price_fallback.overlay_quote', side_effect=overlay_error)
        patcher.start(); self.addCleanup(patcher.stop)
        return s, e, product

    def test_overlay_crash_becomes_a_price_deferral(self):
        from craftingexile.workflow_market import PriceCheckDeferred
        s, e, product = self.engine(TypeError("int() argument must be a string, a bytes-like object or a real number, not 'NoneType'"))
        with self.assertRaises(PriceCheckDeferred) as caught:
            e.quote(product, 'raw text')
        self.assertIn('HTTP 405', str(caught.exception))
        e._defer_prices(caught.exception, 5000)
        self.assertEqual(e._price_backoff_until, 5600)
        self.assertFalse(e._prices_due(5100))

    def test_user_input_during_the_overlay_check_still_pauses(self):
        s, e, product = self.engine(CraftCancelled('Price check stopped by user'))
        with self.assertRaises(CraftCancelled):
            e.quote(product, 'raw text')

    def test_unexpected_errors_retry_only_when_no_item_is_in_doubt(self):
        s = state(); s['workflow']['job'] = None
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Mock())
        self.assertTrue(e._retryable(TypeError('x')))
        s['workflow']['job'] = {'kind': 'craft'}; s['transfer_session'] = dict(phase='pickup_pending')
        self.assertFalse(e._retryable(TypeError('x')))
