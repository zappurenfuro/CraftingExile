"""Saved Cluster Workflow guidance, evaluated from real engine evidence.

Drafts are intentionally separate from active recipe assignments. Visiting a
page, confirming preparation, or starting a run never creates calibration or
successful-craft evidence.
"""
from __future__ import annotations

import copy
import re

from .inventory_catalog import validate_assignment
from .onboarding import guide_steps, required_currencies
from .workflow import initialize, settings_issues

STAGES = ('game', 'recipe', 'spaces', 'currency', 'stock', 'trial')
TITLES = ('Prepare the game', 'Choose recipes', 'Record empty spaces',
          'Locate the currency', 'Load bases and check', 'Try one craft')


def progress(state):
    saved = state.setdefault('cluster_setup', {})
    for key, value in dict(version=1, stage='game', dismissed=False, completed=False,
                           draft={}, first_run={}).items():
        saved.setdefault(key, copy.deepcopy(value))
    if saved['stage'] not in STAGES:
        saved['stage'] = 'game'
    if not isinstance(saved['draft'], dict): saved['draft'] = {}
    if not isinstance(saved['first_run'], dict): saved['first_run'] = {}
    return saved


def should_show(state):
    saved = progress(state)
    return not (saved['completed'] or saved['dismissed'])


def reopen(state):
    saved = progress(state)
    saved['dismissed'] = False
    return saved


def select(state, stage):
    if stage not in STAGES: raise ValueError('Unknown setup stage')
    progress(state).update(stage=stage, dismissed=False)


def point(value):
    return isinstance(value, (list, tuple)) and len(value) == 2 and all(type(x) is int for x in value)


def stage_issues(state, stage, currencies=None):
    """Report missing evidence. Live operations remain with guarded workers."""
    initialize(state)
    saved = progress(state)
    config = state['workflow_config']
    profile = state.get('empty_reference') or {}
    bounds = profile.get('window_rect')
    grid = state.get('grid') or {}
    if stage == 'game':
        viewport = config.get('viewport') or {}
        issues = []
        if not (point(viewport.get('origin')) and viewport.get('size') == [1920, 1080]
                and isinstance(viewport.get('bounds'), list) and len(viewport['bounds']) == 4):
            issues.append('Check the game window to save its screen position')
        elif bounds and viewport['bounds'] != bounds:
            issues.append('The saved screen differs from the stash capture. Record the empty spaces again')
        if config['sell']:
            if not re.fullmatch(r'[^#\s][^#]*#\d{4}', str(config.get('account', '')).strip()):
                issues.append('Enter your account and four-digit tag, such as YourName#1234')
            if not config.get('league', '').strip(): issues.append('Enter the league you are playing')
            if not saved.get('draft', {}).get('nearby'): issues.append('Place Faustus and the stash within reach, without walking between them')
            if not (saved.get('awakened') or {}).get('connected'):
                issues.append('Open Awakened PoE Trade, then check the connection')
        return issues
    if stage == 'recipe':
        enabled = [r for r in state['catalog']['recipes'] if r.get('enabled')]
        if not enabled: return ['Choose a recipe and at least one finished product']
        issues = []
        for assignment in enabled:
            try: validate_assignment(assignment, state['catalog']['products'])
            except (ValueError, TypeError, KeyError) as exc: issues.append(str(exc))
            if not any(p['id'] in assignment.get('products', []) and (p.get('storage_target', 0) or
                    config['sell'] and p.get('listing_target', 0)) for p in state['catalog']['products']):
                issues.append('Set a storage or sales target for ' + assignment['name'])
        from .cluster_products import overlap_issues
        issues.extend(overlap_issues(state['catalog']))
        linked = {pid for r in enabled for pid in r.get('products', [])}
        if not any(p['id'] in linked and (p.get('storage_target', 0) or
                config['sell'] and p.get('listing_target', 0)) for p in state['catalog']['products']):
            issues.append('Set at least one storage or sales target')
        issues.extend(x for x in settings_issues(state) if x.startswith(('Set a minimum price', 'Choose a currency')))
        return issues
    if stage == 'spaces':
        issues = []
        if not (profile.get('accepted') and profile.get('grid') == grid and bounds):
            issues.append('Capture and confirm the empty stash grid')
        empty_tabs = (saved.get('calibration') or {}).get('empty_tabs') or {}
        if not all((empty_tabs.get(key) or {}).get('accepted') for key in ('3', '4')):
            issues.append('Confirm that both Bases and Results are empty')
        slot = state.get('transfer_setup') or {}
        ref = slot.get('reference') or {}
        if not (point(slot.get('point')) and point(slot.get('neutral')) and slot['point'] != slot['neutral']
                and ref.get('accepted') and ref.get('point') == slot.get('point')
                and ref.get('neutral') == slot.get('neutral') and ref.get('window_rect') == bounds and ref.get('grid') == grid):
            issues.append('Record the empty inventory cell and pointer resting spot')
        points = (state.get('refill_setup') or {}).get('points') or {}
        if set(points) != {'3', '4', 'currency'} or not all(point(p) for p in points.values()):
            issues.append('Locate the Bases, Results and Currency tab names')
        if config['sell']:
            merchant = state.get('merchant') or {}
            identity = merchant.get('identity') or {}
            empty = merchant.get('empty_reference') or {}
            if not identity.get('accepted') or not empty.get('accepted'):
                issues.append('Record and confirm the empty merchant tab')
        return issues
    if stage == 'currency':
        needed = required_currencies(state)
        source = currencies if currencies is not None else (state.get('craft_config') or {}).get('currencies', {})
        if not needed: return ['Save a recipe first']
        from .storage import CURRENCIES
        return ['Locate ' + CURRENCIES[k][0] for k in needed
                if not any(point(p) for p in (source.get(k) or {}).get('positions', []))]
    if stage == 'stock':
        checks = {item['key']: item for item in guide_steps(state, currencies)}
        issues = [checks[key]['detail'] for key in ('empty', 'tabs', 'check') if not checks[key]['done']]
        if issues: return list(dict.fromkeys(issues))
        from .inventory_plan import make_plan
        plan = make_plan(state)
        if not any(job.get('status') == 'Preview available' for job in plan.get('jobs', [])):
            issues.append('No eligible base is ready. Add a base matching the selected size, enchantment, passives and item level, then scan again')
        return issues
    if stage == 'trial':
        return [issue for key in STAGES[:-1] for issue in stage_issues(state, key, currencies)]
    raise ValueError('Unknown setup stage')


def ready_issues(state, state_data=None):
    """Strict first-run gate; no old guide's optional resume override."""
    source = (state_data or {}).get('currencies')
    errors = stage_issues(state, 'trial', source)
    from .cluster_calibration import calibration_issues
    for kind in ('game', 'stash', 'currency', 'stock'):
        errors.extend(calibration_issues(state, kind, state_data))
    if state['workflow_config']['sell']:
        errors.extend(calibration_issues(state, 'merchant', state_data))
    errors.extend(settings_issues(state))
    config = state['workflow_config']
    if config.get('max_currency', 0) <= 0:
        errors.append('Choose a currency limit for the first craft')
    if not errors:
        from .inventory_refill import validate_refill
        try: validate_refill(state)
        except (ValueError, TypeError, KeyError) as exc: errors.append(str(exc))
    return list(dict.fromkeys(errors))


def begin_trial(state):
    flow = initialize(state)
    saved = progress(state)
    saved['first_run'] = dict(session_id=flow.get('session_id'), crafts_before=flow.get('crafts', 0),
                              started=True)
    saved['stage'] = 'trial'
    return saved['first_run']


def trial_result(state):
    """Only a successfully delivered, journalled craft finishes guidance."""
    saved = progress(state)
    marker = saved['first_run']
    flow = state.get('workflow') or {}
    session = state.get('transfer_session') or {}
    if not marker.get('started') or not marker.get('finished'): return None
    # The session ID may be assigned by the engine after Start is pressed.
    if marker.get('session_id') and marker['session_id'] != flow.get('session_id'): return None
    if (flow.get('crafts', 0) <= marker.get('crafts_before', 0) or flow.get('job')
            or flow.get('suspended_craft') or session.get('phase') != 'complete'):
        return None
    craft = session.get('craft') or {}
    if (craft.get('result') or {}).get('status') != 'success' or not session.get('raw'): return None
    listing = state.get('merchant_listing') or {}
    listed = listing.get('phase') == 'complete' and listing.get('raw') == session['raw']
    destination = 'Merchant' if listed else 'Results stash'
    return dict(name=(craft.get('product') or {}).get('name', 'Finished cluster jewel'),
                destination=destination, raw=session['raw'])


def acknowledge_result(state):
    result = trial_result(state)
    if not result: return False
    progress(state).update(completed=True, dismissed=True, result=result)
    return True
