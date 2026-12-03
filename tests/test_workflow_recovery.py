"""Failure paths must reconcile evidence rather than repeat unknown input."""
import copy
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtGui import QImage
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_live import LiveWorkflow
from craftingexile.workflow_market import MarketUnavailable, HumanVerification, RateLimited
from craftingexile.workflow_vision import ObservationError, scaled_words, text_point
from craftingexile.windows import CraftCancelled, ClipboardReadTimeout, BackendError
from test_workflow import state


class RecoveryTests(unittest.TestCase):
    def setup_engine(self,phase='dialog_pending',kind='list'):
        s=state(); s['workflow']['job']={'kind':kind}; s['merchant_listing']['phase']=phase
        product=next(p for p in s['catalog']['products'] if p['id']==s['merchant_listing']['product_id'])
        policy=s['workflow_config']['policies'][product['id']];policy.update(minimum='1',currency='divine')
        q=dict(amount='2.5',currency='divine',checked=100,product_id=product['id'],item_fingerprint=s['merchant_listing']['fingerprint'])
        s['workflow']['quotes']={product['id']:q}
        live=Mock();live.recover.return_value='Observed item';market=Mock();market.search.return_value=copy.deepcopy(q)
        e=WorkflowEngine(s,threading.Event(),Mock(),live,market,clock=lambda:100)
        return s,live,market,e,product

    def test_dialog_resume_does_not_repeat_item_transfer(self):
        s,live,market,e,p=self.setup_engine()
        live.price_dialog.side_effect=lambda *a,**kw:s['merchant_listing'].update(phase='complete')
        e.run_job()
        live.recover.assert_called_once();live.price_dialog.assert_called_once()
        live.listing_transfer.assert_not_called();live.scan_merchant.assert_not_called()
        self.assertIsNone(s['workflow']['job'])

    def test_completed_submission_is_recorded_without_submitting_again(self):
        s,live,market,e,p=self.setup_engine('price_submit_pending')
        live.recover.side_effect=lambda *a,**kw:s['merchant_listing'].update(phase='complete') or 'Already listed'
        e.run_job()
        live.price_dialog.assert_not_called();live.listing_transfer.assert_not_called()
        market.search.assert_not_called();self.assertEqual(len(s['workflow']['listings']),1)

    def test_missing_dialog_rechecks_cells_and_recognizes_completed_listing(self):
        s,live,market,e,p=self.setup_engine()
        calls=[]
        def recover(*a,**kw):
            if calls:s['merchant_listing']['phase']='complete'
            calls.append(1);return 'Observed'
        live.recover.side_effect=recover
        live.price_dialog.side_effect=ObservationError('Dialog absent')
        e.run_job()
        self.assertEqual(live.recover.call_count,2);live.price_dialog.assert_called_once()
        live.listing_transfer.assert_not_called();self.assertIsNone(s['workflow']['job'])

    def test_ambiguous_item_never_reaches_mutation(self):
        s,live,market,e,p=self.setup_engine('placement_pending')
        live.recover.side_effect=BackendError('Item may be held')
        with self.assertRaisesRegex(BackendError,'held'):e.run_job()
        live.listing_transfer.assert_not_called();live.price_dialog.assert_not_called()
        self.assertEqual(s['merchant_listing']['phase'],'placement_pending')

    def test_physical_stop_never_triggers_another_recovery(self):
        s,live,market,e,p=self.setup_engine()
        live.price_dialog.side_effect=CraftCancelled('Mouse moved')
        with self.assertRaises(CraftCancelled):e.run_job()
        live.recover.assert_called_once();live.listing_transfer.assert_not_called()

    def test_price_lookup_reconnects_then_uses_overlay_for_verified_item(self):
        s,live,market,e,p=self.setup_engine()
        market.search.side_effect=[MarketUnavailable('connection lost'),MarketUnavailable('no result')]
        result=copy.deepcopy(s['workflow']['quotes'][p['id']]);live.price_point.return_value=[100,200]
        with patch('craftingexile.workflow_price_fallback.overlay_quote',return_value=result) as fallback:
            e.quote(p,s['merchant_listing']['raw'])
        self.assertEqual(market.search.call_count,2);market.connect.assert_called_once()
        live.price_point.assert_called_once();fallback.assert_called_once()

    def test_rate_limit_or_human_check_does_not_try_another_route(self):
        for error in (HumanVerification('Human needed'),RateLimited('Wait')):
            with self.subTest(error=type(error).__name__):
                s,live,market,e,p=self.setup_engine();market.search.side_effect=error
                with self.assertRaises(type(error)): e.quote(p,s['merchant_listing']['raw'])
                market.connect.assert_not_called();live.price_point.assert_not_called()

    def test_stale_quote_or_other_currency_is_not_accepted(self):
        for change in (dict(checked=-1000),dict(currency='chaos'),dict(product_id='another')):
            with self.subTest(change=change):
                s,live,market,e,p=self.setup_engine();market.search.return_value.update(change)
                with self.assertRaises(MarketUnavailable):e.quote(p,s['merchant_listing']['raw'])

    def test_saved_game_heading_reads_at_larger_scale(self):
        image=QImage(str(Path(__file__).parent/'fixtures/merchant-price-title.png'))
        point=text_point(scaled_words(image,2),'Set Item Price')
        self.assertTrue(175<point[0]<325 and 10<point[1]<45)

    def test_partial_scan_gets_one_fresh_read_without_stock_decisions(self):
        s,live,market,e,p=self.setup_engine()
        complete=dict(state='Scan finished',records=[dict(status='Empty') for _ in range(144)])
        live.scan.side_effect=[dict(state='Scan finished',records=[]),complete]
        self.assertEqual(e.scan('4'),complete)
        self.assertEqual(live.scan.call_count,2);live.guard.assert_called_once()
        live.listing_transfer.assert_not_called();live.craft.assert_not_called()

    def test_scan_focus_loss_stops_before_retry(self):
        s,live,market,e,p=self.setup_engine()
        live.scan.side_effect=BackendError('Panel changed')
        live.guard.side_effect=BackendError('Game lost focus')
        with self.assertRaisesRegex(BackendError,'lost focus'):e.scan('4')
        live.scan.assert_called_once()

    def test_inventory_observation_recovers_staged_item_without_clicks(self):
        s,_,_,_,p=self.setup_engine('placement_pending');raw=s['merchant_listing']['raw']
        live=LiveWorkflow.__new__(LiveWorkflow);live.state=s
        live.modal_layout=Mock(return_value=None)
        live.require_occupied=Mock()
        reader=Mock();reader.read.side_effect=[raw,raw,ClipboardReadTimeout('empty'),raw,raw]
        @contextmanager
        def reader_scope(): yield reader
        live.reader=reader_scope
        with patch('craftingexile.workflow_live.verify_identity'),patch('craftingexile.workflow_live.ListingChecks'):
            live.inspect_listing(Mock(),allow_dialog=True)
        self.assertEqual(s['merchant_listing']['phase'],'staged')
        reader.click_once.assert_not_called()

    def test_copied_held_item_cannot_pass_empty_cell_visual_check(self):
        from craftingexile.inventory_vision import encode_image
        from types import SimpleNamespace
        reference=QImage(48,48,QImage.Format.Format_RGB32);reference.fill(0xff101010)
        live=LiveWorkflow.__new__(LiveWorkflow)
        live.state={'transfer_setup':{'reference':{'image':encode_image(reference)}}}
        checks=SimpleNamespace(rect=(0,0,48,48),images=Mock(return_value=(reference,reference,[])))
        with patch('craftingexile.workflow_live.LiveChecks',return_value=checks):
            with self.assertRaisesRegex(ObservationError,'held'):live.require_occupied(Mock(),{'tab':'inventory'})
            occupied=reference.copy();occupied.fill(0xffaa44cc)
            checks.images.return_value=(occupied,occupied,[])
            live.require_occupied(Mock(),{'tab':'inventory'})

    def test_reobserving_same_listing_does_not_reset_undercut_timer(self):
        from craftingexile.workflow import record_listing
        s,live,market,e,p=self.setup_engine()
        record_listing(s,s['merchant_listing'],100)
        record_listing(s,s['merchant_listing'],1000)
        self.assertEqual(s['workflow']['listings'][0]['changed'],100)
        self.assertEqual(s['workflow']['listings'][0]['seen'],1000)

    def dialog_live(self):
        s,_,_,_,_=self.setup_engine();session=s['merchant_listing']
        live=LiveWorkflow.__new__(LiveWorkflow);live.state=s;live.viewport={'origin':[0,0]}
        live.modal_layout=Mock(return_value={'dx':0,'dy':0})
        live.require_occupied=Mock()
        reader=Mock()
        @contextmanager
        def reader_scope(*args):yield reader
        live.reader=reader_scope
        return s,session,live,reader

    def test_closing_dialog_that_returns_item_does_not_click_inventory_again(self):
        s,session,live,reader=self.dialog_live();reader.read.return_value=session['raw']
        with patch('craftingexile.workflow_live.verify_identity'),patch('craftingexile.workflow_live.ListingChecks'):
            point=live.close_price_for_lookup(session,{},Mock())
        self.assertEqual(point,session['staging']['point'])
        self.assertEqual(reader.click_once.call_count,1)
        self.assertEqual(session['phase'],'staged')

    def test_closed_dialog_held_copy_requires_empty_cells_before_single_return(self):
        s,session,live,reader=self.dialog_live();reader.read.return_value=session['raw']
        live.require_occupied.side_effect=[ObservationError('Held'),ObservationError('Held'),None]
        with patch('craftingexile.workflow_live.verify_identity'),patch('craftingexile.workflow_live.ListingChecks') as checks:
            point=live.close_price_for_lookup(session,{},Mock())
        self.assertEqual(reader.click_once.call_count,2)
        self.assertEqual(reader.click_once.call_args.args[0],session['staging']['point'])
        self.assertEqual(checks.return_value.empty.call_count,4)
        self.assertEqual(session['phase'],'staged')

    def test_interrupted_dialog_close_preserves_unsafe_journal(self):
        from craftingexile.workflow import can_manual_craft
        s,session,live,reader=self.dialog_live()
        reader.click_once.side_effect=CraftCancelled('Mouse moved')
        with self.assertRaises(CraftCancelled):live.close_price_for_lookup(session,{},Mock())
        self.assertEqual(session['phase'],'dialog_close_pending')
        self.assertFalse(can_manual_craft(s)[0])
        reader.read.assert_not_called()


if __name__=='__main__':unittest.main()


class HeldTransferTests(unittest.TestCase):
    def test_failed_pickup_check_does_not_copy_or_retry_held_item(self):
        from test_inventory_transfer import transfer_state, World
        from craftingexile.inventory_transfer import run_leg
        from craftingexile.workflow import initialize
        for failure in ('pickup_failed','changed_destination','cancel_after_pickup'):
            with self.subTest(failure=failure):
                s=transfer_state();initialize(s);s['workflow']['job']={'kind':'craft'}
                world=World(s);world.fail=failure
                live=Mock()
                live.transfer.side_effect=lambda leg,persist:run_leg(s,leg,world,world,persist)
                engine=WorkflowEngine(s,threading.Event(),Mock(),live,Mock())
                with self.assertRaisesRegex(BackendError,'item may still be held'):engine.run_job()
                live.recover.assert_not_called();live.craft.assert_not_called()
                self.assertEqual(len(world.clicks),1)
                self.assertEqual(s['transfer_session']['phase'],'attention')
                pickup=next(i for i,event in enumerate(world.events) if event[0]=='click')
                self.assertFalse(any(event[0]=='read' for event in world.events[pickup+1:]))

    def test_merchant_uncertain_transfer_also_skips_automatic_recovery(self):
        s=state();s['workflow']['job']={'kind':'list'};s['merchant_listing']['phase']='ready'
        live=Mock();e=WorkflowEngine(s,threading.Event(),Mock(),live,Mock())
        def fail():
            s['merchant_listing']['phase']='attention'
            raise BackendError('Empty check failed after pickup')
        e._run_job=fail
        with self.assertRaisesRegex(BackendError,'item may still be held'):e.run_job()
        live.recover.assert_not_called()
