import copy
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from craftingexile.inventory_transfer import (TransferBackend, LiveChecks, new_session, run_leg,
                                             setup_geometry, fingerprint, same_image)
from craftingexile.inventory_plan import make_plan
from craftingexile.windows import BackendError, INPUT, MOUSEINPUT, KEYBDINPUT, ClipboardReadTimeout
from test_inventory_plan import state_for_plan, AT


def transfer_state():
    state = state_for_plan(1)
    state["schema"] = 1
    state["transfer_setup"] = dict(point=[1000, 500], neutral=[800, 800], reference={"accepted": True})
    state["transfer_session"] = new_session(state, make_plan(state, AT)["jobs"][0])
    return state


class World:
    """No operating system calls. Simulates pickup, held item and placement."""
    def __init__(self, state):
        self.raw = state["transfer_session"]["raw"]
        self.items = {(100, 100): self.raw}
        self.held = None
        self.clicks = []
        self.events = []
        self.fail = None
        self.closed = False
        self.empty_calls = 0

    def read(self, point):
        self.events.append(("read", point))
        if self.fail == "wrong_source" and not self.clicks:
            return "different item"
        if self.fail == "wrong_drop" and len(self.clicks) == 2:
            return "different item"
        return self.items.get(point, "")

    def validate(self):
        if self.fail == "calibration":
            raise BackendError("calibration")

    def assert_no_text(self, point):
        if self.items.get(point) or self.fail == "occupied":
            raise BackendError("occupied")

    def empty(self, location):
        self.empty_calls += 1
        if self.fail == "changed_destination" and self.empty_calls == 3:
            raise BackendError("destination changed")
        if self.items.get((location["x"], location["y"])):
            raise BackendError("not empty")

    def click_item(self, point):
        self.clicks.append(point)
        self.events.append(("click", point))
        if self.fail == "pickup_failed":
            return
        if self.held:
            self.items[point], self.held = self.held, None
        else:
            self.held = self.items.pop(point)
        if self.fail == "cancel_after_pickup":
            raise BackendError("cancelled")

    def park(self):
        pass

    def close(self):
        self.closed = True


class TransactionTests(unittest.TestCase):
    def test_two_explicit_legs_move_one_unchanged_item(self):
        state = transfer_state()
        world = World(state)
        saved = []
        def persist(state):
            saved.append(copy.deepcopy(state))
            world.events.append(("save", state["transfer_session"]["phase"]))
        run_leg(state, 1, world, world, persist)
        self.assertEqual(state["transfer_session"]["phase"], "staged")
        self.assertEqual(world.items, {(1000, 500): world.raw})
        self.assertEqual(world.clicks, [(100, 100), (1000, 500)])
        self.assertEqual([s["transfer_session"]["phase"] for s in saved], ["pickup_pending", "placement_pending", "staged"])
        for index, event in enumerate(world.events):
            if event[0] == "click":
                self.assertEqual(world.events[index-1][0], "save")
        self.assertTrue(all(s["state"] == "Needs rescan after transfer" for s in state["snapshots"].values()))
        run_leg(state, 2, world, world, persist)
        self.assertEqual(state["transfer_session"]["phase"], "complete")
        self.assertEqual(world.items, {(100, 100): world.raw})
        self.assertIsNone(world.held)
        self.assertEqual(len(world.clicks), 4)
        self.assertTrue(world.closed)

    def test_preflight_failures_never_click(self):
        for fail in ("wrong_source", "occupied", "calibration"):
            with self.subTest(fail=fail):
                state = transfer_state()
                world = World(state)
                world.fail = fail
                with self.assertRaises(BackendError):
                    run_leg(state, 1, world, world, lambda s: None)
                self.assertFalse(world.clicks)
                self.assertEqual(state["transfer_session"]["phase"], "ready")
                self.assertTrue(world.closed)

    def test_uncertainty_never_retries_or_rolls_back(self):
        for fail, count in (("pickup_failed", 1), ("changed_destination", 1), ("cancel_after_pickup", 1), ("wrong_drop", 2)):
            with self.subTest(fail=fail):
                state = transfer_state()
                world = World(state)
                world.fail = fail
                with self.assertRaisesRegex(BackendError, "Inspect the cursor"):
                    run_leg(state, 1, world, world, lambda s: None)
                self.assertEqual(len(world.clicks), count)
                self.assertEqual(state["transfer_session"]["phase"], "attention")
                with self.assertRaises(ValueError):
                    run_leg(state, 1, world, world, lambda s: None)
                self.assertEqual(len(world.clicks), count)

    def test_disk_failure_before_pickup_never_clicks(self):
        state, saved = transfer_state(), []
        world = World(state)
        def fail(s):
            saved.append(s["transfer_session"]["phase"])
            raise OSError("disk full")
        with self.assertRaisesRegex(BackendError, "disk full"):
            run_leg(state, 1, world, world, fail)
        self.assertFalse(world.clicks)
        self.assertEqual(state["transfer_session"]["phase"], "attention")

    def test_disk_failure_after_pickup_stops_holding(self):
        state = transfer_state()
        world = World(state)
        def persist(s):
            if s["transfer_session"]["phase"] == "placement_pending":
                raise OSError("disk full")
        with self.assertRaises(BackendError):
            run_leg(state, 1, world, world, persist)
        self.assertEqual(len(world.clicks), 1)
        self.assertEqual(world.held, world.raw)
        self.assertEqual(state["transfer_session"]["phase"], "attention")

    def test_cannot_skip_first_leg_or_change_setup_mid_transfer(self):
        state = transfer_state()
        world = World(state)
        with self.assertRaises(ValueError):
            run_leg(state, 2, world, world, lambda s: None)
        state["transfer_setup"]["point"] = [900, 400]
        with self.assertRaisesRegex(BackendError, "Calibration changed"):
            run_leg(state, 1, world, world, lambda s: None)
        self.assertFalse(world.clicks)

    def test_full_fingerprint_keeps_mods_and_values(self):
        self.assertEqual(fingerprint("a\r\nb\n"), fingerprint("a\nb"))
        self.assertNotEqual(fingerprint("Added +2"), fingerprint("Added +3"))


class InputTests(unittest.TestCase):
    def test_live_guards_reject_focus_loss_modifiers_stop_and_mouse_movement(self):
        from test_windows import FakeWindows
        from craftingexile.windows import CraftCancelled
        for cause in ("focus", "ctrl", "alt", "shift", "stop", "mouse"):
            with self.subTest(cause=cause):
                fake = FakeWindows()
                reader = TransferBackend(threading.Event(), [(100, 100), (1000, 500)])
                reader._wait = lambda *args, **kwargs: reader._check()
                if cause == "focus": fake.focused = False
                elif cause in ("ctrl", "alt", "shift"): fake.keys.add({"ctrl": 0x11, "alt": 0x12, "shift": 0x10}[cause])
                elif cause == "stop": reader.stop_event.set()
                elif cause == "mouse": reader._expected_cursor = (10, 10)
                with patch("craftingexile.windows._api", return_value=fake), patch("craftingexile.windows.foreground_is_game", side_effect=lambda *args: fake.focused):
                    with self.assertRaises((BackendError, CraftCancelled)):
                        reader.click_item((100, 100))
                self.assertFalse(any(e[0] == "mouse" for e in fake.events))

    def backend(self):
        reader = TransferBackend(threading.Event(), [(100, 100), (1000, 500)])
        reader._move = lambda p: None
        reader._check = lambda p=None: None
        reader._check_cursor = lambda p: None
        reader._check_modifiers = lambda: None
        reader._wait = lambda s: None
        return reader

    def test_only_two_left_clicks_and_no_currency(self):
        reader = self.backend()
        events = []
        with patch("craftingexile.inventory_transfer.key_pressed", return_value=False), patch("craftingexile.windows.WindowsBackend._send", side_effect=lambda owner, e: events.append((e.type, e.mi.dwFlags))):
            reader.click_item((100, 100))
            reader.click_item((1000, 500))
            with self.assertRaises(BackendError):
                reader.click_item((1000, 500))
            for action in (lambda: reader._click("left", (100, 100)), lambda: reader._mouse("right", True),
                           lambda: reader.apply_currency("exalted"), lambda: reader._key(0x12, True)):
                with self.assertRaises(BackendError):
                    action()
            reader.close()
        self.assertEqual(events, [(0, 2), (0, 4), (0, 2), (0, 4)])

    def test_wrong_route_and_held_mouse_do_not_click(self):
        reader = self.backend()
        with patch("craftingexile.windows.WindowsBackend._send") as send:
            with self.assertRaises(BackendError):
                reader.click_item((200, 100))
            with patch("craftingexile.inventory_transfer.key_pressed", return_value=True):
                with self.assertRaises(BackendError):
                    reader.click_item((100, 100))
            send.assert_not_called()

    def test_stop_after_button_down_releases_owned_button_only(self):
        reader = self.backend()
        events = []
        reader._wait = lambda s: (_ for _ in ()).throw(BackendError("stop"))
        with patch("craftingexile.inventory_transfer.key_pressed", return_value=False), patch("craftingexile.windows.WindowsBackend._send", side_effect=lambda owner, e: events.append((e.type, e.mi.dwFlags))):
            with self.assertRaises(BackendError):
                reader.click_item((100, 100))
            reader.close()
        self.assertEqual(events, [(0, 2), (0, 4)])
        self.assertEqual(len(reader.route), 1)


class GeometryAndUITests(unittest.TestCase):
    def test_overlap_and_nearby_inspection_points_rejected(self):
        state = transfer_state()
        setup_geometry(state)
        for key, point in (("point", [100, 100]), ("neutral", [1000, 500]), ("neutral", [100, 100])):
            changed = copy.deepcopy(state)
            changed["transfer_setup"][key] = point
            with self.assertRaises(ValueError):
                setup_geometry(changed)

    def test_empty_slot_requires_two_matching_images_and_no_item_text(self):
        from PySide6.QtGui import QImage, QColor
        state = transfer_state()
        state["empty_reference"]["window_rect"] = [0, 0, 1920, 1080]
        reader = ReadStub()
        checks = LiveChecks(state, reader)
        image = QImage(44, 44, QImage.Format.Format_RGB32)
        image.fill(QColor(20, 20, 20))
        image.setPixelColor(20, 20, QColor(40, 40, 40))
        checks.images = lambda rect: (image, image, [0, 0, 1920, 1080])
        reference = checks.capture_slot()
        self.assertFalse(reference["accepted"])
        self.assertTrue(same_image(image, image))
        reference["accepted"] = True
        state["transfer_setup"]["reference"] = reference
        checks.validate()
        location = dict(tab="inventory", x=1000, y=500)
        checks.empty(location)
        occupied = image.copy()
        occupied.fill(QColor(100, 70, 10))
        checks.images = lambda rect: (occupied, occupied, [0, 0, 1920, 1080])
        with self.assertRaisesRegex(BackendError, "empty cell"):
            checks.empty(location)
        reader.raw = "Item Class: Jewels"
        with self.assertRaisesRegex(BackendError, "contains an item"):
            checks.capture_slot()

    def test_restart_interrupt_requires_manual_recovery_and_ui_rejects_unconfirmed_move(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.inventory_app import InventoryWindow
        from craftingexile.storage import atomic_json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "inventory.json"
            state = transfer_state()
            state["transfer_session"]["phase"] = "pickup_pending"
            state.pop("empty_reference")
            atomic_json(path, state)
            window = InventoryWindow(path)
            page = window.transfer_page
            self.assertEqual(page.phase(), "attention")
            self.assertFalse(page.first.isEnabled())
            self.assertFalse(page.second.isEnabled())
            page.reset()
            self.assertEqual(page.phase(), "attention")
            page.recovered.setChecked(True)
            page.reset()
            self.assertEqual(page.phase(), "recovered")
            page.begin(1)
            self.assertFalse(page.timer.isActive())
            self.assertIn("Confirm", page.status.text())
            page.begin("point")
            self.assertTrue(page.timer.isActive())
            window.stop()
            self.assertFalse(page.timer.isActive())
            self.assertFalse(window.busy)
            window.close()


class ReadStub:
    raw = None
    def read(self, point):
        if self.raw:
            return self.raw
        raise ClipboardReadTimeout("empty")


if __name__ == "__main__":
    unittest.main()


class TransferBorderTests(unittest.TestCase):
    def test_dense_stash_border_does_not_leave_item_held(self):
        from test_inventory_vision import empty_image,profile_for,GRID,BOUNDS
        from PySide6.QtGui import QPainter,QColor
        from unittest.mock import Mock
        base=empty_image(); current=base.copy();painter=QPainter(current)
        painter.fillRect(3,54,44,2,QColor(22,22,44));painter.end()
        checks=LiveChecks.__new__(LiveChecks)
        checks.state={'empty_reference':profile_for(base)};checks.grid=GRID
        checks.reader=Mock();checks.images=Mock(return_value=(current,current,BOUNDS))
        checks.empty({'tab':'3','row':2,'column':1})
        checks.reader.read.assert_not_called()

    def test_transfer_border_check_still_rejects_occupied_cell(self):
        from test_inventory_vision import empty_image,profile_for,occupied,GRID,BOUNDS
        from unittest.mock import Mock
        base=empty_image();item=occupied(base,2,1)
        checks=LiveChecks.__new__(LiveChecks)
        checks.state={'empty_reference':profile_for(base)};checks.grid=GRID
        checks.reader=Mock();checks.images=Mock(return_value=(item,item,BOUNDS))
        with self.assertRaisesRegex(BackendError,'Bases tab row 2, column 1'):
            checks.empty({'tab':'3','row':2,'column':1})
        checks.reader.read.assert_not_called()


class HeldCopyTests(unittest.TestCase):
    def test_transfer_reader_refuses_copy_after_pickup_before_placement(self):
        reader=TransferBackend(threading.Event(),[(100,100),(1000,500)])
        reader.route.pop(0)
        with patch('craftingexile.inventory_transfer.ReadOnlyReader.read') as read:
            with self.assertRaisesRegex(BackendError,'between pickup and placement'):reader.read((100,100))
            read.assert_not_called()
