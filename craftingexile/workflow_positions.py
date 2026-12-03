"""One-time workflow-first migration, then main Positions owns currency points."""
import copy
from .workflow import ACTIVE, log

SYNC_KEY='currency_positions_sync_version'

def _points(value):
    if not isinstance(value,list) or any(not isinstance(p,(list,tuple)) or len(p)!=2
        or any(type(v) is not int for v in p) for p in value):
        raise ValueError('Currency positions must contain pairs of whole-number coordinates')
    return [list(p) for p in value]

def migrate_positions(state, user_state):
    if state.get(SYNC_KEY)==1: return False
    if state['workflow']['status'] in ACTIVE: raise ValueError('Pause before changing currency positions')
    source=state.get('craft_config',{}).get('currencies',{})
    target=user_state['currencies']
    copied={key:_points(entry.get('positions',[])) for key,entry in source.items() if key in target}
    for key,points in copied.items(): target[key]['positions']=points
    # Caller saves userdata before saving this marker, making interrupted migration retryable.
    state[SYNC_KEY]=1
    return True

def sync_positions(state, currencies):
    if state['workflow']['status'] in ACTIVE: raise ValueError('Pause before changing currency positions')
    config=copy.deepcopy(state.get('craft_config',{}))
    changed=[]
    for key,entry in config.get('currencies',{}).items():
        if key not in currencies: continue
        points=_points(currencies[key].get('positions',[]))
        if points!=entry.get('positions',[]): entry['positions']=points; changed.append(key)
    if changed:
        state['craft_config']=config
        log(state,'Synced currency positions from main Positions',currencies=changed)
    return bool(changed)
