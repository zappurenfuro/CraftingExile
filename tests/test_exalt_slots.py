import unittest
from craftingexile.core import parse_item, decide, validate_recipe
from craftingexile.runner import ReplayBackend, run_craft

LIFE="1 Added Passive Skill is Life from Death"
BLESSED="1 Added Passive Skill is Blessed Rebirth"
RULES=[{"text":t,"affix":"P","weight":1} for t in (LIFE,BLESSED)]
RECIPE={"mode":"regal","method":"alteration","magic_rules":RULES,"magic_target_weight":1,
        "rare_rules":RULES,"rare_target_weight":2,"regal_group":False,"exalt":True,
        "exalt_min":1,"exalt_affix":"P","allow_scour":True,"annul":False}

def jewel(prefixes,suffixes):
    text="Item Class: Jewels\nRarity: Rare\nSpirit Ornament\nMedium Cluster Jewel\n--------\nItem Level: 83\n--------\n"
    for side,mods in (("Prefix",prefixes),("Suffix",suffixes)):
        for index,mod in enumerate(mods):
            text+=f'{{ {side} Modifier "Test{index}" (Tier: 1) }}\n{mod}\n'
    return text

class ExaltSlotTests(unittest.TestCase):
    def test_full_prefixes_do_not_exalt_even_with_empty_suffixes(self):
        text=jewel([LIFE,"1 Added Passive Skill is Feasting Fiends"],[])
        decision=decide(parse_item(text),RECIPE)
        self.assertEqual(decision.action,"scouring")
        self.assertIn("no open prefix",decision.reason)
        normal="Item Class: Jewels\nRarity: Normal\nMedium Cluster Jewel\n--------\nItem Level: 83\n--------\n"
        backend=ReplayBackend([text,normal])
        result=run_craft(backend,RECIPE,[],{"max_actions":1})
        self.assertEqual(result["counts"],{"scouring":1})

    def test_open_prefix_allows_exalt_when_weight_met(self):
        self.assertEqual(decide(parse_item(jewel([LIFE],["+10 to Strength","+10 to Dexterity"])),RECIPE).action,"exalted")

    def test_required_open_slot_does_not_bypass_weight(self):
        self.assertEqual(decide(parse_item(jewel(["other"],[])),RECIPE).action,"scouring")

    def test_finished_item_never_exalts_or_scours(self):
        self.assertEqual(decide(parse_item(jewel([LIFE,BLESSED],[])),RECIPE).action,"success")

    def test_no_scouring_stops_instead(self):
        self.assertEqual(decide(parse_item(jewel([LIFE,"other"],[])),{**RECIPE,"allow_scour":False}).action,"stop")

    def test_suffix_gate_and_legacy_any_gate(self):
        item=parse_item(jewel([LIFE],["+10 to Strength","+10 to Dexterity"]))
        self.assertEqual(decide(item,{**RECIPE,"exalt_affix":"S"}).action,"scouring")
        full_prefix=parse_item(jewel([LIFE,"other"],[]))
        self.assertEqual(decide(full_prefix,{**RECIPE,"exalt_affix":"any"}).action,"exalted")

    def test_basic_and_group_modes_obey_same_gate(self):
        item=parse_item(jewel([LIFE,"other"],[]))
        basic={**RECIPE,"mode":"basic","rules":RULES,"target_weight":2}
        self.assertEqual(decide(item,basic).action,"scouring")
        grouped={**RECIPE,"regal_group":True,"group_rules":RULES}
        self.assertEqual(decide(item,grouped).action,"scouring")

    def test_invalid_requirement_is_rejected(self):
        self.assertTrue(validate_recipe({**RECIPE,"exalt_affix":"anything"}))
