import unittest

from craftingexile.core import parse_item, evaluate, decide, validate_recipe, chain_points


def item_text(rarity="Magic", mods=None, item_class="Wands", base="Imbued Wand", extra=""):
    body = "\n".join(mods or [])
    return f'Item Class: {item_class}\nRarity: {rarity}\nTest Item\n{base}\n--------\nQuality: +20% (augmented)\nPhysical Damage: 10-20\n--------\nItem Level: 84\n--------\n{body}\n{extra}'


def prefix(stat="80(70-89)% increased Spell Damage", tier=2, name="Runic"):
    return [f'{{ Prefix Modifier "{name}" (Tier: {tier}) — Damage, Caster }}', stat]


def suffix(stat="+32(30-35)% to Fire Resistance", tier=3):
    return [f'{{ Suffix Modifier "of Fire" (Tier: {tier}) — Elemental, Fire, Resistance }}', stat]


SPELL = {"text": "#% increased Spell Damage", "value": "70", "tier": "2", "weight": 1, "affix": "P"}
FIRE = {"text": "+#% to Fire Resistance", "value": "30", "tier": "", "weight": 1, "affix": "S"}


def recipe(**kwargs):
    return {"mode": "basic", "method": "alteration", "rules": [SPELL], "target_weight": 1, **kwargs}


class ParserTests(unittest.TestCase):
    def test_advanced_and_hybrid_affix_counts(self):
        text = item_text("Rare", prefix() + ["+50(40-60) to maximum Mana"] + suffix())
        item = parse_item(text)
        self.assertEqual((item.prefix_count, item.suffix_count), (1, 1))
        self.assertEqual(len(item.mods), 3)
        self.assertEqual(item.mods[0].values, [80])
        self.assertEqual(item.mods[0].group, item.mods[1].group)
        self.assertEqual(item.mods[0].tier, 2)

    def test_implicit_and_fractured(self):
        mods = ['{ Implicit Modifier — Damage }', '15(10-20)% increased Spell Damage (implicit)',
                '--------'] + prefix(stat="80(70-89)% increased Spell Damage (fractured)")
        item = parse_item(item_text(mods=mods))
        self.assertTrue(item.mods[0].implicit)
        self.assertTrue(item.mods[1].fractured)
        self.assertEqual(item.prefix_count, 1)

    def test_reminder_does_not_inflate_affixes(self):
        item = parse_item(item_text(mods=prefix() + ["(This is explanatory reminder text)"]))
        self.assertEqual(len(item.mods), 1)

    def test_actual_cluster_log_reminder_with_legacy_tags(self):
        item = parse_item(item_text(mods=[
            "1 Added Passive Skill is Life from Death [Tier:1][P]",
            "Added Small Passive Skills also grant: Regenerate 0.1% of Life per Second [Tier:3][S]",
            "(Passive Skills that are not Notable, Masteries, Keystones, or Jewel Sockets are Small) [Tier:3][S]",
        ], item_class="Jewels", base="Medium Cluster Jewel"))
        self.assertEqual((item.prefix_count, item.suffix_count), (1, 1))
        self.assertEqual(len(item.mods), 2)

    def test_normal_cluster_enchants_not_explicit_or_blessable(self):
        mods = ['{ Enchant Modifier }', 'Adds 4 Passive Skills (enchant)',
                'Added Small Passive Skills grant: Minions deal 10% increased Damage (enchant)']
        item = parse_item(item_text("Normal", mods, "Jewels", "Medium Cluster Jewel"))
        self.assertTrue(item.affixes_known)
        self.assertEqual(item.prefix_count + item.suffix_count, 0)
        self.assertTrue(all(m.enchant and not m.implicit for m in item.mods))
        self.assertEqual(decide(item, recipe()).action, "transmutation")
        self.assertEqual(decide(item, recipe(method="blessed")).action, "stop")

    def test_normal_numeric_implicit_allows_transmutation(self):
        item = parse_item(item_text("Normal", ['{ Implicit Modifier }', '+30 to maximum Life (implicit)']))
        self.assertTrue(item.mods[0].implicit)
        self.assertTrue(item.affixes_known)
        self.assertEqual(decide(item, recipe()).action, "transmutation")

    def test_inconsistent_normal_with_explicit_metadata_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_item(item_text("Normal", prefix()))

    def test_missing_metadata_not_guessed(self):
        item = parse_item(item_text(mods=["80% increased Spell Damage"]))
        self.assertFalse(item.affixes_known)
        self.assertIsNone(item.mods[0].tier)
        self.assertFalse(evaluate(item, [SPELL]).matched)

    def test_legacy_log_tag(self):
        item = parse_item(item_text(mods=["80% increased Spell Damage [Tier:2][P]"]))
        self.assertEqual(item.prefix_count, 1)
        self.assertTrue(evaluate(item, [SPELL]).matched)

    def test_capacities(self):
        self.assertEqual(parse_item(item_text("Rare", item_class="Jewels", base="Large Cluster Jewel")).max_prefixes, 2)
        self.assertEqual(parse_item(item_text("Magic", item_class="Utility Flasks")).max_suffixes, 1)

    def test_reject_non_item_and_currency(self):
        for text in ("", "random clipboard", "Rarity: Normal\nIncomplete item", "Rarity: Currency\nOrb of Alteration\n--------"):
            with self.assertRaises(ValueError):
                parse_item(text)

    def test_properties_and_defensive_flags(self):
        item = parse_item(item_text("Rare", prefix(), extra="Corrupted\nUnidentified"))
        self.assertTrue(item.corrupted)
        self.assertFalse(item.identified)
        self.assertEqual(item.item_level, 84)
        self.assertTrue(evaluate(item, [{"text": "Quality", "value": 20}]).matched)


class MatcherTests(unittest.TestCase):
    def setUp(self):
        self.item = parse_item(item_text("Rare", prefix() + suffix()))

    def test_weight_and_tier_direction(self):
        self.assertTrue(evaluate(self.item, [SPELL, FIRE], 2).matched)
        self.assertFalse(evaluate(self.item, [{**SPELL, "tier": 1}]).matched)
        self.assertTrue(evaluate(self.item, [{**SPELL, "tier": 3}]).matched)

    def test_fixed_numeric_text_is_not_placeholder(self):
        item = parse_item(item_text(mods=prefix("1 Added Passive Skill is Blessed Rebirth")))
        self.assertTrue(evaluate(item, [{"text": "1 Added Passive Skill is Blessed Rebirth", "weight": 1}]).matched)
        self.assertFalse(evaluate(item, [{"text": "2 Added Passive Skill is Blessed Rebirth", "weight": 1}]).matched)

    def test_compound_thresholds(self):
        item = parse_item(item_text(mods=prefix("Adds 10(5-10) to 20(15-25) Physical Damage")))
        rule = {"text": "Adds # to # Physical Damage", "value": ">=10, <=20"}
        self.assertTrue(evaluate(item, [rule]).matched)
        self.assertFalse(evaluate(item, [{**rule, "value": ">10,20"}]).matched)
        self.assertFalse(evaluate(item, [{**rule, "value": "10,20,30"}]).matched)

    def test_empty_and_duplicate_rules_do_not_succeed(self):
        self.assertFalse(evaluate(self.item, []).matched)
        result = evaluate(self.item, [SPELL, SPELL.copy()], 2)
        self.assertFalse(result.matched)
        self.assertEqual(result.weight, 1)

    def test_equivalent_any_blank_thresholds_do_not_inflate_weight(self):
        a = {**SPELL, "affix": "Any", "value": "70", "tier": "2"}
        b = {**SPELL, "affix": "", "value": ">=70.0", "tier": "<=2.0"}
        result = evaluate(self.item, [a, b], 2)
        self.assertFalse(result.matched)
        self.assertEqual(result.weight, 1)

    def test_implicit_catalog_annotation_overrides_misfiled_prefix(self):
        item = parse_item(item_text("Rare", ['{ Implicit Modifier }', '7% increased maximum Energy Shield (implicit)', '--------'] + prefix()))
        # This exact row exists in the supplied item_p catalog with affix P.
        rule = {"text": "7% increased maximum Energy Shield (implicit)", "affix": "P"}
        self.assertTrue(evaluate(item, [rule]).matched)

    def test_implicit_rule_cannot_match_item_property(self):
        self.assertFalse(evaluate(self.item, [{"text": "Quality: +#%", "value": 20, "affix": "I"}]).matched)

    def test_group_or_and(self):
        missing = {"text": "+# to maximum Life", "value": 80, "group": 1}
        rules = [{**SPELL, "group": 1}, missing, {**FIRE, "group": 2}]
        self.assertTrue(evaluate(self.item, rules, use_groups=True).matched)
        self.assertFalse(evaluate(self.item, rules[:2], use_groups=True).matched)

    def test_invalid_pseudo_threshold_is_reported_not_raised(self):
        result = evaluate(self.item, [{"text": "~Open prefix~", "tier": "bad"}])
        self.assertFalse(result.matched)
        self.assertTrue(any("Invalid numeric threshold" in detail for detail in result.details))

    def test_open_affix_requires_metadata(self):
        self.assertTrue(evaluate(self.item, [{"text": "~Open prefix~", "value": 2}]).matched)
        unknown = parse_item(item_text(mods=["80% increased Spell Damage"]))
        self.assertFalse(evaluate(unknown, [{"text": "~Open prefix~"}]).matched)

    def test_wrong_affix_and_unknown_tier_fail(self):
        self.assertFalse(evaluate(self.item, [{**SPELL, "affix": "S"}]).matched)
        missing_tier = parse_item(item_text(mods=['{ Prefix Modifier "X" }', '80% increased Spell Damage']))
        self.assertFalse(evaluate(missing_tier, [SPELL]).matched)

    def test_catalog_optional_property_templates(self):
        text = item_text("Rare", prefix()).replace("Physical Damage: 10-20", "Physical Damage: 10-20 (augmented)\nWard: 150 (augmented)\nArmour: 900 (augmented)\nEnergy Shield: 200 (augmented)")
        item = parse_item(text)
        for template, value in [("Quality: +#% (augmented)", "20"),
                                ("Physical Damage: #-# (augmented)", "10,20"),
                                ("Ward: # (augmented)", "150"),
                                ("Armour: # (augmented)", "900"),
                                ("Energy Shield: # (augmented)", "200")]:
            rule = {"text": template, "value": value, "affix": "Any"}
            self.assertTrue(evaluate(item, [rule]).matched, template)
            self.assertFalse(validate_recipe(recipe(rules=[rule])))
        self.assertFalse(evaluate(item, [{"text": "Ward: # (augmented)", "value": 151}]).matched)
        self.assertTrue(evaluate(item, [{"text": "Physical Damage", "value": "10,20"}]).matched)


class RunnerInvariantTests(unittest.TestCase):
    def test_exalt_annul_oscillation_is_bounded_by_runner(self):
        from craftingexile.runner import ReplayBackend, run_craft
        p = prefix("20% increased Spell Damage", 8) + prefix("+10 to maximum Mana", 8, "Mana") + prefix("+10 to maximum Life", 8, "Life")
        s = suffix("+10% to Fire Resistance", 8) + suffix("+10% to Cold Resistance", 8)
        five = item_text("Rare", p + s)
        six = item_text("Rare", p + s + suffix("+10% to Lightning Resistance", 8))
        backend = ReplayBackend([five, six, five, six, five])
        rec = recipe(exalt=True, annul=True, exalt_min=0, annul_min=0)
        result = run_craft(backend, rec, [], {"max_actions": 3, "currency_limit": 0})
        self.assertEqual(result["status"], "stopped")
        self.assertEqual([a for a, _ in backend.actions], ["exalted", "annulment", "exalted"])
        self.assertEqual(result["currency_used"], 3)

    def test_historical_alt_augmentation_sequence(self):
        # 2026-08-07_09.05.24.log observed these two alteration decisions,
        # followed by augmentation of a suffix-only item toward a prefix target.
        from craftingexile.runner import ReplayBackend, run_craft
        frames = [item_text(mods=prefix("28% increased Spell Damage", 7) + suffix("+48% to Fire Resistance", 1)),
                  item_text(mods=prefix("Reflects 5 Physical Damage to Melee Attackers", 3)),
                  item_text(mods=suffix("25% increased Stun and Block Recovery", 2)),
                  item_text(mods=prefix() + suffix("25% increased Stun and Block Recovery", 2))]
        backend = ReplayBackend(frames)
        result = run_craft(backend, recipe(), [], {"max_actions": 10, "currency_limit": 10})
        self.assertEqual(result["status"], "success")
        self.assertEqual([a for a, _ in backend.actions], ["alteration", "alteration", "augmentation"])


class DecisionTests(unittest.TestCase):
    def test_matching_item_no_spend(self):
        self.assertEqual(decide(parse_item(item_text(mods=prefix())), recipe()).action, "success")

    def test_normal_transmute(self):
        self.assertEqual(decide(parse_item(item_text("Normal")), recipe()).action, "transmutation")

    def test_augment_correct_side(self):
        suffix_only = parse_item(item_text(mods=suffix()))
        prefix_only = parse_item(item_text(mods=prefix("20% increased Spell Damage", tier=8)))
        self.assertEqual(decide(suffix_only, recipe()).action, "augmentation")
        self.assertEqual(decide(prefix_only, recipe()).action, "alteration")
        self.assertEqual(decide(prefix_only, recipe(always_augment=True)).action, "augmentation")
        self.assertEqual(decide(suffix_only, recipe(use_augment=False)).action, "alteration")

    def test_regal_phases_and_separate_augment(self):
        rec = recipe(mode="regal", magic_rules=[SPELL], rare_rules=[SPELL, FIRE], rare_target_weight=2)
        magic = parse_item(item_text(mods=prefix()))
        self.assertEqual(decide(magic, rec).action, "regal")
        self.assertEqual(decide(magic, {**rec, "use_augment": False, "aug_before_regal": True}).action, "augmentation")
        rare = parse_item(item_text("Rare", prefix() + suffix()))
        self.assertEqual(decide(rare, rec).action, "success")
        failed = parse_item(item_text("Rare", prefix() + suffix("+5% to Fire Resistance")))
        self.assertEqual(decide(failed, rec).action, "stop")
        self.assertEqual(decide(failed, {**rec, "allow_scour": True}).action, "scouring")

    def test_regal_group_uses_separate_final_table(self):
        rec = recipe(mode="regal", magic_rules=[SPELL], rare_rules=[], regal_group=True,
                     group_rules=[{**SPELL, "group": 1}, {**FIRE, "group": 1}])
        self.assertEqual(decide(parse_item(item_text(mods=prefix())), rec).action, "regal")
        self.assertEqual(decide(parse_item(item_text("Rare", prefix() + suffix())), rec).action, "success")

    def test_regal_group_optional_weight_comes_from_rare_table(self):
        item = parse_item(item_text("Rare", prefix() + suffix()))
        missing = {"text": "+# to maximum Life", "value": 100, "weight": 10, "affix": "P", "group": 1}
        rec = recipe(mode="regal", magic_rules=[SPELL], rare_rules=[{**FIRE, "weight": 3}], regal_group=True,
                     group_rules=[{**SPELL, "weight": 1, "group": 1}, missing],
                     exalt=True, exalt_min=3, allow_scour=True)
        self.assertEqual(decide(item, rec).action, "exalted")
        # Main group table's matched weight is irrelevant to this threshold.
        rec.update(rare_rules=[missing], exalt_min=1)
        self.assertEqual(decide(item, rec).action, "scouring")
        rec.update(rare_rules=[{**FIRE, "weight": 3}], exalt=False, annul=True, annul_min=3)
        self.assertEqual(decide(item, rec).action, "annulment")

    def test_regal_group_ignores_unused_rare_weight_and_checks_optional_rows(self):
        rec = recipe(mode="regal", magic_rules=[SPELL], rare_rules=[FIRE], regal_group=True,
                     group_rules=[SPELL], rare_target_weight=0, target_weight=0)
        self.assertFalse(validate_recipe(rec))
        self.assertEqual(decide(parse_item(item_text("Rare", prefix())), rec).action, "success")
        rec.update(exalt=True, rare_rules=[{**FIRE, "value": "invalid"}])
        self.assertTrue(any("Rare Exalt/Annul" in error for error in validate_recipe(rec)))

    def test_scour_requires_explicit_recipe_option(self):
        rare = parse_item(item_text("Rare", suffix()))
        self.assertEqual(decide(rare, recipe()).action, "stop")
        self.assertEqual(decide(rare, recipe(allow_scour=True)).action, "scouring")

    def test_unreadable_metadata_corruption_unique_no_spend(self):
        cases = [item_text(mods=["20% increased Spell Damage"]),
                 item_text(mods=suffix(), extra="Corrupted"),
                 item_text(mods=suffix(), extra="Mirrored"),
                 item_text(mods=suffix(), extra="Unidentified"),
                 item_text("Unique", suffix())]
        for text in cases:
            self.assertEqual(decide(parse_item(text), recipe()).action, "stop")

    def test_protected_items_cannot_mutate_in_all_modes(self):
        for marker in ("Corrupted", "Mirrored", "Unidentified"):
            for rarity in ("Normal", "Magic", "Rare"):
                mods = [] if rarity == "Normal" else suffix()
                item = parse_item(item_text(rarity, mods, extra=marker))
                for rec in (recipe(), recipe(method="chaos"), recipe(method="alchemy", allow_scour=True),
                            recipe(exalt=True), recipe(annul=True),
                            recipe(mode="regal", magic_rules=[SPELL], rare_rules=[SPELL], allow_scour=True)):
                    self.assertIn(decide(item, rec).action, {"stop", "success"})

    def test_split_is_not_a_mutation_block(self):
        item = parse_item(item_text(mods=suffix(), extra="Split"))
        self.assertEqual(decide(item, recipe()).action, "augmentation")

    def test_incomplete_identity_never_mutates(self):
        for text in (item_text("Normal").replace("Item Level: 84", ""),
                     item_text("Normal").replace("Item Class: Wands", "")):
            self.assertEqual(decide(parse_item(text), recipe()).action, "stop")

    def test_unrecognized_normal_modifiers_stop_before_transmutation(self):
        normal = parse_item(item_text("Normal", ["unrecognized modifier information"]))
        self.assertFalse(normal.affixes_known)
        self.assertEqual(decide(normal, recipe()).action, "stop")

    def test_chaos_and_alchemy_transitions(self):
        normal = parse_item(item_text("Normal"))
        rare = parse_item(item_text("Rare", suffix()))
        self.assertEqual(decide(normal, recipe(method="chaos")).action, "alchemy")
        self.assertEqual(decide(rare, recipe(method="chaos")).action, "chaos")
        self.assertEqual(decide(rare, recipe(method="alchemy", allow_scour=True)).action, "scouring")

    def test_exalt_annul_respect_rarity_capacity(self):
        rare = parse_item(item_text("Rare", suffix()))
        self.assertEqual(decide(rare, recipe(exalt=True, exalt_min=0)).action, "exalted")
        self.assertEqual(decide(rare, recipe(annul=True, annul_min=0)).action, "annulment")
        magic = parse_item(item_text(mods=suffix()))
        self.assertNotEqual(decide(magic, recipe(exalt=True)).action, "exalted")

    def test_basic_group_optional_recovery_uses_separate_weight_table(self):
        rare = parse_item(item_text("Rare", prefix() + suffix()))
        missing = {"text": "+# to maximum Life", "value": 100, "weight": 1, "affix": "P", "group": 1}
        rec = recipe(use_groups=True, rules=[{**SPELL, "weight": 1, "group": 1}, missing],
                     weight_rules=[{**FIRE, "weight": 3}], exalt=True, exalt_min=3, allow_scour=True)
        self.assertEqual(decide(rare, rec).action, "exalted")
        rec.update(weight_rules=[missing], exalt_min=1)
        self.assertEqual(decide(rare, rec).action, "scouring")
        rec.update(weight_rules=[{**FIRE, "weight": 3}], exalt=False, annul=True, annul_min=3)
        self.assertEqual(decide(rare, rec).action, "annulment")
        rec.update(rules=[SPELL], weight_rules=[missing])
        self.assertEqual(decide(rare, rec).action, "success")

    def test_basic_group_optional_recovery_requires_valid_weight_rows(self):
        for flag in ("exalt", "annul"):
            rec = recipe(use_groups=True, **{flag: True})
            self.assertTrue(any("Group Exalt/Annul weight" in error for error in validate_recipe(rec)))
            self.assertEqual(decide(parse_item(item_text("Rare", suffix())), rec).action, "stop")
            rec.update(weight_rules=[{**FIRE, "value": "invalid"}])
            self.assertTrue(any("Group Exalt/Annul weight" in error for error in validate_recipe(rec)))
        self.assertFalse(validate_recipe(recipe(use_groups=True, weight_rules=[])))
        # Weighted mode does not depend on the hidden group-weight table.
        self.assertFalse(validate_recipe(recipe(use_groups=False, weight_rules=[], exalt=True)))

    def test_bad_recipes_fail_closed(self):
        for rec in (recipe(rules=[]), recipe(target_weight=0), recipe(target_weight=float("nan")),
                    recipe(rules=[{**SPELL, "value": "junk"}]), recipe(method="unknown")):
            self.assertTrue(validate_recipe(rec))
            self.assertEqual(decide(parse_item(item_text("Normal")), rec).action, "stop")


class ChainTests(unittest.TestCase):
    def test_original_negative_monitor_example(self):
        self.assertEqual(chain_points(dict(left=-1727, top=590, width=54, height=114, columns=1, rows=3)),
                         [(-1700, 609), (-1700, 647), (-1700, 685)])

    def test_column_major(self):
        self.assertEqual(chain_points(dict(left=0, top=0, width=100, height=100, columns=2, rows=2)),
                         [(25, 25), (25, 75), (75, 25), (75, 75)])

    def test_negative_fractional_centers_truncate_toward_zero(self):
        self.assertEqual(chain_points(dict(left=-3, top=-5, width=3, height=3, columns=2, rows=2)),
                         [(-2, -4), (-2, -2), (0, -4), (0, -2)])

    def test_reject_invalid_geometry(self):
        base = dict(left=0, top=0, width=100, height=100, columns=2, rows=2)
        for patch in ({"width": 0}, {"columns": 2.5}, {"rows": -1}, {"columns": 5000}, {"left": float("nan")}):
            with self.assertRaises(ValueError):
                chain_points({**base, **patch})


if __name__ == "__main__":
    unittest.main()
