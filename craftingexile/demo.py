"""Deterministic examples for exercising the real parser/runner without input."""

DEMO_RECIPE = {
    "mode": "basic", "method": "alteration", "target_weight": 1,
    "rules": [{"text": "1 Added Passive Skill is Life from Death", "value": "", "tier": "", "weight": 1, "affix": "P", "group": 1}],
    "use_augment": False, "always_augment": False, "use_groups": False,
    "allow_scour": False, "exalt": False, "annul": False,
}

DEMO_ITEMS = [
    """Item Class: Jewels
Rarity: Normal
Medium Cluster Jewel
--------
Item Level: 84
--------
{ Enchantment Modifier }
Adds 4 Passive Skills (enchant)
""",
    """Item Class: Jewels
Rarity: Magic
Healthy Medium Cluster Jewel
--------
Item Level: 84
--------
{ Enchantment Modifier }
Adds 4 Passive Skills (enchant)
--------
{ Prefix Modifier "Healthy" (Tier: 3) — Life }
Added Small Passive Skills also grant: +4 to maximum Life
""",
    """Item Class: Jewels
Rarity: Magic
Reviving Medium Cluster Jewel
--------
Item Level: 84
--------
{ Enchantment Modifier }
Adds 4 Passive Skills (enchant)
--------
{ Prefix Modifier "Reviving" (Tier: 1) }
1 Added Passive Skill is Life from Death
""",
]
