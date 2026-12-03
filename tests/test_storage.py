import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from craftingexile.core import validate_recipe
from craftingexile.storage import (
    atomic_json, default_recipe, default_state, import_original_config,
    import_recipe, load_state, save_state,
)


ROOT = Path(__file__).resolve().parent.parent
ROW = ["+# to maximum Life", "50", "3", "1", "P"]


class RecipeStorageTests(unittest.TestCase):
    def test_native_regal_group_import_and_disk_roundtrip(self):
        recipe = default_recipe()
        recipe.update(mode="regal", regal_group=True, aug_before_regal=True, exalt_affix="P",
                      magic_rules=[{"text": "+# to maximum Life", "affix": "P"}],
                      group_rules=[{"text": "+# to maximum Life", "value": "50", "weight": "1", "group": "2"},
                                   {"text": "+#% to Fire Resistance", "value": "40", "weight": "1", "group": "2"}])
        loaded = import_recipe(json.loads(json.dumps(recipe)))
        self.assertEqual(loaded, recipe)
        self.assertEqual(validate_recipe(loaded), [])
        state = default_state()
        state["recipe"] = loaded
        state["presets"]["Regal"] = copy.deepcopy(loaded)
        with tempfile.TemporaryDirectory() as tmp, patch("craftingexile.storage.data_path", return_value=Path(tmp)):
            save_state(state)
            restored = load_state()
        self.assertEqual(restored["recipe"], recipe)
        self.assertEqual(restored["presets"]["Regal"], recipe)

    def test_native_basic_groups_survive_import_without_aliasing(self):
        original = {**default_recipe(), "use_groups": True,
                    "rules": [{"text": "one", "group": 1}, {"text": "two", "group": 2}]}
        loaded = import_recipe(original)
        self.assertEqual(loaded["rules"], original["rules"])
        loaded["rules"][0]["text"] = "changed"
        self.assertEqual(original["rules"][0]["text"], "one")

    def test_supplied_example_preset_and_unsupported_harvest(self):
        presets = json.loads((ROOT / "assets" / "basic_presets.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(list(presets.keys()), ["MIN LIFE"])
        for name, raw in presets.items():
            with self.subTest(name=name):
                recipe = import_recipe(raw)
                self.assertEqual(len(recipe["rules"]), len(raw["tableWidget"]))
                self.assertEqual([r["text"] for r in recipe["rules"]], [r[0] for r in raw["tableWidget"]])
                self.assertEqual(recipe["method"], "alteration")
                self.assertEqual(validate_recipe(recipe), [])
        harvest_raw = {
            "comboBox_basicCraft": 9,
            "tableWidget": [ROW],
            "totalWeightInput": "1",
            "auguse_checkbox": False,
        }
        harvest = import_recipe(harvest_raw)
        self.assertEqual(harvest["method"], "unsupported")
        self.assertEqual(harvest["unsupported_method"], 9)
        self.assertTrue(validate_recipe(harvest))
        self.assertEqual(import_recipe(harvest)["method"], "unsupported")
        always_aug = import_recipe({"tableWidget": [ROW], "checkBox_26": True})
        self.assertTrue(always_aug["always_augment"])
        tiered = import_recipe({"tableWidget": [["#% increased Spell Damage", "", "2", "1", "P"]]})
        self.assertEqual(tiered["rules"][0]["tier"], "2")

    def test_legacy_regal_flat_weighted_tables(self):
        raw = {"comboBox_rare_regal_tab": 0, "tablemagicRWidget": [ROW],
               "tablerareRWidget": [ROW], "tablegroupRWidget": [],
               "weightMagic": "1", "weightRare": "2", "augcheckBox": True,
               "augcheckBox_2": True, "exalcheckBox": True, "exalEdit": "1.5",
               "anulcheckBox": True, "anulEdit": "2"}
        recipe = import_recipe(raw)
        self.assertEqual(recipe["mode"], "regal")
        self.assertFalse(recipe["regal_group"])
        self.assertEqual(recipe["magic_rules"][0]["text"], ROW[0])
        self.assertEqual(recipe["rare_rules"][0]["tier"], "3")
        self.assertEqual(recipe["rare_target_weight"], 2)
        self.assertTrue(recipe["aug_before_regal"])
        self.assertTrue(recipe["use_augment"])
        self.assertEqual(recipe["exalt_min"], 1.5)
        self.assertEqual(recipe["annul_min"], 2)
        self.assertFalse(recipe["allow_scour"])

    def test_unverified_legacy_group_forms_refuse_import(self):
        examples = [
            {"tableWidget": [ROW], "checkBox_29": True},
            {"comboBox_rare_regal_tab": 1, "tablemagicRWidget": [ROW], "tablegroupRWidget": [ROW]},
            {"tablemagicRWidget": [ROW], "tablerareRWidget": [ROW], "tablegroupRWidget": [ROW]},
            {"tableWidget": [[ROW, ROW]]},
            {"tableWidget": ["Group 1", ROW]},
        ]
        for raw in examples:
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "[Uu]nverified"):
                import_recipe(raw)

    def test_arbitrary_json_and_unknown_modes_are_rejected(self):
        for raw in ({"User Profile": {}}, [], {"mode": "other"}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                import_recipe(raw)

    def test_zero_weight_is_not_promoted_to_one(self):
        row = ROW.copy()
        row[3] = 0
        self.assertEqual(import_recipe({"tableWidget": [row]})["rules"][0]["weight"], "0")


class ConfigImportTests(unittest.TestCase):
    def config(self):
        return {"Current User Profile": "Example", "User Profile": {"Example": {
            "Currency position": {"itemButton": [-1703, 602], "altButton": [-3034, 368],
                                  "alt2_button": [-2700, 600], "alt9_button": [-2600, 600],
                                  "augButton": [-2994, 360], "augButton6": [-2500, 650],
                                  "exalButton9": [-2400, 600], "annulButton9": [-2300, 600],
                                  "chaosButton_5": [-2200, 600], "scouringButton_3": [-2100, 600],
                                  "alchemyButton_3": [-2000, 600]},
            "Use 2nd currency": True,
            "Chain position": [-1727, 590, 54, 114, 1, 3],
            "Chain area": [[-1700, 609], [-1700, 647], [-1700, 685]],
            "doublespinbox_data": {"doubleSpinBox": .01, "doubleSpinBox_3": 0,
                                   "doubleSpinBox_2": .1, "postMoveDelayDoubleSpinBox": .05},
            "checkbox": {"randomdelay_checkbox": True, "randomAreaCheckbox": True, "sound_checkbox": False, "checkBox_5011": True,
                         "tele_checkbox": True, "checkBox_18": True},
            "passWordUser": "private"}},
            "Settings": {"keyStart": "F2", "keySequenceEdit_2": "F1"},
            "poessid": "private", "license_key": "private", "teleid": "private"}

    def test_supported_points_delays_switches_and_no_secrets(self):
        raw = self.config()
        before = copy.deepcopy(raw)
        state = default_state()
        self.assertEqual(import_original_config(state, raw), "Example")
        self.assertEqual(raw, before)
        self.assertEqual(state["item_position"], [-1703, 602])
        self.assertEqual(state["chain_positions"], raw["User Profile"]["Example"]["Chain area"])
        self.assertEqual(state["chain_area"]["columns"], 1)
        self.assertEqual(state["currencies"]["alteration"]["positions"], [[-3034, 368], [-2700, 600], [-2600, 600]])
        self.assertEqual(len(state["currencies"]["augmentation"]["positions"]), 2)
        for currency in ("exalted", "annulment", "chaos", "scouring", "alchemy"):
            self.assertEqual(len(state["currencies"][currency]["positions"]), 1)
        self.assertEqual(state["settings"]["click_delay"], .01)
        self.assertEqual(state["settings"]["start_delay"], 0)
        self.assertEqual(state["settings"]["move_delay"], .05)
        self.assertTrue(state["settings"]["random_delay"])
        self.assertTrue(state["settings"]["random_click_position"])
        self.assertFalse(state["settings"]["sound"])
        self.assertTrue(state["settings"]["hold_alt_currency"])
        self.assertTrue(state["settings"]["hold_shift"])
        self.assertEqual(state["settings"]["start_hotkey"], "F6")
        self.assertEqual(state["settings"]["stop_hotkey"], "F8")
        self.assertNotIn("private", json.dumps(state))
        self.assertNotIn("tele_checkbox", json.dumps(state))

    def test_secondary_currency_flag_is_respected(self):
        raw = self.config()
        raw["User Profile"]["Example"]["Use 2nd currency"] = False
        state = default_state()
        import_original_config(state, raw)
        self.assertEqual(state["currencies"]["alteration"]["positions"], [[-3034, 368]])
        self.assertEqual(state["currencies"]["exalted"]["positions"], [])

    def test_old_delay_container_supported(self):
        raw = self.config()
        profile = raw["User Profile"]["Example"]
        profile["doublespinbox"] = profile.pop("doublespinbox_data")
        state = default_state()
        import_original_config(state, raw)
        self.assertEqual(state["settings"]["click_delay"], .01)

    def test_failed_import_is_transactional(self):
        for invalid in (float("nan"), -1, "not a delay"):
            with self.subTest(invalid=invalid):
                state = default_state()
                before = copy.deepcopy(state)
                raw = self.config()
                raw["User Profile"]["Example"]["doublespinbox_data"]["doubleSpinBox"] = invalid
                with self.assertRaises(ValueError):
                    import_original_config(state, raw)
                self.assertEqual(state, before)

    def test_unset_item_does_not_reuse_old_profile_position(self):
        raw = self.config()
        del raw["User Profile"]["Example"]["Currency position"]["itemButton"]
        state = default_state()
        state["item_position"] = [100, 100]
        import_original_config(state, raw)
        self.assertIsNone(state["item_position"])

    def test_missing_profile_rejected(self):
        with self.assertRaises(ValueError):
            import_original_config(default_state(), self.config(), "Missing")


if __name__ == "__main__":
    unittest.main()
