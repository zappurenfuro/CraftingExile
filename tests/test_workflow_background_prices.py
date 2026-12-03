"""1.0.24: due listings are priced while crafting; only real changes interrupt."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

from test_workflow import state
from craftingexile.workflow import record_listing
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_market import NoCompetingOffers, RateLimited, HumanVerification, MarketUnavailable
from craftingexile.workflow_quotes import QuoteService
from craftingexile.workflow_schedule import deadline, due_listings


NOW = 2000.0


class Market:
    """Scripted network: each search returns or raises the next outcome."""
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0
        self.port = 1

    def search(self, product, policy, league, account, raw=''):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return dict(outcome, product_id=product['id'], currency=policy['currency'], checked=NOW)

    def connect(self):
        raise AssertionError('No reconnect for a definitive result')


def setup(*outcomes, inline=True):
    s = state(); s['workflow']['job'] = None
    row = record_listing(s, s['merchant_listing'], 0)  # listed at t=0, due at 900
    currency = row['price']['currency']
    s['workflow_config']['policies'][row['product_id']].update(enabled=True, minimum='1', currency=currency)
    market = Market(*outcomes)
    live = Mock()
    service = QuoteService(market, threading.Event(), clock=lambda: NOW, inline=inline)
    engine = WorkflowEngine(s, threading.Event(), Mock(), live, market, clock=lambda: NOW, background=service)
    return s, row, engine, market, live


def amount(row, delta):
    from decimal import Decimal
    return str(Decimal(row['price']['amount']) + delta)


class BackgroundPriceTests(unittest.TestCase):
    def test_kept_price_is_recorded_without_interrupting_or_touching_the_game(self):
        s, row, e, market, live = setup({'amount': '9999'})
        self.assertFalse(e.price_gate())
        self.assertEqual(row['price_checked'], NOW)
        self.assertIn('checked while crafting', row['check_result'])
        self.assertEqual(due_listings(s, NOW), [])
        self.assertFalse(live.method_calls)
        self.assertEqual(market.calls, 1)

    def test_needed_change_interrupts_and_reuses_the_fresh_quote(self):
        s, row, e, market, live = setup({'amount': '1.5'})
        self.assertTrue(e.price_gate())
        self.assertEqual(row['price_checked'], 0)  # unchanged: still due for the in-game check
        self.assertEqual(due_listings(s, NOW), [row])
        product = next(p for p in s['catalog']['products'] if p['id'] == row['product_id'])
        quote = e.quote(product, row['raw'])  # foreground check after parking
        self.assertEqual(quote['amount'], '1.5')
        self.assertEqual(market.calls, 1)  # reused, not searched again

    def test_no_competing_offers_keeps_price(self):
        s, row, e, market, live = setup(NoCompetingOffers('none'))
        self.assertFalse(e.price_gate())
        self.assertIn('No competing offers found; kept price', row['check_result'])
        self.assertFalse(live.method_calls)

    def test_rate_limit_and_human_check_defer_without_pausing(self):
        for error, wait in ((RateLimited('slow down', 120), 120), (HumanVerification('captcha'), 900)):
            with self.subTest(error=type(error).__name__):
                s, row, e, market, live = setup(error)
                self.assertFalse(e.price_gate())
                self.assertEqual(e._price_backoff_until, NOW + wait)
                self.assertFalse(e.price_gate())  # no new request during the wait
                self.assertEqual(market.calls, 1)
                e.check_prices()  # the foreground check also waits
                self.assertEqual(market.calls, 1)
                self.assertFalse(e._prices_due(NOW))

    def test_other_failures_use_the_full_in_game_check(self):
        s, row, e, market, live = setup(MarketUnavailable('Awakened closed'))
        self.assertTrue(e.price_gate())

    def test_pending_lookup_never_blocks_crafting(self):
        gate = threading.Event()
        class Slow(Market):
            def search(self, *args):
                gate.wait(5); return super().search(*args)
        s, row, _, _, _ = setup()
        service = QuoteService(Slow({'amount': '9999'}), threading.Event(), clock=lambda: NOW)
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Slow(), clock=lambda: NOW, background=service)
        started = time.monotonic()
        self.assertFalse(e.price_gate())
        self.assertLess(time.monotonic() - started, .5)
        gate.set()
        for _ in range(50):
            if not due_listings(s, NOW): break
            e.price_gate(); time.sleep(.02)
        self.assertEqual(due_listings(s, NOW), [])
        service.close()

    def test_without_background_service_a_due_listing_still_yields(self):
        s = state(); s['workflow']['job'] = None
        record_listing(s, s['merchant_listing'], 0)
        e = WorkflowEngine(s, threading.Event(), Mock(), Mock(), Mock(), clock=lambda: NOW)
        self.assertIsNone(e.quotes_bg)
        self.assertTrue(e.price_gate())


class ForegroundPriceTests(unittest.TestCase):
    def test_no_offers_is_not_retried_or_sent_to_ctrl_alt_d(self):
        s, row, e, market, live = setup(NoCompetingOffers('none'))
        product = next(p for p in s['catalog']['products'] if p['id'] == row['product_id'])
        with self.assertRaises(NoCompetingOffers):
            e.quote(product, row['raw'])
        live.price_point.assert_not_called()
        self.assertEqual(market.calls, 1)

    def test_check_prices_keeps_price_when_nobody_competes(self):
        s, row, e, market, live = setup(NoCompetingOffers('none'))
        e.check_prices()
        self.assertIn('No competing offers found', row['check_result'])
        self.assertEqual(deadline(row), NOW + 900)

    def test_check_prices_defers_on_rate_limit(self):
        s, row, e, market, live = setup(RateLimited('slow down', 30))
        e.check_prices()
        self.assertEqual(row['check_state'], 'failed')
        self.assertIn('Check deferred', row['check_result'])
        self.assertEqual(e._price_backoff_until, NOW + 30)


class QuoteServiceTests(unittest.TestCase):
    def test_errors_are_reported_not_raised(self):
        service = QuoteService(Market(ValueError('bad')), threading.Event(), inline=True)
        service.request('k', ({'id': 'p'}, {'currency': 'chaos'}, 'L', 'a', ''))
        job = service.get('k')
        self.assertEqual(job['state'], 'error')
        self.assertIsInstance(job['error'], ValueError)

    def test_duplicate_requests_are_ignored(self):
        market = Market({'amount': '1'})
        service = QuoteService(market, threading.Event(), inline=True)
        for _ in range(3):
            service.request('k', ({'id': 'p'}, {'currency': 'chaos'}, 'L', 'a', ''))
        self.assertEqual(market.calls, 1)


class TabRecheckTests(unittest.TestCase):
    def live(self):
        from craftingexile.workflow_live import LiveWorkflow
        live = LiveWorkflow.__new__(LiveWorkflow)
        live.state = {'refill_tabs': {'3': {'rect': [0, 0, 10, 10]}}}
        live.TAB_RECHECK_SECONDS = 1
        return live

    def run_with(self, outcomes):
        from craftingexile.windows import BackendError
        def selected(*args):
            outcome = outcomes.pop(0)
            if outcome is None: raise BackendError('covered')
            return outcome
        reader = Mock(settings={})
        with patch('craftingexile.workflow_live.LiveChecks') as checks, \
                patch('craftingexile.inventory_refill.selected_tab', side_effect=selected):
            checks.return_value.images.return_value = (1, 2, 3)
            return self.live().tab_still_selected(reader, '3'), reader

    def test_briefly_covered_header_is_observed_again(self):
        ok, reader = self.run_with([None, None, '3'])
        self.assertTrue(ok)
        self.assertEqual(reader._wait.call_count, 2)

    def test_clearly_different_tab_fails_at_once(self):
        ok, reader = self.run_with(['4'])
        self.assertFalse(ok)
        reader._wait.assert_not_called()


if __name__ == '__main__':
    unittest.main()


class MergedSaveTests(unittest.TestCase):
    def test_one_save_per_currency_action_and_always_before_the_click(self):
        from test_inventory_craft import craft_state, Factory, MAGIC, PRODUCT, notable
        from test_inventory import cluster
        from craftingexile.inventory_craft import craft_one
        s = craft_state()
        factory = Factory([cluster(rarity='Magic', extra=notable('Renewal')), MAGIC, PRODUCT])
        saved = []  # attempts recorded at each save
        result = craft_one(s, threading.Event(), lambda st: saved.append(dict(st['transfer_session']['craft']['attempts'])),
                           backend_factory=factory, preflight=lambda *a: None)
        self.assertEqual(result['status'], 'success', result['message'])
        actions = factory.backend.actions
        self.assertEqual(len(actions), 2)
        # Each attempt is saved before its click (the save shows it already counted).
        for n in range(1, len(actions) + 1):
            self.assertTrue(any(sum(a.values()) == n for a in saved))
        # Start, one per action, and the final result: no extra save after each read.
        self.assertLessEqual(len(saved), len(actions) + 2)
