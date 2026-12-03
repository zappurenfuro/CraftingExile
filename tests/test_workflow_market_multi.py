import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from craftingexile.workflow_market import (MarketClient, MarketUnavailable, RateLimited,
    compare_offers, divine_rate_from_response, price_action)
from craftingexile.workflow_price_fallback import open_checker, observed_currency_offers
from craftingexile.windows import BackendError, CraftCancelled


class CheckerWaitTests(unittest.TestCase):
    def run_wait(self,appear=1.8,ready_at=2.4,stop_at=None,foreground_other=False,visible=False):
        elapsed=[0.0]
        live=SimpleNamespace(overlay_hwnd=None,overlay_opening=False,point=lambda x,y:(x,y))
        foreground=[10]
        backend=SimpleNamespace(game_hwnd=10,opening=False,_move=Mock(),chord=Mock())
        def check():
            if stop_at is not None and elapsed[0]>=stop_at: raise CraftCancelled('Stopped')
            if foreground_other: raise BackendError('Unrelated foreground')
            if elapsed[0]>=appear and not visible:
                live.overlay_hwnd=20;foreground[0]=20
        backend._check=check
        backend.focus_owned=lambda hwnd:foreground.__setitem__(0,hwnd)
        def wait(backend,seconds):
            elapsed[0]+=seconds;check()
        def ready():
            if elapsed[0]<ready_at: raise MarketUnavailable('Item controls still rendering')
            return 'ready'
        api=SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda:foreground[0]))
        with patch('craftingexile.workflow_price_fallback.wait_action',side_effect=wait),\
             patch('craftingexile.workflow_price_fallback._api',return_value=api),\
             patch('craftingexile.workflow_price_fallback.window_under_point',side_effect=lambda p:20 if visible and elapsed[0]>=appear else 10),\
             patch('craftingexile.workflow_price_fallback._process_name',side_effect=lambda hwnd:'Awakened PoE Trade.exe' if hwnd==20 else 'PathOfExile.exe'):
            try: return open_checker(backend,live,(12,34),ready,clock=lambda:elapsed[0]),elapsed[0]
            finally:
                backend.chord.assert_called_once()
                self.assertFalse(backend.opening);self.assertFalse(live.overlay_opening)

    def test_late_focus_and_late_render_are_waited_for(self):
        result,elapsed=self.run_wait()
        self.assertEqual(result,'ready');self.assertGreaterEqual(elapsed,2.4)

    def test_visible_owned_panel_can_take_focus_without_a_click(self):
        self.assertEqual(self.run_wait(visible=True)[0],'ready')

    def test_missing_overlay_times_out_without_another_shortcut(self):
        with self.assertRaisesRegex(MarketUnavailable,'within 6 seconds'):
            self.run_wait(appear=10)

    def test_stop_during_wait_does_not_wait_out_timeout(self):
        with self.assertRaises(CraftCancelled): self.run_wait(stop_at=1.5)

    def test_unrelated_foreground_is_not_retried(self):
        with self.assertRaises(BackendError): self.run_wait(foreground_other=True)


class CurrencyComparisonTests(unittest.TestCase):
    def test_conversion_compares_value_not_numeric_amount(self):
        offers=[dict(amount='350',currency='chaos'),dict(amount='3',currency='divine')]
        result=compare_offers(offers,'chaos','132.6')
        self.assertEqual(result['amount'],'350')
        self.assertEqual(result['market_offer']['currency'],'chaos')
        offers[0]['amount']='420'
        self.assertEqual(compare_offers(offers,'chaos','132.6')['amount'],'397.8')

    def test_other_currency_only_and_minimum_still_apply(self):
        result=compare_offers([dict(amount='3',currency='divine')],'chaos','132.6')
        self.assertEqual(result['amount'],'397.8')
        self.assertEqual(price_action(None,result['amount'],'400',0),'400')
        self.assertEqual(price_action('397.8',result['amount'],'40',900),'396.8')

    def test_divine_conversion_rounds_up_to_supported_precision(self):
        result=compare_offers([dict(amount='100',currency='chaos')],'divine','133')
        self.assertEqual(result['amount'],'0.752')

    def test_conversion_cannot_guess_a_missing_rate(self):
        with self.assertRaises(MarketUnavailable):
            compare_offers([dict(amount='3',currency='divine')],'chaos')
        self.assertEqual(compare_offers([dict(amount='3',currency='chaos')],'chaos')['amount'],'3')

    def test_rate_parser_rejects_ambiguous_or_invalid_data(self):
        data={'currencyOverviews':[{'type':'Currency','lines':[{'name':'Divine Orb','chaos':132.6}]}]}
        self.assertEqual(divine_rate_from_response(data),'132.6')
        for value in (0,-1,'NaN',None):
            data['currencyOverviews'][0]['lines'][0]['chaos']=value
            with self.assertRaises(MarketUnavailable): divine_rate_from_response(data)
        with self.assertRaises(MarketUnavailable):divine_rate_from_response({})

    def test_overlay_reads_both_currencies_and_excludes_own_rows(self):
        lines=[dict(text='PRICE',rect=[0,0,40,10]),dict(text='100 CHAOS',rect=[0,20,80,10]),
               dict(text='2 DIVINE',rect=[0,40,80,10]),dict(text='You',rect=[200,40,40,10]),
               dict(text='3 DIVINE',rect=[0,60,80,10])]
        self.assertEqual(observed_currency_offers(lines,True),[
            dict(amount='100',currency='chaos'),dict(amount='3',currency='divine')])

    def client(self):
        client=MarketClient(threading.Event(),port=1234)
        client.entries=[{'id':'explicit.life','text':'1 Added Passive Skill is Life from Death','type':'explicit'},
            {'id':'enchant.family','text':'Added Small Passive Skills grant: Minion Life','type':'enchant'},
            {'id':'enchant.passives','text':'Adds # Passive Skills','type':'enchant'}]
        product={'id':'life','name':'Life','notables':['Life from Death'],
                 'filters':{'base':'Medium Cluster Jewel','family':'Minion Life'}}
        client.exchange_rate=Mock(return_value={'amount':'133','league':'Covens','checked':100})
        return client,product

    @staticmethod
    def fetched(amount,currency):
        return {'result':[{'id':'other','listing':{'account':{'name':'other'},'fee':1,
            'price':{'amount':amount,'currency':currency}}}]}

    def test_api_queries_both_when_chaos_search_is_empty(self):
        client,product=self.client()
        client.request=Mock(side_effect=[{'id':'c','result':[]},{'id':'d','result':['other']},self.fetched(3,'divine')])
        result=client.search(product,{'currency':'chaos'},'Covens','me')
        self.assertEqual(result['amount'],'399');self.assertEqual(result['currency'],'chaos')
        queries=[call.args[1] for call in client.request.call_args_list if len(call.args)==2]
        self.assertEqual([q['query']['filters']['trade_filters']['filters']['price']['option'] for q in queries],['chaos','divine'])

    def test_api_compares_both_cheapest_offers(self):
        client,product=self.client()
        client.request=Mock(side_effect=[{'id':'c','result':['other']},self.fetched(450,'chaos'),
            {'id':'d','result':['other']},self.fetched(3,'divine')])
        self.assertEqual(client.search(product,{'currency':'chaos'},'Covens','me')['amount'],'399')

    def test_rate_limit_does_not_accept_only_half_a_comparison(self):
        client,product=self.client()
        client.request=Mock(side_effect=[{'id':'c','result':['other']},self.fetched(450,'chaos'),RateLimited('wait')])
        with self.assertRaises(RateLimited): client.search(product,{'currency':'chaos'},'Covens','me')
        client.exchange_rate.assert_not_called()

    def test_rate_cache_is_per_league_and_expires(self):
        client=MarketClient(threading.Event(),port=1234)
        client.rate_cache={'Covens':{'amount':'100','checked':100}}
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.read.return_value=json.dumps({'currencyOverviews':[{'type':'Currency','lines':[{'name':'Divine Orb','chaos':133}]}]}).encode()
        with patch('craftingexile.workflow_market.time.time',return_value=200),patch('craftingexile.workflow_market.urlopen',return_value=response) as fetch:
            self.assertEqual(client.exchange_rate('Covens')['amount'],'100');fetch.assert_not_called()
            self.assertEqual(client.exchange_rate('Standard')['amount'],'133');self.assertEqual(fetch.call_count,1)
        with patch('craftingexile.workflow_market.time.time',return_value=1001),patch('craftingexile.workflow_market.urlopen',return_value=response) as fetch:
            self.assertEqual(client.exchange_rate('Covens')['amount'],'133');fetch.assert_called_once()


if __name__=='__main__':unittest.main()
