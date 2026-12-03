import threading
import copy
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from craftingexile.workflow_price_fallback import (validate_config,notable_controls,
    verify_filters,verify_base,passive_inputs,verify_passive_range,observed_offers,check_screen_errors,OverlayInput,bind_blank_account)
from craftingexile.workflow_market import MarketUnavailable,HumanVerification,RateLimited
from craftingexile.workflow_vision import scaled_words
from craftingexile.windows import BackendError,CraftCancelled


class OverlayPriceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        fixtures=Path(__file__).parent/'fixtures'
        cls.unselected=QImage(str(fixtures/'overlay-unselected.png'))
        cls.results=QImage(str(fixtures/'overlay-results.png'))
        cls.before=scaled_words(cls.unselected,2)
        cls.after=scaled_words(cls.results,2)
        cls.product=dict(id='crit',notables=['Pressure Points','Basics of Pain'],
                         filters=dict(family='15% increased Critical Strike Chance',ilvl_min=75))

    def test_real_screenshots_distinguish_each_notable_checkbox(self):
        before=notable_controls(self.before,self.unselected,self.product)
        after=notable_controls(self.after,self.results,self.product)
        self.assertEqual([checked for point,checked in before],[False,False])
        self.assertEqual([checked for point,checked in after],[True,True])
        self.assertEqual([point for point,checked in before],[point for point,checked in after])

    def test_four_filters_and_base_verified_from_user_screenshot(self):
        sample=dict(base='Medium Cluster Jewel',passives=5,item_level=83)
        verify_filters(self.after,self.results,self.product,sample)
        updated=copy.deepcopy(self.after)
        for line in updated: line['text']=line['text'].replace('ITEM LEVEL: 75 - 100','ITEM LEVEL: 1 - 100')
        verify_base(updated,self.results,self.product,{},sample)
        with self.assertRaises(MarketUnavailable): verify_filters(self.before,self.unselected,self.product,sample)
        with self.assertRaises(MarketUnavailable):
            verify_base(self.after,self.results,self.product,{},sample)

    def test_passive_input_locations_and_readback_use_both_fields(self):
        sample=dict(base='Medium Cluster Jewel',passives=5,item_level=83)
        boxes=passive_inputs(self.after,self.results,sample)
        self.assertEqual(len(boxes),2)
        self.assertLess(boxes[0][0],boxes[1][0])
        with self.assertRaises(MarketUnavailable):verify_passive_range(self.after,self.results,self.product,sample)
        lines=copy.deepcopy(self.after)
        # Replace only OCR words inside the inputs, preserving real geometry.
        for line in lines:
            line['words']=[word for word in line.get('words',[]) if not any(
                x<=word['rect'][0]+word['rect'][2]/2<x+w and y<=word['rect'][1]+word['rect'][3]/2<y+h for x,y,w,h in boxes)]
        for (x,y,w,h),value in zip(boxes,(4,5)):
            word=dict(text=str(value),rect=[x+w/2-3,y+5,6,10])
            lines.append(dict(text=str(value),rect=word['rect'],words=[word]))
        verify_passive_range(lines,self.results,self.product,sample)
        lines[-1]['words'][0]['text']='6'
        with self.assertRaises(MarketUnavailable):verify_passive_range(lines,self.results,self.product,sample)

    def test_wrong_notable_is_not_replaced_with_first_unchecked_row(self):
        with self.assertRaises(MarketUnavailable):
            notable_controls(self.before,self.unselected,dict(notables=['Quick Getaway']))

    def test_result_prices_are_currency_specific(self):
        self.assertEqual(observed_offers(self.after,'chaos',True),['129']*4+['140']*3+['149'])
        self.assertEqual(set(observed_offers(self.after,'divine',True)),{'1'})

    def test_own_rows_and_unsorted_prices(self):
        lines=[dict(text='PRICE',rect=[0,0,40,10]),dict(text='1 CHAOS',rect=[0,20,80,10]),
               dict(text='You',rect=[200,20,40,10]),dict(text='8 CHAOS',rect=[0,40,80,10])]
        self.assertEqual(observed_offers(lines,'chaos',True),['8'])
        self.assertEqual(observed_offers(lines,'chaos',False),['1','8'])
        lines[-1]['text']='0.5 CHAOS'
        with self.assertRaises(MarketUnavailable): observed_offers(lines,'chaos',False)

    def test_captcha_and_rate_limits_are_not_prices(self):
        for text,kind in [('Verify you are human',HumanVerification),('Too many requests',RateLimited)]:
            with self.assertRaises(kind): check_screen_errors([dict(text=text)])

    def test_configuration_mismatch_is_not_ignored(self):
        config=dict(leagueId='Covens',language='en',widgets=[dict(wmType='price-check',hotkeyLocked='Ctrl + Alt + D')])
        validate_config(config,'Covens')
        with self.assertRaises(MarketUnavailable): validate_config(config,'Standard')
        config['widgets'][0]['hotkeyLocked']='Ctrl + D'
        with self.assertRaises(MarketUnavailable): validate_config(config,'Covens')

    def test_input_scope_rejects_unrelated_foreground_and_changed_geometry(self):
        live=SimpleNamespace(stop=threading.Event(),expected=None,overlay_hwnd=20)
        focus=Mock();focus.geometry.return_value=([0,0,1920,1080],True,False)
        api=SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda:30))
        with patch('craftingexile.workflow_price_fallback.WindowFocus',return_value=focus),patch('craftingexile.workflow_price_fallback._api',return_value=api),patch('craftingexile.workflow_price_fallback.key_pressed',return_value=False):
            backend=OverlayInput(live,10)
            with self.assertRaises(BackendError): backend._check()
            api.user32.GetForegroundWindow=lambda:10
            focus.geometry.return_value=([0,0,1600,900],True,False)
            with self.assertRaises(BackendError): backend._check()

    def test_cancel_always_wins_over_overlay_adoption(self):
        live=SimpleNamespace(stop=threading.Event(),expected=None,overlay_hwnd=None)
        with patch('craftingexile.workflow_price_fallback.WindowFocus'):
            backend=OverlayInput(live,10);backend.opening=True;live.stop.set()
            with self.assertRaises(CraftCancelled): backend._check()
        self.assertIsNone(live.overlay_hwnd)

    def test_account_binding_uses_own_api_and_preserves_other_settings(self):
        original=dict(accountName='',leagueId='Covens',widgets=[dict(wmType='price-check',merchantOnly=True)],other={'a':[1,2]})
        updated=copy.deepcopy(original);updated['accountName']='Example#1234'
        class Event:
            def connect(self,callback): self.callback=callback
            def emit(self,*args): self.callback(*args)
        class Socket:
            def __init__(self):
                self.connected,self.textMessageReceived,self.errorOccurred=Event(),Event(),Event()
                self.frames=[]
            def open(self,url): QTimer.singleShot(0,self.connected.emit)
            def sendTextMessage(self,text):
                event=json.loads(text);self.frames.append(event)
                self.textMessageReceived.emit(json.dumps(dict(name='MAIN->CLIENT::config-changed',payload=event['payload'])))
            def close(self): pass
            def abort(self): pass
        socket=Socket(); emit=Mock()
        with patch('craftingexile.workflow_price_fallback.read_config',side_effect=[original,original,updated]),patch('PySide6.QtWebSockets.QWebSocket',return_value=socket):
            result=bind_blank_account(1234,'Example#1234',threading.Event(),emit)
        self.assertEqual(result,updated);self.assertEqual(original['accountName'],'')
        self.assertEqual(len(socket.frames),1)
        self.assertEqual(socket.frames[0]['name'],'CLIENT->MAIN::save-config')
        self.assertEqual(json.loads(socket.frames[0]['payload']['contents']),updated)
        self.assertFalse(socket.frames[0]['payload']['isTemporary']);emit.assert_called_once()

    def test_account_binding_never_overwrites_another_account(self):
        with patch('craftingexile.workflow_price_fallback.read_config',return_value={'accountName':'Other#1234'}),patch('PySide6.QtWebSockets.QWebSocket') as socket:
            with self.assertRaises(MarketUnavailable): bind_blank_account(1234,'Example#1234',threading.Event())
            socket.assert_not_called()


if __name__=='__main__': unittest.main()


class NullForegroundTests(unittest.TestCase):
    """1.0.27: Windows may report no foreground window during a focus handoff."""
    def backend(self, sequence):
        live=SimpleNamespace(stop=threading.Event(),expected=None,overlay_hwnd=20)
        focus=Mock();focus.geometry.return_value=([0,0,1920,1080],True,False)
        values=iter(sequence)
        last=[None]
        def foreground():
            last[0]=next(values,last[0]); return last[0]
        api=SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=foreground))
        patches=[patch('craftingexile.workflow_price_fallback.WindowFocus',return_value=focus),
                 patch('craftingexile.workflow_price_fallback._api',return_value=api),
                 patch('craftingexile.workflow_price_fallback.key_pressed',return_value=False)]
        for p in patches: p.start(); self.addCleanup(p.stop)
        backend=OverlayInput(live,10); backend.NULL_FOREGROUND_GRACE=.5
        return backend

    def test_brief_null_foreground_is_waited_out(self):
        backend=self.backend([None,None,10])
        backend._check()  # the game is back in front: no TypeError, no focus error

    def test_lasting_null_foreground_is_lost_focus_not_a_crash(self):
        backend=self.backend([None])
        with self.assertRaises(BackendError): backend._check()

    def test_a_real_other_window_still_fails_at_once(self):
        backend=self.backend([None,30])
        with self.assertRaises(BackendError): backend._check()
