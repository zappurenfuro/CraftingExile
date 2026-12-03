"""Product definitions and recipe assignments. Pure matching, no input backend."""
from __future__ import annotations

import copy
import uuid
from collections import Counter

from .core import evaluate, parse_item, validate_recipe
from .inventory import identify
from .storage import import_recipe


def normalized(value):
    return " ".join(str(value).split()).casefold()


def filters():
    return dict(base="Medium Cluster Jewel", family="", passives_min=0, passives_max=0, ilvl_min=0, ilvl_max=0)


def new_product(name="New product"):
    return dict(id=uuid.uuid4().hex, name=name, notables=[], exact_notables=False,
                filters=filters(), storage_target=0, listing_target=3)


def default_catalog():
    products = []
    for key, names, family in [
        ("life", ["Life from Death", "Blessed Rebirth"], "Minions have 12% increased maximum Life"),
        ("crit", ["Pressure Points", "Quick Getaway"], "15% increased Critical Strike Chance"),
        ("lt-ei", ["Low Tolerance", "Eldritch Inspiration"], ""),
        ("lt-wa", ["Low Tolerance", "Wasting Affliction"], ""),
    ]:
        product = new_product(" + ".join(names))
        product.update(id=key, notables=names)
        product["filters"]["family"] = family
        products.append(product)
    return dict(version=1, products=products, recipes=[])


def validate_filters(value, require_family=False):
    if value.get("base", "") not in ("", "Small Cluster Jewel", "Medium Cluster Jewel", "Large Cluster Jewel"):
        raise ValueError("Choose a cluster jewel base size")
    if not isinstance(value.get("family", ""), str):
        raise ValueError("Base family must be text")
    if require_family and not value.get("family", "").strip():
        raise ValueError("Choose an exact base enchantment for this recipe assignment")
    for key in ("passives_min", "passives_max", "ilvl_min", "ilvl_max"):
        number = value.get(key, 0)
        if type(number) is not int or not 0 <= number <= 100:
            raise ValueError("Passive and item-level limits must be whole numbers from 0 to 100")
    if value.get("passives_max") and value.get("passives_min", 0) > value["passives_max"]:
        raise ValueError("Minimum passive count cannot exceed the maximum")
    if value.get("ilvl_max") and value.get("ilvl_min", 0) > value["ilvl_max"]:
        raise ValueError("Minimum item level cannot exceed the maximum")


def validate_product(product, others=()):
    if not str(product.get("name", "")).strip():
        raise ValueError("Enter a product name")
    if any(p["id"] != product["id"] and normalized(p["name"]) == normalized(product["name"]) for p in others):
        raise ValueError("A product with this name already exists")
    notables = product.get("notables")
    if not isinstance(notables, list) or not notables or any(not isinstance(n, str) or not n.strip() for n in notables):
        raise ValueError("Enter at least one required notable, one name per line")
    if len({normalized(n) for n in notables}) != len(notables):
        raise ValueError("Each required notable must appear only once")
    validate_filters(product.get("filters", {}))
    for key in ("storage_target", "listing_target"):
        if type(product.get(key)) is not int or not 0 <= product[key] <= 9999:
            raise ValueError("Stock targets must be whole numbers from 0 to 9999")
    if product.get('rarity', 'Rare') not in ('Magic', 'Rare'):
        raise ValueError('Choose a magic or rare finished product')
    if product.get('generated_from'):
        from .storage import default_recipe
        final = product.get('final_conditions') or {}
        if final.get('rarity') != product.get('rarity'):
            raise ValueError('The product rarity must match its final recipe step')
        for conditions in (final, product.get('selection_conditions') or {}):
            check = default_recipe()
            check.update(rules=conditions.get('rules', []), target_weight=conditions.get('target', 1),
                         use_groups=conditions.get('use_groups', False))
            errors = validate_recipe(check)
            if errors:
                raise ValueError('Review the generated product conditions: ' + '; '.join(errors))


def filter_mismatches(item, rule):
    reasons = []
    if rule.get("base") and normalized(item["base"]) != normalized(rule["base"]):
        reasons.append("Base size differs")
    if rule.get("family") and normalized(item["family"]) != normalized(rule["family"]):
        reasons.append("Base enchantment differs")
    for key, actual, relation, message in [
        ("passives_min", item["passives"], "min", "Too few passive skills"),
        ("passives_max", item["passives"], "max", "Too many passive skills"),
        ("ilvl_min", item["item_level"], "min", "Item level is too low"),
        ("ilvl_max", item["item_level"], "max", "Item level is too high"),
    ]:
        limit = rule.get(key, 0)
        if limit and (actual is None or (actual < limit if relation == "min" else actual > limit)):
            reasons.append(message)
    return reasons


def product_reasons(item, product, parsed=None):
    reasons = filter_mismatches(item, product.get("filters", {}))
    if not item["counted"]:
        reasons.append(item["note"])
    rarity = product.get("rarity", "Rare")
    if item["rarity"] != rarity:
        reasons.append("Requires a " + rarity.lower() + " item")
    actual = {normalized(n) for n in item["notables"]}
    missing = [n for n in product["notables"] if normalized(n) not in actual]
    if missing:
        reasons.append("Missing: " + ", ".join(missing))
    if product.get("exact_notables") and actual - {normalized(n) for n in product["notables"]}:
        reasons.append("Extra notables are not allowed")
    if product.get("generated_from"):
        final = product.get("final_conditions") or {}
        if parsed is None:
            reasons.append("Copy the complete item text to check final recipe conditions")
        elif not parsed.affixes_known:
            reasons.append("Copy advanced item text so the final modifiers can be checked")
        else:
            chosen = product.get('selection_conditions') or {}
            if not evaluate(parsed, chosen.get('rules', []), chosen.get('target', 1), chosen.get('use_groups', False)).matched:
                reasons.append("Selected product conditions are not met")
            if not evaluate(parsed, final.get("rules", []), final.get("target", 1), final.get("use_groups", False)).matched:
                reasons.append("Final recipe conditions are not met")
    return reasons


def import_recipes(document, source="Imported recipe"):
    """Import copies of native state presets, single recipes or legacy presets."""
    if not isinstance(document, dict):
        raise ValueError("Select a recipe JSON file or Crafting Exile state.json")
    if "presets" in document:
        entries = document["presets"]
    elif "recipe" in document and isinstance(document["recipe"], dict):
        entries = {str(document.get("name", source)): document["recipe"]}
    else:
        entries = {source: document}
    if not isinstance(entries, dict):
        raise ValueError("The recipe collection must be a JSON object")
    accepted, rejected = [], []
    for name, raw in entries.items():
        try:
            recipe = import_recipe(raw)
            errors = validate_recipe(recipe)
            if errors:
                raise ValueError("; ".join(errors))
            accepted.append(dict(id=uuid.uuid4().hex, name=str(name), recipe=recipe,
                                 filters=filters(), products=[], enabled=False, source=source))
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            rejected.append(f"{name}: {exc}")
    return accepted, rejected


def catalog_in_use(state):
    """Products and recipes that an open job or an active listing still needs.

    Returns ({product_id: reason}, {recipe_id: reason}). Editing them is safe
    (an open craft keeps its own pinned copy); removing them is not.
    """
    products, recipes = {}, {}
    flow = state.get("workflow") or {}
    job = flow.get("job") or {}
    if job.get("kind") in ("list", "reprice"):
        pid = (state.get("merchant_listing") or {}).get("product_id")
        if pid:
            products[pid] = "its listing or price update is unfinished"
    if job.get("kind") == "craft" or flow.get("suspended_craft"):
        assignment = (state.get("transfer_session") or {}).get("assignment") or {}
        if assignment.get("id"):
            recipes[assignment["id"]] = "the paused craft uses it"
        for pid in assignment.get("products", []):
            products.setdefault(pid, "the paused craft can produce it")
    for listing in flow.get("listings", []):
        if listing.get("status") in ("listed", "missing") and listing.get("product_id"):
            products.setdefault(listing["product_id"], "it has an active listing in the Merchant tab")
    return products, recipes


def validate_assignment(assignment, products):
    if not str(assignment.get("name", "")).strip():
        raise ValueError("Enter a recipe assignment name")
    errors = validate_recipe(assignment["recipe"])
    if errors:
        raise ValueError("; ".join(errors))
    validate_filters(assignment["filters"], require_family=assignment.get("enabled", False))
    linked = assignment.get("products", [])
    if assignment.get("enabled") and not linked:
        raise ValueError("Select at least one possible product")
    if set(linked) - {p["id"] for p in products}:
        raise ValueError("A linked product no longer exists")


def match_item(raw, catalog):
    item = identify(raw, "3")
    parsed = parse_item(raw)
    product_checks = [{"id": p["id"], "name": p["name"], "reasons": product_reasons(item, p, parsed)}
                      for p in catalog["products"]]
    products = [p for p in product_checks if not p["reasons"]]
    # Generated alternatives may overlap when an item has several accepted
    # combinations. Assign it once to the most specific alternative, then a
    # stable option ID. Unrelated/manual definitions retain manual-review rules.
    if len(products) > 1:
        definitions = {p['id']: p for p in catalog['products']}
        candidates = [definitions[p['id']] for p in products]
        active = {r['id'] for r in catalog['recipes'] if r.get('enabled')}
        preferred = [p for p in candidates if p.get('generated_from') in active]
        if preferred and len({p['generated_from'] for p in preferred}) == 1:
            candidates = preferred
        sources = {p.get('generated_from') for p in candidates}
        if None not in sources and len(sources) == 1:
            selected = min(candidates, key=lambda p: (-len(p['notables']), p.get('source_option_id', p['id'])))
            products = [p for p in products if p['id'] == selected['id']]
    recipes = []
    for assignment in catalog["recipes"]:
        reasons = filter_mismatches(item, assignment["filters"])
        if not item["counted"]:
            reasons.append(item["note"])
        if not assignment.get("enabled"):
            reasons.append("Assignment is disabled")
        if not assignment["filters"].get("family", "").strip():
            reasons.append("No base enchantment assigned")
        possible = [p["id"] for p in catalog["products"] if p["id"] in assignment["products"]
                    and not filter_mismatches(item, p["filters"])]
        if not possible:
            reasons.append("No linked product accepts this base")
        recipe = assignment["recipe"]
        result = dict(id=assignment["id"], name=assignment["name"], reasons=reasons,
                      products=assignment["products"], base_product_ids=possible,
                      final_match=False, final_note="Base filters do not match")
        if not reasons:
            rarity = 'Rare' if recipe.get('mode') == 'regal' or recipe.get('method', 'alteration') in ('chaos', 'alchemy') else 'Magic'
            if parsed.rarity != rarity:
                result["final_note"] = "Final conditions require a " + rarity.lower() + " item"
            else:
                group = recipe.get("regal_group", False) if recipe.get("mode") == "regal" else recipe.get("use_groups", False)
                rules = recipe.get("group_rules" if group else "rare_rules", []) if recipe.get("mode") == "regal" else recipe.get("rules", [])
                target = recipe.get("rare_target_weight", 1) if recipe.get("mode") == "regal" else recipe.get("target_weight", 1)
                outcome = evaluate(parsed, rules, target, group)
                result.update(final_match=outcome.matched,
                              final_note="Final conditions met" if outcome.matched else "Final conditions not met")
        recipes.append(result)
    excluded = [e["name"] for e in catalog.get("excluded_outcomes", [])
                if {normalized(n) for n in e["notables"]} <= {normalized(n) for n in item["notables"]}]
    return dict(item=item, products=products, product_checks=product_checks, recipes=recipes, excluded=excluded,
                product_id=products[0]["id"] if len(products) == 1 and not excluded else None,
                ambiguous=len(products) > 1)


def classify_snapshot(snapshot, catalog):
    """Re-evaluate copied text without mutating historical observations."""
    result = copy.deepcopy(snapshot)
    for record in result.get("records", []):
        if not record.get("raw") or record.get("status") != "Read":
            continue
        matched = match_item(record["raw"], catalog)
        record["matching"] = matched
        item = matched["item"]
        record["item"] = item
        if snapshot["tab"] == "4":
            item.update(counted=False, group="", kind="Needs review")
            if matched["excluded"]:
                item.update(kind="Unwanted", note="Excluded outcome: " + ", ".join(matched["excluded"]))
            elif matched["ambiguous"]:
                item.update(kind="Ambiguous", note="Matches multiple products: " + ", ".join(p["name"] for p in matched["products"]))
            elif matched["product_id"]:
                item.update(counted=True, kind="Product", group=matched["products"][0]["name"], note="Matches saved product definition")
            else:
                item["note"] = "No saved product definition matches this item"
        else:
            names = [r["name"] for r in matched["recipes"] if not r["reasons"]]
            item["note"] += "; matching recipe base filters: " + (", ".join(names) or "none")
    return result


def stock_report(snapshots, catalog):
    observed = classify_snapshot(snapshots.get("4", {}), catalog)
    quantities = Counter(r["matching"]["product_id"] for r in observed.get("records", [])
                         if r.get("matching") and r["matching"]["product_id"])
    bases = classify_snapshot(snapshots.get("3", {}), catalog)
    recipe_positions = {}
    for assignment in catalog["recipes"]:
        recipe_positions[assignment["id"]] = [(r["row"], r["column"]) for r in bases.get("records", [])
            if r.get("matching") and any(m["id"] == assignment["id"] and not m["reasons"] for m in r["matching"]["recipes"])]
    return [dict(id=p["id"], name=p["name"], observed=quantities[p["id"]], target=p["storage_target"],
                 shortfall=max(0, p["storage_target"] - quantities[p["id"]]), listing_target=p["listing_target"])
            for p in catalog["products"]], recipe_positions
