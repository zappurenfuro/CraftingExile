import copy
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtGui import QImage, QColor
from craftingexile.merchant import verify_identity, PanelNotReady
from craftingexile.windows import BackendError, CraftCancelled
from craftingexile.workflow_stock_cache import StockReadCache
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.inventory import Grid,new_snapshot,scan_cells
from craftingexile.inventory_refill import LiveRefill
from test_inventory import cluster
from test_workflow import state, snapshot
from test_inventory_refill import refill_state


class PanelWaitTests(unittest.TestCase):
    def check(self,failures=2,stop=False,permanent=False):
        elapsed=[0];calls=[];reader=Mock();reader.merchant_wait_seconds=10
        config={'identity':{'title':{'rect':[1]},'tabs':{'rect':[2]}}}
        def pair(reader,config,rect):
            calls.append(rect)
            if permanent or len(calls)<=failures: raise PanelNotReady('notification')
            return 'clear','clear'
        def wait(reader,seconds):
            elapsed[0]+=seconds
            if stop: raise CraftCancelled('Physical input')
        with patch('craftingexile.merchant.validate_identity'),patch('craftingexile.merchant.pair',side_effect=pair),\
             patch('craftingexile.merchant.decode_patch',return_value='clear'),patch('craftingexile.merchant.same_image',return_value=True),\
             patch('craftingexile.merchant.time.monotonic',side_effect=lambda:elapsed[0]),patch('craftingexile.merchant.wait_action',side_effect=wait):
            verify_identity(reader,config)
        return reader,calls

    def test_notification_clears_without_repeating_price_input(self):
        reader,calls=self.check()
        self.assertEqual(calls,[[1],[1],[1],[2]])
        reader.panel_notice.assert_called_once();reader.click_once.assert_not_called()

    def test_permanent_occlusion_has_bounded_wait(self):
        with self.assertRaises(PanelNotReady): self.check(permanent=True)

    def test_physical_input_interrupts_read_only_wait(self):
        with self.assertRaises(CraftCancelled):self.check(stop=True)

    def test_geometry_failure_is_not_retried(self):
        reader=Mock();config={'identity':{'title':{'rect':[1]}}}
        with patch('craftingexile.merchant.validate_identity'),patch('craftingexile.merchant.pair',side_effect=BackendError('Bounds changed')) as pair,\
             patch('craftingexile.merchant.wait_action') as wait:
            with self.assertRaisesRegex(BackendError,'Bounds'):verify_identity(reader,config,10)
            pair.assert_called_once();wait.assert_not_called()

    def test_stable_notification_mismatch_is_rechecked(self):
        reader=Mock();config={'identity':{'title':{'rect':[1]},'tabs':{'rect':[2]}}}
        with patch('craftingexile.merchant.validate_identity'),patch('craftingexile.merchant.pair',return_value=('image','image')),\
             patch('craftingexile.merchant.decode_patch',return_value='reference'),\
             patch('craftingexile.merchant.same_image',side_effect=[False,True,True,True,True]),\
             patch('craftingexile.merchant.wait_action') as wait:
            verify_identity(reader,config,10)
            wait.assert_called_once();reader.click_once.assert_not_called()

    def test_late_stash_tab_selection_does_not_repeat_click(self):
        s=refill_state();live=LiveRefill(s,threading.Event());reader=Mock()
        live.adopt=Mock(return_value=reader);live.remember=Mock()
        ref=s['refill_tabs']['3'];image=QImage(600,24,QImage.Format.Format_RGB32)
        with patch('craftingexile.inventory_refill.game_rect',return_value=ref['window_rect']),\
             patch('craftingexile.inventory_refill.capture_rect',return_value=(image,ref['window_rect'])),\
             patch('craftingexile.inventory_refill.selected_tab',side_effect=[BackendError('Still rendering'),'3']),\
             patch('craftingexile.inventory_refill.wait_action'):
            live.select('3')
        reader.click_item.assert_called_once_with(ref['point'])


class StockCacheTests(unittest.TestCase):
    def setUp(self):
        self.stamp=0
        self.cache=StockReadCache(clock=lambda:self.stamp)
        self.image=QImage(600,600,QImage.Format.Format_RGB32);self.image.fill(QColor(22,35,48))
        self.visual={(r,c):{'stable':True,'empty_candidate':False} for r in range(1,13) for c in range(1,13)}
        self.raw=cluster()
        self.snapshot={'state':'Scan finished','records':[{'row':1,'column':c,'status':'Read','raw':self.raw} for c in range(1,4)]}
        self.cache.remember('3',self.snapshot,self.image,'calibration')

    def reuse(self):return self.cache.reusable('3',self.image,self.image,self.visual,'calibration')

    def test_only_mutated_cell_needs_fresh_copy(self):
        self.assertEqual(len(self.reuse()),3)
        self.cache.invalidate('3',1,2)
        self.assertEqual(set(self.reuse()),{(1,1),(1,3)})

    def test_changed_or_unstable_pixels_are_not_reused(self):
        self.image.setPixelColor(2,2,QColor(100,100,100))
        self.visual[(1,2)]['stable']=False
        self.assertEqual(set(self.reuse()),{(1,3)})

    def test_cache_expires_without_extending_on_reuse(self):
        self.stamp=100
        for r in self.snapshot['records']:r['copy_reused']=True
        self.cache.remember('3',self.snapshot,self.image,'calibration')
        self.stamp=1799
        self.assertEqual(len(self.reuse()),3)  # 1.0.29: valid for 30 minutes of one uninterrupted run
        self.stamp=1800
        self.assertFalse(self.reuse())

    def test_proven_empty_cell_is_reused_only_while_pixels_are_unchanged(self):
        snapshot={'state':'Scan finished','records':[
            {'row':2,'column':1,'status':'Empty','visual':{'empty_candidate':False}},  # proven by failed copies
            {'row':2,'column':2,'status':'Empty','visual':{'empty_candidate':True}}]}  # plain empty: not stored
        self.cache.remember('4',snapshot,self.image,'calibration')
        empty=lambda:self.cache.reusable_empty('4',self.image,self.image,self.visual,'calibration')
        self.assertEqual(empty(),{(2,1)})
        self.assertFalse(self.cache.reusable_empty('4',self.image,self.image,self.visual,'changed calibration'))
        changed=self.image.copy(); changed.setPixelColor(10,60,QColor(90,90,90))  # inside cell (2,1)
        self.assertFalse(self.cache.reusable_empty('4',self.image,changed,self.visual,'calibration'))
        self.visual[(2,1)]['stable']=False
        self.assertFalse(empty())
        self.visual[(2,1)]['stable']=True
        self.cache.invalidate('4',2,1)
        self.assertFalse(empty())

    def test_geometry_change_resume_and_other_tab_cannot_reuse(self):
        self.assertFalse(self.cache.reusable('3',self.image,self.image,self.visual,'changed calibration'))
        self.assertFalse(self.cache.reusable('4',self.image,self.image,self.visual,'calibration'))
        self.assertFalse(StockReadCache().reusable('3',self.image,self.image,self.visual,'calibration'))

    def test_scan_copies_only_invalidated_item_and_still_checks_guard(self):
        self.cache.invalidate('3',1,2)
        reader=Mock();reader.read.return_value=self.raw
        grid=Grid((100,100),(650,650))
        scan=new_snapshot('3',grid,[(1,1),(1,2),(1,3)])
        scan_cells(reader,scan,cached_raw=self.reuse())
        reader.read.assert_called_once_with(grid.point(1,2))
        self.assertEqual(reader._check.call_count,2)
        self.assertTrue(all(r['status']=='Read' for r in scan['records']))
        reader._check.side_effect=CraftCancelled('Stopped')
        with self.assertRaises(CraftCancelled):scan_cells(reader,new_snapshot('3',grid,[(1,1)]),cached_raw=self.reuse())

    def test_transfer_invalidates_before_any_pickup_even_on_failure(self):
        s={'transfer_setup':{'point':[900,500]},'transfer_session':{'source':{'tab':'3','row':1,'column':2,'x':150,'y':100}}}
        live=LiveRefill(s,threading.Event());live.scan_cache=self.cache
        live.adopt=Mock(side_effect=BackendError('No focus'))
        with self.assertRaises(BackendError):live.transfer(1,Mock())
        self.assertNotIn((1,2),self.reuse())


class ScheduleEfficiencyTests(unittest.TestCase):
    def engine(self):
        s=state();s['workflow_config'].update(account='me',refill=False)
        engine=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock(),clock=lambda:1000)
        engine.scan=Mock(return_value=snapshot())
        return s,engine

    def test_no_repeat_merchant_scan_within_a_minute(self):
        s,e=self.engine()
        with patch('craftingexile.workflow_engine.reconcile'),patch('craftingexile.workflow_engine.listing_candidates',return_value=[]):
            e.cycle();e.cycle()
        self.assertEqual([c.args for c in e.scan.call_args_list].count(('merchant',)),1)

    def test_due_listing_overrides_recent_merchant_scan(self):
        s,e=self.engine();e._merchant_checked=995;e.monitor_prices=Mock()
        with patch('craftingexile.workflow_engine.due_listings',return_value=[{}]),patch('craftingexile.workflow_engine.listing_candidates',return_value=[]):e.cycle()
        self.assertTrue(e.monitor_prices.called)

    def test_matching_product_quotes_share_short_cache_but_not_changed_policy(self):
        s,e=self.engine();p=s['catalog']['products'][0]
        currency=s['workflow_config']['policies'][p['id']]['currency']
        e.market.search.return_value={'amount':'100','currency':currency,'product_id':p['id'],'checked':1000}
        raw=cluster()
        e.quote(p,raw);e.quote(p,raw.replace('Adds 5 Passive Skills','Adds 4 Passive Skills'))
        self.assertEqual(e.market.search.call_count,1)
        s['workflow_config']['policies'][p['id']]['minimum']='90'
        e.quote(p,raw);self.assertEqual(e.market.search.call_count,2)
        e.clock=lambda:1091
        e.market.search.return_value['checked']=1091
        e.quote(p,raw);self.assertEqual(e.market.search.call_count,3)


if __name__=='__main__':unittest.main()
