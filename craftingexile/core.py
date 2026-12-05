"""Pure crafting decisions reconstructed from Crafter UI, presets and logs.

This module never sends input. Decisions are deliberately conservative when an
item lacks advanced affix metadata. Protected original code was not recovered.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import math
import re
from typing import Any

NUMBER = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)"
_NUMBER = re.compile(NUMBER)
_RANGE = re.compile(r"\([+-]?\d+(?:\.\d+)?\s*[-–]\s*[+-]?\d+(?:\.\d+)?\)")
_META = re.compile(r"^\{\s*(.*?)\s*\}$")
_ANNOTATION = re.compile(r"\s*\((?:implicit|crafted|fractured|enchant|enchantment|unscalable|augmented)\)", re.I)
# Advanced clipboard adds this exact presentation annotation to fixed-value
# modifiers (including cluster notables). It is not part of the modifier name.
# Keep an anchored whitelist: arbitrary text after a dash must still fail a
# full template match rather than silently accepting a different modifier.
_ADVANCED_SUFFIX = re.compile(r"\s+\u2014\s+Unscalable Value\s*$", re.I)


@dataclass
class Mod:
    text: str
    affix: str = ""
    tier: int | None = None
    values: list[float] = field(default_factory=list)
    group: int = 0
    implicit: bool = False
    fractured: bool = False
    enchant: bool = False


@dataclass
class Item:
    raw: str
    name: str
    base: str
    rarity: str
    item_class: str = ""
    item_level: int | None = None
    corrupted: bool = False
    mods: list[Mod] = field(default_factory=list)
    prefix_count: int = 0
    suffix_count: int = 0
    max_prefixes: int = 3
    max_suffixes: int = 3
    identified: bool = True
    properties: dict[str, str] = field(default_factory=dict)

    @property
    def affixes_known(self) -> bool:
        return all(m.affix in ("P", "S") for m in self.mods if not (m.implicit or m.enchant))


@dataclass
class Evaluation:
    matched: bool
    weight: float
    matched_rules: list[int]
    details: list[str]


@dataclass
class Decision:
    action: str
    reason: str
    # An Exalt on an item that already meets a final group. Product checks
    # must let it run instead of accepting the smaller product early.
    keeps_result: bool = False


def _clean(text: str) -> str:
    text = _RANGE.sub("", text)
    text = _ANNOTATION.sub("", text)
    text = re.sub(r"\[Tier:\s*\d+\]|\[[PS]\]", "", text, flags=re.I)
    text = _ADVANCED_SUFFIX.sub("", text)
    return " ".join(text.replace("−", "-").replace("–", "-").split()).strip()


def _numbers(text: str) -> list[float]:
    """A hyphen between digits separates a displayed range, not a sign."""
    return [abs(float(m.group())) if m.group().startswith("-") and m.start() > 0 and text[m.start() - 1].isdigit()
            else float(m.group()) for m in _NUMBER.finditer(text)]


def parse_item(text: str) -> Item:
    """Read English standard or advanced Path of Exile clipboard text.

    Each advanced modifier header defines one affix, even when it has several
    stat lines. Without headers, affix and tier remain unknown rather than being
    guessed from the wording. That distinction is retained for decision safety.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("No item text. Copy the item with Ctrl+C.")
    lines = [line.strip() for line in text.replace("\r", "").split("\n")]
    rarity_idx = next((i for i, line in enumerate(lines) if line.startswith("Rarity: ")), None)
    if rarity_idx is None:
        raise ValueError("Clipboard does not contain a Path of Exile item (missing Rarity).")
    rarity = lines[rarity_idx].split(":", 1)[1].strip()
    if rarity not in {"Normal", "Magic", "Rare", "Unique"}:
        raise ValueError(f"Unsupported item rarity: {rarity}. Select equipment, a jewel, or a flask.")
    end = next((i for i in range(rarity_idx + 1, len(lines)) if lines[i] == "--------"), len(lines))
    if end == len(lines):
        raise ValueError("Item text is incomplete (missing the first section separator).")
    names = [line for line in lines[rarity_idx + 1:end] if line]
    if not names:
        raise ValueError("The item name is missing.")
    item_class = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("Item Class:")), "")
    item_level_text = next((line.split(":", 1)[1].strip() for line in lines if line.startswith("Item Level:")), "")
    try:
        item_level = int(item_level_text) if item_level_text else None
    except ValueError as exc:
        raise ValueError("Item Level is not a number.") from exc
    item = Item(text, names[0], names[-1], rarity, item_class, item_level,
                any(line == "Corrupted" for line in lines),
                identified=not any(line == "Unidentified" for line in lines))
    if "flask" in item_class.lower() or rarity == "Magic":
        item.max_prefixes = item.max_suffixes = 1
    elif "jewel" in item_class.lower():
        item.max_prefixes = item.max_suffixes = 2
    # Normal items use the eventual rare capacity; their current count is zero.
    group = 0
    current: tuple[str, int | None, bool, bool, int, bool] | None = None
    seen_mod_section = False
    after_item_level = False
    explicit_groups: dict[str, set[int]] = {"P": set(), "S": set()}
    skipped = {"Corrupted", "Unidentified", "Mirrored", "Split", "Fractured Item",
               "Synthesised Item", "Shaper Item", "Elder Item", "Crusader Item",
               "Redeemer Item", "Hunter Item", "Warlord Item"}
    property_names = {"Quality", "Physical Damage", "Elemental Damage", "Chaos Damage", "Critical Strike Chance",
                      "Attacks per Second", "Weapon Range", "Armour", "Evasion Rating", "Energy Shield", "Ward",
                      "Chance to Block", "Sockets", "Item Level", "Level", "Str", "Dex", "Int", "Requirements",
                      "Map Tier", "Item Quantity", "Item Rarity", "Monster Pack Size"}
    for line in lines[end + 1:]:
        if not line:
            continue
        if line == "--------":
            current = None
            continue
        meta = _META.match(line)
        if meta:
            description = meta.group(1)
            group += 1
            affix = "P" if re.search(r"\bPrefix\b", description, re.I) else "S" if re.search(r"\bSuffix\b", description, re.I) else ""
            tier_match = re.search(r"\bTier:\s*(\d+)", description, re.I)
            implicit = bool(re.search(r"\bImplicit\b", description, re.I))
            enchant = bool(re.search(r"\b(?:Enchant(?:ment)?|Rune)\b", description, re.I))
            current = (affix, int(tier_match.group(1)) if tier_match else None,
                       implicit, "fractured" in description.lower(), group, enchant)
            seen_mod_section = True
            continue
        key, colon, value = line.partition(":")
        if colon and key in property_names and current is None:
            item.properties[key] = _clean(value.strip())
            after_item_level = after_item_level or key == "Item Level"
            continue
        if line in skipped or line.startswith(("Note:", "You cannot", "Place into", "Right click", "Travel to", "This item", "Requires ")):
            continue
        reminder = re.sub(r"\s*\[Tier:\s*\d+\]|\s*\[[PS]\]", "", line, flags=re.I).strip()
        if reminder.startswith("(") and reminder.endswith(")"):
            # Advanced reminder text is explanatory and not another stat/affix.
            continue
        if current is None and not after_item_level and not seen_mod_section:
            continue
        implicit_marker = bool(re.search(r"\(implicit\)", line, re.I))
        enchant_marker = bool(re.search(r"\((?:enchant|enchantment)\)", line, re.I))
        fractured_marker = "(fractured)" in line.lower()
        if current is None:
            group += 1
            legacy_affix = re.search(r"\[([PS])\]", line)
            legacy_tier = re.search(r"\[Tier:\s*(\d+)\]", line, re.I)
            veiled_affix = "P" if line == "Veiled Prefix" else "S" if line == "Veiled Suffix" else ""
            info = (legacy_affix.group(1) if legacy_affix else veiled_affix,
                    int(legacy_tier.group(1)) if legacy_tier else None,
                    implicit_marker, fractured_marker, group, enchant_marker)
        else:
            info = current
        clean = _clean(line)
        if not clean:
            continue
        mod = Mod(clean, info[0], info[1], _numbers(clean),
                  info[4], info[2] or implicit_marker, info[3] or fractured_marker, info[5] or enchant_marker)
        item.mods.append(mod)
        if mod.affix and not (mod.implicit or mod.enchant):
            explicit_groups[mod.affix].add(mod.group)
    item.prefix_count = len(explicit_groups["P"])
    item.suffix_count = len(explicit_groups["S"])
    if item.rarity == "Normal" and (item.prefix_count or item.suffix_count):
        raise ValueError("A normal item cannot have explicit prefix/suffix modifiers; check copied text.")
    if item.prefix_count > item.max_prefixes or item.suffix_count > item.max_suffixes:
        raise ValueError("Affix counts exceed item capacity; check copied item text.")
    return item


def _number(value: Any, default: float = 0.0) -> float:
    if value is None or str(value).strip() == "":
        return default
    n = float(value)
    if not math.isfinite(n):
        raise ValueError("Numbers must be finite.")
    return n


def _comparisons(spec: Any, default_op: str = ">=") -> list[tuple[str, float]]:
    if spec is None or str(spec).strip() == "":
        return []
    parts = str(spec).split(",")
    result = []
    for part in parts:
        match = re.fullmatch(r"\s*(>=|<=|==|=|>|<)?\s*(" + NUMBER + r")\s*", part)
        if not match:
            raise ValueError(f"Invalid numeric threshold: {spec}")
        result.append((match.group(1) or default_op, _number(match.group(2))))
    return result


def _satisfies(values: list[float], spec: Any, default_op: str = ">=") -> bool:
    comparisons = _comparisons(spec, default_op)
    if not comparisons:
        return True
    if not values:
        return False
    if len(comparisons) == 1:
        comparisons = comparisons * len(values)
    if len(comparisons) != len(values):
        return False
    ops = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
           ">": lambda a, b: a > b, "<": lambda a, b: a < b,
           "=": lambda a, b: a == b, "==": lambda a, b: a == b}
    return all(ops[op](value, threshold) for value, (op, threshold) in zip(values, comparisons))


@lru_cache(maxsize=2048)
def _compiled_template(cleaned_template: str) -> re.Pattern[str]:
    escaped = re.escape(cleaned_template)
    escaped = escaped.replace(r"\#", "(" + NUMBER + ")")
    escaped = escaped.replace(r"\ ", r"\s+")
    return re.compile(escaped, flags=re.I)


def _template_match(template: str, text: str) -> list[float] | None:
    template, text = _clean(template), _clean(text)
    if not template:
        return None
    match = _compiled_template(template).fullmatch(text)
    if not match:
        return None
    return [float(v) for v in match.groups()] if "#" in template else []


def _effective_affix(rule: dict) -> str:
    # The shipped catalog contains an explicitly '(implicit)' row in item_p.
    # Preserve that explicit meaning rather than misreading it as a prefix.
    if re.search(r"\(implicit\)", str(rule.get("text", "")), re.I):
        return "I"
    affix = str(rule.get("affix", "")).strip().upper()
    return "" if affix == "ANY" else "I" if affix == "IMPLICIT" else affix


def _rule_match(item: Item, rule: dict) -> bool:
    template = str(rule.get("text", "")).strip()
    pseudo = template.lower().strip("~ ")
    if pseudo in {"open prefix", "open suffix"}:
        if not item.affixes_known:
            return False
        available = item.max_prefixes - item.prefix_count if pseudo == "open prefix" else item.max_suffixes - item.suffix_count
        return available > 0 and _satisfies([float(available)], rule.get("value"))
    for mod in item.mods:
        affix = _effective_affix(rule)
        if affix in {"P", "S"} and (mod.affix != affix or mod.implicit or mod.enchant):
            continue
        if affix in {"I", "IMPLICIT"} and not mod.implicit:
            continue
        values = _template_match(template, mod.text)
        if values is None:
            continue
        if not _satisfies(values, rule.get("value")):
            continue
        if str(rule.get("tier", "") or "").strip():
            if mod.tier is None or not _satisfies([float(mod.tier)], rule.get("tier"), "<="):
                continue
        return True
    # Numeric property rules are allowed without pretending they are affixes.
    if not _effective_affix(rule):
        for key, value in item.properties.items():
            if str(rule.get("tier", "") or "").strip():
                continue
            values = _template_match(template, f"{key}: {value}")
            if values is not None:
                return _satisfies(values, rule.get("value"))
            if pseudo == key.lower():
                return _satisfies(_numbers(value), rule.get("value"))
    return False


def _rule_identity(rule: dict) -> tuple:
    return (_clean(str(rule.get("text", ""))).casefold(),
            tuple(_comparisons(rule.get("value"))), tuple(_comparisons(rule.get("tier"), "<=")),
            _effective_affix(rule))


def evaluate(item: Item, rules: list[dict], target_weight: float = 1, use_groups: bool = False) -> Evaluation:
    """Evaluate all rows; duplicate identical conditions never add extra weight.

    Groups are alternatives: all conditions in at least one group must match.
    An empty rule set never matches. Missing tier/affix metadata never satisfies
    a requirement that depends on that metadata.
    """
    if not rules:
        return Evaluation(False, 0.0, [], ["No target modifiers configured."])
    matched_rules, details, groups, seen = [], [], {}, set()
    weight = 0.0
    for index, rule in enumerate(rules):
        try:
            matches = _rule_match(item, rule)
            rule_weight = _number(rule.get("weight", 1), 1)
            identity = _rule_identity(rule)
        except (ValueError, TypeError) as exc:
            matches, rule_weight = False, 0
            details.append(f"Row {index + 1}: {exc}")
        groups.setdefault(str(rule.get("group", 1)), []).append(matches)
        if matches:
            matched_rules.append(index)
            if identity not in seen:
                weight += max(0.0, rule_weight)
                seen.add(identity)
            details.append(f"Matched: {rule.get('text', '')}")
    matched = any(all(rows) for rows in groups.values()) if use_groups else bool(matched_rules) and weight >= _number(target_weight, 1)
    return Evaluation(matched, weight, matched_rules, details)


def validate_recipe(recipe: dict) -> list[str]:
    errors: list[str] = []
    mode = recipe.get("mode", "basic")
    if mode not in {"basic", "regal"}:
        errors.append("Choose Basic craft or Regal-Group.")
    if recipe.get("exalt_affix", "any") not in {"any", "P", "S"}:
        errors.append("Exalt requirement must be any open affix, open prefix, or open suffix.")
    if recipe.get("method", "alteration") not in {"alteration", "chaos", "alchemy", "blessed", "ichor", "ember"}:
        errors.append("This crafting method is not supported.")
    final_title, final_key = ("Group", "group_rules") if recipe.get("regal_group", False) else ("Rare", "rare_rules")
    rule_sets = [("Target", recipe.get("rules", []))] if mode == "basic" else [("Magic", recipe.get("magic_rules", [])), (final_title, recipe.get(final_key, []))]
    if mode == "basic" and recipe.get("use_groups", False) and (recipe.get("exalt") or recipe.get("annul")):
        rule_sets.append(("Group Exalt/Annul weight", recipe.get("weight_rules", [])))
    if mode == "regal" and recipe.get("regal_group", False) and (recipe.get("exalt") or recipe.get("annul")) and recipe.get("rare_rules"):
        rule_sets.append(("Rare Exalt/Annul", recipe["rare_rules"]))
    for title, rules in rule_sets:
        if not isinstance(rules, list) or not rules:
            errors.append(f"{title}: add at least one modifier condition.")
            continue
        for index, rule in enumerate(rules):
            if not isinstance(rule, dict):
                errors.append(f"{title} row {index + 1}: invalid rule.")
                continue
            if not str(rule.get("text", "")).strip():
                errors.append(f"{title} row {index + 1}: modifier is empty.")
            if str(rule.get("affix", "")).upper() not in {"", "ANY", "P", "S", "I", "IMPLICIT"}:
                errors.append(f"{title} row {index + 1}: affix must be P, S, I, or blank.")
            try:
                _comparisons(rule.get("value"))
                tier = _comparisons(rule.get("tier"), "<=")
                if any(n < 1 or not n.is_integer() for _, n in tier):
                    raise ValueError("Tier must be a positive integer.")
                if _number(rule.get("weight", 1), 1) < 0:
                    raise ValueError("Weight cannot be negative.")
            except (TypeError, ValueError) as exc:
                errors.append(f"{title} row {index + 1}: {exc}")
    # The recovered Regal UI explicitly marks rare weight unused in Group
    # mode; inactive weights must not block a recipe's active completion mode.
    weight_keys = (["target_weight"] if not recipe.get("use_groups", False) else []) if mode == "basic" else ["magic_target_weight"] + ([] if recipe.get("regal_group", False) else ["rare_target_weight"])
    for key in weight_keys:
        try:
            if _number(recipe.get(key, 1), 1) <= 0:
                errors.append(f"{key.replace('_', ' ').capitalize()} must be greater than zero.")
        except (TypeError, ValueError):
            errors.append(f"{key.replace('_', ' ').capitalize()} must be a finite number.")
    for key in ("exalt_min", "annul_min"):
        try:
            if _number(recipe.get(key, 0)) < 0:
                raise ValueError()
        except (TypeError, ValueError):
            errors.append(f"{key.replace('_', ' ').capitalize()} must be a non-negative finite number.")
    return errors


def _augment(item: Item, rules: list[dict], recipe: dict) -> bool:
    if not recipe.get("use_augment", True) or item.rarity != "Magic" or not item.affixes_known:
        return False
    if item.prefix_count + item.suffix_count != 1:
        return False
    if recipe.get("always_augment", False):
        return True
    missing = "P" if not item.prefix_count else "S"
    return any(_effective_affix(rule) in {"", missing} and not _rule_match(item, rule) for rule in rules)


def _scour(recipe: dict, reason: str) -> Decision:
    if recipe.get("allow_scour", False):
        return Decision("scouring", reason)
    return Decision("stop", reason + " Enable Allow Scouring to restart this item.")


def _exalt_slot_open(item: Item, recipe: dict) -> bool:
    if not item.affixes_known:
        return False
    side = recipe.get("exalt_affix", "any")
    if side == "P":
        return item.prefix_count < item.max_prefixes
    if side == "S":
        return item.suffix_count < item.max_suffixes
    return item.prefix_count < item.max_prefixes or item.suffix_count < item.max_suffixes


def _fuller_group_reachable(item: Item, rules: list[dict]) -> bool:
    """An unmet group that contains every row of a largest met group, whose missing
    rows fit the item's open prefix/suffix slots."""
    groups: dict[str, list[tuple[bool, dict]]] = {}
    for rule in rules:
        try:
            matched = _rule_match(item, rule)
        except (ValueError, TypeError):
            matched = False
        groups.setdefault(str(rule.get("group", 1)), []).append((matched, rule))
    met = [{_rule_identity(r) for _, r in rows} for rows in groups.values() if all(ok for ok, _ in rows)]
    # Only the largest met groups count: FtF + QaD + Martial Prowess is finished
    # even though FtF + QaD + Heavy Hitter also contains its FtF + QaD part.
    met = [m for m in met if not any(m < other for other in met)]
    open_p = max(0, item.max_prefixes - item.prefix_count)
    open_s = max(0, item.max_suffixes - item.suffix_count)
    for rows in groups.values():
        identities = {_rule_identity(r) for _, r in rows}
        if all(ok for ok, _ in rows) or not any(m < identities for m in met):
            continue
        missing = [_effective_affix(r) for ok, r in rows if not ok]
        if "I" in missing:
            continue
        if missing.count("P") <= open_p and missing.count("S") <= open_s and len(missing) <= open_p + open_s:
            return True
    return False


def _upgrade_exalt(item: Item, recipe: dict) -> bool:
    """Opt-in: Exalt a rare that meets a result group while a fuller group can still roll."""
    if not (recipe.get("exalt") and recipe.get("exalt_upgrade") and recipe.get("regal_group")):
        return False
    if item.corrupted or not _exalt_slot_open(item, recipe):
        return False
    weight = evaluate(item, recipe.get("rare_rules", [])).weight
    return weight >= _number(recipe.get("exalt_min", 0)) and _fuller_group_reachable(item, recipe.get("group_rules", []))


def decide(item: Item, recipe: dict, context: dict | None = None) -> Decision:
    """Return one action; the caller must read fresh item text after every action."""
    errors = validate_recipe(recipe)
    if errors:
        return Decision("stop", errors[0])
    mode = recipe.get("mode", "basic")
    if not item.identified:
        return Decision("stop", "Identify the item before crafting.")
    if item.rarity == "Unique":
        return Decision("stop", "Unique items are not supported by this recipe.")
    if mode == "regal":
        group_final = item.rarity == "Rare" and recipe.get("regal_group", False)
        rules = recipe["group_rules"] if group_final else recipe["rare_rules"] if item.rarity == "Rare" else recipe["magic_rules"]
        target = recipe.get("rare_target_weight", 1) if item.rarity == "Rare" else recipe.get("magic_target_weight", 1)
        evaluation = evaluate(item, rules, target, group_final)
        if item.rarity == "Rare" and evaluation.matched:
            if group_final and _upgrade_exalt(item, recipe):
                return Decision("exalted", "Result group met; exalting toward a fuller group. The item is kept if it misses.", True)
            return Decision("success", "Rare item meets the final conditions.")
    else:
        rules = recipe["rules"]
        evaluation = evaluate(item, rules, recipe.get("target_weight", 1), recipe.get("use_groups", False))
        if evaluation.matched:
            return Decision("success", f"Target matched (weight {evaluation.weight:g}).")
    if item.corrupted or any(line.strip() == "Mirrored" for line in item.raw.splitlines()):
        return Decision("stop", "Cannot apply crafting currency to a corrupted or mirrored item.")
    if item.item_level is None or not item.item_class:
        return Decision("stop", "Item identity is incomplete. Copy the complete item text before crafting.")
    if not item.affixes_known:
        # Implicit-only methods can use plain text, but other state decisions
        # depend on the number and kind of explicit affixes.
        if mode == "regal" or recipe.get("method", "alteration") not in {"blessed", "ichor", "ember"}:
            return Decision("stop", "Affix metadata is missing. Enable Use Ctrl+Alt+C for item copies in Settings, or configure the game to include modifier headers in normal copies.")
    if mode == "regal":
        if item.rarity == "Normal":
            return Decision("transmutation", "Make the normal item magic before rolling.")
        if item.rarity == "Rare":
            # Recovered UISetting.show_dialog_groupcraft uses the group table
            # for completion and the rare table for Exalt/Annul scoring.
            optional_weight = (evaluate(item, recipe.get("rare_rules", [])).weight
                               if group_final and (recipe.get("exalt") or recipe.get("annul")) else evaluation.weight)
            if recipe.get("exalt", False) and optional_weight >= _number(recipe.get("exalt_min", 0)) and _exalt_slot_open(item, recipe):
                return Decision("exalted", "Rare item reached the configured exalt threshold and has an open affix.")
            if recipe.get("annul", False) and optional_weight >= _number(recipe.get("annul_min", 0)) and item.prefix_count + item.suffix_count > 1:
                return Decision("annulment", "Rare item reached the configured annul threshold.")
            reason = "Rare item did not meet the final conditions."
            if recipe.get("exalt") and optional_weight >= _number(recipe.get("exalt_min", 0)) and not _exalt_slot_open(item, recipe):
                side = {"P": "prefix", "S": "suffix", "any": "affix"}[recipe.get("exalt_affix", "any")]
                reason = f"Exalt skipped: no open {side}. " + reason
            return _scour(recipe, reason)
        if evaluation.matched:
            if recipe.get("aug_before_regal", False) and item.prefix_count + item.suffix_count == 1:
                return Decision("augmentation", "Augment before Regal is enabled; fill the second magic affix.")
            return Decision("regal", "Magic item meets its conditions; add a rare modifier.")
        if _augment(item, rules, recipe):
            return Decision("augmentation", "The missing affix side can satisfy a magic target.")
        return Decision("alteration", "Reroll magic modifiers toward the pre-Regal conditions.")
    method = recipe.get("method", "alteration")
    if item.rarity == "Rare":
        # Basic group mode's tableWidget_basic is independent from the result
        # groups. It scores optional recovery; it cannot complete a goal.
        optional_weight = (evaluate(item, recipe.get("weight_rules", [])).weight
                           if recipe.get("use_groups", False) and (recipe.get("exalt") or recipe.get("annul")) else evaluation.weight)
        if recipe.get("exalt", False) and optional_weight >= _number(recipe.get("exalt_min", 0)) and _exalt_slot_open(item, recipe):
            return Decision("exalted", "Rare item reached the configured exalt threshold and has an open affix.")
        if recipe.get("annul", False) and optional_weight >= _number(recipe.get("annul_min", 0)) and item.prefix_count + item.suffix_count > 0:
            return Decision("annulment", "Rare item reached the configured annul threshold.")
    if method == "alteration":
        if item.rarity == "Normal":
            return Decision("transmutation", "Make the normal item magic before rolling.")
        if item.rarity == "Rare":
            return _scour(recipe, "Alteration cannot reroll a rare item.")
        if _augment(item, rules, recipe):
            return Decision("augmentation", "The missing affix side can satisfy a target.")
        return Decision("alteration", "Reroll magic modifiers.")
    if method in {"chaos", "alchemy"}:
        if item.rarity == "Normal":
            return Decision("alchemy", "Make the normal item rare.")
        if item.rarity == "Magic":
            return _scour(recipe, "This method needs a normal or rare item.")
        if method == "chaos":
            return Decision("chaos", "Reroll rare modifiers.")
        return _scour(recipe, "Scour the rare item before the next Alchemy Orb.")
    if method == "blessed":
        if not any(m.implicit and m.values for m in item.mods):
            return Decision("stop", "No numeric implicit modifier was read for Blessed crafting.")
        return Decision("blessed", "Reroll implicit modifier values.")
    if method in {"ichor", "ember"}:
        if not any(word in item.item_class.lower() for word in ("helmet", "glove", "boot", "body armour")):
            return Decision("stop", "Eldritch currency requires a helmet, gloves, boots, or body armour.")
        return Decision(method, "Reroll the selected Eldritch implicit.")
    return Decision("stop", "Unsupported crafting method.")


def chain_points(area: dict) -> list[tuple[int, int]]:
    """Generate column-major cell centers in desktop coordinates."""
    try:
        left, top, width, height = (_number(area[k]) for k in ("left", "top", "width", "height"))
        cols_raw, rows_raw = _number(area["columns"]), _number(area["rows"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Chain area needs left, top, width, height, columns, and rows.") from exc
    if not cols_raw.is_integer() or not rows_raw.is_integer():
        raise ValueError("Grid rows and columns must be whole numbers.")
    cols, rows = int(cols_raw), int(rows_raw)
    if width <= 0 or height <= 0 or cols <= 0 or rows <= 0:
        raise ValueError("Chain area size, columns, and rows must be greater than zero.")
    if cols * rows > 2000:
        raise ValueError("Chain area is limited to 2,000 cells.")
    return [(int(left + width * (column + 0.5) / cols), int(top + height * (row + 0.5) / rows))
            for column in range(cols) for row in range(rows)]
