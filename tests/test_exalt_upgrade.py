"""Opt-in 'Exalt finished items toward a fuller group' (Regal-Group mode)."""
import copy
import json
import os
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from craftingexile.cluster_products import apply_selection, ensure_example, product_options
from craftingexile.core import decide, parse_item
from craftingexile.inventory_catalog import match_item
from craftingexile.inventory_craft import product_decision
from craftingexile.storage import import_recipe

RECIPE_FILE = Path(__file__).resolve().parents[1] / 'recipes' / 'Large Attack Dual Wield - FtF + QaD (3 notables).json'
# recipes/ is local (gitignored); these tests need the user's saved recipe.
NEEDS_RECIPE = unittest.skipUnless(RECIPE_FILE.exists(), 'local recipe file not present')
FAMILY = '12% increased Attack Damage while Dual Wielding'
NOTABLE = '1 Added Passive Skill is '
JUNK_S = ('Added Small Passive Skills also grant: +3% to Fire Resistance',
          'Added Small Passive Skills also grant: +3 to Strength')


def jewel(prefixes, suffixes, rarity='Rare'):
    blocks = [f'{{ Prefix Modifier "P{i}" (Tier: 1) }}\n{text}' for i, text in enumerate(prefixes)]
    blocks += [f'{{ Suffix Modifier "S{i}" (Tier: 1) }}\n{text}' for i, text in enumerate(suffixes)]
    return (f'Item Class: Jewels\nRarity: {rarity}\nTest Jewel\nLarge Cluster Jewel\n--------\n'
            'Item Level: 84\n--------\nAdds 8 Passive Skills (enchant)\n'
            '2 Added Passive Skills are Jewel Sockets (enchant)\n'
            f'Added Small Passive Skills grant: {FAMILY} (enchant)\n--------\n' + '\n'.join(blocks) + '\n')


BOTH = [NOTABLE + 'Feed the Fury', NOTABLE + 'Quick and Deadly']


def fallback_recipe(upgrade=True):
    recipe = import_recipe(json.loads(RECIPE_FILE.read_text(encoding='utf-8')))
    rows = [r for r in recipe['group_rules'] if str(r['group']) == '1' and r['affix'] == 'P']
    recipe['group_rules'] += [dict(copy.deepcopy(r), group='4') for r in rows]
    recipe['exalt_upgrade'] = upgrade
    return recipe


def action(prefixes, suffixes, recipe):
    return decide(parse_item(jewel(prefixes, suffixes)), recipe)


@NEEDS_RECIPE
class ExaltUpgradeDecisionTests(unittest.TestCase):
    def test_two_notables_with_open_suffix_exalt_when_enabled(self):
        decision = action(BOTH, [], fallback_recipe())
        self.assertEqual(decision.action, 'exalted')
        self.assertTrue(decision.keeps_result)
        decision = action(BOTH, [JUNK_S[0]], fallback_recipe())
        self.assertEqual(decision.action, 'exalted')

    def test_disabled_option_accepts_the_smaller_group_immediately(self):
        self.assertEqual(action(BOTH, [], fallback_recipe(upgrade=False)).action, 'success')

    def test_no_open_suffix_keeps_the_smaller_group(self):
        self.assertEqual(action(BOTH, list(JUNK_S), fallback_recipe()).action, 'success')

    def test_full_group_completes(self):
        self.assertEqual(action(BOTH, [NOTABLE + 'Martial Prowess'], fallback_recipe()).action, 'success')

    def test_exalt_threshold_and_exalt_toggle_still_apply(self):
        recipe = fallback_recipe()
        self.assertEqual(action(BOTH, [], dict(recipe, exalt_min=9)).action, 'success')
        self.assertEqual(action(BOTH, [], dict(recipe, exalt=False)).action, 'success')

    def test_prefix_only_exalt_cannot_reach_a_suffix_group(self):
        self.assertEqual(action(BOTH, [], dict(fallback_recipe(), exalt_affix='P')).action, 'success')

    def test_unrelated_groups_are_not_chased(self):
        recipe = fallback_recipe()
        # Group 4 only; no larger group contains it.
        recipe['group_rules'] = [r for r in recipe['group_rules'] if str(r['group']) == '4']
        self.assertEqual(action(BOTH, [], recipe).action, 'success')

    def test_option_survives_import(self):
        self.assertTrue(import_recipe(fallback_recipe())['exalt_upgrade'])
        self.assertFalse(import_recipe(fallback_recipe(upgrade=False))['exalt_upgrade'])


@NEEDS_RECIPE
class ExaltUpgradeProductTests(unittest.TestCase):
    def setUp(self):
        state, self.inventory = {}, {}
        self.assignment = ensure_example(state, self.inventory)
        self.assignment['recipe'] = fallback_recipe()
        self.assignment['filters'].update(base='Large Cluster Jewel', family=FAMILY,
                                          passives_min=8, passives_max=8)
        self.options = product_options(self.assignment)
        apply_selection(self.inventory, self.assignment['id'], [o['id'] for o in self.options])
        self.session = dict(assignment=copy.deepcopy(self.inventory['catalog']['recipes'][0]),
                            catalog=self.inventory['catalog'])

    def name(self, raw):
        found = match_item(raw, self.inventory['catalog'])
        self.assertFalse(found['ambiguous'])
        return next(p['name'] for p in found['products'] if p['id'] == found['product_id'])

    def test_fallback_and_full_groups_are_separate_products(self):
        names = sorted(o['name'] for o in self.options)
        self.assertEqual(names, ['Feed the Fury + Quick and Deadly',
                                 'Feed the Fury + Quick and Deadly + Heavy Hitter',
                                 'Feed the Fury + Quick and Deadly + Martial Prowess',
                                 'Feed the Fury + Quick and Deadly + Smite the Weak'])

    def test_items_are_assigned_to_the_most_specific_product(self):
        self.assertEqual(self.name(jewel(BOTH, list(JUNK_S))), 'Feed the Fury + Quick and Deadly')
        self.assertEqual(self.name(jewel(BOTH, [NOTABLE + 'Smite the Weak', JUNK_S[0]])),
                         'Feed the Fury + Quick and Deadly + Smite the Weak')

    def test_product_check_lets_the_upgrade_exalt_run(self):
        raw = jewel(BOTH, [JUNK_S[0]])
        decision = decide(parse_item(raw), self.session['assignment']['recipe'])
        self.assertEqual(product_decision(self.session, raw, decision).action, 'exalted')
        raw = jewel(BOTH, list(JUNK_S))
        decision = decide(parse_item(raw), self.session['assignment']['recipe'])
        result = product_decision(self.session, raw, decision)
        self.assertEqual((result.action, result.reason), ('success', 'Product matched: Feed the Fury + Quick and Deadly'))


if __name__ == '__main__':
    unittest.main()
