import base64
import copy
import ctypes
import gzip
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtWidgets import QApplication
from craftingexile.workflow import initialize, startup, settings_issues, reconcile, record_listing, can_manual_craft
from craftingexile.workflow_market import price_action, offers_from_response, trade_url, decode_search, MarketUnavailable
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_input import RAWINPUTHEADER, RAWMOUSE, RAWKEYBOARD, physical_reason
from craftingexile.merchant import classify
from craftingexile.workflow_live import recovered_item
from craftingexile.workflow_vision import empty_interior,text_point,label_matches
from test_inventory_listing import state_for_listing


def state():
    value=state_for_listing(); initialize(value)
    value['schema']=1
    return value


def snapshot(raw=None):
    records=[dict(row=r,column=c,status='Empty',raw='',item=None) for r in range(1,13) for c in range(1,13)]
    if raw: records[0].update(status='Read',raw=raw,item=classify(raw,state()['catalog']))
    return dict(state='Scan finished',records=records)


class PolicyTests(unittest.TestCase):
    def restart_engine(self, phase='dialog_pending'):
        value=state(); value['workflow_config']['sell']=False
        value['workflow'].update(job={'kind':'list'},counts={'Alt':171},attempts={'Alt':172},crafts=4,quotes={'crit':{'checked':1}})
        value['merchant_listing']['phase']=phase
        live=Mock(); persist=Mock()
        engine=WorkflowEngine(value,threading.Event(),persist,live,Mock())
        return value,live,engine

    def test_workflow_restart_recovers_before_scheduling_and_keeps_item_and_spend(self):
        value,live,engine=self.restart_engine()
        def recover(persist,**kwargs):
            self.assertEqual(value['workflow']['quotes'],{'crit':{'checked':1}})
            value['merchant_listing']['phase']='staged'
            return 'Product verified in inventory'
        live.recover.side_effect=recover
        engine.prepare_restart()
        self.assertEqual(value['workflow']['job'],{'kind':'list'})
        self.assertEqual(value['merchant_listing']['phase'],'staged')
        self.assertEqual(value['workflow']['counts'],{'Alt':171})
        self.assertEqual(value['workflow']['attempts'],{'Alt':172})
        self.assertEqual(value['workflow']['crafts'],4)
        self.assertEqual(value['workflow']['quotes'],{})
        live.listing_transfer.assert_not_called()
        live.craft.assert_not_called()

    def test_failed_restart_does_not_drop_job_or_repeat_transfer(self):
        value,live,engine=self.restart_engine()
        before=copy.deepcopy(value['merchant_listing'])
        # Old decimal intent is normalized to a supported whole merchant price.
        from craftingexile.merchant_listing import merchant_price_spec
        before['price']=merchant_price_spec(before['price']['amount'],before['price']['currency'])
        live.recover.side_effect=RuntimeError('Price dialog still open')
        with self.assertRaisesRegex(RuntimeError,'Price dialog'): engine.prepare_restart()
        self.assertEqual(value['merchant_listing'],before)
        self.assertEqual(value['workflow']['job'],{'kind':'list'})
        live.listing_transfer.assert_not_called()
        self.assertTrue(value['workflow']['quotes'])

    def test_restart_cancelled_during_recovery_does_not_start_schedule(self):
        value,live,engine=self.restart_engine()
        live.recover.side_effect=lambda persist,**kwargs: engine.stop.set() or 'Checked'
        with self.assertRaisesRegex(RuntimeError,'cancelled'): engine.prepare_restart()
        self.assertTrue(value['workflow']['quotes'])
        self.assertIsNotNone(value['workflow']['job'])

    def test_workflow_capture_provider_never_enters_gdi(self):
        from craftingexile.inventory_capture import capture_rect
        from types import SimpleNamespace
        from PySide6.QtGui import QImage
        result=QImage(60,20,QImage.Format.Format_RGB32)
        reader=SimpleNamespace(_check=Mock(),capture_provider=Mock(return_value=result))
        api=SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda:1))
        with patch('craftingexile.inventory_capture._api',return_value=api),patch('craftingexile.inventory_capture.game_rect',return_value=[0,0,1920,1080]),patch('craftingexile.inventory_capture.cursor_position',return_value=(800,800)),patch('craftingexile.inventory_capture.window_under_point',return_value=1),patch('craftingexile.inventory_capture.ctypes.WinDLL') as gdi:
            image,bounds=capture_rect(reader,(10,20,60,20))
            self.assertEqual(image,result);gdi.assert_not_called()
            reader.capture_provider.assert_called_once_with((10,20,60,20))

    def test_dxgi_exception_has_no_fallback(self):
        from craftingexile.workflow_capture import DesktopCapture
        from types import SimpleNamespace
        cap=DesktopCapture(dict(origin=[-1920,0],size=[1920,1080]),threading.Event())
        cap.output=SimpleNamespace(update_desc=lambda:None,desc=SimpleNamespace(DesktopCoordinates=SimpleNamespace(left=-1920,top=0,right=0,bottom=1080)))
        cap.camera=Mock();cap.camera.grab.side_effect=RuntimeError('device lost')
        with self.assertRaisesRegex(RuntimeError,'no GDI fallback'): cap((-1900,20,60,20))
        self.assertEqual(cap.camera.grab.call_count,1)

    def test_joined_ocr_line_finds_whole_label_without_fuzzy_matching(self):
        words=[dict(text='Faustus',rect=[20,10,60,16]),dict(text='Stash',rect=[140,10,40,16])]
        lines=[dict(text='Faustus Stash',rect=[20,10,160,16],words=words)]
        self.assertEqual(text_point(lines,'Faustus'),(50,18))
        with self.assertRaises(RuntimeError): text_point(lines,'Faust')
        with self.assertRaises(RuntimeError): text_point(lines+lines,'Faustus')

    def test_saved_label_requires_visible_matching_letters(self):
        from PySide6.QtGui import QImage,QPainter,QColor
        from craftingexile.inventory_vision import encode_image
        image=QImage(80,25,QImage.Format.Format_RGB32); image.fill(QColor(0,0,0))
        painter=QPainter(image);painter.fillRect(12,7,45,12,QColor(220,220,220));painter.end()
        encoded=encode_image(image)
        self.assertTrue(label_matches(encoded,image))
        hidden=image.copy();hidden.fill(QColor(0,0,0))
        self.assertFalse(label_matches(encoded,hidden))
        self.assertFalse(label_matches(encoded,image.scaled(90,25)))

    def test_navigation_retries_transient_missing_text_without_clicking(self):
        from craftingexile.workflow_live import LiveWorkflow
        from craftingexile.workflow_vision import ObservationError
        from PySide6.QtGui import QImage
        live=LiveWorkflow.__new__(LiveWorkflow);live.state=dict(workflow_config={});live.bounds=[0,0,1920,1080]
        live.viewport=dict(origin=[0,0]);live.last_ocr_image=QImage(100,40,QImage.Format.Format_RGB32)
        found=[dict(text='Faustus',rect=[5,8,60,16])]
        live.words=Mock(side_effect=[([], (0,0)),(found,(0,0)),(found,(0,0))])
        live.alternate_words=Mock(side_effect=ObservationError('Text not found: Faustus'))
        reader=Mock()
        self.assertEqual(live.target(reader,'Faustus',(0,0,100,40)),(35,16))
        reader.click_once.assert_not_called()
        self.assertIn('Faustus',live.state['workflow_config']['navigation_anchors'])

    def test_navigation_does_not_retry_user_cancellation(self):
        from craftingexile.workflow_live import LiveWorkflow
        from craftingexile.windows import CraftCancelled
        live=LiveWorkflow.__new__(LiveWorkflow);live.state=dict(workflow_config={})
        live.words=Mock(side_effect=CraftCancelled('Paused'))
        with self.assertRaises(CraftCancelled): live.target(Mock(),'Faustus',(0,0,100,40))
        self.assertEqual(live.words.call_count,1)

    def test_focus_waits_for_activation_without_attaching_input_queues(self):
        from craftingexile.workflow_live import focus_game
        from craftingexile.windows import BackendError
        api=Mock();api.candidates.return_value=[10];api.geometry.return_value=([0,0,1920,1080],True,False);api.foreground.return_value=10
        with patch('craftingexile.workflow_live.WindowFocus',return_value=api),patch('craftingexile.workflow_live.focus_preserving_geometry',side_effect=BackendError('Windows did not allow game focus')),patch('craftingexile.workflow_live.time.sleep'),patch('craftingexile.workflow_live._api') as winapi:
            self.assertEqual(focus_game([0,0,1920,1080]),10)
            winapi.assert_not_called()

    def test_empty_cell_with_adjacent_tint_on_border(self):
        from test_inventory_vision import empty_image,profile_for,GRID,BOUNDS
        from PySide6.QtGui import QPainter,QColor
        from craftingexile.inventory_vision import compare_grid
        base=empty_image(); current=base.copy(); painter=QPainter(current)
        painter.fillRect(3,54,44,2,QColor(22,22,44)); painter.end()
        profile=profile_for(base)
        self.assertFalse(compare_grid(profile,current,current,GRID,BOUNDS)[(2,1)]['empty_candidate'])
        self.assertTrue(empty_interior(profile,current,current,GRID,BOUNDS,2,1))

    def test_border_fallback_rejects_occupied_or_moving_cells(self):
        from test_inventory_vision import empty_image,profile_for,occupied,GRID,BOUNDS
        base=empty_image(); item=occupied(base,2,1); profile=profile_for(base)
        self.assertFalse(empty_interior(profile,item,item,GRID,BOUNDS,2,1))
        self.assertFalse(empty_interior(profile,base,item,GRID,BOUNDS,2,1))

    def test_border_fallback_rejects_small_central_object(self):
        from test_inventory_vision import empty_image,profile_for,GRID,BOUNDS
        from PySide6.QtGui import QPainter,QColor
        base=empty_image(); current=base.copy(); painter=QPainter(current)
        painter.fillRect(22,72,5,5,QColor(50,50,50)); painter.end()
        self.assertFalse(empty_interior(profile_for(base),current,current,GRID,BOUNDS,2,1))

    def test_first_price_ties_floor_and_wait(self):
        self.assertEqual(price_action(None,5,2,0),'5')
        self.assertEqual(price_action(None,1,2,0),'2')
        self.assertIsNone(price_action(5,5,1,899))
        self.assertEqual(price_action(5,5,1,900),'4')
        self.assertIsNone(price_action(4,5,1,900))
        self.assertEqual(price_action(9,5,4.5,900),'4.5')
        self.assertIsNone(price_action(4.5,4,4.5,900))
        self.assertEqual(price_action(1,4,2,900),'2')

    def test_invalid_prices_never_become_free_listings(self):
        for value in ('NaN','Infinity','-1','0','',None,'10000000'):
            with self.assertRaises(ValueError): price_action(None,5,value,0)

    def test_own_listings_and_nonmerchant_offers_excluded(self):
        def entry(name,amount,fee=1,currency='chaos'):
            return dict(id=name,listing=dict(account=dict(name=name),price=dict(amount=amount,currency=currency),fee=fee))
        data=dict(result=[entry('Me#1234',1),entry('Other',5),entry('Cheap',1,None),entry('Wrong',1,1,'divine'),entry('Invalid',0)])
        self.assertEqual(offers_from_response(data,'me#1234','chaos'),[dict(id='Other',amount='5',currency='chaos')])
        with self.assertRaises(MarketUnavailable): offers_from_response(data,'','chaos')

    def test_current_trade_urls_preserve_query(self):
        query=dict(stats=[],type='Medium Cluster Jewel')
        token=base64.urlsafe_b64encode(gzip.compress(json.dumps(query).encode())).decode().rstrip('=')
        league,search=trade_url('https://www.pathofexile.com/trade/search/Covens/'+token)
        self.assertEqual(league,'Covens'); self.assertEqual(decode_search(search),dict(query=query))
        with self.assertRaises(ValueError): trade_url('https://evil.example/trade/search/Covens/123')

    def test_start_requires_floors_and_account(self):
        value=state(); issues=settings_issues(value)
        self.assertTrue(any('minimum' in i for i in issues)); self.assertIn('Enter your trade account name',issues)

    def test_restart_never_resumes_and_invalidates_sale_inference(self):
        value=state(); value['workflow'].update(status='running',epoch=8)
        startup(value)
        self.assertEqual(value['workflow']['status'],'paused'); self.assertEqual(value['workflow']['epoch'],9)

    def test_missing_listing_is_sold_once_after_complete_scan(self):
        value=state(); s=value['merchant_listing']; s['verified_raw']=s['raw']+'\n--------\nNote: ~b/o 2.5 divine'
        record_listing(value,s,100)
        reconcile(value,snapshot(),101); self.assertEqual(value['workflow']['sales'][0]['status'],'sold')
        reconcile(value,snapshot(),102); self.assertEqual(len(value['workflow']['sales']),1)
        reconcile(value,snapshot(),103); self.assertEqual(value['workflow']['sales'][0]['status'],'sold')

    def test_missing_after_pause_is_also_treated_as_sale(self):
        value=state(); record_listing(value,value['merchant_listing'],100); value['workflow']['epoch']+=1
        reconcile(value,snapshot(),101); reconcile(value,snapshot(),104)
        self.assertEqual(value['workflow']['sales'][0]['status'],'sold')

    def test_unread_scan_never_changes_ledger(self):
        value=state(); record_listing(value,value['merchant_listing'],100); before=copy.deepcopy(value['workflow']['listings'])
        scan=snapshot(); scan['records'][2]['status']='Unread'
        with self.assertRaises(RuntimeError): reconcile(value,scan,104)
        self.assertEqual(before,value['workflow']['listings'])

    def test_manual_price_change_restarts_age(self):
        value=state(); s=value['merchant_listing']; record_listing(value,s,100)
        raw=s['raw']+'\n--------\nNote: ~b/o 4 divine'
        reconcile(value,snapshot(raw),200)
        self.assertEqual(len(value['workflow']['listings']),1)
        self.assertEqual(value['workflow']['listings'][0]['price']['amount'],'4')
        self.assertEqual(value['workflow']['listings'][0]['changed'],200)

    def test_uncertain_transfer_blocks_manual_craft(self):
        value=state(); value['workflow']['job']=dict(kind='list'); value['merchant_listing']['phase']='placement_pending'
        self.assertFalse(can_manual_craft(value)[0])

    def test_currency_attempts_survive_resume(self):
        value=state(); value['craft_config']=dict(total_limit=100,currencies=dict(alteration=dict(limit=90,positions=[[1,2]])))
        value['workflow']['attempts']=dict(alteration=42)
        engine=WorkflowEngine(value,threading.Event(),lambda s:None,Mock(),Mock())
        self.assertEqual(engine.remaining()['total_limit'],58)
        self.assertEqual(engine.remaining()['currencies']['alteration']['limit'],48)
        value['workflow']['attempts']['alteration']=100
        with self.assertRaises(RuntimeError): engine.remaining()

    def test_interrupted_listing_never_repeats_input(self):
        value=state(); value['workflow']['job']=dict(kind='list'); value['merchant_listing']['phase']='placement_pending'
        live=Mock(); engine=WorkflowEngine(value,threading.Event(),lambda s:None,live,Mock())
        with self.assertRaises(RuntimeError): engine.run_job()
        live.recover.assert_called_once()
        live.listing_transfer.assert_not_called()
        live.price_dialog.assert_not_called()

    def test_stop_before_step_sends_no_input(self):
        value=state(); stop=threading.Event(); stop.set(); live=Mock()
        engine=WorkflowEngine(value,stop,lambda s:None,live,Mock())
        with self.assertRaises(RuntimeError): engine.step('Testing')
        self.assertEqual(live.mock_calls,[])

    def test_raw_physical_motion_and_injected_motion_differ(self):
        header=RAWINPUTHEADER(0,48,123,0); mouse=RAWMOUSE(); mouse.lLastX=1
        self.assertEqual(physical_reason(header,bytes(mouse)),'Mouse moved')
        header.hDevice=None; self.assertIsNone(physical_reason(header,bytes(mouse)))
        header.hDevice=123; mouse.lLastX=0; mouse.buttons.ulButtons=1
        self.assertEqual(physical_reason(header,bytes(mouse)),'Mouse button or wheel used')

    def test_keyboard_reason_distinguishes_device_input_from_injection(self):
        key=RAWKEYBOARD();key.VKey=0x1B
        self.assertIsNone(physical_reason(RAWINPUTHEADER(1,48,None,0),bytes(key)))
        self.assertEqual(physical_reason(RAWINPUTHEADER(1,48,123,0),bytes(key)),'Keyboard device: Escape')
        key.Flags=1
        self.assertIsNone(physical_reason(RAWINPUTHEADER(1,48,123,0),bytes(key)))

    def test_recovery_accepts_assigned_finished_product(self):
        value=state(); product=value['catalog']['products'][0]
        session=dict(raw=value['merchant_listing']['raw'],catalog=value['catalog'],assignment=dict(products=[product['id']]))
        self.assertEqual(recovered_item(session,session['raw'])['id'],product['id'])

    def test_recovery_rejects_different_base_level(self):
        value=state(); session=dict(raw=value['merchant_listing']['raw'],catalog=value['catalog'],assignment=dict(products=['life']))
        original=session['raw']
        import re
        changed=re.sub(r'Item Level: \d+','Item Level: 1',original)
        with self.assertRaises(RuntimeError): recovered_item(session,changed)

    def test_recovery_rejects_unassigned_product(self):
        value=state(); session=dict(raw=value['merchant_listing']['raw'],catalog=value['catalog'],assignment=dict(products=[]))
        with self.assertRaises(RuntimeError): recovered_item(session,session['raw'])


class WorkflowUiTests(unittest.TestCase):
    def test_saved_main_positions_drive_workflow_and_total_zero_displays_unlimited(self):
        points=[[101,202],[303,404]]
        self.window.state_data['currencies']['alteration']['positions']=points
        self.window.persist()
        self.assertEqual(self.window.inventory['craft_config']['currencies']['alteration']['positions'],points)
        saved=json.loads((self.path/'inventory.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['craft_config']['currencies']['alteration']['positions'],points)
        page=self.window.workflow_page
        page.limit_total.setValue(0)
        page.limit_spins['alteration'][1].setValue(0)
        page.refresh_limits()
        row=page.limit_spins['alteration'][0]
        self.assertEqual(page.limit_table.item(row,3).text(),'Unlimited')
        self.assertTrue(page.save_limits())
        self.assertEqual(self.window.inventory['workflow_config']['max_currency'],0)

    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.path=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'CRAFTINGEXILE_DATA_DIR':str(self.path/'userdata')}); self.env.start()
        self.feed_patch=patch('craftingexile.monitor_feed.default_feed',return_value=self.path/'monitor-status.json')
        self.feed_patch.start(); self.addCleanup(self.feed_patch.stop)
        (self.path/'inventory.json').write_text(json.dumps(state()))
        from craftingexile.workflow_app import WorkflowWindow
        self.window=WorkflowWindow(self.path/'inventory.json'); self.window.hotkeys.stop(); self.window.guard_timer.stop()

    def tearDown(self):
        self.window.workflow_busy=False; self.window.close(); self.app.processEvents(); self.env.stop(); self.temp.cleanup()

    def test_normal_craft_waits_for_workflow_release(self):
        self.window.workflow_busy=True
        with patch('craftingexile.app.MainWindow.start_run') as start:
            self.window.start_run(True)
            self.assertTrue(self.window.flow_stop.is_set()); start.assert_not_called()
            self.window.flow_finished(); self.app.processEvents(); start.assert_called_once_with(True)
        self.assertEqual(self.window.inventory['workflow']['status'],'paused')

    def test_currency_switch_escape_does_not_pause_workflow(self):
        from test_windows import FakeWindows
        from craftingexile.windows import WindowsBackend
        fake=FakeWindows();stop=self.window.flow_stop
        backend=WindowsBackend({'hold_shift':True,'stop_hotkey':'F8','clipboard_timeout':.01},
            {'alteration':{'positions':[(10,20)]},'augmentation':{'positions':[(30,40)]}},(100,200),stop)
        self.window.workflow_busy=True
        geometry=([0,0,1920,1080],True,False)
        self.window.flow_guard=(1,geometry)
        self.window.monitor=Mock()
        escapes=[]
        def interrupt(event):
            if event[:3]==('key',0x1B,True):
                escapes.append(event);self.window.guard_tick()
        fake.hook=interrupt
        with patch('craftingexile.windows._api',return_value=fake),patch('craftingexile.windows.foreground_is_game',return_value=True),patch('craftingexile.inventory_setup.WindowFocus') as focus,patch.object(backend,'_clipboard_clear',side_effect=fake.clear),patch.object(backend,'_clipboard_text',side_effect=lambda:fake.clipboard),patch.object(backend,'_wait',side_effect=lambda *a,**kw:backend._check()):
            focus.return_value.geometry.return_value=geometry
            backend.apply_currency('alteration');backend.read_item();backend.confirm_action('alteration')
            backend.apply_currency('augmentation');backend.read_item();backend.confirm_action('augmentation')
            self.assertTrue(escapes)
            self.assertFalse(stop.is_set())
            self.assertEqual(self.window.pause_reason,'')
            backend.release_all()
        self.window.monitor.close();self.window.monitor=None

    def test_f8_guard_still_stops_with_specific_reason(self):
        self.window.workflow_busy=True;self.window.flow_guard=(1,([0,0,1920,1080],True,False))
        with patch('craftingexile.windows._api') as api,patch('craftingexile.windows.key_pressed',side_effect=lambda key:key=='F8'):
            api.return_value.user32.GetForegroundWindow.return_value=1
            self.window.guard_tick()
        self.assertTrue(self.window.flow_stop.is_set())
        self.assertEqual(self.window.pause_reason,'F8 stop signal detected')

    def test_device_escape_still_pauses_the_workflow(self):
        self.window.workflow_busy=True
        key=RAWKEYBOARD();key.VKey=0x1B
        reason=physical_reason(RAWINPUTHEADER(1,48,123,0),bytes(key))
        self.window.pause_workflow(reason)
        self.assertTrue(self.window.flow_stop.is_set())
        self.assertEqual(self.window.pause_reason,'Keyboard device: Escape')

    def test_missing_floors_block_start_without_game_input(self):
        with patch('craftingexile.workflow_app.warn') as warning,patch.object(self.window,'launch_workflow') as launch:
            self.window.resume_workflow(); warning.assert_called_once(); launch.assert_not_called()

    def test_restart_requires_clear_cursor_and_uses_guarded_launch(self):
        self.window.inventory['workflow_config']['sell']=False
        self.window.workflow_page.sell.setChecked(False)  # 1.0.28: Restart saves the visible settings
        self.window.inventory['workflow']['job']={'kind':'list'}
        with patch('craftingexile.workflow_app.warn') as warning,patch.object(self.window,'launch_workflow') as launch:
            self.window.restart_workflow(); warning.assert_called_once(); launch.assert_not_called()
            self.window.workflow_page.cursor_clear.setChecked(True)
            self.window.workflow_page.restart.click()
            launch.assert_called_once_with(False,restart=True)

    def test_restart_cannot_overlap_an_input_worker(self):
        self.window.workflow_busy=True
        self.window.workflow_page.refresh(self.window.inventory)
        self.assertFalse(self.window.workflow_page.restart.isEnabled())
        with patch.object(self.window,'launch_workflow') as launch:
            self.window.restart_workflow(); launch.assert_not_called()

    def test_workflow_launch_snapshots_current_app_randomization(self):
        wanted=dict(random_delay=True,random_click_position=True,click_radius=7)
        self.window.state_data['settings'].update(wanted)
        with patch('craftingexile.workflow_app.QTimer.singleShot'):
            self.window.launch_workflow(False)
        self.assertEqual(self.window.inventory['workflow_config']['input_settings'],wanted)
        saved=json.loads((self.path/'inventory.json').read_text())
        self.assertEqual(saved['workflow_config']['input_settings'],wanted)
        self.window.state_data['settings']['random_delay']=False
        self.assertTrue(self.window.inventory['workflow_config']['input_settings']['random_delay'])

    def test_craft_timing_defaults_to_stable_and_logs_fixed_delays(self):
        page=self.window.workflow_page
        self.assertEqual(page.craft_timing.currentData(),'stable')
        self.window.state_data['settings'].update(click_delay=.01,move_delay=.02)
        with patch('craftingexile.workflow_app.QTimer.singleShot'):
            self.window.launch_workflow(False)
        config=self.window.inventory['workflow_config']
        self.assertEqual(config['craft_timing'],'stable')
        self.assertEqual(config['craft_timings'],dict(click_delay=.01,move_delay=.02))
        self.assertIn('Craft timing: stable (action 0.08 s, post-move 0.12 s)',
                      [e['message'] for e in self.window.inventory['workflow']['events']])

    def test_craft_timing_choice_persists_and_snapshots_settings_at_launch(self):
        page=self.window.workflow_page
        page.craft_timing.setCurrentIndex(page.craft_timing.findData('mine'))
        self.assertTrue(page.save())
        saved=json.loads((self.path/'inventory.json').read_text())
        self.assertEqual(saved['workflow_config']['craft_timing'],'mine')
        self.window.state_data['settings'].update(click_delay=.01,move_delay=.02)
        with patch('craftingexile.workflow_app.QTimer.singleShot'):
            self.window.launch_workflow(False)
        saved=json.loads((self.path/'inventory.json').read_text())
        self.assertEqual(saved['workflow_config']['craft_timings'],dict(click_delay=.01,move_delay=.02))
        self.assertIn('Craft timing: your Settings (action 0.01 s, post-move 0.02 s)',
                      [e['message'] for e in saved['workflow']['events']])
        # Later Settings edits apply at the next Resume, not mid-run.
        self.window.state_data['settings']['move_delay']=.5
        self.assertEqual(self.window.inventory['workflow_config']['craft_timings']['move_delay'],.02)
        page.craft_timing.setCurrentIndex(0); page.load()
        self.assertEqual(page.craft_timing.currentData(),'mine')

    def test_product_settings_persist(self):
        row=self.window.workflow_page.rows[0]; row[4].setText('80'); row[5].setCurrentIndex(0)
        self.window.workflow_page.save()
        value=json.loads((self.path/'inventory.json').read_text())
        self.assertEqual(value['workflow_config']['policies'][row[0]]['minimum'],'80')

    def test_workflow_navigation_keeps_recipe(self):
        before=self.window.recipe()
        for i in (5,0,1,5): self.window.show_workspace(i)
        self.assertEqual(self.window.recipe(),before)

    def test_listing_timer_keeps_running_while_paused_without_game_input(self):
        page=self.window.workflow_page
        value=self.window.inventory
        record_listing(value,value['merchant_listing'],100)
        value['workflow']['status']='paused'
        with patch('craftingexile.workflow_app.time.time',return_value=940):
            page.refresh(value)
        page.tabs.setCurrentIndex(4)
        self.assertEqual(page.listings.item(0,4).text(),'01:00')
        with patch('craftingexile.workflow_app.time.time',return_value=1001):
            page.tick_listings()
        self.assertEqual(page.listings.item(0,4).text(),'Due on resume')
        self.assertTrue(page.listing_timer.isActive())
        self.assertFalse(self.window.workflow_busy)
        self.assertEqual(value['workflow']['listings'][0]['price_checked'],100)

    def test_limits_remain_editable_with_paused_item(self):
        page=self.window.workflow_page;value=self.window.inventory
        from craftingexile.inventory_craft import default_config
        value['craft_config']=default_config()
        for entry in value['craft_config']['currencies'].values(): entry['positions']=[[10,20]]
        for entry in self.window.state_data['currencies'].values(): entry['positions']=[[10,20]]
        page.load_limits()
        value['workflow'].update(status='paused',job={'kind':'craft'},attempts={'alteration':1000})
        before=copy.deepcopy(value.get('transfer_session'))
        page.refresh(value)
        self.assertTrue(page.manager.isEnabled())  # 1.0.28: opens edit-only with a paused item
        self.assertTrue(page.limits_page.isEnabled())
        row,spin=page.limit_spins['alteration'];spin.setValue(5000)
        page.limit_total.setValue(10000)
        with patch.object(self.window,'launch_workflow') as launch:
            page.save_limits_button.click();launch.assert_not_called()
        self.assertEqual(page.limit_table.item(row,3).text(),'4000')
        self.assertEqual(self.window.state_data['currencies']['alteration']['limit'],5000)
        self.assertEqual(value['craft_config']['currencies']['alteration']['limit'],5000)
        self.assertEqual(value.get('transfer_session'),before)
        self.assertEqual(value['workflow']['job'],{'kind':'craft'})
        saved=json.loads(self.window.inventory_path.read_text())
        self.assertEqual(saved['workflow']['attempts']['alteration'],1000)
        self.window.workflow_busy=True;page.refresh(value)
        self.assertFalse(page.limits_page.isEnabled())
        self.window.workflow_busy=False

    def test_positions_limit_save_updates_workflow_while_item_is_paused(self):
        page=self.window.workflow_page
        self.window.inventory['workflow'].update(status='paused',job={'kind':'craft'},attempts={'alteration':1000})
        self.window.inventory['craft_config']['currencies']['alteration']['limit']=1000
        self.window.state_data['currencies']['alteration']['limit']=0
        before=copy.deepcopy(self.window.inventory.get('transfer_session'))
        self.window.persist()
        self.assertEqual(self.window.inventory['craft_config']['currencies']['alteration']['limit'],0)
        self.assertEqual(page.limit_spins['alteration'][1].value(),0)
        self.assertEqual(self.window.inventory.get('transfer_session'),before)

    def test_sold_items_tab_shows_each_sale_and_separate_totals(self):
        from craftingexile.merchant_listing import price_spec
        from craftingexile.inventory import now
        value=self.window.inventory
        value['workflow']['sales']=[dict(id=str(i),product_id='life',name='Jewel '+str(i),time=now(),status='sold',price=price_spec(amount,currency))
                                   for i,(amount,currency) in enumerate((('108','chaos'),('2.5','divine')))]
        page=self.window.workflow_page;page.refresh(value);page.tabs.setCurrentWidget(page.sales_page)
        self.assertEqual(page.tabs.tabText(page.tabs.indexOf(page.sales_page)),'Sold items')
        self.assertEqual(page.sales_table.rowCount(),2)
        self.assertIn('108 Chaos',page.sales_totals.text());self.assertIn('2.5 Divine',page.sales_totals.text())
        self.window.inventory['workflow'].update(job=None,suspended_craft={'kind':'craft'})
        page.refresh(value)
        self.assertFalse(page.new_session.isEnabled());self.assertTrue(page.manager.isEnabled())  # edit-only

    def test_long_status_does_not_change_window_size(self):
        self.window.show(); self.app.processEvents(); before=self.window.size()
        self.window.inventory['workflow']['reason']='A very long failed clipboard observation. '*100
        self.window.workflow_page.refresh(self.window.inventory); self.app.processEvents()
        self.assertEqual(self.window.size(),before)


if __name__=='__main__': unittest.main()
