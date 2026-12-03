import copy
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from craftingexile.inventory_setup import FocusDenied, focus_preserving_geometry, validate_setup, capture_setup, scan_stock
from craftingexile.windows import BackendError, CraftCancelled
from test_inventory_refill import refill_state


class FakeFocus:
    def __init__(self):
        self.ids = [12]
        self.bounds = [0, 0, 1920, 1080]
        self.zoomed, self.minimized = True, False
        self.current, self.calls = 7, []
        self.allow = True
        self.resize = False

    def candidates(self): return self.ids
    def geometry(self, hwnd): return (list(self.bounds), self.zoomed, self.minimized)
    def foreground(self): return self.current
    def focus(self, hwnd):
        self.calls.append(hwnd)
        if self.allow: self.current = hwnd
        if self.resize: self.zoomed = False


class FocusClock:
    def __init__(self, on_sleep=lambda clock: None):
        self.elapsed, self.sleeps, self.on_sleep = 0, [], on_sleep

    def __call__(self): return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds
        self.sleeps.append(seconds)
        self.on_sleep(self)


def setup_state():
    state = refill_state()
    state["refill_setup"] = dict(points={k: v["point"] for k, v in state["refill_tabs"].items()},
                                 grid=copy.deepcopy(state["grid"]), window_rect=[0, 0, 1920, 1080])
    return state


class SetupTests(unittest.TestCase):
    def test_focus_keeps_maximized_geometry_and_only_focuses_once(self):
        api = FakeFocus()
        before = api.geometry(12)
        self.assertEqual(focus_preserving_geometry(api.bounds, api), 12)
        focus_preserving_geometry(api.bounds, api)
        self.assertEqual(api.geometry(12), before)
        self.assertEqual(api.calls, [12])

    def test_minimized_changed_and_ambiguous_windows_get_no_focus_call(self):
        for mode in ("minimized", "bounds", "ambiguous", "missing"):
            api = FakeFocus()
            expected = list(api.bounds)
            if mode == "minimized": api.minimized = True
            if mode == "bounds": api.bounds[0] = 10
            if mode == "ambiguous": api.ids = [12, 13]
            if mode == "missing": api.ids = []
            with self.assertRaises(BackendError): focus_preserving_geometry(expected, api)
            self.assertEqual(api.calls, [])

    def test_refused_focus_and_unexpected_geometry_change_stop(self):
        for mode in ("refused", "changed"):
            api = FakeFocus()
            api.allow = mode != "refused"
            api.resize = mode == "changed"
            with self.assertRaises(BackendError): focus_preserving_geometry(api.bounds, api, timeout=0)

    def test_focus_waits_for_delayed_and_null_foreground_without_reactivating(self):
        for initial in (7, 0):
            with self.subTest(initial=initial):
                api = FakeFocus(); api.allow = False; api.current = initial
                def activate(clock):
                    if len(clock.sleeps) == 3: api.current = 12
                clock = FocusClock(activate)
                with patch('craftingexile.inventory_setup.time.monotonic', clock), \
                     patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
                    self.assertEqual(focus_preserving_geometry(api.bounds, api), 12)
                self.assertEqual(api.calls, [12])
                self.assertEqual(len(clock.sleeps), 3)

    def test_focus_denial_is_bounded_and_zero_timeout_never_sleeps(self):
        for timeout in (0, .1):
            with self.subTest(timeout=timeout):
                api = FakeFocus(); api.allow = False; clock = FocusClock()
                with patch('craftingexile.inventory_setup.time.monotonic', clock), \
                     patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
                    with self.assertRaisesRegex(FocusDenied, 'did not allow game focus.*retry'):
                        focus_preserving_geometry(api.bounds, api, timeout=timeout)
                self.assertEqual(api.calls, [12])
                self.assertAlmostEqual(clock.elapsed, timeout)
                if timeout == 0: self.assertEqual(clock.sleeps, [])

    def test_transient_refusal_is_retried_automatically(self):
        api = FakeFocus(); api.allow = False; clock = FocusClock()
        original_focus = api.focus
        def focus(hwnd):
            api.allow = bool(api.calls)
            original_focus(hwnd)
        api.focus = focus
        with patch('craftingexile.inventory_setup.time.monotonic', clock), \
             patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
            self.assertEqual(focus_preserving_geometry(api.bounds, api), 12)
        self.assertEqual(api.calls, [12, 12])
        self.assertLessEqual(clock.elapsed, .3)

    def test_permanent_refusal_stops_after_three_automatic_attempts(self):
        api = FakeFocus(); api.allow = False; clock = FocusClock()
        with patch('craftingexile.inventory_setup.time.monotonic', clock), \
             patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
            with self.assertRaises(FocusDenied) as caught:
                focus_preserving_geometry(api.bounds, api)
        self.assertEqual(api.calls, [12, 12, 12])
        self.assertAlmostEqual(clock.elapsed, 1.5)
        self.assertNotIn('countdown', str(caught.exception))
        self.assertNotIn('Switch to PoE', str(caught.exception))

    def test_geometry_change_before_retry_never_requests_more_activation(self):
        api = FakeFocus(); api.allow = False; expected = list(api.bounds)
        def change(clock):
            if clock.elapsed >= .2: api.bounds[0] = 1
        clock = FocusClock(change)
        with patch('craftingexile.inventory_setup.time.monotonic', clock), \
             patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
            with self.assertRaisesRegex(BackendError, 'geometry changed'):
                focus_preserving_geometry(expected, api)
        self.assertEqual(api.calls, [12])

    def test_geometry_and_window_state_changes_during_focus_wait_are_hard_errors(self):
        for mode in ('movement', 'maximized', 'minimized'):
            with self.subTest(mode=mode):
                api = FakeFocus(); api.allow = False; expected = list(api.bounds)
                def change(clock):
                    if mode == 'movement': api.bounds[0] = 1
                    elif mode == 'maximized': api.zoomed = False
                    else: api.minimized = True
                    api.current = 12
                clock = FocusClock(change)
                with patch('craftingexile.inventory_setup.time.monotonic', clock), \
                     patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
                    with self.assertRaisesRegex(BackendError, 'geometry changed') as caught:
                        focus_preserving_geometry(expected, api)
                self.assertNotIsInstance(caught.exception, FocusDenied)
                self.assertEqual(api.calls, [12])
                self.assertEqual(len(clock.sleeps), 1)

    def test_cancelled_focus_never_requests_activation(self):
        api = FakeFocus(); stop = threading.Event(); stop.set()
        with self.assertRaises(CraftCancelled): focus_preserving_geometry(api.bounds, api, stop=stop)
        self.assertEqual(api.calls, [])

    def test_cancellation_during_focus_wait_stops_after_one_poll(self):
        api = FakeFocus(); api.allow = False; stop = threading.Event()
        clock = FocusClock(lambda clock: stop.set())
        with patch('craftingexile.inventory_setup.time.monotonic', clock), \
             patch('craftingexile.inventory_setup.time.sleep', clock.sleep):
            with self.assertRaises(CraftCancelled): focus_preserving_geometry(api.bounds, api, stop=stop)
        self.assertEqual(api.calls, [12])
        self.assertEqual(len(clock.sleeps), 1)

    def test_setup_rejects_stale_grid_item_cells_duplicate_labels_and_active_item(self):
        for mode in ("grid", "cell", "duplicate", "active", "row"):
            state = setup_state()
            if mode == "grid": state["refill_setup"]["grid"] = {}
            if mode == "cell": state["refill_setup"]["points"]["3"] = [100, 100]
            if mode == "duplicate": state["refill_setup"]["points"]["4"] = [100, 50]
            if mode == "active": state["transfer_session"] = dict(phase="staged")
            if mode == "row": state["refill_setup"]["points"]["4"][1] = 20
            with self.assertRaises(ValueError): validate_setup(state)

    def test_setup_accepts_different_click_heights_on_same_tab_row(self):
        state = setup_state()
        state['refill_setup']['points']['4'][1] += 1
        self.assertEqual(validate_setup(state), state['refill_setup']['points'])

    def test_failed_capture_keeps_previous_references(self):
        state = setup_state()
        previous = copy.deepcopy(state)
        with patch("craftingexile.inventory_setup.TabClickBackend") as backend:
            backend.return_value._check.side_effect = BackendError("focus lost")
            with self.assertRaises(BackendError): capture_setup(state, threading.Event())
            backend.return_value.click_item.assert_not_called()
        self.assertEqual(state, previous)

    def test_stock_check_only_scans_without_crafting_or_transfer(self):
        state = setup_state()
        with patch("craftingexile.inventory_setup.LiveRefill") as factory, patch("craftingexile.inventory_setup.game_rect", return_value=[0, 0, 1920, 1080]):
            live = factory.return_value
            live.scan.side_effect = [dict(state="Scan finished", records=[]), dict(state="Scan finished", records=[])]
            scan_stock(state, threading.Event(), lambda s: None)
            self.assertEqual([call.args[0] for call in live.select.call_args_list], ["3", "4"])
            live.transfer.assert_not_called()
            live.craft.assert_not_called()
            self.assertEqual(state["setup_audit"]["currency_used"], 0)

    def test_preview_confirmation_and_failed_focus_prevent_worker_start(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.inventory_app import InventoryWindow
        from craftingexile.storage import atomic_json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "inventory.json"
            state = setup_state()
            for ref in state["refill_tabs"].values(): ref["accepted"] = False
            atomic_json(path, state)
            window = InventoryWindow(path)
            page = window.refill_page
            page.accept_reference()
            self.assertFalse(window.state["refill_tabs"]["3"]["accepted"])
            for i, key in enumerate(("3", "4", "currency")):
                page.tab_choice.setCurrentIndex(i)
                page.accept_check.setChecked(True)
                page.accept_reference()
                self.assertTrue(window.state["refill_tabs"][key]["accepted"])
            with patch("craftingexile.inventory_setup.focus_preserving_geometry", side_effect=BackendError("focus refused")):
                page.begin("stock")
            self.assertFalse(page.timer.isActive())
            self.assertIsNone(window.worker)
            self.assertIn("focus refused", page.status.text())
            window.close()
