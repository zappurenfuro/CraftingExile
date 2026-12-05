"""1.4.5-dev: a listing whose price dialog will not open (locked in Merchant,
for example while it is offered in an active trade) defers only that price
edit and retries it every 15 minutes, instead of retrying at once and pausing."""
import copy
import json
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import Mock, patch

from test_workflow import state
from test_workflow_fallbacks import merchant_records
from craftingexile.workflow import record_listing, startup
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_live import LiveWorkflow
from craftingexile.workflow_schedule import (LOCKED_RETRY, countdown, deadline, due_listings, listing_view,
                                             next_wake)
from craftingexile.workflow_vision import ListingLocked, ObservationError
from craftingexile.windows import ClipboardReadTimeout

LOCKED = ListingLocked('The price dialog for X did not open; it is locked in Merchant row 1, column 1')


class Clock:
    def __init__(self, value): self.value = value
    def __call__(self): return self.value


class LockedRepriceScheduleTests(unittest.TestCase):
    def setup_engine(self, start=1000):
        s = state(); s['workflow']['job'] = None
        s['workflow_config'].update(account='me')
        row = record_listing(s, s['merchant_listing'], 0)
        policy = s['workflow_config']['policies'][row['product_id']]
        policy.update(enabled=True, minimum='1', currency=row['price']['currency'])
        clock = Clock(start)
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Mock(), clock=clock)
        e.quote = Mock(return_value={'amount': '1'})  # undercut: a price change needs the game
        return s, row, e, clock

    def test_locked_listing_is_deferred_15_minutes_and_nothing_stops(self):
        s, row, e, clock = self.setup_engine()
        e.live.reprice.side_effect = LOCKED
        e.check_prices()  # does not raise
        self.assertIsNone(s['workflow']['job'])
        self.assertEqual(s['merchant_listing']['phase'], 'deferred')
        retry = row['reprice_retry']
        self.assertEqual((retry['attempts'], retry['failed'], retry['next']), (1, 1000, 1000 + LOCKED_RETRY))
        self.assertEqual(retry['price']['amount'], '1')
        self.assertEqual(row['check_state'], 'deferred')
        self.assertIn('Locked in Merchant', row['check_result'])
        self.assertEqual(deadline(row), 1900)
        self.assertEqual(due_listings(s, 1899), [])
        self.assertEqual(next_wake(s, 1000), 1900)
        e.live.reprice.assert_called_once(); e.live.price_dialog.assert_not_called()
        e.live.recover.assert_not_called()  # no immediate retry loop
        self.assertIn('retrying in 15 min (attempt 1)', s['workflow']['events'][-1]['message'])

    def test_each_further_failure_retries_15_minutes_later(self):
        s, row, e, clock = self.setup_engine()
        e.live.reprice.side_effect = LOCKED
        e.check_prices()
        clock.value = 1900; e.check_prices()
        self.assertEqual(row['reprice_retry']['attempts'], 2)
        self.assertEqual(row['reprice_retry']['since'], 1000)
        self.assertEqual(deadline(row), 2800)
        clock.value = 2000; e.check_prices()  # not due yet: no game input
        self.assertEqual(e.live.reprice.call_count, 2)
        clock.value = 2800; e.check_prices()
        self.assertEqual(row['reprice_retry']['attempts'], 3)
        self.assertEqual(deadline(row), 3700)

    def test_successful_retry_clears_the_deferral(self):
        s, row, e, clock = self.setup_engine()
        e.live.reprice.side_effect = LOCKED
        e.check_prices()
        clock.value = 1900
        e.live.reprice.side_effect = lambda session, persist: session.update(phase='complete')
        e.check_prices()
        self.assertNotIn('reprice_retry', row)
        self.assertEqual(row['check_state'], 'complete')
        self.assertIn('Updated', row['check_result'])
        self.assertEqual(deadline(row), 2800)  # back on the normal 15-minute interval

    def test_kept_price_on_retry_also_clears_the_deferral(self):
        s, row, e, clock = self.setup_engine()
        e.live.reprice.side_effect = LOCKED
        e.check_prices()
        clock.value = 1900; e.quote.return_value = {'amount': '100'}  # the market moved above it
        e.check_prices()
        self.assertNotIn('reprice_retry', row)
        self.assertIn('Kept price', row['check_result'])

    def test_other_due_listings_are_still_updated(self):
        s, row, e, clock = self.setup_engine()
        other = copy.deepcopy(row); other.update(id='other', cell=[1, 2], fingerprint='other-fp')
        s['workflow']['listings'].append(other)
        def reprice(session, persist):
            if session['fingerprint'] == row['fingerprint']: raise LOCKED
            session.update(phase='complete')
        e.live.reprice.side_effect = reprice
        with patch('craftingexile.workflow_engine.record_listing'):
            e.check_prices()
        self.assertIn('reprice_retry', row)
        self.assertNotIn('reprice_retry', other)
        self.assertIn('Updated', other['check_result'])
        self.assertEqual(e.live.reprice.call_count, 2)

    def test_pending_retry_survives_a_restart_and_is_shown(self):
        s, row, e, clock = self.setup_engine()
        e.live.reprice.side_effect = LOCKED
        e.check_prices()
        saved = json.loads(json.dumps(s))  # the journal round trip
        saved['workflow']['status'] = 'running'; startup(saved)
        restored = saved['workflow']['listings'][0]
        self.assertEqual(restored['reprice_retry']['next'], 1900)
        self.assertEqual(deadline(restored), 1900)
        self.assertEqual(due_listings(saved, 1900), [restored])
        view = listing_view(saved)[0]
        self.assertEqual(view['retry']['attempts'], 1)
        self.assertEqual(view['check_state'], 'deferred')
        self.assertEqual(countdown(view, 1000, True), 'Locked 15:00')
        self.assertEqual(countdown(view, 1900, True), 'Locked, retry now')
        self.assertEqual(countdown(view, 1900, False), 'Locked, retry on resume')
        from craftingexile.monitor_feed import project
        feed = json.loads(json.dumps(project(saved)))
        self.assertEqual(feed['listings'][0]['retry']['next'], 1900)
        self.assertIn('Locked in Merchant', feed['listings'][0]['result'])

    def test_resumed_reprice_job_that_finds_the_lock_is_deferred(self):
        # The live 1.4.4 journal pauses with this reprice job open. On resume,
        # recovery finds the listing in place and the lock defers it.
        s, row, e, clock = self.setup_engine()
        s['merchant_listing'].update(phase='dialog_pending', product_name='X',
                                     price=dict(row['price'], amount='1'))
        s['workflow']['job'] = {'kind': 'reprice'}
        def recover(persist, allow_dialog=False):
            s['merchant_listing']['phase'] = 'ready'; return 'Existing listing found; price needs checking'
        e.live.recover.side_effect = recover
        e.live.reprice.side_effect = LOCKED
        e.run_job()
        self.assertIsNone(s['workflow']['job'])
        self.assertEqual(row['reprice_retry']['attempts'], 1)
        e.live.recover.assert_called_once()

    def test_run_loop_keeps_working_after_a_lock(self):
        s, row, e, clock = self.setup_engine()
        s['workflow']['job'] = {'kind': 'reprice'}
        s['merchant_listing'].update(phase='ready', product_name='X')
        e.live.reprice.side_effect = LOCKED
        e.cycle = Mock(side_effect=lambda: e.stop.set() or False)
        with patch('craftingexile.workflow_engine.validate_refill'),                 patch('craftingexile.workflow_engine.settings_issues', return_value=[]):
            e.run()
        e.cycle.assert_called_once()  # the next cycle ran: no pause, no 3/10/30 s retries
        self.assertNotIn('Trying again', ' '.join(x['message'] for x in s['workflow']['events']))
        self.assertIn('reprice_retry', row)

    def test_a_new_listing_is_not_deferred(self):
        s, row, e, clock = self.setup_engine()
        s['workflow']['job'] = {'kind': 'list'}
        with self.assertRaises(ListingLocked):
            e._listing_locked(LOCKED)
        self.assertNotIn('reprice_retry', row)

    def test_unrecorded_listing_is_rescanned_instead(self):
        s, row, e, clock = self.setup_engine()
        s['workflow']['listings'].clear()
        s['workflow']['job'] = {'kind': 'reprice'}; e._merchant_checked = 1000
        e._listing_locked(LOCKED)
        self.assertIsNone(s['workflow']['job'])
        self.assertIsNone(e._merchant_checked)


class LockedDialogDetectionTests(unittest.TestCase):
    def live(self, modal, reads):
        s = state(); session = s['merchant_listing']
        session.update(phase='ready', product_name='X')
        live = LiveWorkflow.__new__(LiveWorkflow); live.state = s; live.viewport = {'origin': [0, 0]}
        live.shop = Mock(); live.verify_merchant = Mock(); live.require_occupied = Mock()
        live.modal_layout = Mock(side_effect=modal)
        live.price_dialog = Mock()
        reader = Mock(); reader.read.side_effect = reads
        @contextmanager
        def reader_scope(*args): yield reader
        live.reader = reader_scope
        return s, session, live, reader

    def run_reprice(self, live, session):
        with patch('craftingexile.workflow_live.wait_action'):
            live.reprice(session, Mock())

    def test_no_dialog_with_the_listing_still_in_place_is_a_lock(self):
        raw = state()['merchant_listing']['raw']
        s, session, live, reader = self.live([None, None, None], [raw] * 3)
        with self.assertRaisesRegex(ListingLocked, 'locked in Merchant row'):
            self.run_reprice(live, session)
        self.assertEqual(reader.click_once.call_count, 1)  # only the right-click
        live.price_dialog.assert_not_called()
        self.assertEqual(session['phase'], 'ready')
        self.assertIn('Nothing was moved', session['events'][-1]['message'])

    def test_a_late_dialog_is_used_normally(self):
        raw = state()['merchant_listing']['raw']
        s, session, live, reader = self.live([None, {'dx': 0, 'dy': 0}], [raw])
        self.run_reprice(live, session)
        live.price_dialog.assert_called_once()

    def test_a_dialog_that_opens_during_the_checks_is_used(self):
        raw = state()['merchant_listing']['raw']
        s, session, live, reader = self.live([None, None, {'dx': 0, 'dy': 0}], [raw] * 3)
        self.run_reprice(live, session)
        live.price_dialog.assert_called_once()

    def test_unproven_cell_keeps_the_former_check(self):
        raw = state()['merchant_listing']['raw']
        for reads in ([raw, ClipboardReadTimeout('empty')], [raw, 'Rarity: Rare\nOther\n']):
            with self.subTest(reads=reads):
                s, session, live, reader = self.live([None, None], reads)
                self.run_reprice(live, session)  # price_dialog then reports "not visible" as before
                live.price_dialog.assert_called_once()

    def test_unproven_occupancy_keeps_the_former_check(self):
        raw = state()['merchant_listing']['raw']
        s, session, live, reader = self.live([None, None], [raw] * 3)
        live.require_occupied.side_effect = ObservationError('Held')
        self.run_reprice(live, session)
        live.price_dialog.assert_called_once()


if __name__ == '__main__':
    unittest.main()
