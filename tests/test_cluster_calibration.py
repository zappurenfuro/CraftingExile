import copy
import json
import os
import threading
import time
import unittest
from unittest.mock import patch, Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QPointF, QEvent, QCoreApplication
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from craftingexile.cluster_calibration import (ClusterCalibration, ScreenshotPicker,
    calibration, calibration_issues, detect_viewport, validate_viewport, perform_calibration,
    guard_inputs, _complete_snapshot)
from craftingexile.inventory_vision import encode_image
from craftingexile.onboarding import new_inventory
from craftingexile.storage import default_state


VIEWPORT = dict(origin=[-1920, 0], size=[1920, 1080], bounds=[-1928, -8, 8, 1048], detected='fixture')
BASE_RAW = ('Item Class: Jewels\nRarity: Normal\nMedium Cluster Jewel\n--------\nItem Level: 83\n--------\n'
            'Adds 5 Passive Skills (enchant)\n1 Added Passive Skill is a Jewel Socket (enchant)\n'
            'Added Small Passive Skills grant: Minions have 12% increased maximum Life (enchant)\n')


def picture(width=1920, height=1080):
    image = QImage(width, height, QImage.Format.Format_RGB32); image.fill(QColor('#19191b'))
    return encode_image(image)


def colored_picture(width, height, color):
    image = QImage(width, height, QImage.Format.Format_RGB32); image.fill(QColor(color))
    return encode_image(image)


def empty_snapshot():
    return dict(state='Scan finished', records=[dict(row=r, column=c, status='Empty')
                for r in range(1, 13) for c in range(1, 13)])


class Owner(QWidget):
    def __init__(self):
        super().__init__(); self.inventory = new_inventory(); self.state_data = default_state()
        self.running = self.workflow_busy = False; self.active_capture = None; self.fail = False; self.changes = 0

    def cluster_save(self):
        json.dumps(self.inventory); json.dumps(self.state_data)
        return not self.fail

    def cluster_changed(self): self.changes += 1


def complete_calibration(owner, currencies=('alteration', 'regal'), base_raw=BASE_RAW):
    """Injected evidence fixture, never a live game check. Returns owned widgets.

    Exercises the same GUI result/approval paths as the capture workers, so a
    coordinator test can continue from a completely fresh profile. The caller
    must delete the returned widgets before QApplication shutdown.
    """
    from craftingexile.inventory_transfer import setup_geometry
    from craftingexile.inventory_vision import grid_rect
    from craftingexile.merchant import identity_regions
    from craftingexile.inventory import Grid
    from craftingexile.inventory import now
    widgets = [ClusterCalibration(owner, kind) for kind in ('game', 'stash', 'currency', 'merchant', 'stock')]
    game, stash, currency, merchant, stock = widgets
    frame = dict(image=picture(), viewport=copy.deepcopy(VIEWPORT))
    game.apply_result('window', frame)
    stash.frame = copy.deepcopy(frame)
    for step, point in (('first', [-1880, 181]), ('last', [-1312, 746]), ('point', [-500, 625]), ('neutral', [-900, 870])):
        stash.store_point(step, point)
    grid = copy.deepcopy(owner.inventory['grid']); bounds = copy.deepcopy(VIEWPORT['bounds'])
    rectangle = grid_rect(Grid(tuple(grid['first']), tuple(grid['last'])))
    def profile(id):
        return dict(id=id, version=1, captured='injected test evidence', accepted=False, verified=False,
                    grid=copy.deepcopy(grid), window_rect=bounds, image=picture(*rectangle[2:]))
    def approve(widget, task, result):
        widget.saved.setdefault('steps', {})[widget.kind] = task
        widget.apply_result(task, result); widget.accept_candidate()
        if widget.candidate is not None: raise AssertionError(widget.status.text())
    approve(stash, 'empty_3', dict(candidate=profile('fixture-bases'), empty_snapshot=empty_snapshot()))
    _, point, neutral, slot_rect = setup_geometry(owner.inventory)
    approve(stash, 'slot', dict(candidate=dict(image=picture(*slot_rect[2:]), rect=list(slot_rect),
        point=list(point), neutral=list(neutral), grid=grid, window_rect=bounds, accepted=False)))
    for key, point, color in (('3', [-1860, 138], '#604020'), ('4', [-1750, 138], '#306050'), ('currency', [-1650, 138], '#404080')):
        if key == '4': approve(stash, 'empty_4', dict(candidate=profile('fixture-results'), empty_snapshot=empty_snapshot()))
        approve(stash, 'tab_'+key, dict(candidate=dict(image=colored_picture(rectangle[2], 24, color),
            point=point, rect=[rectangle[0], 126, rectangle[2], 24], grid=grid, window_rect=bounds, accepted=False)))
    currency.set_required_currencies(currencies); currency.frame = copy.deepcopy(frame)
    for key in currencies:
        currency.saved.setdefault('steps', {})['currency'] = 'currency:'+key
        currency.apply_result('currency:'+key, dict(currency=key, evidence=dict(point=[-1800, 300], window_rect=bounds,
            count=100, name=__import__('craftingexile.storage', fromlist=['CURRENCIES']).CURRENCIES[key][0], checked='injected test evidence')))
    if owner.inventory['workflow_config'].get('sell'):
        merchant.frame = copy.deepcopy(frame)
        for step, point in (('merchant_first', grid['first']), ('merchant_last', grid['last']), ('merchant_neutral', [-900, 870])):
            merchant.store_point(step, point)
        config = owner.inventory['merchant']
        identity = dict(grid=copy.deepcopy(config['grid']), window_rect=bounds, accepted=False)
        for key, rect in identity_regions(config).items():
            identity[key] = dict(rect=rect, image=colored_picture(rect[2], rect[3], '#604020' if key == 'title' else '#306050'))
        approve(merchant, 'merchant_identity', {'candidate': identity})
        empty = profile('fixture-merchant'); empty['scope'] = 'merchant:5'
        approve(merchant, 'merchant_empty', dict(candidate=empty, empty_snapshot=empty_snapshot()))
    mixed = empty_snapshot(); mixed['records'][0].update(status='Read', raw=base_raw)
    mixed.update(grid=grid, reference_id='fixture-bases', visual_audit={'passed': True, 'note': 'Injected passing mixed audit'})
    stock.apply_result('audit', {'snapshot': mixed})
    snapshots = {key: dict(empty_snapshot(), tab=key, grid=copy.deepcopy(grid), reference_id='fixture-bases',
        finished=now(), scan_mode='fast', advanced_copy=owner.inventory['workflow_config'].get('advanced_copy') is True) for key in ('3', '4')}
    fixture_grid = Grid(tuple(grid['first']), tuple(grid['last']))
    for snapshot in snapshots.values():
        for record in snapshot['records']:
            x, y = fixture_grid.point(record['row'], record['column'])
            record.update(x=x, y=y, checked=now(), raw='', visual={'empty_candidate': True})
    snapshots['3']['records'][0].update(status='Read', raw=base_raw, visual={'empty_candidate': False})
    stock.apply_result('stock', dict(snapshots=snapshots, setup_audit=dict(finished='injected test evidence',
        window_rect=bounds, staging_empty=True, items_moved=0, currency_used=0)))
    if owner.inventory['workflow_config'].get('sell'):
        stock.apply_result('merchant_stock', {'merchant_snapshot': empty_snapshot()})
    return widgets


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = Owner(); self.widgets = []; self.ui = self.make('stash')
        self.owner.inventory['workflow_config']['viewport'] = copy.deepcopy(VIEWPORT)
        calibration(self.owner.inventory)['window_checked'] = copy.deepcopy(VIEWPORT)
        self.ui.frame = dict(viewport=copy.deepcopy(VIEWPORT), image=picture())
        self.ui._show_frame()

    def tearDown(self):
        for widget in self.widgets:
            widget.cancel()
            if widget.worker: widget.worker.wait(3000); self.app.processEvents()
            widget.close(); widget.deleteLater()
        self.owner.close(); self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def make(self, kind, **kwargs):
        widget = ClusterCalibration(self.owner, kind, **kwargs); self.widgets.append(widget); return widget

    def step(self, value):
        self.ui.saved.setdefault('steps', {})[self.ui.kind] = value; self.ui.refresh()

    def geometry(self):
        self.owner.inventory['grid'] = dict(first=[-1880, 181], last=[-1312, 746])
        self.owner.inventory['transfer_setup'] = dict(point=[-500, 625], neutral=[-900, 870])

    def candidate(self, task, extra=None):
        self.geometry(); self.step(task)
        ref = dict(image=picture(620, 616), accepted=False, verified=False,
                   grid=copy.deepcopy(self.owner.inventory['grid']), window_rect=VIEWPORT['bounds'], id='empty-test')
        ref.update(extra or {})
        result = dict(candidate=ref, empty_snapshot=empty_snapshot())
        self.ui.apply_result(task, result)
        return result

    def test_detect_negative_monitor_and_actual_window_geometry(self):
        class API:
            def candidates(self): return [33]
            def geometry(self, hwnd): return VIEWPORT['bounds'], True, False
            def monitor(self, hwnd): return [-1920, 0, 0, 1080]
        result = detect_viewport(API())
        self.assertEqual(result['origin'], [-1920, 0]); self.assertEqual(result['bounds'], VIEWPORT['bounds'])

    def test_unsupported_resolution_and_small_window_have_recovery(self):
        with self.assertRaisesRegex(ValueError, 'Windows Display'):
            validate_viewport(dict(VIEWPORT, size=[2560, 1440]))
        with self.assertRaisesRegex(ValueError, 'maximize'):
            validate_viewport(dict(VIEWPORT, bounds=[-1800, 50, -600, 800]))

    def test_game_evidence_requires_native_check_not_preexisting_config(self):
        self.assertEqual(calibration_issues(self.owner.inventory, 'game'), [])
        calibration(self.owner.inventory).pop('window_checked')
        self.assertTrue(calibration_issues(self.owner.inventory, 'game'))

    def test_picker_letterbox_mapping_negative_origin_and_keyboard(self):
        picker = ScreenshotPicker(); picker.resize(960, 600); picker.set_frame(picture(), [-1920, 0]); picker.show()
        self.app.processEvents()
        self.assertIsNone(picker.screen_point(QPointF(5, 5)))
        self.assertEqual(picker.screen_point(QPointF(480, 300)), [-960, 540])
        picker.select([-960, 540]); QTest.keyClick(picker, Qt.Key.Key_Right)
        self.assertEqual(picker.point, [-959, 540])
        QTest.keyClick(picker, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(picker.point, [-959, 530]); picker.close(); picker.deleteLater()

    def test_native_point_saved_and_dependents_invalidated(self):
        self.owner.inventory['empty_reference'] = {'accepted': True}
        self.ui.store_point('first', [-1880, 181])
        self.assertEqual(self.ui.step, 'last'); self.assertEqual(self.owner.inventory['grid']['first'], [-1880, 181])
        self.assertNotIn('empty_reference', self.owner.inventory)
        self.ui.store_point('last', [-1880, 181])
        self.assertEqual(self.ui.step, 'last'); self.assertIn('Capture', self.ui.status.text())
        self.ui.store_point('last', [-1312, 746]); self.assertEqual(self.ui.step, 'point')

    def test_reject_stale_screenshot_and_outside_game(self):
        self.ui.frame['viewport']['bounds'] = [-1920, 0, 0, 1080]
        self.ui.store_point('first', [-1880, 181]); self.assertEqual(self.ui.step, 'first')
        self.assertIn('older', self.ui.status.text())
        self.ui.frame['viewport'] = copy.deepcopy(VIEWPORT)
        self.ui.store_point('first', [-100, 1070]); self.assertEqual(self.ui.step, 'first')
        self.assertIn('inside', self.ui.status.text())

    def test_atomic_save_failure_restores_positions_and_step(self):
        before = copy.deepcopy(self.owner.inventory); self.owner.fail = True
        self.ui.store_point('first', [-1880, 181]); self.assertEqual(self.owner.inventory, before)
        self.assertIn('could not be saved', self.ui.status.text())

    def test_job_and_run_lock_prevent_capture_and_mutation(self):
        before = copy.deepcopy(self.owner.inventory); self.owner.running = True
        self.ui.store_point('first', [-1880, 181]); self.assertEqual(self.owner.inventory, before)
        self.owner.running = False; self.owner.inventory['workflow']['job'] = {'kind': 'craft'}
        with patch('craftingexile.inventory_setup.focus_preserving_geometry') as focus:
            self.ui.begin('screen'); focus.assert_not_called()
        self.assertIn('recover', self.ui.status.text()); self.assertFalse(self.ui.busy)

    def test_suspended_ready_craft_blocks_calibration(self):
        self.owner.inventory['workflow']['suspended_craft'] = {'kind': 'craft'}
        self.owner.inventory['transfer_session'] = {'phase': 'ready'}
        before = copy.deepcopy(self.owner.inventory)
        with patch('craftingexile.inventory_setup.focus_preserving_geometry') as focus:
            self.ui.begin('screen'); self.ui.store_point('first', [-1880, 181]); focus.assert_not_called()
        self.assertEqual(self.owner.inventory, before)
        self.assertFalse(self.ui.busy); self.assertIn('recover', self.ui.status.text())

    def test_empty_tab_needs_review_and_does_not_mark_audit_verified(self):
        self.candidate('empty_3')
        self.assertNotIn('empty_reference', self.owner.inventory)
        self.ui.accept_candidate()
        self.assertTrue(self.owner.inventory['empty_reference']['accepted'])
        self.assertFalse(self.owner.inventory['empty_reference']['verified'])
        self.assertTrue(self.ui.saved['empty_tabs']['3']['accepted']); self.assertEqual(self.ui.step, 'slot')

    def test_occupied_or_partial_empty_scan_is_rejected(self):
        result = self.candidate('empty_3'); result['empty_snapshot']['records'][0]['status'] = 'Read'
        self.ui.apply_result('empty_3', result); self.ui.accept_candidate()
        self.assertNotIn('empty_reference', self.owner.inventory)
        self.assertEqual(self.ui.step, 'empty_3'); self.assertIn('contain an item', self.ui.status.text())

    def test_second_empty_tab_evidence_is_separate(self):
        self.candidate('empty_3'); self.ui.accept_candidate()
        original = copy.deepcopy(self.owner.inventory['empty_reference'])
        self.candidate('empty_4', {'id': 'results-ref'}); self.ui.accept_candidate()
        self.assertEqual(self.owner.inventory['empty_reference'], original)
        self.assertEqual(self.ui.saved['empty_tabs']['4']['id'], 'results-ref')

    def test_stale_candidate_does_not_overwrite_changed_geometry(self):
        self.candidate('empty_3'); self.owner.inventory['grid']['first'][0] += 1
        self.ui.accept_candidate(); self.assertNotIn('empty_reference', self.owner.inventory)
        self.assertIn('changed', self.ui.status.text())

    def test_currency_verified_name_point_count_and_backups_are_saved(self):
        self.ui = self.make('currency'); self.ui.set_required_currencies(['alteration'])
        self.ui.frame = dict(viewport=copy.deepcopy(VIEWPORT), image=picture())
        for source in (self.owner.state_data, self.owner.inventory['craft_config']):
            source['currencies']['alteration']['positions'] = [[-1700, 300], [-1600, 300]]
        evidence = dict(point=[-1800, 300], window_rect=VIEWPORT['bounds'], count=80, name='Orb of Alteration', checked='fixture')
        self.ui.apply_result('currency:alteration', dict(currency='alteration', evidence=evidence))
        self.assertEqual(self.owner.state_data['currencies']['alteration']['positions'], [[-1800, 300], [-1600, 300]])
        self.assertTrue(self.ui.ready); self.assertIn('image', self.ui.saved['currencies']['alteration'])
        self.owner.state_data['currencies']['alteration']['positions'] = [[-1700, 300]]
        self.assertFalse(self.ui.ready)

    def test_currency_save_failure_rolls_back_both_sources(self):
        self.ui = self.make('currency'); self.ui.set_required_currencies(['regal']); self.owner.fail = True
        before = copy.deepcopy(self.owner.inventory); main = copy.deepcopy(self.owner.state_data)
        self.ui.apply_result('currency:regal', dict(currency='regal', evidence=dict(point=[-1800, 300], window_rect=VIEWPORT['bounds'], count=12)))
        self.assertEqual(self.owner.inventory, before); self.assertEqual(self.owner.state_data, main)

    def test_cancel_countdown_calls_no_backend(self):
        with patch('craftingexile.inventory_setup.focus_preserving_geometry'), patch.object(self.ui, 'backend') as backend:
            self.ui.begin('screen'); self.assertTrue(self.ui.busy); self.assertIs(self.owner.active_capture, self.ui)
            self.assertFalse(self.ui.close_pending()); self.assertIsNone(self.owner.active_capture); backend.assert_not_called()

    def test_focus_failure_never_asks_user_to_race_a_countdown(self):
        from craftingexile.inventory_setup import FocusDenied
        with patch('craftingexile.inventory_setup.focus_preserving_geometry', side_effect=FocusDenied('focus denied')), \
                patch.object(self.ui, 'backend') as backend:
            self.ui.begin('screen')
            self.assertFalse(self.ui.busy)
            self.assertEqual(self.ui.remaining, 0)
            self.assertNotIn('seconds', self.ui.status.text())
            backend.assert_not_called()

    def test_changed_geometry_stops_before_countdown(self):
        from craftingexile.windows import BackendError
        with patch('craftingexile.inventory_setup.focus_preserving_geometry', side_effect=BackendError('geometry changed')):
            self.ui.begin('screen')
        self.assertFalse(self.ui.busy)
        self.assertIn('geometry changed', self.ui.status.text())

    def test_window_check_requests_focus_before_countdown(self):
        game = self.make('game')
        with patch('craftingexile.cluster_calibration.detect_viewport', return_value=VIEWPORT), \
                patch('craftingexile.inventory_setup.focus_preserving_geometry') as focus:
            game.begin('window')
            focus.assert_called_once_with(VIEWPORT['bounds'])
        self.assertTrue(game.busy)
        self.assertEqual(game.timer.interval(), 250)
        self.assertNotIn('Switch to PoE', game.status.text())

    def test_worker_requires_actual_focus_before_capture_or_read(self):
        from craftingexile.inventory_setup import FocusDenied
        with patch('craftingexile.inventory_setup.focus_preserving_geometry', side_effect=FocusDenied('focus denied')), \
                patch('craftingexile.cluster_calibration.capture_screen') as capture, \
                patch('craftingexile.inventory_reader.ReadOnlyReader') as reader:
            with self.assertRaises(FocusDenied):
                perform_calibration(self.owner.inventory, 'screen', threading.Event())
            capture.assert_not_called(); reader.assert_not_called()

    def test_worker_accepts_verified_automatic_handoff(self):
        stop = threading.Event()
        with patch('craftingexile.inventory_setup.focus_preserving_geometry', return_value=12) as focus, \
                patch('craftingexile.inventory_capture.game_rect', return_value=VIEWPORT['bounds']), \
                patch('craftingexile.cluster_calibration.capture_screen', return_value={'image': 'fixture'}) as capture:
            self.assertEqual(perform_calibration(self.owner.inventory, 'screen', stop), {'image': 'fixture'})
            focus.assert_called_once_with(VIEWPORT['bounds'], stop=stop)
            capture.assert_called_once_with(VIEWPORT, stop)

    def test_cancelled_worker_discards_result_and_releases_owner(self):
        started = threading.Event()
        def backend(state, task, stop, emit, point):
            started.set(); stop.wait(2)
            return dict(image=picture(), viewport=copy.deepcopy(VIEWPORT))
        self.ui.backend = backend
        with patch('craftingexile.inventory_setup.focus_preserving_geometry'):
            self.ui.begin('screen'); self.ui.tick(); self.ui.tick(); self.ui.tick()
        self.assertTrue(started.wait(2)); self.assertTrue(self.ui.close_pending())
        self.ui.worker.wait(3000); self.app.processEvents()
        self.assertFalse(self.ui.busy); self.assertIsNone(self.owner.active_capture)
        self.assertIn('Cancelled', self.ui.status.text())

    def test_success_notification_is_sent_after_result_saved_and_capture_released(self):
        events = []
        self.owner.cluster_notify = lambda title, message, **kwargs: events.append(
            (title, kwargs, self.owner.active_capture, bool(self.ui.frame)))
        self.ui.task = 'screen'; self.ui.remaining = 1; self.owner.active_capture = self.ui
        self.ui.guard = guard_inputs(self.owner.inventory)
        self.ui.currency_guard = copy.deepcopy(self.owner.state_data['currencies'])
        self.ui.pending_result = dict(image=picture(), viewport=copy.deepcopy(VIEWPORT))
        self.ui._finished()
        self.assertEqual(events, [('Your picture is ready', {'failed': False}, None, True)])

    def test_failed_save_notifies_error_instead_of_success(self):
        self.owner.fail = True; self.owner.cluster_notify = Mock()
        self.ui.task = 'screen'; self.ui.guard = guard_inputs(self.owner.inventory)
        self.ui.currency_guard = copy.deepcopy(self.owner.state_data['currencies'])
        self.ui.pending_result = dict(image=picture(), viewport=copy.deepcopy(VIEWPORT))
        self.ui._finished()
        self.assertEqual(self.owner.cluster_notify.call_args.args[0], 'Setup needs attention')
        self.assertTrue(self.owner.cluster_notify.call_args.kwargs['failed'])

    def test_cancelled_capture_does_not_send_success_notification(self):
        self.owner.cluster_notify = Mock(); self.ui.stop.set()
        self.ui.pending_result = dict(image=picture(), viewport=copy.deepcopy(VIEWPORT))
        self.ui._finished(); self.owner.cluster_notify.assert_not_called()

    def test_failed_audit_never_marks_ready(self):
        self.geometry(); self.owner.inventory['empty_reference'] = {'verified': True}
        self.ui = self.make('stock')
        self.ui.apply_result('audit', {'snapshot': {'visual_audit': {'passed': False, 'note': 'Need one readable base'}}})
        self.assertFalse(self.owner.inventory['empty_reference']['verified']); self.assertEqual(self.ui.step, 'audit')
        self.assertIn('Need one', self.ui.status.text())

    def test_partial_stock_scan_never_advances(self):
        self.geometry(); self.owner.inventory['empty_reference'] = {'window_rect': VIEWPORT['bounds'], 'id': 'test'}
        self.ui = self.make('stock'); self.step('stock')
        self.ui.apply_result('stock', {'setup_audit': {'finished': 'test', 'staging_empty': True, 'window_rect': VIEWPORT['bounds']}, 'snapshots': {}})
        self.assertEqual(self.ui.step, 'stock'); self.assertNotIn('setup_audit', self.owner.inventory)

    def test_reopen_resumes_saved_step_without_creating_evidence(self):
        self.ui.store_point('first', [-1880, 181]); other = self.make('stash')
        self.assertEqual(other.step, 'last'); self.assertFalse(other.ready)

    def test_currency_reader_checks_stack_name_without_spending(self):
        self.geometry()
        raw = 'Rarity: Currency\nOrb of Alteration\n--------\nStack Size: 80/20\n'
        with patch('craftingexile.inventory_capture.game_rect', return_value=VIEWPORT['bounds']), \
                patch('craftingexile.inventory_setup.focus_preserving_geometry'), \
                patch('craftingexile.inventory_reader.ReadOnlyReader') as reader:
            reader.return_value.read.return_value = raw
            result = perform_calibration(self.owner.inventory, 'currency:alteration', threading.Event(), point=[-1800, 300])
            self.assertEqual(result['evidence']['count'], 80); reader.return_value.apply_currency.assert_not_called()
            reader.return_value._mouse.assert_not_called()
            with self.assertRaisesRegex(Exception, 'does not contain'):
                perform_calibration(self.owner.inventory, 'currency:regal', threading.Event(), point=[-1800, 300])

    def test_complete_fresh_capture_approval_sequence_for_both_sales_modes(self):
        for selling in (False, True):
            self.owner.inventory = new_inventory(); self.owner.inventory['workflow_config']['sell'] = selling
            self.owner.state_data = default_state()
            widgets = complete_calibration(self.owner); self.widgets.extend(widgets)
            for widget in widgets:
                if widget.kind == 'merchant' and not selling: continue
                self.assertTrue(widget.ready, (widget.kind, widget.issues()))
            self.assertTrue(self.owner.inventory['empty_reference']['verified'])
            self.assertEqual(self.owner.inventory['setup_audit']['currency_used'], 0)
            self.assertEqual(self.owner.inventory['setup_audit']['items_moved'], 0)

    def test_empty_backend_reads_all_cells_and_preserves_advanced_copy_mode(self):
        from craftingexile.inventory import Grid
        from craftingexile.inventory_vision import grid_rect
        from craftingexile.windows import ClipboardReadTimeout
        self.geometry(); self.owner.inventory['workflow_config']['advanced_copy'] = True
        grid = self.owner.inventory['grid']; rect = grid_rect(Grid(tuple(grid['first']), tuple(grid['last'])))
        image = QImage(rect[2], rect[3], QImage.Format.Format_RGB32); image.fill(QColor('#263844'))
        with patch('craftingexile.inventory_capture.game_rect', return_value=VIEWPORT['bounds']), \
                patch('craftingexile.inventory_setup.focus_preserving_geometry'), \
                patch('craftingexile.inventory_capture.capture_grid', return_value=(image, VIEWPORT['bounds'])), \
                patch('craftingexile.inventory_reader.ReadOnlyReader') as reader:
            reader.return_value.read.side_effect = ClipboardReadTimeout('empty fixture')
            result = perform_calibration(self.owner.inventory, 'empty_3', threading.Event())
            self.assertEqual(reader.return_value.read.call_count, 144)
            self.assertTrue(reader.call_args.kwargs['advanced_copy'])
            self.assertFalse(result['candidate']['accepted']); self.assertFalse(result['candidate']['verified'])
            self.assertTrue(result['empty_snapshot']['advanced_copy'])
            self.assertTrue(all(r['status'] == 'Empty' for r in result['empty_snapshot']['records']))
            reader.return_value.apply_currency.assert_not_called(); reader.return_value._mouse.assert_not_called()

    def test_game_geometry_change_invalidates_evidence_and_restarts_positions(self):
        widgets = complete_calibration(self.owner); self.widgets.extend(widgets)
        game = widgets[0]; game.saved['steps']['game'] = 'window'
        changed = dict(origin=[0, 0], size=[1920, 1080], bounds=[-8, -8, 1928, 1048], detected='new fixture')
        game.apply_result('window', dict(image=picture(), viewport=changed))
        self.assertNotIn('empty_reference', self.owner.inventory)
        self.assertNotIn('currencies', game.saved)
        self.assertEqual(widgets[1].step, 'first'); self.assertEqual(widgets[4].step, 'audit')

    def test_narrow_action_row_stacks_without_hiding_keyboard_actions(self):
        from PySide6.QtWidgets import QBoxLayout
        self.ui.resize(390, 650); self.ui.show(); self.app.processEvents()
        self.assertEqual(self.ui.actions.direction(), QBoxLayout.Direction.TopToBottom)
        self.assertLessEqual(self.ui.capture.geometry().right(), self.ui.width())
        self.ui.picker.setFocus(); QTest.keyClick(self.ui.picker, Qt.Key.Key_Right)
        self.assertIsNotNone(self.ui.point); self.assertTrue(self.ui.primary.isEnabled())

    def test_inventory_picker_rejects_ground_and_equipment_without_saving(self):
        self.geometry(); self.step('point')
        before = copy.deepcopy(self.owner.inventory)
        for point in ([-900, 650], [-500, 400], [-642, 580]):
            self.ui.store_point('point', point)
            self.assertEqual(self.owner.inventory, before)
            self.assertIn('lower-right inventory grid', self.ui.status.text())
        self.assertIsNotNone(self.ui.picker.highlight)
        self.ui.store_point('point', [-520, 650])
        self.assertEqual(self.owner.inventory['transfer_setup']['point'], [-520, 650])
        self.assertEqual(self.ui.step, 'neutral')

    def test_tab_row_crop_maps_clicks_to_original_screen_coordinates(self):
        self.geometry(); self.step('tab_3'); self.ui.resize(800, 600); self.ui.show(); self.app.processEvents()
        picker = self.ui.picker
        self.assertIsNotNone(picker.view_region)
        picker.setFocus(); QTest.keyClick(picker, Qt.Key.Key_Left)
        self.assertIsNotNone(self.ui.point)
        self.assertTrue(self.ui.primary.isEnabled())
        source, target = picker.source_rect(), picker.target_rect()
        point = [-1800, 145]
        local = QPointF(target.x()+(point[0]-picker.origin[0]-source.x()+.25)*target.width()/source.width(),
                        target.y()+(point[1]-picker.origin[1]-source.y()+.25)*target.height()/source.height())
        self.assertEqual(picker.screen_point(local), point)
        picker.select(point)
        self.assertEqual(self.ui.point, point)
        self.assertTrue(self.ui.primary.isEnabled())

    def test_tab_click_inside_grid_is_rejected_before_countdown(self):
        self.geometry(); self.step('tab_3')
        self.ui.picker.select([-1880, 181])
        self.assertIsNone(self.ui.point); self.assertFalse(self.ui.primary.isEnabled())
        self.assertIn('gold box', self.ui.status.text())
        self.ui.point = [-1880, 181]
        with patch('craftingexile.inventory_setup.focus_preserving_geometry') as focus:
            self.ui.begin('tab_3'); focus.assert_not_called()
        self.assertFalse(self.ui.busy)

    def test_stash_panel_title_is_not_accepted_as_tab_name(self):
        self.geometry(); self.step('tab_3')
        self.ui.picker.select([-1600, 90])
        self.assertIsNone(self.ui.point)
        self.assertFalse(self.ui.primary.isEnabled())
        self.assertIn('gold box', self.ui.status.text())

    def test_tab_review_asks_about_selected_tab_not_empty_area(self):
        self.geometry(); self.step('tab_3')
        self.ui.candidate = {'task': 'tab_3'}
        self.ui.refresh()
        self.assertIn('Bases tab selected', self.ui.instruction.text())
        self.assertNotIn('empty', self.ui.instruction.text())
        self.assertEqual(self.ui.primary.text(), 'Use this tab')
        self.assertIsNone(self.ui.picker.view_region)


if __name__ == '__main__': unittest.main()
