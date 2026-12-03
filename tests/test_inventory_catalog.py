import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from craftingexile.inventory import Grid, new_snapshot, scan_cells
from craftingexile.inventory_catalog import (classify_snapshot, default_catalog, filters,
    import_recipes, match_item, new_product, stock_report, validate_assignment, validate_product)
from craftingexile.inventory_catalog_ui import LIFE_EXAMPLE
from craftingexile.storage import default_recipe
from test_inventory import FakeReader, cluster


def recipe_copy():
    recipe = default_recipe()
    recipe.update(mode="regal", magic_rules=[{"text": "1 Added Passive Skill is Life from Death"}],
                  rare_rules=[{"text": "1 Added Passive Skill is Life from Death"},
                              {"text": "1 Added Passive Skill is Blessed Rebirth"}], rare_target_weight=2)
    return recipe


def catalog_with_recipe():
    catalog = default_catalog()
    imported, errors = import_recipes(recipe_copy(), "Life recipe")
    assert not errors
    recipe = imported[0]
    recipe.update(enabled=True, products=["life"])
    recipe["filters"]["family"] = "Minions have 12% increased maximum Life"
    catalog["recipes"] = imported
    return catalog


def snapshot(tab, texts):
    snap = new_snapshot(tab, Grid((100, 100), (650, 650)), [(1, i + 1) for i in range(len(texts))])
    return scan_cells(FakeReader(texts), snap)


class CatalogTests(unittest.TestCase):
    def test_user_life_jewel_matches_product_and_imported_final_conditions(self):
        result = match_item(LIFE_EXAMPLE, catalog_with_recipe())
        self.assertEqual(result["product_id"], "life")
        self.assertTrue(result["recipes"][0]["final_match"])
        self.assertFalse(result["recipes"][0]["reasons"])

    def test_optional_limits_and_exact_family(self):
        catalog = default_catalog()
        product = catalog["products"][0]
        for key, value in [("passives_min", 6), ("passives_max", 4), ("ilvl_min", 84),
                           ("base", "Large Cluster Jewel"), ("family", "Some other enchantment")]:
            with self.subTest(key=key):
                changed = copy.deepcopy(catalog)
                changed["products"][0]["filters"][key] = value
                self.assertIsNone(match_item(LIFE_EXAMPLE, changed)["product_id"])
        product["notables"] = [" LIFE from Death ", "blessed rebirth"]
        self.assertEqual(match_item(LIFE_EXAMPLE, catalog)["product_id"], "life")

    def test_extra_notables_and_single_notable_product(self):
        catalog = default_catalog()
        text = cluster(["Life from Death", "Blessed Rebirth", "Other Notable"])
        self.assertEqual(match_item(text, catalog)["product_id"], "life")
        catalog["products"][0]["exact_notables"] = True
        self.assertIsNone(match_item(text, catalog)["product_id"])
        catalog["products"][0]["notables"] = ["Life from Death"]
        self.assertEqual(match_item(cluster(["Life from Death"]), catalog)["product_id"], "life")

    def test_ambiguous_product_is_not_counted_twice(self):
        catalog = default_catalog()
        duplicate = copy.deepcopy(catalog["products"][0])
        duplicate.update(id="duplicate", name="Other life definition")
        catalog["products"].append(duplicate)
        result = match_item(LIFE_EXAMPLE, catalog)
        self.assertTrue(result["ambiguous"])
        observed = classify_snapshot(snapshot("4", [LIFE_EXAMPLE]), catalog)
        self.assertEqual(observed["records"][0]["item"]["kind"], "Ambiguous")
        self.assertFalse(observed["records"][0]["item"]["counted"])
        stocks, _ = stock_report({"4": snapshot("4", [LIFE_EXAMPLE])}, catalog)
        self.assertEqual(sum(p["observed"] for p in stocks), 0)

    def test_corrupted_magic_unidentified_and_mirrored_never_stock(self):
        for text in [LIFE_EXAMPLE + "Corrupted\n", LIFE_EXAMPLE + "Mirrored\n", LIFE_EXAMPLE + "Unidentified\n",
                     cluster(["Life from Death", "Blessed Rebirth"], rarity="Magic")]:
            self.assertIsNone(match_item(text, default_catalog())["product_id"])

    def test_reclassification_preserves_exported_observations(self):
        original = snapshot("4", [LIFE_EXAMPLE])
        before = copy.deepcopy(original)
        classify_snapshot(original, default_catalog())
        self.assertEqual(original, before)

    def test_shared_base_recipe_supports_multiple_products_and_overstock(self):
        catalog = catalog_with_recipe()
        recipe = catalog["recipes"][0]
        recipe["products"] = ["lt-ei", "lt-wa"]
        recipe["filters"]["family"] = "12% increased Chaos Damage over Time"
        catalog["products"][2]["storage_target"] = 3
        catalog["products"][3]["storage_target"] = 1
        chaos = "12% increased Chaos Damage over Time"
        wa = cluster(["Low Tolerance", "Wasting Affliction"], family=chaos)
        bases = snapshot("3", [cluster(rarity="Normal", family=chaos), cluster(rarity="Normal")])
        stocks, positions = stock_report({"3": bases, "4": snapshot("4", [wa, wa, wa])}, catalog)
        by_id = {p["id"]: p for p in stocks}
        self.assertEqual((by_id["lt-wa"]["observed"], by_id["lt-wa"]["shortfall"]), (3, 0))
        self.assertEqual(by_id["lt-ei"]["shortfall"], 3)
        self.assertEqual(positions[recipe["id"]], [(1, 1)])

    def test_disabled_or_unassigned_recipes_never_match_base(self):
        catalog = catalog_with_recipe()
        catalog["recipes"][0]["enabled"] = False
        self.assertTrue(match_item(LIFE_EXAMPLE, catalog)["recipes"][0]["reasons"])
        catalog["recipes"][0]["enabled"] = True
        catalog["recipes"][0]["filters"]["family"] = ""
        with self.assertRaises(ValueError):
            validate_assignment(catalog["recipes"][0], catalog["products"])

    def test_linked_product_base_requirements_also_apply(self):
        catalog = catalog_with_recipe()
        catalog["products"][0]["filters"]["ilvl_min"] = 84
        result = match_item(LIFE_EXAMPLE, catalog)["recipes"][0]
        self.assertIn("No linked product accepts this base", result["reasons"])
        self.assertEqual(result["base_product_ids"], [])

    def test_recipe_group_rules_and_missing_metadata_are_respected(self):
        catalog = catalog_with_recipe()
        recipe = catalog["recipes"][0]["recipe"]
        recipe["regal_group"] = True
        recipe["group_rules"] = [{"text": "1 Added Passive Skill is Life from Death", "tier": "1", "group": 1},
                                 {"text": "1 Added Passive Skill is Blessed Rebirth", "group": 1}]
        self.assertTrue(match_item(LIFE_EXAMPLE, catalog)["recipes"][0]["final_match"])
        self.assertFalse(match_item(cluster(["Life from Death", "Blessed Rebirth"]), catalog)["recipes"][0]["final_match"])

    def test_imports_are_copies_and_invalid_recipes_are_reported(self):
        document = {"presets": {"Good": recipe_copy(), "Bad": {"mode": "unknown"}}}
        accepted, rejected = import_recipes(document, "state.json")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 1)
        self.assertFalse(accepted[0]["enabled"])
        accepted[0]["recipe"]["rare_rules"].clear()
        self.assertEqual(len(document["presets"]["Good"]["rare_rules"]), 2)

    def test_product_validation(self):
        p = new_product()
        with self.assertRaises(ValueError):
            validate_product(p)
        p["notables"] = ["Life from Death", "life FROM death"]
        with self.assertRaises(ValueError):
            validate_product(p)
        p["notables"] = ["Life from Death"]
        p["filters"].update(passives_min=6, passives_max=4)
        with self.assertRaises(ValueError):
            validate_product(p)


class CatalogUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from craftingexile.inventory_app import InventoryWindow
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "inventory.json"
        self.old = dict(schema=1, grid=dict(first=[100, 100], last=[650, 650]), snapshots={"4": snapshot("4", [LIFE_EXAMPLE])})
        self.path.write_text(json.dumps(self.old), encoding="utf-8")
        self.old = json.loads(self.path.read_text(encoding="utf-8"))
        self.window = InventoryWindow(self.path)
        self.ui = self.window.catalog_ui

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_old_data_loads_and_product_edits_reclassify_without_scanning(self):
        self.assertEqual(self.window.state["snapshots"], self.old["snapshots"])
        self.ui.load_product(0)
        self.ui.storage_target.setValue(5)
        self.ui.save_product()
        self.assertEqual(self.ui.stock_table.item(0, 1).text(), "1")
        self.assertEqual(self.ui.stock_table.item(0, 3).text(), "4")
        self.ui.product_filters.spins["ilvl_min"].setValue(84)
        self.ui.save_product()
        self.assertEqual(self.ui.stock_table.item(0, 1).text(), "0")
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["snapshots"], self.old["snapshots"])
        self.assertIsNone(self.window.worker)

    def test_recipe_import_assignment_and_deletion_cleans_links(self):
        from PySide6.QtCore import Qt
        added, rejected = self.ui.import_document(recipe_copy(), "Life recipe")
        self.assertEqual(len(added), 1)
        self.ui.load_recipe(0)
        self.ui.enabled.setChecked(True)
        self.ui.recipe_filters.family.setCurrentText("Minions have 12% increased maximum Life")
        self.ui.product_choices.item(0).setCheckState(Qt.CheckState.Checked)
        self.ui.save_recipe()
        self.assertTrue(self.ui.catalog["recipes"][0]["enabled"])
        self.ui.load_product(0)
        self.ui.remove_product()
        self.assertEqual(self.ui.catalog["recipes"][0]["products"], [])
        self.assertFalse(self.ui.catalog["recipes"][0]["enabled"])

    def test_item_example_never_enters_stock_and_catalog_is_exported(self):
        before = copy.deepcopy(self.window.state["snapshots"])
        self.ui.load_example()
        self.assertIn("Product: Life from Death + Blessed Rebirth", self.ui.test_output.toPlainText())
        self.assertEqual(before, self.window.state["snapshots"])
        out = Path(self.temp.name) / "export.json"
        self.window.export_to(out)
        exported = json.loads(out.read_text())
        self.assertIn("catalog", exported)
        self.assertEqual(exported["classified_snapshots"]["4"]["records"][0]["matching"]["product_id"], "life")

    def test_scan_disables_catalog_edits(self):
        self.window.set_busy(True)
        self.assertFalse(self.window.navigation.isTabEnabled(1))
        self.window.set_busy(False)
        self.assertTrue(self.window.navigation.isTabEnabled(1))


if __name__ == "__main__":
    unittest.main()
