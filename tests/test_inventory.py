import copy
import csv
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from craftingexile.inventory import Grid, identify, counts, new_snapshot, scan_cells
from craftingexile.inventory_reader import ReadOnlyReader
from craftingexile.windows import BackendError, ClipboardReadTimeout, CraftCancelled


def cluster(notables=(), rarity="Rare", extra="", family="Minions have 12% increased maximum Life"):
    mods = "\n".join("1 Added Passive Skill is " + n for n in notables)
    return (f"Item Class: Jewels\nRarity: {rarity}\nTest Jewel\nMedium Cluster Jewel\n--------\n"
            "Item Level: 83\n--------\nAdds 5 Passive Skills (enchant)\n"
            "1 Added Passive Skill is a Jewel Socket (enchant)\n"
            f"Added Small Passive Skills grant: {family} (enchant)\n--------\n{mods}\n{extra}")


class FakeReader:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.closed = False
        self.points = []

    def read(self, point):
        self.points.append(point)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response

    def close(self):
        self.closed = True


class InventoryTests(unittest.TestCase):
    def test_snapshot_coordinates_are_json_native_before_and_after_restart(self):
        snapshot = new_snapshot('3', Grid((100, 200), (650, 750)), [(1, 1), (12, 12)])
        self.assertEqual(snapshot, json.loads(json.dumps(snapshot)))
        self.assertEqual(snapshot['grid'], {'first': [100, 200], 'last': [650, 750]})

    def test_grid_is_row_major_and_handles_negative_monitor_coordinates(self):
        grid = Grid((-1000, 100), (-450, 650))
        grid.validate()
        self.assertEqual(grid.point(2, 3), (-900, 150))
        self.assertEqual(grid.point(12, 12), (-450, 650))
        for bad in [Grid((0, 0), (0, 0)), Grid((500, 500), (0, 0)), Grid((0, 0), (550, 900))]:
            with self.assertRaises(ValueError):
                bad.validate()
        with self.assertRaises(ValueError):
            grid.point(13, 1)

    def test_product_order_is_canonical_and_enchanted_socket_is_excluded(self):
        text = cluster(["Life from Death", "Blessed Rebirth"])
        observed = identify(text, "4")
        self.assertTrue(observed["counted"])
        self.assertEqual(observed["group"], "Blessed Rebirth + Life from Death")
        reversed_item = identify(cluster(["Blessed Rebirth", "Life from Death"]), "4")
        self.assertEqual(observed["group"], reversed_item["group"])
        advanced = text.replace("1 Added Passive Skill is Life from Death", '{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death — Unscalable Value')
        self.assertEqual(identify(advanced, "4")["notables"], observed["notables"])

    def test_base_family_passives_level_and_magic_name(self):
        text = cluster(rarity="Magic").replace("Medium Cluster Jewel", "Notable Medium Cluster Jewel of the Pupil")
        item = identify(text, "3")
        self.assertEqual(item["base"], "Medium Cluster Jewel")
        self.assertEqual(item["family"], "Minions have 12% increased maximum Life")
        self.assertIn("5 passives | ilvl 83", item["group"])
        self.assertNotEqual(item["group"], identify(text.replace("83", "84"), "3")["group"])

    def test_multiline_family(self):
        text = cluster().replace("grant: Minions have 12% increased maximum Life (enchant)",
                                "grant: (enchant)\n10% increased Damage (enchant)\n+2 to maximum Life (enchant)")
        self.assertEqual(identify(text, "3")["family"], "10% increased Damage; +2 to maximum Life")

    def test_ineligible_and_incomplete_items_are_not_counted(self):
        for text in [cluster(["Life from Death"]), cluster(["A", "B"], "Magic"),
                     cluster(["A", "B"], extra="Corrupted"), cluster(["A", "B"], extra="Unidentified"),
                     cluster(["A", "B"], extra="Mirrored"), cluster(["A", "B"], "Unique"),
                     cluster(["A", "B"]).replace("Adds 5 Passive Skills (enchant)", ""),
                     cluster(["A", "B"]).replace("Medium Cluster Jewel", "Cobalt Jewel")]:
            with self.subTest(text=text):
                self.assertFalse(identify(text, "4")["counted"])

    def test_duplicate_items_in_different_cells_are_both_counted(self):
        text = cluster(["Low Tolerance", "Eldritch Inspiration"])
        reader = FakeReader([text, text])
        snapshot = new_snapshot("4", Grid((100, 100), (650, 650)), [(1, 1), (1, 2), (1, 2)])
        scan_cells(reader, snapshot)
        self.assertEqual(sum(counts(snapshot).values()), 2)
        self.assertEqual(reader.points, [(100, 100), (150, 100)])
        self.assertTrue(reader.closed)

    def test_failed_copy_and_invalid_text_never_become_empty_or_stock(self):
        reader = FakeReader([ClipboardReadTimeout("timeout"), "not an item", cluster(rarity="Normal")])
        snapshot = new_snapshot("3", Grid((100, 100), (650, 650)), [(1, 1), (1, 2), (1, 3)])
        scan_cells(reader, snapshot)
        self.assertEqual([r["status"] for r in snapshot["records"]], ["Unread", "Unread", "Read"])
        self.assertEqual(sum(counts(snapshot).values()), 1)
        self.assertEqual(snapshot["state"], "Scan finished")

    def test_focus_loss_and_cancellation_preserve_partial_result_and_stop(self):
        for error in [BackendError("focus lost"), CraftCancelled("stop")]:
            reader = FakeReader([cluster(rarity="Normal"), error, cluster()])
            snapshot = new_snapshot("3", Grid((100, 100), (650, 650)), [(1, 1), (1, 2), (1, 3)])
            with self.assertRaises(type(error)):
                scan_cells(reader, snapshot)
            self.assertEqual(snapshot["state"], "Interrupted")
            self.assertEqual(len(snapshot["records"]), 1)
            self.assertEqual(len(reader.points), 2)
            self.assertTrue(reader.closed)

    def test_reader_blocks_mouse_currency_and_noncopy_keys(self):
        reader = ReadOnlyReader(threading.Event())
        for call in [lambda: reader._mouse("left", True), lambda: reader._click((10, 10)),
                     lambda: reader.apply_currency("exalted"), lambda: reader._key(0x12, True),
                     lambda: reader._key(0x10, True), lambda: reader._key(0x1B, True)]:
            with self.assertRaises(BackendError):
                call()
        with patch.object(reader, "_copy", return_value="text") as copy_call:
            self.assertEqual(reader.read((100, 100)), "text")
            copy_call.assert_called_once_with((100, 100), advanced=False)
        with patch.object(reader, "_release_keys") as release:
            reader._held_keys = {0x11, ord("C")}
            reader.close()
            self.assertEqual(set(release.call_args.args[0]), {0x11, ord("C")})

    def test_real_copy_path_uses_only_ctrl_c_with_fake_windows(self):
        from test_windows import FakeWindows
        fake = FakeWindows()
        reader = ReadOnlyReader(threading.Event())
        with patch("craftingexile.windows._api", return_value=fake), \
             patch("craftingexile.windows.foreground_is_game", return_value=True), \
             patch.object(reader, "_clipboard_clear", side_effect=fake.clear), \
             patch.object(reader, "_clipboard_text", side_effect=lambda: fake.clipboard), \
             patch.object(reader, "_wait", side_effect=lambda *args, **kw: reader._check()), \
             patch("ctypes.WinDLL", side_effect=AssertionError("Real Windows input forbidden")):
            reader.read((100, 200))
            reader.read((150, 200))
            reader.close()
        self.assertEqual(len([e for e in fake.events if e[0] == "move"]), 2)
        self.assertFalse(any(e[0] == "mouse" for e in fake.events))
        self.assertEqual({e[1] for e in fake.events if e[0] == "key"}, {0x11, ord("C")})
        self.assertEqual(fake.keys, set())


class InventoryUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from craftingexile.inventory_app import InventoryWindow
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "inventory.json"
        self.window = InventoryWindow(self.path)

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_requires_tab_confirmation_valid_grid_and_selection(self):
        self.window.prepare(True)
        self.assertFalse(self.window.busy)
        self.window.confirm.setChecked(True)
        self.window.prepare(True)
        self.assertFalse(self.window.busy)
        for spins, point in zip(self.window.coordinates, [(100, 100), (650, 650)]):
            for spin, value in zip(spins, point):
                spin.setValue(value)
        self.window.prepare(False)
        self.assertFalse(self.window.busy)
        self.window.grid.setCurrentCell(0, 0)
        self.window.prepare(False)
        self.assertTrue(self.window.busy)
        self.assertEqual(self.window.pending["selected"], [[1, 1]])
        self.window.stop()
        self.assertFalse(self.window.busy)
        self.assertIsNone(self.window.worker)

    def test_both_tabs_persist_and_export_without_stable_data(self):
        for tab in ("3", "4"):
            snap = new_snapshot(tab, Grid((100, 100), (650, 650)), [(2, 3)])
            scan_cells(FakeReader([cluster(["Life from Death", "Blessed Rebirth"])]), snap)
            self.window.state["snapshots"][tab] = snap
        self.window.save()
        self.assertEqual(set(json.loads(self.path.read_text())["snapshots"]), {"3", "4"})
        self.window.tab.setCurrentIndex(1)
        self.assertFalse(self.window.confirm.isChecked())
        self.assertEqual(self.window.grid.item(1, 2).text(), "P")
        self.assertEqual(self.window.summary.item(0, 1).text(), "1")
        self.window.show_item(0, 0)
        self.assertIn("Row 2, column 3", self.window.detail.toPlainText())
        target = Path(self.temp.name) / "result.csv"
        self.window.export_to(target)
        with target.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([r["tab"] for r in rows], ["3", "4"])
        self.assertEqual(rows[1]["counted"], "True")

    def test_long_messages_do_not_resize_window(self):
        self.window.resize(980, 720)
        self.window.show()
        self.app.processEvents()
        size = self.window.size()
        self.window.status.setText("Long item name and clipboard failure " * 100)
        self.app.processEvents()
        self.assertEqual(self.window.size(), size)

    def test_worker_with_fake_reader_delivers_results_without_game_input(self):
        from craftingexile.inventory_app import ScanWorker
        from PySide6.QtCore import QEventLoop, QTimer
        snapshot = new_snapshot("4", Grid((100, 100), (650, 650)), [(1, 1)])
        worker = ScanWorker(snapshot, threading.Event(), lambda stop: FakeReader([cluster(["A", "B"])]))
        received = []
        worker.completed.connect(lambda snap, error: received.append((snap, error)))
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(3000, loop.quit)
        worker.start()
        loop.exec()
        self.assertTrue(worker.wait(1000))
        self.assertEqual(received[0][1], "")
        self.assertEqual(sum(counts(received[0][0]).values()), 1)


if __name__ == "__main__":
    unittest.main()
