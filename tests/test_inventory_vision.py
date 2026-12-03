import copy
import ctypes
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage, QColor, QPainter
from craftingexile.inventory import Grid, new_snapshot, scan_cells
from craftingexile.inventory_vision import (grid_rect, reference_profile, compare_grid,
    encode_image, decode_image, finish_audit)
from craftingexile.windows import ClipboardReadTimeout, CraftCancelled, BackendError
from test_inventory import cluster, FakeReader


GRID = Grid((100, 100), (650, 650))
BOUNDS = [0, 0, 1920, 1080]


def empty_image():
    image = QImage(600, 600, QImage.Format.Format_RGB32)
    image.fill(QColor(22, 22, 22))
    painter = QPainter(image)
    for y in range(0, 600, 8):
        painter.fillRect(0, y, 600, 2, QColor(28, 28, 28))
    painter.end()
    return image


def occupied(image, row=1, column=1):
    image = image.copy()
    painter = QPainter(image)
    painter.fillRect((column - 1) * 50 + 10, (row - 1) * 50 + 10, 30, 30, QColor(150, 95, 25))
    painter.end()
    return image


def profile_for(image):
    result = reference_profile(image, GRID, BOUNDS)
    result["accepted"] = True
    return result


class VisionTests(unittest.TestCase):
    def test_physical_rectangle_includes_cell_edges_and_negative_monitors(self):
        self.assertEqual(grid_rect(GRID), (75, 75, 600, 600))
        self.assertEqual(grid_rect(Grid((-3100, 100), (-2550, 650))), (-3125, 75, 600, 600))

    def test_png_roundtrip_and_black_reference_rejected(self):
        image = empty_image()
        self.assertEqual(decode_image(encode_image(image)), image)
        image.fill(QColor(0, 0, 0))
        with self.assertRaises(ValueError):
            reference_profile(image, GRID, BOUNDS)

    def test_reference_with_visible_item_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'differ strongly'):
            reference_profile(occupied(empty_image(),6,6), GRID, BOUNDS)

    def test_only_stable_reference_matching_cells_are_empty_candidates(self):
        baseline = empty_image()
        first = occupied(baseline)
        second = occupied(first, 2, 2)
        results = compare_grid(profile_for(baseline), first, second, GRID, BOUNDS)
        self.assertEqual(results[(1, 1)]["label"], "Changed")
        self.assertEqual(results[(2, 2)]["label"], "Uncertain")
        self.assertTrue(results[(12, 12)]["empty_candidate"])
        self.assertEqual(sum(r["empty_candidate"] for r in results.values()), 142)

    def test_changed_grid_window_and_unconfirmed_reference_block_comparison(self):
        image = empty_image()
        profile = profile_for(image)
        with self.assertRaises(ValueError):
            compare_grid(profile, image, image, Grid((101, 100), (651, 650)), BOUNDS)
        with self.assertRaises(ValueError):
            compare_grid(profile, image, image, GRID, [1, 0, 1921, 1080])
        profile["accepted"] = False
        with self.assertRaises(ValueError):
            compare_grid(profile, image, image, GRID, BOUNDS)

    def test_audit_reads_every_cell_and_requires_readable_occupied_cell(self):
        baseline = empty_image()
        image = occupied(baseline)
        visual = compare_grid(profile_for(baseline), image, image, GRID, BOUNDS)
        snap = new_snapshot("3", GRID, list(visual))
        snap["scan_mode"] = "audit"
        reader = FakeReader([cluster(rarity="Normal")] + [ClipboardReadTimeout("empty")] * 143)
        scan_cells(reader, snap, visual=visual)
        self.assertEqual(len(reader.points), 144)
        self.assertTrue(snap["visual_audit"]["passed"])
        self.assertEqual(sum(r["status"] == "Empty" for r in snap["records"]), 143)
        snap["records"][0]["status"] = "Unread"
        self.assertFalse(finish_audit(snap)["passed"])

    def test_bad_reference_is_invalidated_and_empty_claims_are_withdrawn(self):
        image = empty_image()
        visual = compare_grid(profile_for(image), image, image, GRID, BOUNDS)
        snap = new_snapshot("3", GRID, list(visual))
        snap["scan_mode"] = "audit"
        reader = FakeReader([cluster(rarity="Normal")] + [ClipboardReadTimeout("empty")] * 143)
        scan_cells(reader, snap, visual=visual)
        self.assertFalse(snap["visual_audit"]["passed"])
        self.assertEqual(snap["visual_audit"]["false_empty_cells"], [[1, 1]])
        self.assertFalse(any(r["status"] == "Empty" for r in snap["records"]))

    def test_fast_scan_skips_empty_but_reads_changed_cells(self):
        baseline = empty_image()
        image = occupied(baseline, 6, 6)
        visual = compare_grid(profile_for(baseline), image, image, GRID, BOUNDS)
        snap = new_snapshot("3", GRID, list(visual))
        snap["scan_mode"] = "fast"
        reader = FakeReader([cluster(rarity="Normal")])
        reader._check = Mock()
        scan_cells(reader, snap, visual=visual)
        self.assertEqual(reader.points, [GRID.point(6, 6)])
        self.assertEqual(reader._check.call_count, 143)
        self.assertEqual(sum(r["status"] == "Empty" for r in snap["records"]), 143)

    def test_fast_scan_cancellation_checks_skipped_cells(self):
        image = empty_image()
        visual = compare_grid(profile_for(image), image, image, GRID, BOUNDS)
        snap = new_snapshot("3", GRID, list(visual))
        snap["scan_mode"] = "fast"
        reader = FakeReader([])
        reader._check = Mock(side_effect=CraftCancelled("Stop"))
        with self.assertRaises(CraftCancelled):
            scan_cells(reader, snap, visual=visual)
        self.assertEqual(snap["records"], [])
        self.assertTrue(reader.closed)

    def test_capture_win32_lifecycle_without_real_desktop_access(self):
        from craftingexile.inventory_capture import capture_grid
        user = SimpleNamespace(GetDC=Mock(return_value=11), ReleaseDC=Mock(return_value=1))
        gdi = SimpleNamespace(**{name: Mock(return_value=value) for name, value in {
            'CreateCompatibleDC':22, 'CreateCompatibleBitmap':33, 'SelectObject':44,
            'DeleteObject':1, 'DeleteDC':1, 'BitBlt':1, 'GetDIBits':600}.items()})
        def get_bits(dc, bitmap, start, height, pixels, header, usage):
            self.assertEqual(header._obj.height, -600)
            self.assertEqual(header._obj.bits, 32)
            ctypes.memset(pixels, 34, 600 * 600 * 4)
            return 600
        gdi.GetDIBits.side_effect = get_bits
        reader = SimpleNamespace(_check=Mock())
        api = SimpleNamespace(user32=SimpleNamespace(GetForegroundWindow=lambda:1))
        with patch('craftingexile.inventory_capture._api',return_value=api), \
             patch('craftingexile.inventory_capture.game_rect',return_value=BOUNDS), \
             patch('craftingexile.inventory_capture.cursor_position',return_value=(0,0)), \
             patch('craftingexile.inventory_capture.window_under_point',return_value=1), \
             patch('ctypes.WinDLL',side_effect=lambda name,**kw:user if name=='user32' else gdi):
            image,bounds=capture_grid(reader,GRID)
            self.assertEqual(image.pixelColor(0,0).red(),34)
            gdi.DeleteObject.assert_called_with(33)
            gdi.DeleteDC.assert_called_with(22)
            user.ReleaseDC.assert_called_with(None,11)
            gdi.BitBlt.return_value=0
            with self.assertRaises(BackendError):
                capture_grid(reader,GRID)
            self.assertEqual(gdi.DeleteObject.call_count,2)


class VisionUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_confirmation_and_full_audit_gate_fast_mode(self):
        from craftingexile.inventory_app import InventoryWindow
        with tempfile.TemporaryDirectory() as tmp:
            window=InventoryWindow(Path(tmp)/'state.json')
            for spins,values in zip(window.coordinates,(GRID.first,GRID.last)):
                for spin,value in zip(spins,values):spin.setValue(value)
            page=window.vision_page
            page.on_captured(reference_profile(empty_image(),GRID,BOUNDS),'')
            page.accept_reference()
            self.assertNotIn('empty_reference',window.state)
            page.confirm.setChecked(True)
            page.accept_reference()
            self.assertTrue(window.state['empty_reference']['accepted'])
            self.assertFalse(window.state['empty_reference']['verified'])
            window.scan_mode.setCurrentIndex(window.scan_mode.findData('fast'))
            window.confirm.setChecked(True)
            window.prepare(True)
            self.assertFalse(window.busy)
            self.assertIn('audit',window.status.text())
            window.close()

    def test_unwanted_combination_stays_excluded_even_with_broad_definition(self):
        from craftingexile.inventory_catalog import default_catalog,match_item
        catalog=default_catalog()
        catalog['products'][2]['notables']=['Eldritch Inspiration']
        catalog['excluded_outcomes']=[{'name':'EI + WA','notables':['Eldritch Inspiration','Wasting Affliction']}]
        result=match_item(cluster(['Eldritch Inspiration','Wasting Affliction']),catalog)
        self.assertEqual(result['excluded'],['EI + WA'])
        self.assertIsNone(result['product_id'])
