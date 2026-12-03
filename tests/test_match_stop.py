"""Regressions for the exact advanced clipboard sample supplied by the user."""
from pathlib import Path
import unittest

from craftingexile.core import decide, evaluate, parse_item
from craftingexile.runner import ReplayBackend, run_craft


FIXTURE = Path(__file__).resolve().parents[1] / "research" / "fixtures" / "life-from-death-user.txt"
LIFE = "1 Added Passive Skill is Life from Death"
BLESSED = "1 Added Passive Skill is Blessed Rebirth"
RULES = [
    {"text": LIFE, "affix": "P", "weight": 1, "value": "", "tier": ""},
    {"text": BLESSED, "affix": "P", "weight": 1, "value": "", "tier": ""},
]
RECIPE = {"mode": "basic", "method": "alteration", "rules": RULES,
          "target_weight": 1, "use_augment": False}
SETTINGS = {"max_actions": 10, "currency_limit": 10, "start_delay": 0}


class AdvancedClipboardStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.exact_text = FIXTURE.read_text(encoding="utf-8")

    def test_exact_user_item_matches_without_spending(self):
        item = parse_item(self.exact_text)
        self.assertEqual((item.rarity, item.item_level), ("Magic", 83))
        self.assertEqual((item.prefix_count, item.suffix_count), (1, 0))
        self.assertEqual([m.text for m in item.mods if m.affix == "P"], [LIFE])
        self.assertIn("\u2014 Unscalable Value", item.raw)
        result = evaluate(item, RULES, 1)
        self.assertTrue(result.matched)
        self.assertEqual(result.weight, 1)
        self.assertEqual(result.matched_rules, [0])
        self.assertEqual(decide(item, RECIPE).action, "success")
        backend = ReplayBackend([self.exact_text])
        run = run_craft(backend, RECIPE, [], SETTINGS)
        self.assertEqual(run["status"], "success")
        self.assertEqual(run["currency_used"], 0)
        self.assertEqual(backend.actions, [])

    def test_roll_stops_on_matching_frame_before_next_currency(self):
        wrong = self.exact_text.replace("Life from Death", "Feasting Fiends")
        backend = ReplayBackend([wrong, self.exact_text, wrong])
        run = run_craft(backend, RECIPE, [], SETTINGS)
        self.assertEqual(run["status"], "success")
        self.assertEqual(run["currency_used"], 1)
        self.assertEqual([action for action, _ in backend.actions], ["alteration"])
        self.assertEqual(backend.read_item(), self.exact_text)

    def test_other_selected_notable_uses_same_annotation(self):
        item = parse_item(self.exact_text.replace("Life from Death", "Blessed Rebirth"))
        self.assertTrue(evaluate(item, RULES).matched)
        self.assertEqual(decide(item, RECIPE).action, "success")

    def test_arbitrary_trailing_text_and_other_notables_do_not_match(self):
        variants = [
            self.exact_text.replace("Life from Death", "Feasting Fiends"),
            self.exact_text.replace("\u2014 Unscalable Value", "\u2014 while stationary"),
            self.exact_text.replace("\u2014 Unscalable Value", "\u2014 Unscalable Value plus another effect"),
            self.exact_text.replace(LIFE, "2 Added Passive Skills are Life from Death"),
        ]
        for text in variants:
            with self.subTest(text=text):
                self.assertFalse(evaluate(parse_item(text), RULES).matched)

    def test_numeric_ranges_still_preserve_actual_value_and_tier(self):
        text = self.exact_text.replace(LIFE + " \u2014 Unscalable Value",
                                       "2.2(2-2.4)% of Physical Attack Damage Leeched as Life")
        item = parse_item(text)
        rule = {"text": "#% of Physical Attack Damage Leeched as Life", "affix": "P",
                "value": "2.2", "tier": "1", "weight": 1}
        self.assertTrue(evaluate(item, [rule]).matched)
        self.assertFalse(evaluate(item, [{**rule, "value": "2.3"}]).matched)


if __name__ == "__main__":
    unittest.main()
