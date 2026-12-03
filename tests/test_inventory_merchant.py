import copy
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage, QColor, QPainter
from craftingexile.merchant import (copied_price, classify, merchant_grid, identity_regions,
    capture_identity, validate_identity, verify_identity, new_snapshot, scan_cells, report, live_scan)
from craftingexile.inventory_catalog import default_catalog, stock_report
from craftingexile.inventory_vision import encode_image
from craftingexile.windows import ClipboardReadTimeout, CraftCancelled, BackendError
from test_inventory import cluster, FakeReader


def config():
    result = dict(tab="5", version=1, grid=dict(first=[-3081, 214], last=[-2513, 782]),
                  neutral=[-2160, 553], window_rect=[-3128, -8, -1192, 1088])
    ref = dict(accepted=True, grid=copy.deepcopy(result["grid"]), window_rect=result["window_rect"])
    for name, rect in identity_regions(result).items():
        image = QImage(rect[2], rect[3], QImage.Format.Format_RGB32)
        image.fill(QColor(70, 50, 20))
        ref[name] = dict(rect=rect, image=encode_image(image))
    result["identity"] = ref
    return result


class Reader(FakeReader):
    def _check(self): pass


class MerchantTests(unittest.TestCase):
    def test_prices_preserve_exact_value_and_reject_ambiguous_or_invalid_notes(self):
        for text, expected in (("~b/o 5 chaos", (5, 1)), ("~price 1.5 divine", (3, 2)), ("~b/o 1/3 divine", (1, 3))):
            price = copied_price("Note: " + text)
            self.assertEqual(price["status"], "Copied price")
            self.assertEqual((price["numerator"], price["denominator"]), expected)
        for text in ("~b/o 0 chaos", "~b/o -5 chaos", "~b/o 5 mirror", "~b/o 1/0 divine", "~b/o 5 chaos extra", "~b/o 5 chaos\nNote: ~price 6 chaos"):
            self.assertEqual(copied_price("Note: " + text)["status"], "Unrecognized note")
        self.assertEqual(copied_price("no price")["status"], "Not copied")

    def test_merchant_role_marker_and_calibration_are_validated(self):
        cfg = config()
        self.assertEqual(merchant_grid(cfg).point(1, 1), (-3081, 214))
        cfg["tab"] = "6"
        with self.assertRaisesRegex(ValueError, "Configure the Merchant tab"): merchant_grid(cfg)
        cfg = config()
        cfg["grid"]["first"][1] += 1
        with self.assertRaises(ValueError): validate_identity(cfg)

    def test_identity_binds_user_selected_shop_tab_instead_of_personal_number(self):
        cfg = config(); cfg.pop('identity')
        regions = identity_regions(cfg)
        def patch_image(name, selected=2):
            rect = regions[name]
            image = QImage(rect[2], rect[3], QImage.Format.Format_RGB32)
            image.fill(QColor('#252525'))
            painter = QPainter(image)
            if name == 'tabs':
                # Eight visible buttons; the user chose the second button.
                # Selection is captured as pixels, never compared to ID "5".
                width = rect[2] // 8
                for index in range(8):
                    painter.fillRect(index*width+2, 4, width-4, rect[3]-8,
                                     QColor('#d8bd83' if index+1 == selected else '#604020'))
            else:
                painter.fillRect(4, 4, rect[2]-8, rect[3]-8, QColor('#d8bd83'))
            painter.end()
            return image
        images = {name: patch_image(name) for name in regions}
        def selected_pair(reader, config, rect):
            name = next(name for name, expected in regions.items() if expected == rect)
            return images[name], images[name]
        with patch('craftingexile.merchant.ReadOnlyReader') as factory, \
                patch('craftingexile.merchant.pair', side_effect=selected_pair):
            factory.return_value.merchant_wait_seconds = 0
            identity = capture_identity(cfg, threading.Event())
            identity['accepted'] = True; cfg['identity'] = identity
            verify_identity(factory.return_value, cfg)
            factory.return_value.read.assert_not_called()
            images['tabs'] = patch_image('tabs', selected=5)
            with self.assertRaisesRegex(BackendError, 'does not match'):
                verify_identity(factory.return_value, cfg)

    def test_wrong_panel_or_tab_is_rejected_before_item_copy(self):
        cfg = config()
        reader = Reader([])
        mismatch = QImage(248, 34, QImage.Format.Format_RGB32)
        mismatch.fill(QColor(255, 255, 255))
        with patch("craftingexile.merchant.pair", return_value=(mismatch, mismatch)):
            with self.assertRaisesRegex(BackendError, "does not match"): verify_identity(reader, cfg)
        self.assertEqual(reader.points, [])

    def test_identical_adjacent_cluster_products_are_two_items_not_one(self):
        raw = cluster(["Life from Death", "Blessed Rebirth"], extra="Note: ~b/o 5 divine")
        snap = new_snapshot(config())
        scan_cells(Reader([raw, raw] + [ClipboardReadTimeout("no copy")] * 142), snap, default_catalog())
        summary = report(snap, default_catalog())
        self.assertEqual(summary["products"][0]["observed"], 2)
        self.assertEqual(summary["products"][0]["priced"], 2)
        self.assertEqual(summary["unread"], 142)
        self.assertEqual(summary["empty"], 0)
        self.assertFalse(snap["sales_inferred"])

    def test_visual_match_requires_copy_attempt_and_no_item_text(self):
        snap = new_snapshot(config())
        visual = {(r, c): dict(empty_candidate=True) for r in range(1, 13) for c in range(1, 13)}
        reader = Reader([ClipboardReadTimeout("no copy")] * 144)
        scan_cells(reader, snap, default_catalog(), visual)
        self.assertEqual(len(reader.points), 144)
        self.assertEqual(report(snap, default_catalog())["empty"], 144)

    def test_item_text_overrides_empty_reference_and_invalidates_earlier_empty_cells(self):
        snap = new_snapshot(config())
        visual = {(r, c): dict(empty_candidate=True) for r in range(1, 13) for c in range(1, 13)}
        raw = cluster(["Life from Death", "Blessed Rebirth"])
        scan_cells(Reader([ClipboardReadTimeout("no copy"), raw] + [ClipboardReadTimeout("no copy")] * 142), snap, default_catalog(), visual)
        self.assertTrue(snap["reference_contradicted"])
        self.assertEqual(report(snap, default_catalog())["empty"], 0)
        self.assertEqual(report(snap, default_catalog())["products"][0]["observed"], 1)

    def test_ambiguous_product_is_not_counted_and_noncluster_footprints_are_cells(self):
        catalog = default_catalog()
        duplicate = copy.deepcopy(catalog["products"][0])
        duplicate["id"] = "duplicate"
        catalog["products"].append(duplicate)
        item = classify(cluster(["Life from Death", "Blessed Rebirth"]), catalog)
        self.assertEqual(item["kind"], "Ambiguous")
        self.assertIsNone(item["product_id"])
        boots = "Item Class: Boots\nRarity: Rare\nDire Track\nShagreen Boots\n--------\nItem Level: 61\n--------\nNote: ~b/o 5 chaos"
        self.assertEqual(classify(boots, catalog)["kind"], "Other item cell")

    def test_interruption_keeps_partial_observations_without_complete_claim(self):
        snap = new_snapshot(config())
        reader = Reader([cluster(), CraftCancelled("F8")])
        with self.assertRaises(CraftCancelled): scan_cells(reader, snap, default_catalog())
        self.assertEqual(snap["state"], "Interrupted")
        self.assertEqual(len(snap["records"]), 1)
        self.assertFalse(report(snap, default_catalog())["complete"])

    def test_live_scan_closes_reader_on_wrong_panel(self):
        cfg = config()
        snap = new_snapshot(cfg)
        with patch("craftingexile.merchant.ReadOnlyReader") as factory, patch("craftingexile.merchant.verify_identity", side_effect=BackendError("wrong panel")):
            with self.assertRaises(BackendError): live_scan(cfg, default_catalog(), threading.Event(), snap)
            factory.return_value.close.assert_called_once()
            factory.return_value.read.assert_not_called()

    def test_ui_cancel_export_state_and_stash_counts_are_separate(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.inventory_app import InventoryWindow
        from craftingexile.storage import atomic_json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "inventory.json"
            state = dict(schema=1, grid=dict(first=[-3081, 175], last=[-2513, 745]), snapshots={},
                         catalog=default_catalog(), merchant=config())
            atomic_json(path, state)
            window = InventoryWindow(path)
            page = window.merchant_page
            self.assertEqual(page.products.item(0, 1).text(), "Not scanned")
            with patch("craftingexile.merchant_ui.focus_preserving_geometry"):
                page.begin("scan")
            self.assertTrue(page.timer.isActive())
            self.assertIsNone(window.worker)
            window.stop()
            self.assertFalse(page.timer.isActive())
            self.assertFalse(window.busy)
            snap = new_snapshot(config())
            scan_cells(Reader([cluster(["Life from Death", "Blessed Rebirth"])] + [ClipboardReadTimeout("no copy")]*143), snap, state["catalog"])
            page.task = "scan"
            page.completed(snap, "")
            self.assertEqual(page.products.item(0, 1).text(), "1")
            self.assertEqual(stock_report(window.state["snapshots"], state["catalog"])[0][0]["observed"], 0)
            self.assertEqual(window.state["grid"], state["grid"])
            window.close()
