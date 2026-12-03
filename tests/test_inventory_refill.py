import copy
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage, QColor, QPainter
from craftingexile.inventory import identify
from craftingexile.inventory_refill import (run_refill, validate_refill, selected_tab,
    header_rect, tab_name_region, decode_header, TAB_NAMES, TabClickBackend, LiveRefill)
from craftingexile.inventory_vision import encode_image
from craftingexile.inventory_plan import make_plan
from craftingexile.inventory_catalog import stock_report
from craftingexile.inventory_craft import craft_one, default_config
from craftingexile.inventory_transfer import fingerprint
from craftingexile.windows import BackendError
from test_inventory_plan import state_for_plan, AT
from test_inventory_craft import MAGIC, PRODUCT, Factory, notable
from test_inventory import cluster
from test_inventory_vision import empty_image


def refill_state(bases=3, target=2):
    state = state_for_plan(bases)
    state["schema"] = 1
    state["catalog"]["products"][0]["storage_target"] = target
    state["empty_reference"].update(image=encode_image(empty_image()), window_rect=[0, 0, 1920, 1080])
    state["transfer_setup"] = dict(point=[1000, 500], neutral=[800, 800], reference=dict(accepted=True))
    state["craft_config"] = default_config()
    for entry in state["craft_config"]["currencies"].values():
        entry["positions"] = [[50, 50]]
        if entry["limit"]:
            entry["limit"] = 10
    state["refill_config"] = dict(max_items=10)
    state["refill_tabs"] = {}
    for index, key in enumerate(TAB_NAMES):
        image = QImage(600, 24, QImage.Format.Format_RGB32)
        image.fill(QColor(20, 20, 20))
        painter = QPainter(image)
        painter.fillRect(index * 100 + 10, 3, 60, 18, QColor(160, 120, 50))
        painter.end()
        state["refill_tabs"][key] = dict(point=[100 + 100 * index, 50], rect=[75, 38, 600, 24],
            image=encode_image(image), accepted=True, grid=copy.deepcopy(state["grid"]), window_rect=[0, 0, 1920, 1080])
    return state


class SimulatedRefill:
    def __init__(self, state, stop, products=None):
        self.state, self.stop = state, stop
        self.world = copy.deepcopy(state["snapshots"])
        self.inventory = None
        self.actions, self.configs = [], []
        self.products = iter(products or [PRODUCT] * 10)
        self.fail = None

    def empty_inventory(self):
        if self.inventory:
            raise BackendError("occupied inventory")

    def select(self, key):
        self.actions.append(("select", key))
        if self.fail == key:
            raise BackendError("wrong selected tab")

    def scan(self, tab):
        self.actions.append(("scan", tab))
        snapshot = copy.deepcopy(self.world[tab])
        snapshot.update(state="Scan finished", finished=AT.isoformat())
        return snapshot

    def record(self, location):
        return next(r for r in self.world[location["tab"]]["records"] if (r["row"], r["column"]) == (location["row"], location["column"]))

    def transfer(self, leg, persist):
        self.actions.append(("transfer", leg))
        session = self.state["transfer_session"]
        if self.fail == leg:
            session["phase"] = "attention"
            raise BackendError("transfer verification failed")
        if leg == 1:
            record = self.record(session["source"])
            assert fingerprint(record["raw"]) == session["fingerprint"]
            self.inventory = record["raw"]
            record.update(raw="", item=None, status="Empty", visual=dict(empty_candidate=True))
            session["phase"] = "staged"
        else:
            assert session["phase"] == "product_ready"
            record = self.record(session["destination"])
            assert record["status"] == "Empty"
            record.update(raw=session["raw"], item=identify(session["raw"], "4"), status="Read", visual=dict(empty_candidate=False))
            self.inventory = None
            session["phase"] = "complete"
        persist(self.state)

    def craft(self, config, persist, emit):
        self.actions.append(("craft", None))
        self.configs.append(copy.deepcopy(config))
        factory = Factory([self.inventory, MAGIC, next(self.products)])
        result = craft_one(self.state, self.stop, persist, emit, factory, lambda s,b: None, config_override=config)
        self.inventory = factory.backend.read_item() if not self.stop.is_set() else self.inventory
        return result


class RefillTests(unittest.TestCase):
    def execute(self, state=None, adapter=None, persist=lambda s: None):
        state = state or refill_state()
        stop = threading.Event()
        adapter = adapter or SimulatedRefill(state, stop)
        result = run_refill(state, stop, persist, adapter=adapter, planner=lambda s: make_plan(s, AT))
        return state, adapter, result

    def test_two_items_reach_target_and_finish_with_fresh_scans(self):
        state, adapter, run = self.execute()
        self.assertEqual(run["status"], "complete")
        self.assertEqual(len(run["cycles"]), 2)
        self.assertEqual(run["attempts"], {"transmutation": 2, "regal": 2})
        self.assertEqual(adapter.configs[1]["total_limit"], 98)
        self.assertEqual(adapter.configs[1]["currencies"]["regal"]["limit"], 9)
        self.assertEqual(adapter.actions[-4:], [("select", "3"), ("scan", "3"), ("select", "4"), ("scan", "4")])
        self.assertEqual(stock_report(state["snapshots"], state["catalog"])[0][0]["observed"], 2)
        self.assertIsNone(adapter.inventory)
        self.assertEqual(state["craft_config"]["total_limit"], 100)

    def test_alternate_products_can_exceed_target_while_needed_product_is_missing(self):
        state = refill_state(4, 2)
        other = copy.deepcopy(state["catalog"]["products"][0])
        other.update(id="other", name="Other desired product", notables=["Life from Death", "Another Notable"], storage_target=0)
        state["catalog"]["products"].append(other)
        state["catalog"]["recipes"][0]["products"].append("other")
        alternate = cluster(rarity="Rare", extra=notable("Life from Death") + "\n" + notable("Another Notable"))
        adapter = SimulatedRefill(state, threading.Event(), [alternate, alternate, PRODUCT, PRODUCT])
        state, _, run = self.execute(state, adapter)
        self.assertEqual(run["status"], "complete")
        self.assertEqual(len(run["cycles"]), 4)
        stock = {p["id"]: p for p in stock_report(state["snapshots"], state["catalog"])[0]}
        self.assertEqual(stock["other"]["observed"], 2)
        self.assertEqual(stock["life"]["observed"], 2)

    def test_whole_run_currency_cap_does_not_reset_per_item(self):
        state = refill_state()
        state["craft_config"]["total_limit"] = 3
        state, adapter, run = self.execute(state)
        self.assertEqual(sum(run["attempts"].values()), 3)
        self.assertEqual(len(run["cycles"]), 1)
        self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")
        self.assertEqual(adapter.actions[-1][0], "craft")
        self.assertIsNotNone(adapter.inventory)

    def test_per_currency_cap_blocks_next_pickup_when_first_action_is_disabled(self):
        state = refill_state()
        state["craft_config"]["currencies"]["transmutation"]["limit"] = 1
        _, adapter, run = self.execute(state)
        self.assertEqual(run["status"], "limited")
        self.assertEqual(len(run["cycles"]), 1)
        self.assertEqual(adapter.actions.count(("transfer", 1)), 1)

    def test_item_limit_and_no_bases_stop_after_rescan(self):
        for maximum, bases, expected in ((1, 3, "limited"), (10, 1, "blocked")):
            state = refill_state(bases, 2)
            state["refill_config"]["max_items"] = maximum
            _, adapter, run = self.execute(state)
            self.assertEqual(run["status"], expected)
            self.assertEqual(len(run["cycles"]), 1)
            self.assertIsNone(adapter.inventory)

    def test_wrong_tab_or_failed_pickup_never_crafts(self):
        for failure in ("3", "currency", 1):
            state = refill_state()
            adapter = SimulatedRefill(state, threading.Event())
            adapter.fail = failure
            _, _, run = self.execute(state, adapter)
            self.assertEqual(run["status"], "stopped")
            self.assertFalse(any(action[0] == "craft" for action in adapter.actions))

    def test_failed_storage_never_starts_another_item(self):
        state = refill_state()
        adapter = SimulatedRefill(state, threading.Event())
        adapter.fail = 2
        _, _, run = self.execute(state, adapter)
        self.assertEqual(run["status"], "stopped")
        self.assertEqual(adapter.actions.count(("transfer", 1)), 1)
        self.assertEqual(state["transfer_session"]["phase"], "attention")

    def test_no_targets_does_not_move_or_craft(self):
        _, adapter, run = self.execute(refill_state(target=0))
        self.assertEqual(run["status"], "complete")
        self.assertFalse(any(action[0] in ("craft", "transfer") for action in adapter.actions))

    def test_save_failure_before_input_sends_no_tab_clicks(self):
        state = refill_state()
        adapter = SimulatedRefill(state, threading.Event())
        def fail(s):
            raise OSError("disk full")
        _, _, run = self.execute(state, adapter, fail)
        self.assertEqual(run["status"], "stopped")
        self.assertFalse(adapter.actions)

    def test_unfinished_item_and_missing_or_moved_tab_references_block_start(self):
        for fault in ("staged", "missing", "unaccepted", "moved"):
            state = refill_state()
            if fault == "staged": state["transfer_session"] = dict(phase="staged")
            elif fault == "missing": state["refill_tabs"].pop("currency")
            elif fault == "unaccepted": state["refill_tabs"]["3"]["accepted"] = False
            else: state["refill_tabs"]["3"]["window_rect"] = [1, 0, 1921, 1080]
            with self.assertRaises(ValueError):
                validate_refill(state)


class TabTests(unittest.TestCase):
    def test_selection_requires_one_unique_stable_header_match(self):
        state = refill_state()
        refs = state["refill_tabs"]
        a, b = decode_header(refs["3"]), decode_header(refs["4"])
        self.assertEqual(selected_tab((a, a), refs), "3")
        with self.assertRaises(BackendError): selected_tab((a, b), refs)
        refs["4"]["image"] = refs["3"]["image"]
        with self.assertRaises(BackendError): selected_tab((a, a), refs)

    def test_tab_click_positions_cannot_be_item_cells(self):
        state = refill_state()
        self.assertEqual(header_rect(state, [100, 50]), (75, 38, 600, 24))
        for point in ([100, 100], [1000, 500], [20, 50]):
            with self.assertRaises(ValueError): header_rect(state, point)

    def test_maximized_window_tab_label_and_lower_button_edge_are_valid(self):
        state = refill_state()
        state['grid'] = dict(first=[40, 172], last=[580, 712])
        state['refill_tabs'] = {}
        # Actual reported layout: grid starts at y147, tab text is at y134.
        expected = (15, 123, 590, 24)
        self.assertEqual(header_rect(state, [438, 134]), expected)
        self.assertEqual(header_rect(state, [438, 146]), expected)
        self.assertEqual(tab_name_region(state), (23, 111, 574, 36))
        self.assertEqual(expected[1] + expected[3], 147)
        for point in ([438, 147], [438, 172], [610, 134], [16, 134]):
            with self.assertRaises(ValueError): header_rect(state, point)

    def test_new_tab_references_share_one_crop_across_button_click_heights(self):
        state = refill_state()
        state['grid'] = dict(first=[40, 172], last=[580, 712])
        state['refill_tabs'] = {}
        rect = header_rect(state, [438, 134])
        state['refill_tabs'] = {'3': {'rect': list(rect)}}
        for point in ([510, 113], [510, 134], [510, 146]):
            self.assertEqual(header_rect(state, point), rect)
        with self.assertRaises(ValueError): header_rect(state, [510, 100])

    def test_old_accepted_tab_picture_is_kept_for_lower_same_row_click(self):
        state = refill_state()
        expected = (75, 38, 600, 24)
        self.assertEqual(header_rect(state, [200, 70]), expected)
        self.assertEqual(header_rect(state, [200, 38]), expected)
        with self.assertRaises(ValueError): header_rect(state, [200, 20])

    def test_saved_tab_picture_cannot_include_item_grid_pixels(self):
        state = refill_state()
        state['refill_tabs']['3']['rect'][1] = 60
        with self.assertRaisesRegex(ValueError, 'includes item cells'):
            header_rect(state, [100, 50])

    def test_only_one_tab_click_is_allowed(self):
        reader = TabClickBackend(threading.Event(), [100, 50], [800, 800])
        reader._move = lambda p: None
        reader._check = lambda p=None: None
        reader._check_cursor = lambda p: None
        reader._check_modifiers = lambda: None
        reader._wait = lambda s: None
        events = []
        with patch("craftingexile.inventory_transfer.key_pressed", return_value=False), patch("craftingexile.windows.WindowsBackend._send", side_effect=lambda owner, e: events.append(e.mi.dwFlags)):
            reader.click_item((100, 50))
            with self.assertRaises(BackendError): reader.click_item((100, 50))
            with self.assertRaises(BackendError): reader.click_item((800, 800))
        self.assertEqual(events, [2, 4])

    def test_mouse_movement_between_adapters_stops_before_next_operation(self):
        live = LiveRefill(refill_state(), threading.Event())
        live.expected = (100, 100)
        class Reader:
            def _check(self): pass
        with patch("craftingexile.inventory_refill.cursor_position", return_value=(101, 100)):
            with self.assertRaisesRegex(BackendError, "mouse moved"):
                live.adopt(Reader())

    def test_failed_tab_verification_names_the_assigned_role_not_a_tab_number(self):
        for key, role in (('3', 'Bases'), ('4', 'Results'), ('currency', 'Currency')):
            with self.subTest(role=role):
                state = refill_state()
                state['refill_tabs'][key]['point'] = [438, 134]
                live = LiveRefill(state, threading.Event()); reader = Mock()
                with patch('craftingexile.inventory_refill.TabClickBackend', return_value=reader), \
                        patch.object(live, 'adopt', return_value=reader), \
                        patch.object(live, 'remember'), \
                        patch('craftingexile.inventory_refill.wait_action'), \
                        patch('craftingexile.inventory_refill.game_rect', return_value=[0, 0, 1920, 1080]), \
                        patch('craftingexile.inventory_refill.capture_rect', return_value=(None, [0, 0, 1920, 1080])), \
                        patch('craftingexile.inventory_refill.selected_tab', return_value='different'), \
                        patch('craftingexile.inventory_refill.time.monotonic', side_effect=[0, 5]):
                    with self.assertRaises(BackendError) as caught:
                        live.select(key)
                self.assertIn(f'The {role} tab could not be verified', str(caught.exception))
                self.assertNotIn(f'Stash tab {key}', str(caught.exception))
                self.assertIn('Refresh its saved picture in Setup', str(caught.exception))
                reader.click_item.assert_called_once_with([438, 134])

    def test_ui_confirmation_capture_countdown_and_stop(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.inventory_app import InventoryWindow
        from craftingexile.storage import atomic_json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "inventory.json"
            atomic_json(path, refill_state())
            window = InventoryWindow(path)
            self.assertEqual([window.tab.itemText(i) for i in range(window.tab.count())], ['Bases', 'Results'])
            window.tab.setCurrentIndex(1)
            self.assertEqual(window.selected_tab(), '4')
            self.assertIn('Results', window.confirm.text())
            window.tab.setCurrentIndex(0)
            page = window.refill_page
            self.assertFalse(page.start.isEnabled())
            page.confirm.setChecked(True)
            with patch("craftingexile.inventory_setup.focus_preserving_geometry"):
                page.begin("run")
            self.assertTrue(page.timer.isActive())
            self.assertIsNone(window.worker)
            self.assertIs(window.navigation.currentWidget(), page)
            window.stop()
            self.assertFalse(page.timer.isActive())
            self.assertFalse(window.busy)
            window.close()


if __name__ == "__main__":
    unittest.main()
