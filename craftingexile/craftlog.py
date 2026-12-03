"""Readable per-roll results and structured matching diagnostics."""
from .core import evaluate

CURRENCY_LABELS = {
    "alteration": "Alt", "augmentation": "Augment", "transmutation": "Transmutation",
    "regal": "Regal", "scouring": "Scouring", "alchemy": "Alchemy", "chaos": "Chaos",
    "exalted": "Exalted", "annulment": "Annul", "blessed": "Blessed", "ichor": "Ichor", "ember": "Ember",
}


def currency_label(key):
    return CURRENCY_LABELS.get(key, key)


def matching_snapshot(item, recipe):
    if recipe.get("mode", "basic") == "regal":
        rare = item.rarity == "Rare"
        grouped = rare and recipe.get("regal_group", False)
        rules = recipe.get("group_rules" if grouped else "rare_rules" if rare else "magic_rules", [])
        target = recipe.get("rare_target_weight" if rare else "magic_target_weight", 1)
        phase = "Group" if grouped else "Rare" if rare else "Magic"
    else:
        rules = recipe.get("rules", [])
        target = recipe.get("target_weight", 1)
        grouped = recipe.get("use_groups", False)
        phase = "Group" if grouped else "Currency"
    result = evaluate(item, rules, target, grouped)
    snapshot = {"phase": phase, "weight": result.weight, "target_weight": target,
                "matched": result.matched, "matched_rules": result.matched_rules,
                "details": result.details, "groups": []}
    if grouped:
        groups = {}
        for index, rule in enumerate(rules):
            groups.setdefault(str(rule.get("group", 1)), []).append(index)
        for name, rows in groups.items():
            hits = sum(index in result.matched_rules for index in rows)
            snapshot["groups"].append({"group": name, "hits": hits, "total": len(rows), "matched": hits == len(rows)})
        if recipe.get("exalt") or recipe.get("annul"):
            key = "rare_rules" if recipe.get("mode") == "regal" else "weight_rules"
            snapshot["recovery_weight"] = evaluate(item, recipe.get(key, [])).weight
    return snapshot


def roll_log_lines(item, snapshot):
    lines = [""]
    for mod in item.mods:
        if mod.enchant:
            continue
        tier = f" [Tier:{mod.tier}]" if mod.tier is not None else ""
        affix = "I" if mod.implicit else mod.affix
        lines.append(f"{mod.text}{tier}{'[' + affix + ']' if affix else ''}")
    if snapshot["groups"]:
        for group in snapshot["groups"]:
            lines.append(f"Group {group['group']}: {group['hits']}/{group['total']} conditions matched")
        if "recovery_weight" in snapshot:
            lines.append(f"Exalt/Annul weight: {snapshot['recovery_weight']:g}")
    else:
        lines.append(f"{snapshot['phase']} weight: {snapshot['weight']:g}/{float(snapshot['target_weight']):g}")
    return lines
