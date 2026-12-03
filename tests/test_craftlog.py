import unittest
from pathlib import Path

from craftingexile.runner import ReplayBackend, run_craft
from craftingexile.core import parse_item
from craftingexile.craftlog import matching_snapshot, roll_log_lines

EXACT = (Path(__file__).resolve().parents[1] / "research/fixtures/life-from-death-user.txt").read_text(encoding="utf-8")
RULE = {"text":"1 Added Passive Skill is Life from Death","weight":1,"affix":"P"}
RECIPE = {"mode":"basic","method":"alteration","rules":[RULE],"target_weight":1,"use_augment":False}


class CraftLogTests(unittest.TestCase):
    def test_every_roll_precedes_action_and_matching_roll_stops(self):
        wrong = EXACT.replace("Life from Death","Feasting Fiends")
        events=[]
        result=run_craft(ReplayBackend([wrong,EXACT,wrong]),RECIPE,[],{"max_actions":10,"currency_limit":10},on_event=events.append)
        lines=[e["message"] for e in events if e["type"]=="log"]
        self.assertEqual(result["status"],"success")
        self.assertLess(lines.index("Currency weight: 0/1"),lines.index("Using Alt"))
        self.assertIn("1 Added Passive Skill is Life from Death [Tier:1][P]",lines)
        self.assertLess(lines.index("Currency weight: 1/1"),lines.index("Found good item"))
        self.assertEqual(lines.count("Using Alt"),1)
        self.assertIn(" - Alt: 1",lines)
        snapshot=[e for e in events if e["type"]=="item"][-1]
        self.assertEqual(snapshot["text"],EXACT)
        self.assertTrue(snapshot["evaluation"]["matched"])
        self.assertEqual(snapshot["decision"]["action"],"success")

    def test_group_diagnostics_use_completion_groups_and_separate_weights(self):
        item=parse_item(EXACT)
        recipe={**RECIPE,"use_groups":True,"rules":[{**RULE,"group":1},{"text":"other", "group":1}],
                "exalt":True,"weight_rules":[{**RULE,"weight":4}]}
        snapshot=matching_snapshot(item,recipe)
        self.assertFalse(snapshot["matched"])
        self.assertEqual(snapshot["recovery_weight"],4)
        lines=roll_log_lines(item,snapshot)
        self.assertIn("Group 1: 1/2 conditions matched",lines)
        self.assertIn("Exalt/Annul weight: 4",lines)

    def test_unchanged_item_logs_zero_spend_when_already_matched(self):
        events=[]
        run_craft(ReplayBackend([EXACT]),RECIPE,[],{"max_actions":10},on_event=events.append)
        lines=[e["message"] for e in events if e["type"]=="log"]
        self.assertIn("Found good item",lines)
        self.assertIn("No Currency Used",lines)
        self.assertFalse(any(line.startswith("Using ") for line in lines))
