"""Saved first-use guidance. No screen, clipboard, network or game input.

Guide completion is evidence from the same saved configuration used by the
application. Navigating or dismissing a step never marks calibration complete.
"""
from __future__ import annotations

import copy
import re

from .core import evaluate, parse_item
from .demo import DEMO_ITEMS, DEMO_RECIPE
from .inventory import Grid
from .inventory_catalog import filters, new_product, normalized, validate_assignment, validate_product
from .storage import CURRENCIES, default_recipe
from .workflow import initialize, settings_issues
from .workflow_setup import setup_steps

VERSION = 1
STEP_ORDER = ('intro', 'practice', 'products', 'recipes', 'prices', 'grid',
              'empty', 'cell', 'currency', 'tabs', 'check', 'merchant', 'account', 'finish')
EXAMPLE_ITEM = DEMO_ITEMS[-1]
EXAMPLE_RECIPE = copy.deepcopy(DEMO_RECIPE)


def new_inventory():
    """An independent, uncalibrated profile for a first development launch."""
    state = dict(schema=1, grid=dict(first=[0, 0], last=[0, 0]), snapshots={},
                 catalog=dict(version=1, products=[], recipes=[], excluded_outcomes=[]))
    initialize(state)
    state['workflow_config'].update(sell=False, reprice=False, refill=True,
                                    max_crafts=1, max_currency=100, league='', account='',
                                    craft_timing='stable')
    caps = dict(transmutation=5, alteration=50, augmentation=20, regal=5, scouring=5)
    state['craft_config'] = dict(total_limit=100,
        currencies={key: dict(positions=[], limit=caps.get(key, 0)) for key in CURRENCIES})
    state['currency_positions_sync_version'] = 1
    ensure_progress(state)
    return state


def ensure_progress(state):
    """Add only guide defaults; existing configuration is never reset."""
    saved = state.get('onboarding')
    if not isinstance(saved, dict):
        saved = {}; state['onboarding'] = saved
    defaults = dict(version=VERSION, started=False, dismissed=False, completed=False,
                    step='intro', draft='', practice={}, mode_chosen=False)
    for key, value in defaults.items():
        saved.setdefault(key, copy.deepcopy(value))
    if saved.get('step') not in STEP_ORDER:
        saved['step'] = 'intro'
    if not isinstance(saved.get('draft'), str):
        saved['draft'] = ''
    if not isinstance(saved.get('practice'), dict):
        saved['practice'] = {}
    return saved


def should_show(state):
    """Automatic display respects completion and an explicit dismissal."""
    saved = ensure_progress(state)
    return not saved['completed'] and not saved['dismissed']


def begin(state, sell=False, apply_defaults=False):
    """Save an explicit mode choice. Budget resets require an explicit opt-in."""
    initialize(state)
    saved = ensure_progress(state)
    state['workflow_config']['sell'] = bool(sell)
    if not sell:
        state['workflow_config']['reprice'] = False
    if apply_defaults:
        state['workflow_config'].update(refill=True, max_crafts=1, max_currency=100,
                                        craft_timing='stable')
        state.setdefault('craft_config', {})['total_limit'] = 100
    saved.update(started=True, dismissed=False, mode_chosen=True, step='practice')
    return saved


def update_practice_draft(state, text):
    saved = ensure_progress(state)
    text = str(text)
    if saved['draft'] != text:
        saved['draft'] = text
        saved['practice'] = {}
    return saved


def validate_practice(state, raw):
    """Check actual item text against the introductory Life from Death rule."""
    saved = update_practice_draft(state, raw)
    result = dict(valid=False, matched=False, message='')
    try:
        item = parse_item(raw)
        outcome = evaluate(item, EXAMPLE_RECIPE['rules'], EXAMPLE_RECIPE['target_weight'])
        result.update(valid=True, matched=outcome.matched, name=item.name,
                      prefix_count=item.prefix_count, suffix_count=item.suffix_count,
                      weight=outcome.weight)
        if outcome.matched:
            result['message'] = 'Life from Death matched. The recipe would stop before another currency click'
        elif not item.affixes_known:
            result['message'] = ('The item was read, but its prefix and suffix headers are missing. '
                                 'Copy advanced item text with Ctrl+Alt+C, or load the example and check again')
        else:
            result['message'] = ('The item was read, but Life from Death did not match. '
                                 'Load the example to see a matching result, then check again')
    except (ValueError, TypeError, KeyError) as exc:
        result['message'] = str(exc).rstrip('.') + '. Paste the complete copied item text or load the example'
    saved['practice'] = result
    return result


def create_example_product(state):
    """Opt-in real catalog entries. Never replace a user's product or recipe.

    Filters mirror the existing verified Life jewel fixture: a medium minion
    life base, four to five passives, item level 83 or higher. The recipe stops
    on a failed rare result; it never enables Scouring, Exalt or Annul recovery.
    """
    initialize(state)
    catalog = state['catalog']
    name = 'Life from Death + Blessed Rebirth'
    products = catalog['products']
    existing = next((p for p in products if normalized(p.get('name', '')) == normalized(name)), None)
    if existing:
        assignment = next((r for r in catalog['recipes'] if r.get('onboarding_example')
                           and existing['id'] in r.get('products', [])), None)
        if assignment:
            return dict(product=existing, recipe=assignment, created=False)
        raise ValueError('A product with this name already exists. Open Products and Recipes to finish its setup')
    product = new_product(name)
    product.update(notables=['Life from Death', 'Blessed Rebirth'], storage_target=1, listing_target=0)
    product['filters'].update(family='Minions have 12% increased maximum Life',
                              passives_min=4, passives_max=5, ilvl_min=83)
    recipe = default_recipe()
    rules = [dict(text='1 Added Passive Skill is ' + notable, affix='P', value='', tier='', weight=1, group=1)
             for notable in product['notables']]
    recipe.update(mode='regal', magic_rules=copy.deepcopy(rules), rare_rules=copy.deepcopy(rules),
                  magic_target_weight=1, rare_target_weight=2, use_augment=True, aug_before_regal=True,
                  allow_scour=False, exalt=False, annul=False)
    assignment = dict(id='onboarding-' + product['id'], name=name, recipe=recipe,
                      filters=copy.deepcopy(product['filters']), products=[product['id']], enabled=True,
                      source='First-use example', onboarding_example=True)
    validate_product(product, products)
    validate_assignment(assignment, products + [product])
    products.append(product); catalog['recipes'].append(assignment)
    initialize(state)
    return dict(product=product, recipe=assignment, created=True)


def required_currencies(state):
    """Conservative union of currencies enabled by the saved recipe policies."""
    required = set()
    for assignment in state.get('catalog', {}).get('recipes', []):
        if not assignment.get('enabled'):
            continue
        recipe = assignment.get('recipe') or {}
        if recipe.get('mode') == 'regal':
            required.update(('transmutation', 'alteration', 'regal'))
        else:
            method = recipe.get('method', 'alteration')
            required.add(method)
            if method == 'alteration': required.add('transmutation')
            if method in ('alchemy', 'chaos'): required.add('alchemy')
            if method == 'alchemy': required.add('scouring')
        if ((recipe.get('mode') == 'regal' or recipe.get('method', 'alteration') == 'alteration')
                and (recipe.get('use_augment', True) or recipe.get('aug_before_regal'))):
            required.add('augmentation')
        for option, currency in (('allow_scour', 'scouring'), ('exalt', 'exalted'), ('annul', 'annulment')):
            if recipe.get(option): required.add(currency)
    return [key for key in CURRENCIES if key in required]


def _valid_point(point):
    return (isinstance(point, (tuple, list)) and len(point) == 2
            and all(type(number) is int for number in point))


def _grid_error(state):
    try:
        grid = state.get('grid') or {}
        if not _valid_point(grid.get('first')) or not _valid_point(grid.get('last')):
            raise ValueError('Capture both stash cell centres')
        Grid(tuple(grid['first']), tuple(grid['last'])).validate()
        return ''
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        return str(exc)


def _make_step(key, title, how, done, detail, target=None, phase='Get started', optional=False):
    return dict(key=key, title=title, how=how, done=bool(done), detail=detail,
                target=target, phase=phase, group=phase, needed=True, optional=optional)


def guide_steps(state, currencies=None):
    """Current evidence and recovery instructions for every guide step."""
    saved = ensure_progress(state)
    steps = {step['key']: dict(step) for step in setup_steps(state, currencies)}
    config = state['workflow_config']
    products = state.get('catalog', {}).get('products') or []
    recipes = state.get('catalog', {}).get('recipes') or []
    profile = state.get('empty_reference') or {}
    window = profile.get('window_rect')
    for key, step in steps.items():
        step['optional'] = key in ('merchant', 'account')
        step['phase'] = ('Choose what to craft' if key in ('products', 'recipes', 'prices') else
                         'Optional selling' if key in ('merchant', 'account') else 'Connect the game')

    steps['intro'] = _make_step('intro', 'Set up your first craft',
        'First check a copied item, then choose a product and connect your game layout. '
        'Start with crafting and storage. Selling can be added later',
        saved['mode_chosen'], 'Choose how you want to use the app')
    practice = saved['practice']
    steps['practice'] = _make_step('practice', 'Check an item before spending currency',
        'This rule looks for the Life from Death prefix. Load the example, or paste an item copied '
        'from Path of Exile, then check whether it matches',
        practice.get('valid') and practice.get('matched'),
        practice.get('message') or 'No item checked yet. This check sends no input to the game')

    error = _grid_error(state)
    steps['grid'].update(done=not error, detail=error or 'Both cell centres form a valid stash grid')
    steps['grid']['how'] = ('Open your Bases tab. Press the top-left Capture button, then move the pointer '
                            'to that cell centre during the countdown. Repeat for the bottom-right cell')
    reference_ok = (steps['empty']['done'] and not error and profile.get('grid') == state.get('grid')
                    and isinstance(window, list) and len(window) == 4)
    steps['empty']['done'] = bool(reference_ok)
    if profile.get('accepted') and not reference_ok:
        steps['empty']['detail'] = ('The empty reference must match this grid and pass a check scan. '
                                    'Recapture it if the grid or game layout changed')

    slot = state.get('transfer_setup') or {}
    reference = slot.get('reference') or {}
    slot_ok = (reference.get('accepted') and _valid_point(slot.get('point')) and _valid_point(slot.get('neutral'))
               and slot['point'] != slot['neutral'] and reference.get('point') == slot['point']
               and reference.get('neutral') == slot['neutral'] and reference.get('grid') == state.get('grid')
               and window is not None and reference.get('window_rect') == window)
    steps['cell']['done'] = bool(slot_ok)
    if not slot_ok:
        steps['cell']['detail'] = 'Capture the cell and resting spot, then confirm an empty-cell picture for this layout'

    product_errors = []
    for product in products:
        try: validate_product(product, products)
        except (ValueError, TypeError, KeyError) as exc: product_errors.append(str(exc))
    steps['products']['done'] = bool(products) and not product_errors
    if product_errors: steps['products']['detail'] = product_errors[0]
    steps['products']['how'] = ('Add the finished jewel you want. For example, name it Life from Death + Blessed Rebirth '
                              'and enter each required notable on its own line')

    enabled = [recipe for recipe in recipes if recipe.get('enabled')]
    recipe_errors = []
    for recipe in enabled:
        try:
            validate_assignment(recipe, products)
            from .cluster_products import final_conditions
            final_conditions(recipe['recipe'])
        except (ValueError, TypeError, KeyError) as exc: recipe_errors.append(str(exc))
    steps['recipes']['done'] = bool(enabled) and not recipe_errors
    if recipe_errors: steps['recipes']['detail'] = recipe_errors[0]
    steps['recipes']['how'] = ('Choose a cluster crafting preset and its exact small-passive enchantment, '
                              'shown on your base, select its possible products, then enable and save the assignment')

    source = currencies if currencies is not None else (state.get('craft_config') or {}).get('currencies', {})
    required = required_currencies(state)
    missing = [key for key in required if not any(_valid_point(p) for p in (source or {}).get(key, {}).get('positions', []))]
    steps['currency']['done'] = bool(required) and not missing
    steps['currency']['detail'] = ('Capture: ' + ', '.join(CURRENCIES[k][0] for k in missing) if missing else
                                   'All currencies used by the enabled recipes are placed' if required else
                                   'Save an enabled recipe first so the app can identify its currencies')
    steps['currency']['required_currencies'] = required

    linked = {pid for assignment in enabled for pid in assignment.get('products', [])}
    useful_target = any(p.get('id') in linked and
                       (p.get('storage_target', 0) > 0 or (config['sell'] and p.get('listing_target', 0) > 0))
                       for p in products)
    price_issues = [message for message in settings_issues(state)
                    if message.startswith(('Set a minimum price', 'Choose a currency'))]
    steps['prices']['done'] = useful_target and not price_issues
    steps['prices']['title'] = 'Set a small stock target'
    steps['prices']['how'] = ('For your first product, set Storage to 1. This asks the workflow to keep one '
                             'finished jewel in Results. Set Listed and a minimum price only if selling is enabled')
    steps['prices']['detail'] = (price_issues[0] if price_issues else 'A product with an enabled recipe has a stock target'
                                if useful_target else 'Set Storage to 1 for a product linked to an enabled recipe')

    audit = state.get('setup_audit') or {}
    snapshots = state.get('snapshots') or {}
    stock_ok = all((snapshots.get(tab) or {}).get('state') == 'Scan finished'
                   and (snapshots.get(tab) or {}).get('grid') == state.get('grid')
                   and (snapshots.get(tab) or {}).get('reference_id') == profile.get('id')
                   and len((snapshots.get(tab) or {}).get('records', [])) == 144
                   and {(r.get('row'), r.get('column')) for r in snapshots[tab]['records']}
                       == {(row, column) for row in range(1, 13) for column in range(1, 13)}
                   and all(r.get('status') in ('Read', 'Empty') for r in snapshots[tab]['records'])
                   for tab in ('3', '4'))
    steps['check']['done'] = bool(steps['check']['done'] and stock_ok and audit.get('staging_empty')
                                and steps['tabs']['done'] and steps['empty']['done'] and steps['cell']['done'])
    if not steps['check']['done']:
        steps['check']['detail'] = 'Run Check setup and scan stock after calibrating. Both full-tab scans must finish for this grid'

    if config['sell']:
        valid_account = re.fullmatch(r'[^#\s][^#]*#\d{4}', str(config.get('account', '')).strip())
        steps['account']['done'] = bool(valid_account and str(config.get('league', '')).strip())
        if not steps['account']['done']:
            steps['account']['detail'] = 'Enter an account such as YourName#1234 and the league you are playing'
    for key in ('merchant', 'account'):
        steps[key]['optional'] = True

    required_steps = [steps[key] for key in STEP_ORDER if key not in ('intro', 'finish') and steps[key]['needed']]
    issues = settings_issues(state)
    remaining = [step for step in required_steps if not step['done']]
    ready = not remaining and not issues and saved['mode_chosen']
    steps['finish'] = _make_step('finish', 'Review your first run',
        'Your setup is saved. Check that the game still matches your captures and nothing is held on '
        'the game cursor. Resume workflow is a separate action and begins with a countdown. F8 stops it',
        ready, ('Setup checks passed. No crafting has started' if ready else
                remaining[0]['title'] + ': ' + remaining[0]['detail'] if remaining else
                issues[0] if issues else 'Choose your setup mode first'), phase='Ready to run')
    result = [steps[key] for key in STEP_ORDER]
    for index, step in enumerate(result, 1): step['number'] = index
    return result


def select(state, key):
    if key not in STEP_ORDER:
        raise ValueError('Unknown guide step')
    saved = ensure_progress(state)
    saved.update(step=key, started=True, dismissed=False)
    return saved


def advance(state, currencies=None):
    saved = ensure_progress(state)
    steps = guide_steps(state, currencies)
    index = STEP_ORDER.index(saved['step'])
    current = steps[index]
    if not current['done']:
        raise ValueError(current['detail'])
    if current['key'] == 'finish':
        return finish(state, currencies)
    next_step = next((step for step in steps[index + 1:] if step['needed']), steps[-1])
    return select(state, next_step['key'])


def back(state):
    saved = ensure_progress(state)
    index = STEP_ORDER.index(saved['step'])
    steps = guide_steps(state)
    previous = next((step for step in reversed(steps[:index]) if step['needed']), steps[0])
    return select(state, previous['key'])


def skip_optional(state):
    saved = ensure_progress(state)
    if saved['step'] not in ('merchant', 'account'):
        raise ValueError('Only selling setup is optional. Use Save and close to resume other steps later')
    state['workflow_config'].update(sell=False, reprice=False)
    return select(state, 'finish')


def pause(state):
    saved = ensure_progress(state)
    saved['dismissed'] = True
    return saved


def reopen(state):
    saved = ensure_progress(state)
    saved.update(started=True, dismissed=False)
    return saved


def finish(state, currencies=None):
    review = guide_steps(state, currencies)[-1]
    if not review['done']:
        raise ValueError(review['detail'])
    saved = ensure_progress(state)
    saved.update(completed=True, dismissed=True, step='finish')
    return saved
