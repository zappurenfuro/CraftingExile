"""Wall-clock listing deadlines, shared by the worker and its read-only view."""
import math

INTERVAL = 900


def deadline(listing):
    # Old journals inherit the original listing/price time, never the app-open time.
    return max(listing.get('price_checked', 0), listing.get('changed', listing.get('listed', 0))) + INTERVAL


def enabled(state, listing):
    config = state['workflow_config']
    return (config['sell'] and config['reprice'] and listing['status'] == 'listed'
            and config['policies'].get(listing['product_id'], {}).get('enabled', False)
            and any(p['id'] == listing['product_id'] for p in state['catalog']['products']))


def due_listings(state, stamp):
    return sorted((x for x in state['workflow']['listings'] if enabled(state, x)
                   and deadline(x) <= stamp), key=deadline)


def next_wake(state, stamp):
    return min([stamp + INTERVAL] + [max(stamp, deadline(x))
               for x in state['workflow']['listings'] if enabled(state, x)])


def checked(listing, stamp, result):
    listing.update(price_checked=stamp, check_result=result, check_state='complete')


def listing_view(state):
    products = {p['id']: p['name'] for p in state['catalog']['products']}
    return [dict(id=x['id'], product=products.get(x['product_id'], x['name']), name=x['name'],
                 cell=list(x['cell']), price=x['price']['amount']+' '+x['price']['currency'],
                 due=deadline(x), checked=x.get('price_checked'), enabled=enabled(state, x),
                 status=x['status'], check_state=x.get('check_state', ''),
                 result=x.get('check_result', 'Waiting for first scheduled check'))
            for x in state['workflow']['listings'] if x['status'] in ('listed', 'missing')]


def countdown(row, stamp, active):
    seconds = max(0, math.ceil(row['due'] - stamp))
    if row['status'] == 'missing': return 'Verify item'
    if not row['enabled']: return 'Checks off'
    if active and row['check_state'] == 'checking': return 'Checking'
    if not seconds: return 'Due now' if active else 'Due on resume'
    return f'{seconds // 60:02d}:{seconds % 60:02d}'
