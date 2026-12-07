"""Cluster setup data and recipe-derived products, without game input.

Options describe minimal combinations accepted by a recipe. Affix capacity is
checked; the modifier catalog does not certify rollability for every base.
"""
from __future__ import annotations

import copy
from functools import lru_cache
import hashlib
import itertools
import json

from .core import _rule_identity, evaluate, parse_item, validate_recipe
from .storage import asset_path, default_recipe

EXAMPLE_NAME = 'Ex: Medium Cluster: Minion Life'
EXAMPLE_ID = 'cluster-example-minion-life'
NOTABLE_PREFIX = '1 Added Passive Skill is '

# Enchantment facts from PathOfBuildingCommunity/PathOfBuilding,
# src/Data/ClusterJewels.lua (generated game data), checked 2026-12-03.
# https://github.com/PathOfBuildingCommunity/PathOfBuilding/blob/dev/src/Data/ClusterJewels.lua
# Multi-line enchants use the same separator as inventory.identify.
ENCHANTMENTS = {
    'Small Cluster Jewel': (
        '4% increased maximum Life', '6% increased maximum Energy Shield',
        '6% increased maximum Mana', '15% increased Armour', '15% increased Evasion Rating',
        '+2% Chance to Block Attack Damage', '2% Chance to Block Spell Damage',
        '+15% to Fire Resistance', '+15% to Cold Resistance', '+15% to Lightning Resistance',
        '+12% to Chaos Resistance', '+4% chance to Suppress Spell Damage',
        '+10 to Strength', '+10 to Dexterity', '+10 to Intelligence',
        '6% increased Mana Reservation Efficiency of Skills', '2% increased Effect of your Curses'),
    'Medium Cluster Jewel': (
        '12% increased Burning Damage', '12% increased Chaos Damage over Time',
        '12% increased Physical Damage over Time', '12% increased Cold Damage over Time',
        '10% increased Damage over Time', '10% increased Effect of Non-Damaging Ailments',
        '3% increased effect of Non-Curse Auras from your Skills', '2% increased Effect of your Curses',
        '10% increased Damage while affected by a Herald',
        'Minions deal 10% increased Damage while you are affected by a Herald',
        'Exerted Attacks deal 20% increased Damage', '15% increased Critical Strike Chance',
        'Minions have 12% increased maximum Life', '10% increased Area Damage',
        '10% increased Projectile Damage', '12% increased Trap Damage; 12% increased Mine Damage',
        '12% increased Totem Damage', '12% increased Brand Damage',
        'Channelling Skills deal 12% increased Damage', '6% increased Flask Effect Duration',
        '10% increased Life Recovery from Flasks; 10% increased Mana Recovery from Flasks'),
    'Large Cluster Jewel': (
        'Axe Attacks deal 12% increased Damage with Hits and Ailments; Sword Attacks deal 12% increased Damage with Hits and Ailments',
        'Staff Attacks deal 12% increased Damage with Hits and Ailments; Mace or Sceptre Attacks deal 12% increased Damage with Hits and Ailments',
        'Claw Attacks deal 12% increased Damage with Hits and Ailments; Dagger Attacks deal 12% increased Damage with Hits and Ailments',
        '12% increased Damage with Bows; 12% increased Damage Over Time with Bow Skills',
        'Wand Attacks deal 12% increased Damage with Hits and Ailments',
        '12% increased Damage with Two Handed Weapons', '12% increased Attack Damage while Dual Wielding',
        '12% increased Attack Damage while holding a Shield', '10% increased Attack Damage',
        '10% increased Spell Damage', '10% increased Elemental Damage', '12% increased Physical Damage',
        '12% increased Fire Damage', '12% increased Lightning Damage', '12% increased Cold Damage',
        '12% increased Chaos Damage', 'Minions deal 10% increased Damage'),
}


def enchantment_choices(base=''):
    """A fresh profile has choices before any stash is scanned."""
    return sorted(set(ENCHANTMENTS.get(base, ()) if base else
                      itertools.chain.from_iterable(ENCHANTMENTS.values())))


def example_recipe():
    """The original MIN LIFE - Regal (open prefix), independent of user files."""
    def row(name):
        return dict(text=NOTABLE_PREFIX + name, value='', tier='', weight='1', affix='P', group='1')
    rules = [row('Blessed Rebirth'), row('Life from Death')]
    recipe = default_recipe()
    recipe.update(mode='regal', method='alteration', rules=copy.deepcopy(rules),
                  magic_rules=list(reversed(copy.deepcopy(rules))), rare_rules=copy.deepcopy(rules),
                  target_weight=1.0, magic_target_weight=1.0, rare_target_weight=2.0,
                  use_augment=True, always_augment=False, aug_before_regal=True,
                  allow_scour=True, exalt=True, exalt_min=1.0, exalt_affix='P',
                  annul=False, annul_min=0.0)
    return recipe


def ensure_example(state_data, inventory):
    """Add an unselected example without replacing existing recipes or settings."""
    from .inventory_catalog import filters
    recipe = example_recipe()
    presets = state_data.setdefault('presets', {})
    presets.setdefault(EXAMPLE_NAME, copy.deepcopy(recipe))
    catalog = inventory.setdefault('catalog', dict(version=1, products=[], recipes=[]))
    catalog.setdefault('products', [])
    assignments = catalog.setdefault('recipes', [])
    existing = next((a for a in assignments if a.get('cluster_example') == 1), None)
    if existing:
        return existing
    assignment_id = EXAMPLE_ID
    if any(a.get('id') == assignment_id for a in assignments):
        assignment_id += '-' + _digest(recipe)
    base = filters()
    base.update(family='Minions have 12% increased maximum Life', passives_min=4,
                passives_max=5, ilvl_min=68, ilvl_max=100)
    assignment = dict(id=assignment_id, name=EXAMPLE_NAME, recipe=recipe,
                      filters=base, products=[], selected_option_ids=[], enabled=False,
                      source='Built-in Cluster Workflow example', cluster_example=1)
    assignments.append(assignment)
    return assignment


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:18]


def final_conditions(recipe):
    """Use the same active final table as core.decide, never pre-Regal weights."""
    regal = recipe.get('mode') == 'regal'
    method = recipe.get('method', 'alteration')
    if not regal and method not in ('alteration', 'chaos', 'alchemy'):
        raise ValueError('Cluster Workflow supports Alteration, Regal, Chaos, or Alchemy recipes')
    grouped = bool(recipe.get('regal_group' if regal else 'use_groups', False))
    key = ('group_rules' if grouped else 'rare_rules') if regal else 'rules'
    return dict(rarity='Rare' if regal or method in ('chaos', 'alchemy') else 'Magic',
                rules=copy.deepcopy(recipe.get(key, [])),
                target=recipe.get('rare_target_weight' if regal else 'target_weight', 1),
                use_groups=grouped)


@lru_cache(maxsize=1)
def _notable_catalog():
    rows = json.loads(asset_path('mod_catalog.json').read_text(encoding='utf-8'))
    return {r['text'].casefold(): r for r in rows
            if r.get('category') in ('cluster_p', 'cluster_s') and r.get('affix') in ('P', 'S')
            and r.get('text', '').startswith(NOTABLE_PREFIX)}


def _sample(rules, rarity, base):
    """Synthetic rule evaluation only. This does not claim the item can roll."""
    blocks = []
    for row in rules:
        blocks.append('{ ' + ('Prefix' if row['affix'] == 'P' else 'Suffix') +
                      ' Modifier "Notable" (Tier: 1) }\n' + row['text'])
    return parse_item('Item Class: Jewels\nRarity: ' + rarity + '\nExample\n' + base +
                      '\n--------\nItem Level: 100\n--------\n' + '\n'.join(blocks))


def product_options(assignment_or_recipe):
    """Minimal notable combinations accepted by the final recipe table.

    Named notable rows support value/tier restrictions using the real evaluator.
    Other modifier/pseudo rules cannot be reduced to notable-only combinations.
    Callers show their validation error and keep the existing advanced editor.
    """
    assignment = assignment_or_recipe if 'recipe' in assignment_or_recipe else None
    recipe = assignment['recipe'] if assignment else assignment_or_recipe
    errors = validate_recipe(recipe)
    if errors:
        raise ValueError('; '.join(errors))
    final = final_conditions(recipe)
    base = (assignment or {}).get('filters', {}).get('base') or 'Large Cluster Jewel'
    rows, seen = [], set()
    def text_key(value):
        return ' '.join(str(value).split()).casefold()
    for raw in final['rules']:
        row = copy.deepcopy(raw)
        text = ' '.join(str(row.get('text', '')).split())
        entry = _notable_catalog().get(text.casefold())
        if not entry:
            raise ValueError('Automatic products need named cluster notables in the final recipe step. '
                             'Use the recipe editor for other conditions')
        affix, text = entry['affix'], entry['text']
        declared = str(row.get('affix', '')).upper()
        if declared not in ('', 'ANY', affix):
            raise ValueError(text.removeprefix(NOTABLE_PREFIX) + ' has a different prefix/suffix type in the modifier catalog')
        row['text'], row['affix'] = text, affix
        # Match core's duplicate rule semantics before making candidate sets.
        identity = _rule_identity(raw)
        if not final['use_groups'] and identity in seen:
            continue
        seen.add(identity)
        rows.append(row)
    names = list(dict.fromkeys(r['text'] for r in rows))
    if len(names) > 40:
        raise ValueError('Choose up to 40 final notables to generate product choices')
    capacity = 1 if final['rarity'] == 'Magic' else 2
    max_notables = {'Small Cluster Jewel': 1, 'Medium Cluster Jewel': 2, 'Large Cluster Jewel': 3}.get(base, 3)
    max_notables = min(max_notables, 2 * capacity)
    groups = list(dict.fromkeys(str(r.get('group', 1)) for r in final['rules']))
    def complete_groups(keys):
        return frozenset(group for group in groups if all(text_key(r['text']) in keys
                         for r in final['rules'] if str(r.get('group', 1)) == group))
    options, accepted = [], []
    for count in range(1, min(len(names), max_notables) + 1):
        for combination in itertools.combinations(names, count):
            selected = set(combination)
            selected_keys = {text_key(text) for text in selected}
            # In group mode a larger combination that completes another result
            # group (FtF + QaD + Martial Prowess over FtF + QaD) is its own product.
            complete = complete_groups(selected_keys) if final['use_groups'] else frozenset()
            if any(previous <= selected and complete <= done for previous, done in accepted):
                continue
            representatives = [next(r for r in rows if r['text'] == name) for name in combination]
            if any(sum(r['affix'] == affix for r in representatives) > capacity for affix in ('P', 'S')):
                continue
            sample = _sample(representatives, final['rarity'], base)
            result = evaluate(sample, final['rules'], final['target'], final['use_groups'])
            if not result.matched:
                continue
            # Evaluate this selected combination's contribution again on the real
            # item. Do not turn tier alternatives into an unintended AND rule.
            required = [copy.deepcopy(r) for r in final['rules'] if text_key(r['text']) in selected_keys]
            if final['use_groups']:
                required = [copy.deepcopy(r) for r in final['rules'] if str(r.get('group', 1)) in complete]
            notables = [text.removeprefix(NOTABLE_PREFIX) for text in combination]
            token = _digest(dict(notables=notables, rules=required, final=final))
            options.append(dict(id=token, name=' + '.join(notables), notables=notables,
                                rules=required, weight=result.weight, target=final['target'],
                                rarity=final['rarity'], final_conditions=copy.deepcopy(final),
                                selection_conditions=dict(rules=copy.deepcopy(required), target=final['target'],
                                                          use_groups=final['use_groups']),
                                note='Matches the recipe. Base compatibility depends on the chosen enchantment and item level.'))
            accepted.append((selected, complete))
    if not options:
        raise ValueError('No final notable combination fits this cluster size and recipe. '
                         'Check the final weights, prefix/suffix limits, and conditions')
    return options


def apply_selection(inventory, assignment_id, option_ids, *, filters=None,
                    storage_target=1, listing_target=0, enabled=True):
    """Validate atomically and update one recipe without changing the others."""
    from .inventory_catalog import catalog_in_use, new_product, validate_assignment, validate_product
    catalog = copy.deepcopy(inventory['catalog'])
    config = copy.deepcopy(inventory.get('workflow_config') or {})
    policies = config.setdefault('policies', {})
    def policy_for(pid):
        policy = policies.setdefault(pid, {})
        for key, value in dict(enabled=True, minimum='', currency='chaos', trade_url='', price_ilvl_min=1).items():
            policy.setdefault(key, value)
        return policy
    assignment = next((r for r in catalog['recipes'] if r['id'] == assignment_id), None)
    if assignment is None:
        raise ValueError('Choose an available recipe')
    if filters is not None:
        assignment['filters'] = copy.deepcopy(filters)
    options = {o['id']: o for o in product_options(assignment)}
    chosen = list(dict.fromkeys(option_ids))
    if not chosen or any(key not in options for key in chosen):
        raise ValueError('Select at least one available finished product')
    existing = {p['id']: p for p in catalog['products']}
    selected = []
    for key in chosen:
        option = options[key]
        pid = 'cluster-' + _digest([assignment_id, key])
        product = copy.deepcopy(existing.get(pid)) if pid in existing else new_product(option['name'])
        product.update(id=pid, name=option['name'], notables=copy.deepcopy(option['notables']),
                       filters=copy.deepcopy(assignment['filters']), rarity=option['rarity'],
                       final_conditions=copy.deepcopy(option['final_conditions']),
                       selection_conditions=copy.deepcopy(option['selection_conditions']),
                       required_rules=copy.deepcopy(option['rules']), generated_from=assignment_id,
                       source_option_id=key, storage_target=storage_target, listing_target=listing_target,
                       exact_notables=False)
        product.pop('cluster_saved_targets', None)
        # Preserve distinct definitions from other recipes without a name collision.
        if any(p['id'] != pid and p['name'].casefold() == product['name'].casefold()
               and p.get('generated_from') != assignment_id for p in catalog['products']):
            product['name'] += ' (' + assignment['name'] + ')'
            occupied = {p['name'].casefold() for p in catalog['products'] if p['id'] != pid and p.get('generated_from') != assignment_id}
            label, number = product['name'], 2
            while product['name'].casefold() in occupied:
                product['name'] = label + f' ({number})'
                number += 1
        validate_product(product)
        selected.append(product)
    removed = {p['id'] for p in catalog['products'] if p.get('generated_from') == assignment_id} - {p['id'] for p in selected}
    locked = set(catalog_in_use(inventory)[0]) & removed
    if locked:
        raise ValueError('A deselected product still has an active listing or unfinished job. Finish it first')
    shared = {pid for r in catalog['recipes'] if r['id'] != assignment_id for pid in r.get('products', [])}
    replaced = {p['id'] for p in selected} | (removed - shared)
    catalog['products'] = [p for p in catalog['products'] if p['id'] not in replaced] + selected
    assignment.update(products=[p['id'] for p in selected], selected_option_ids=chosen, enabled=bool(enabled))
    validate_assignment(assignment, catalog['products'])
    for product in selected:
        policy_for(product['id'])['enabled'] = bool(enabled)
    conflicts = overlap_issues(catalog)
    if conflicts: raise ValueError(conflicts[0])
    inventory['catalog'] = catalog
    inventory['workflow_config'] = config
    return selected


def _filter_ranges_overlap(a, b):
    from .inventory_catalog import normalized
    for key in ('base', 'family'):
        if a.get(key) and b.get(key) and normalized(a[key]) != normalized(b[key]): return False
    for low, high in (('passives_min', 'passives_max'), ('ilvl_min', 'ilvl_max')):
        if max(a.get(low, 0), b.get(low, 0)) > min(a.get(high) or 100, b.get(high) or 100): return False
    return True


def overlap_issues(catalog):
    """Keep a finished item attributable to one enabled recipe's stock target.

    Generated alternatives inside one recipe already have stable precedence.
    Across recipes, reject potentially shared results instead of silently
    counting one jewel twice or leaving it ambiguous after a craft.
    """
    enabled = {r['id']: r for r in catalog['recipes'] if r.get('enabled')}
    products = [p for p in catalog['products'] if p.get('generated_from') in enabled
                and p['id'] in enabled[p['generated_from']].get('products', [])]
    for first, second in itertools.combinations(products, 2):
        if first['generated_from'] == second['generated_from']: continue
        if first.get('rarity', 'Rare') != second.get('rarity', 'Rare'): continue
        if not _filter_ranges_overlap(first['filters'], second['filters']): continue
        names = set(first['notables']) | set(second['notables'])
        base = first['filters'].get('base') or second['filters'].get('base')
        maximum = {'Small Cluster Jewel': 1, 'Medium Cluster Jewel': 2, 'Large Cluster Jewel': 3}.get(base, 3)
        capacity = 1 if first.get('rarity') == 'Magic' else 2
        if len(names) > min(maximum, capacity * 2): continue
        affixes = [_notable_catalog().get((NOTABLE_PREFIX + name).casefold(), {}).get('affix') for name in names]
        if any(affixes.count(affix) > capacity for affix in ('P', 'S')): continue
        yield_message = ('Finished products could match both "' + enabled[first['generated_from']]['name'] +
                         '" and "' + enabled[second['generated_from']]['name'] +
                         '". Use separate base ranges, or keep these product choices in one recipe.')
        return [yield_message]
    return []


def remove_assignment(inventory, assignment_id):
    """Disable one plan while retaining its recipe, product history and drafts."""
    from .inventory_catalog import catalog_in_use
    catalog = copy.deepcopy(inventory['catalog'])
    config = copy.deepcopy(inventory.get('workflow_config') or {})
    assignment = next((r for r in catalog['recipes'] if r['id'] == assignment_id), None)
    if assignment is None: raise ValueError('This recipe is no longer available')
    _, used_recipes = catalog_in_use(inventory)
    if assignment_id in used_recipes:
        raise ValueError('Finish or discard this recipe\'s paused craft before removing it')
    active_listed_pids = {
        x.get('product_id')
        for x in (inventory.get('workflow') or {}).get('listings', [])
        if x.get('status') in ('listed', 'missing') and x.get('product_id')
    }
    assignment['enabled'] = False
    shared = {pid for r in catalog['recipes'] if r.get('enabled') for pid in r.get('products', [])}
    for product in catalog['products']:
        if product['id'] not in assignment.get('products', []) or product['id'] in shared: continue
        product.setdefault('cluster_saved_targets', dict(storage_target=product['storage_target'],
                                                       listing_target=product['listing_target']))
        product.update(storage_target=0, listing_target=0)
        # Keep repricing enabled for products that still have active listings in Merchant tab;
        # zeroing targets prevents any new crafting or new listings for them.
        if product['id'] not in active_listed_pids:
            config.setdefault('policies', {}).setdefault(product['id'], {})['enabled'] = False
    inventory['catalog'], inventory['workflow_config'] = catalog, config


def restore_assignment(inventory, assignment_id):
    """Re-enable a previously configured recipe, restoring its saved targets."""
    catalog = copy.deepcopy(inventory['catalog'])
    config = copy.deepcopy(inventory.get('workflow_config') or {})
    assignment = next((r for r in catalog['recipes'] if r['id'] == assignment_id), None)
    if assignment is None:
        raise ValueError('This recipe is no longer available')
    if not assignment.get('products'):
        raise ValueError('Configure this recipe in Setup first to select its finished products')
    assignment['enabled'] = True
    policies = config.setdefault('policies', {})
    by_id = {p['id']: p for p in catalog['products']}
    for pid in assignment.get('products', []):
        product = by_id.get(pid)
        if not product:
            continue
        saved = product.pop('cluster_saved_targets', None)
        if isinstance(saved, dict):
            product['storage_target'] = int(saved.get('storage_target', product.get('storage_target', 1)))
            product['listing_target'] = int(saved.get('listing_target', product.get('listing_target', 0)))
        elif product.get('storage_target', 0) == 0 and product.get('listing_target', 0) == 0:
            product['storage_target'] = 1
        policy = policies.setdefault(pid, {})
        for key, value in dict(enabled=True, minimum='', currency='chaos', trade_url='', price_ilvl_min=1).items():
            policy.setdefault(key, value)
        policy['enabled'] = True
    conflicts = overlap_issues(catalog)
    if conflicts:
        raise ValueError(conflicts[0])
    inventory['catalog'], inventory['workflow_config'] = catalog, config
