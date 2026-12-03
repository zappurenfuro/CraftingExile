"""1.0.32: a stalled exchange-rate source and the focus handoff after the
in-game price check never stop or stall the workflow."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from test_workflow import state
from craftingexile.windows import BackendError, CraftCancelled
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_market import (MarketClient, ExchangeRateUnavailable, PriceCheckDeferred,
                                           MarketUnavailable)
from craftingexile import workflow_price_fallback as fallback

RATE = json.dumps({'currencyOverviews': [{'type': 'Currency', 'lines': [{'name': 'Divine Orb', 'chaos': 159.8}]}]}).encode()


def answering(port_ok):
    def urlopen(url, timeout=None):
        port = int(url.split(':')[2].split('/')[0])
        if port != port_ok: raise TimeoutError('timed out')
        response = Mock(); response.__enter__ = Mock(return_value=response); response.__exit__ = Mock(return_value=False)
        response.read.return_value = RATE
        return response
    return urlopen


class ExchangeRateFallbackTests(unittest.TestCase):
    def test_another_awakened_proxy_supplies_the_rate(self):
        client = MarketClient(threading.Event(), port=64944)
        with patch('craftingexile.workflow_market.urlopen', side_effect=answering(50789)), \
             patch('craftingexile.workflow_market.find_awakened_port', return_value=iter([64944, 50789])):
            self.assertEqual(client.exchange_rate('Covens')['amount'], '159.8')
        self.assertEqual(client.port, 64944)  # trade requests keep their own proxy

    def test_recent_rate_is_used_when_no_source_answers_and_retries_wait(self):
        client = MarketClient(threading.Event(), port=64944)
        client.rate_cache = {'Covens': {'amount': '150', 'checked': 1000, 'league': 'Covens'}}
        with patch('craftingexile.workflow_market.time.time', return_value=1000 + 3600), \
             patch('craftingexile.workflow_market.urlopen', side_effect=answering(1)) as fetch, \
             patch('craftingexile.workflow_market.find_awakened_port', return_value=iter([64944])):
            rate = client.exchange_rate('Covens')
            self.assertEqual((rate['amount'], rate['stale']), ('150', True))
            calls = fetch.call_count
            client.exchange_rate('Covens')  # within 5 minutes: no new attempt
            self.assertEqual(fetch.call_count, calls)

    def test_no_rate_and_no_recent_rate_is_never_guessed(self):
        client = MarketClient(threading.Event(), port=64944)
        client.rate_cache = {'Covens': {'amount': '150', 'checked': 1000}}
        with patch('craftingexile.workflow_market.time.time', return_value=1000 + 7201), \
             patch('craftingexile.workflow_market.urlopen', side_effect=answering(1)), \
             patch('craftingexile.workflow_market.find_awakened_port', return_value=iter([])):
            with self.assertRaises(ExchangeRateUnavailable):
                client.exchange_rate('Covens')


class EngineRateTests(unittest.TestCase):
    def engine(self):
        s = state(); s['workflow']['job'] = None; s['workflow_config'].update(account='me')
        market = Mock(); live = Mock()
        e = WorkflowEngine(s, threading.Event(), Mock(), live, market, clock=lambda: 5000)
        return s, e, market, live

    def test_missing_rate_defers_prices_without_reconnect_or_ingame_check(self):
        s, e, market, live = self.engine()
        market.search.side_effect = ExchangeRateUnavailable('Could not read the Divine exchange rate')
        with self.assertRaises(PriceCheckDeferred):
            e.quote(s['catalog']['products'][0], 'raw')
        market.connect.assert_not_called()
        live.price_point.assert_not_called()
        self.assertEqual(market.search.call_count, 1)

    def test_background_rate_failure_waits_instead_of_using_the_game(self):
        s, e, market, live = self.engine()
        listing = dict(id='l', product_id=s['catalog']['products'][0]['id'], raw='raw', name='x',
                       price={'amount': '100', 'currency': 'chaos'}, changed=0)
        s['workflow_config']['policies'][listing['product_id']]['currency'] = 'chaos'
        e.quotes_bg = Mock(); e.quotes_bg.get.return_value = dict(state='error', error=ExchangeRateUnavailable('stalled'))
        self.assertEqual(e._background_check(listing, 5000), 'pending')
        self.assertEqual(e._price_backoff_until, 5600)


class AwakenedClosedTests(unittest.TestCase):
    """1.0.33: Awakened PoE Trade closed, or the item not locatable for Ctrl+Alt+D."""
    def engine(self):
        s = state(); s['workflow']['job'] = None; s['workflow_config'].update(account='me')
        market = Mock(); live = Mock()
        e = WorkflowEngine(s, threading.Event(), Mock(), live, market, clock=lambda: 5000)
        return s, e, market, live

    def test_closed_awakened_defers_prices_without_ctrl_alt_d(self):
        from craftingexile.workflow_market import AwakenedUnavailable
        s, e, market, live = self.engine()
        market.search.side_effect = AwakenedUnavailable('Awakened PoE Trade is not running or not answering')
        market.connect.side_effect = AwakenedUnavailable('Awakened PoE Trade is not running or not answering')
        with self.assertRaises(PriceCheckDeferred) as caught:
            e.quote(s['catalog']['products'][0], 'raw')
        self.assertIn('Open Awakened PoE Trade', str(caught.exception))
        live.price_point.assert_not_called()

    def test_item_not_found_for_ctrl_alt_d_defers_instead_of_pausing(self):
        from craftingexile.workflow_vision import ObservationError
        s, e, market, live = self.engine()
        market.search.side_effect = MarketUnavailable('Trade returned HTTP 405')
        live.price_point.side_effect = ObservationError('No recorded storage cell matches the price-check item')
        with self.assertRaises(PriceCheckDeferred):
            e.quote(s['catalog']['products'][0], 'raw')

    def test_possibly_held_item_still_stops(self):
        s, e, market, live = self.engine()
        market.search.side_effect = MarketUnavailable('Trade returned HTTP 405')
        live.price_point.side_effect = BackendError('Price-check item may be held; no navigation or shortcut sent')
        with self.assertRaises(BackendError) as caught:
            e.quote(s['catalog']['products'][0], 'raw')
        self.assertNotIsInstance(caught.exception, PriceCheckDeferred)


class FocusReturnTests(unittest.TestCase):
    def live(self):
        live = Mock(); live.stop = threading.Event(); return live

    def fake_time(self, live):
        now = [0.0]
        def wait(seconds):
            now[0] += seconds; return False
        live.stop = Mock(); live.stop.is_set.return_value = False; live.stop.wait.side_effect = wait
        return lambda: now[0]

    def test_focus_is_handed_back_to_the_game(self):
        backend = Mock(game_hwnd=10); live = Mock(); clock = self.fake_time(live); api = Mock()
        # Overlay, a moment of no window, another window, then the game once asked.
        def foreground():
            if api.user32.SetForegroundWindow.called and clock() > .4: return 10
            return 20 if clock() < .1 else 0 if clock() < .2 else 30
        with patch.object(fallback, 'foreground_window', side_effect=foreground),              patch.object(fallback, '_api', return_value=api), patch.object(fallback, 'key_pressed', return_value=False):
            fallback.return_game_focus(backend, live, clock=clock)
        api.user32.SetForegroundWindow.assert_called_with(10)
        self.assertLess(clock(), 1.5)

    def test_user_input_wins_and_no_focus_is_taken(self):
        backend = Mock(game_hwnd=10); live = self.live(); live.stop.set(); api = Mock()
        with patch.object(fallback, 'foreground_window', return_value=30), patch.object(fallback, '_api', return_value=api):
            with self.assertRaises(CraftCancelled):
                fallback.return_game_focus(backend, live)
        api.user32.SetForegroundWindow.assert_not_called()

    def test_focus_that_never_returns_still_fails(self):
        backend = Mock(game_hwnd=10); live = Mock(); clock = self.fake_time(live)
        with patch.object(fallback, 'foreground_window', return_value=30), patch.object(fallback, '_api', return_value=Mock()),              patch.object(fallback, 'key_pressed', return_value=False):
            with self.assertRaises(BackendError):
                fallback.return_game_focus(backend, live, clock=clock)
        self.assertGreaterEqual(clock(), 1.5)

if __name__ == '__main__':
    unittest.main()
