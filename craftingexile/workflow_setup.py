"""First-time setup checklist for the workflow. Reads saved state only.

Nothing here sends input, reads the screen or changes the journal. Each step
reports whether the saved state already has what the workflow needs, and
where in the app the user does it.
"""
from .workflow import initialize, settings_issues

# Where a step is done: ('manager', tab title), ('workspace', index) or
# ('workflow', tab title). Tab titles match the visible tab names.
GROUPS = (
    ('screen', 'Teach it your screen'),
    ('craft', 'Tell it what to craft'),
    ('tabs', 'Connect the stash tabs'),
    ('sell', 'Set up selling'),
)

GLOSSARY = (
    ('Tab roles', 'Bases holds the items to craft. Results holds finished products. '
                 'Currency holds crafting currencies. Merchant is the shop tab you choose at Faustus. '
                 'These are app roles; your tabs can have any names and positions'),
    ('Inventory cell', 'One empty cell in your character inventory. Each base is moved there to be crafted'),
    ('Product', 'A finished cluster jewel you want, named by its notables'),
    ('Recipe', 'A crafting preset from the Recipe page, plus the bases it may use and the products it can make'),
    ('Storage and Listed', 'How many of a product to keep in Results, and how many to keep for sale in Merchant'),
    ('Session', 'One stretch of crafting with its own craft and currency limits. New session resets them'),
    ('Currency attempt', 'One click of a currency on the item. Limits count attempts'),
    ('Parked craft', 'An unfinished item put back in its Bases cell while prices are updated. '
                     'It is taken out again and finished afterwards'),
)

BEFORE_RESUME = (
    'Path of Exile is open at the same window size and position you calibrated',
    'Awakened PoE Trade is running, if selling is on',
    'Nothing is held on the game cursor, then tick the cursor box',
    'After Resume, keep your hands off the mouse and keyboard. Any input pauses it. F8 stops everything',
)


def _cells(grid):
    try:
        first, last = list(grid['first']), list(grid['last'])
    except (KeyError, TypeError):
        return False
    return first != last and first != [0, 0] and last != [0, 0]


def _step(key, group, title, how, done, detail, target, needed=True):
    return dict(key=key, group=group, title=title, how=how, done=bool(done) or not needed,
                detail=detail if needed else 'Not needed while selling is off', target=target, needed=needed)


def setup_steps(state, currencies=None):
    """Return every setup step in order, each with done, detail and target.

    `currencies` is the main app's currency settings (Positions page). The
    workflow copies them into the journal on Resume, so either source counts.
    """
    initialize(state)
    config = state['workflow_config']
    selling = bool(config.get('sell'))
    profile = state.get('empty_reference') or {}
    window = profile.get('window_rect')
    steps = []

    grid = state.get('grid') or {}
    steps.append(_step('grid', 'screen', 'Stash grid',
        'Open your Bases tab in the game. Hover the centre of the top-left cell and press Capture, '
        'then do the same for the bottom-right cell',
        _cells(grid), 'Both cell centres captured' if _cells(grid) else 'Not captured yet',
        ('manager', 'Stash grid')))

    accepted, verified = profile.get('accepted'), profile.get('verified')
    if accepted and verified: detail = 'Reference saved and checked'
    elif accepted: detail = 'Reference saved. Finish with a check scan: on Stash grid choose Check empty cells and press Scan whole tab'
    else: detail = 'No empty-tab picture yet'
    steps.append(_step('empty', 'screen', 'Empty cells',
        'Open an empty stash tab and capture a picture of it. The app compares cells with this picture '
        'to see which are empty, so scans are fast',
        accepted and verified, detail, ('manager', 'Empty cells')))

    slot = state.get('transfer_setup') or {}
    ready = bool(slot.get('point') and slot.get('neutral') and (slot.get('reference') or {}).get('accepted'))
    steps.append(_step('cell', 'screen', 'Inventory cell',
        'Open the stash and your inventory. Pick one empty inventory cell for crafting, and a clear spot '
        'outside both panels where the mouse can rest (the inspection point)',
        ready, 'Cell and resting spot saved' if ready else 'Not chosen yet', ('manager', 'Inventory cell')))

    source = currencies if currencies is not None else (state.get('craft_config') or {}).get('currencies', {})
    placed = sum(1 for entry in (source or {}).values() if entry.get('positions'))
    steps.append(_step('currency', 'screen', 'Currency stacks',
        'Open your currency tab. On the Positions page, press Capture on each currency you craft with '
        'and hover its stack',
        placed, f'{placed} of {len(source or {})} currencies placed' if source else 'No currencies placed yet',
        ('workspace', 1)))

    catalog = state.get('catalog') or {}
    products = catalog.get('products') or []
    steps.append(_step('products', 'craft', 'Products',
        'Add each cluster jewel you want to make, named by its notables',
        products, f'{len(products)} products defined' if products else 'No products yet',
        ('manager', 'Products')))

    recipes = [r for r in catalog.get('recipes') or [] if r.get('enabled') and r.get('products')]
    steps.append(_step('recipes', 'craft', 'Recipes',
        'Import a crafting preset, choose the base enchantment, tick every product it can make, '
        'tick Enable and save',
        recipes, f'{len(recipes)} recipes enabled' if recipes else 'No enabled recipe with products yet',
        ('manager', 'Recipes')))

    refs = state.get('refill_tabs') or {}
    tabs_ok = (set(refs) == {'3', '4', 'currency'} and window is not None
               and all(r.get('accepted') and r.get('grid') == grid and r.get('window_rect') == window
                       for r in refs.values()))
    steps.append(_step('tabs', 'tabs', 'Stash tab names',
        'Assign your own tabs to Bases, Results and Currency by recording their names on screen. '
        'Follow buttons 1 to 3 on that page',
        tabs_ok, 'All three tabs captured' if tabs_ok else
        ('Captured for a different window size. Capture again' if refs else 'Not captured yet'),
        ('manager', 'Stash tabs')))

    audit = state.get('setup_audit') or {}
    checked = bool(audit.get('finished')) and window is not None and audit.get('window_rect') == window
    steps.append(_step('check', 'tabs', 'Setup check',
        'Press 4. Check setup and scan stock. It switches tabs and reads Bases and Results without moving '
        'any item or spending currency',
        checked, 'Passed' if checked else 'Not run for this setup yet', ('manager', 'Stash tabs')))

    merchant = state.get('merchant') or {}
    identity = merchant.get('identity') or {}
    shop = bool(identity.get('accepted')) and _cells(merchant.get('grid') or {})
    steps.append(_step('merchant', 'sell', 'Merchant shop',
        'At Faustus, open Manage Shop and select the empty tab you want to use. On Merchant, open Calibration and capture '
        'the grid and the panel',
        shop, 'Merchant tab calibrated' if shop else 'Not calibrated yet', ('manager', 'Merchant'), selling))

    issues = settings_issues(state)
    price_issues = [i for i in issues if i.startswith('Set a minimum price') or i.startswith('Choose a currency')]
    targets = any(p.get('storage_target', 0) or p.get('listing_target', 0) for p in products)
    if not targets: detail = 'Every Storage and Listed target is 0'
    elif price_issues: detail = f'{len(price_issues)} products still need a minimum price'
    else: detail = 'Targets and prices set'
    steps.append(_step('prices', 'sell', 'Targets and prices',
        'For each product, set how many to keep in storage and for sale, and the lowest price '
        'you accept',
        targets and not price_issues, detail, ('workflow', 'Products')))

    account = bool(config.get('account', '').strip()) and bool(config.get('league', '').strip())
    steps.append(_step('account', 'sell', 'Trade account',
        'Enter your trade account name with its # number, and the league. The account is used to '
        'ignore your own listings when pricing',
        account, 'Account and league set' if account else 'Account name missing',
        ('workflow', 'Settings'), selling))
    for number, step in enumerate(steps, 1): step['number'] = number
    return steps


def progress(steps):
    done = sum(1 for s in steps if s['done'])
    following = next((s for s in steps if not s['done']), None)
    return done, len(steps), following


def flow_counts(state):
    """Counts for the item flow strip, from the last scans and the journal."""
    snapshots = state.get('snapshots') or {}
    flow = state.get('workflow') or {}
    def filled(tab):
        return sum(1 for r in (snapshots.get(tab) or {}).get('records', []) if r.get('raw'))
    job = flow.get('job') or {}
    listed = sum(1 for x in flow.get('listings', []) if x.get('status') == 'listed')
    return dict(bases=filled('3'), stored=filled('4'), listed=listed,
                active={'craft': 'inventory', 'list': 'shop', 'reprice': 'shop'}.get(job.get('kind')))
