"""Wall-clock listing deadlines, shared by the worker and its read-only view."""
import math

INTERVAL = 900
LOCKED_RETRY = 900  # A locked listing's price edit is retried this long after each failure.


def deadline(listing):
    # A deferred (locked) price edit is due at its own retry time.
    retry = listing.get('reprice_retry')
    if retry and retry.get('next') is not None:
        return retry['next']
    # Old journals inherit the original listing/price time, never the app-open time.
    return max(listing.get('price_checked', 0), listing.get('changed', listing.get('listed', 0))) + INTERVAL


def defer_locked(listing, stamp, price, reason):
    """Record a price edit the game refused because the listing is locked.

    Stored on the journal's listing row, so the retry survives a restart. The
    next try is LOCKED_RETRY after this failure; each further failure pushes it
    another LOCKED_RETRY. A completed check (kept, updated or sold) clears it.
    """
    previous = listing.get('reprice_retry') or {}
    attempts = int(previous.get('attempts', 0)) + 1
    retry = dict(since=previous.get('since', stamp), failed=stamp, next=stamp + LOCKED_RETRY,
                 attempts=attempts, price=dict(price or {}), reason=str(reason))
    listing['reprice_retry'] = retry
    target = ' to ' + price['amount'] + ' ' + price['currency'] if price and price.get('amount') else ''
    listing.update(check_state='deferred',
                   check_result=f'Locked in Merchant (price dialog did not open, for example in a trade). '
                                f'Price update{target} retried in {LOCKED_RETRY // 60} min (attempt {attempts})')
    return retry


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
    listing.pop('reprice_retry', None)
    listing.update(price_checked=stamp, check_result=result, check_state='complete')


def listing_view(state):
    products = {p['id']: p['name'] for p in state['catalog']['products']}
    return [dict(id=x['id'], product=products.get(x['product_id'], x['name']), name=x['name'],
                 cell=list(x['cell']), price=x['price']['amount']+' '+x['price']['currency'],
                 due=deadline(x), checked=x.get('price_checked'), enabled=enabled(state, x),
                 status=x['status'], check_state=x.get('check_state', ''),
                 result=x.get('check_result', 'Waiting for first scheduled check'),
                 retry=_retry_view(x.get('reprice_retry')))
            for x in state['workflow']['listings'] if x['status'] in ('listed', 'missing')]


def _retry_view(retry):
    if not retry: return None
    return dict(next=retry.get('next'), attempts=retry.get('attempts', 0), since=retry.get('since'),
                price=' '.join(str(retry.get('price', {}).get(k, '')) for k in ('amount', 'currency')).strip())


def countdown(row, stamp, active):
    seconds = max(0, math.ceil(row['due'] - stamp))
    if row['status'] == 'missing': return 'Verify item'
    if not row['enabled']: return 'Checks off'
    if active and row['check_state'] == 'checking': return 'Checking'
    if row.get('retry'):
        if not seconds: return 'Locked, retry now' if active else 'Locked, retry on resume'
        return f'Locked {seconds // 60:02d}:{seconds % 60:02d}'
    if not seconds: return 'Due now' if active else 'Due on resume'
    return f'{seconds // 60:02d}:{seconds % 60:02d}'
