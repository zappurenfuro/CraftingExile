"""Edit paused workflow budgets without changing the current item or counters."""
import copy

from .inventory_craft import validate_config, default_config
from .workflow import ACTIVE, log


def total_ceiling(*limits):
    """Zero is unlimited; any finite ceiling still applies."""
    finite=[value for value in limits if value>0]
    return min(finite) if finite else 0


def sync_currency_limits(state, currencies):
    """Normal Positions and Workflow Limits share per-currency ceilings."""
    if state['workflow']['status'] in ACTIVE:
        raise ValueError('Pause the workflow before editing limits')
    config=copy.deepcopy(state.get('craft_config',default_config()))
    changes={}
    for key,entry in config['currencies'].items():
        if key not in currencies: continue
        value=currencies[key]['limit']
        if type(value) is not int or not 0 <= value <= 100000:
            raise ValueError('Currency limits must be whole numbers from 0 to 100000')
        if entry['limit']!=value:
            entry['limit']=value; changes[key]=value
    if changes:
        state['craft_config']=config
        log(state,'Synced currency limits from Positions; 0 means unlimited',currency_limits=changes)
    return bool(changes)


def update_limits(state, limits, total, crafts):
    flow = state['workflow']
    if flow['status'] in ACTIVE:
        raise ValueError('Pause the workflow before editing limits')
    config = copy.deepcopy(state.get('craft_config',default_config()))
    if set(limits) != set(config['currencies']):
        raise ValueError('Currency rows changed. Reopen the limits tab')
    for key, value in limits.items(): config['currencies'][key]['limit'] = value
    config['total_limit'] = total
    validate_config(config)
    if type(crafts) is not int or not 0 <= crafts <= 1000:
        raise ValueError('Craft limit must be between 0 and 1,000; 0 means unlimited')
    state['craft_config'] = config
    state['workflow_config'].update(max_currency=total, max_crafts=crafts)
    log(state, 'Workflow limits saved; current item and spent attempts kept',
        currency_limits=limits, total_limit=total, craft_limit=crafts)
