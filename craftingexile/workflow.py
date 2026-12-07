"""Persistent workflow policy and journal. No desktop or network input here."""
import copy
import time
import uuid
from collections import Counter

from .inventory import now
from .merchant_listing import item_fingerprint, price_spec
from .workflow_market import money, price_action

ACTIVE = {"starting", "running", "waiting", "pausing"}
EVENT_LIMIT = 2000
DETAIL_LIMIT = 300  # Recent per-roll craft lines, kept apart from durable events.
UNSAFE_PHASES = {"pickup_pending", "placement_pending", "attention", "dialog_pending", "dialog_close_pending", "price_editing", "price_submit_pending"}


def initialize(state):
    config = state.setdefault("workflow_config", {})
    defaults = dict(sell=True, refill=True, reprice=True, interval=900, league="Covens", account="",
                    max_crafts=20, max_currency=10000, policies={}, craft_timing="stable")
    for key,value in defaults.items(): config.setdefault(key, copy.deepcopy(value))
    for product in state["catalog"]["products"]:
        config["policies"].setdefault(product["id"], dict(enabled=True, minimum="", currency="chaos",
            trade_url="", price_ilvl_min=1))
    flow = state.setdefault("workflow", {})
    for key,value in dict(status="paused", reason="Ready to configure", phase="idle", job=None,
                          listings=[], sales=[], events=[], craft_events=[], attempts={}, counts={}, crafts=0,
                          recipe_stats={}, epoch=0, next_check=0, session_id=None).items():
        flow.setdefault(key, copy.deepcopy(value))
    return flow


def _sequence(flow):
    # One counter orders durable events and craft detail lines for display.
    flow["log_seq"] = flow.get("log_seq", 0) + 1
    return flow["log_seq"]


def log(state, message, **details):
    flow = initialize(state)
    flow["events"].append(dict(time=now(), message=message, **details, seq=_sequence(flow)))
    flow["events"] = flow["events"][-EVENT_LIMIT:]


def log_detail(state, message):
    """Routine per-roll craft output: shown in Activity, never displaces events."""
    flow = initialize(state)
    flow["craft_events"].append(dict(time=now(), message=message, seq=_sequence(flow)))
    if len(flow["craft_events"]) > DETAIL_LIMIT:
        del flow["craft_events"][:-DETAIL_LIMIT]


def startup(state):
    flow = initialize(state)
    if flow["status"] in ACTIVE:
        flow.update(status="paused", reason="App restarted. Check the current item before resuming")
        flow["epoch"] += 1
        log(state, flow["reason"])
    return flow


def settings_issues(state):
    initialize(state)
    config = state["workflow_config"]
    issues = []
    if not (config["sell"] or config["refill"]): issues.append("Enable storage refill or merchant sales")
    if config["sell"]:
        if not config["account"].strip(): issues.append("Enter your trade account name")
        if not config["league"].strip(): issues.append("Choose the trade league")
        for product in state["catalog"]["products"]:
            policy = config["policies"][product["id"]]
            if not policy["enabled"] or product.get("listing_target",0) <= 0: continue
            try: price_spec(policy["minimum"],policy['currency'])
            except ValueError: issues.append("Set a minimum price for " + product["name"])
            if policy["currency"] not in ("chaos","divine"): issues.append("Choose a currency for " + product["name"])
    if type(config["max_crafts"]) is not int or not 0 <= config["max_crafts"] <= 1000: issues.append("Craft limit must be between 0 and 1,000; 0 means unlimited")
    if type(config['max_currency']) is not int or not 0 <= config["max_currency"] <= 100000: issues.append("Currency limit must be between 0 and 100,000; 0 means unlimited")
    if config["interval"] != 900: issues.append("This release checks prices every 15 minutes")
    return issues


def can_manual_craft(state):
    flow = initialize(state)
    if flow["status"] in ACTIVE: return False, "Waiting for the workflow to pause"
    job = flow.get("job") or {}
    if job.get("kind") in ("list", "reprice"):
        session = state.get("merchant_listing", {})
        if session.get("phase") in UNSAFE_PHASES:
            return False, "Resolve the held item or price dialog in the game, then use Check recovery"
    session = state.get("transfer_session", {})
    if job.get("kind") == "craft" and session.get("phase") in ("pickup_pending","placement_pending","attention"):
        return False, "Place the held item safely, then use Check recovery"
    return True, ""


def record_listing(state, session, timestamp=None):
    stamp = time.time() if timestamp is None else timestamp
    flow = initialize(state)
    dest = session["destination"]
    fingerprint = item_fingerprint(session.get("verified_raw") or session["raw"])
    candidates = [x for x in flow["listings"] if x["status"] == "listed" and x["cell"] == [dest["row"],dest["column"]]]
    if candidates and candidates[0]["fingerprint"] == fingerprint:
        record = candidates[0]
        same_price=all(record['price'].get(k)==session['price'].get(k) for k in ('currency','numerator','denominator'))
        changed=record['changed'] if same_price else stamp
    else:
        record = dict(id=uuid.uuid4().hex, product_id=session["product_id"], name=session["name"],
                      fingerprint=fingerprint, cell=[dest["row"],dest["column"]], listed=stamp, status="listed")
        flow["listings"].append(record)
        changed=stamp
        same_price=False
    record.update(price=copy.deepcopy(session["price"]), changed=changed, seen=stamp, epoch=flow["epoch"],
                  raw=session.get("verified_raw") or session["raw"], missing_since=None)
    if not same_price:
        from .workflow_schedule import checked
        checked(record, stamp, 'Verified price: '+session['price']['amount']+' '+session['price']['currency'])
    log(state, "Listed " + session["product_name"] + " for " + session["price"]["amount"] + " " + session["price"]["currency"])
    return record


def reconcile(state, snapshot, timestamp=None):
    """A missing listing in a verified whole-tab scan is treated as sold."""
    stamp = time.time() if timestamp is None else timestamp
    flow = initialize(state)
    records = snapshot.get("records", [])
    if (snapshot.get("state") != "Scan finished" or len(records) != 144
            or {(r['row'],r['column']) for r in records}!={(r,c) for r in range(1,13) for c in range(1,13)}
            or any(r["status"] not in ('Read','Empty') for r in records)):
        raise RuntimeError("Merchant scan is incomplete. No stock or sales decision was made")
    live = {(r["row"],r["column"]):r for r in records}
    claimed = set()
    # First reserve items still in their own cells. Otherwise a missing item
    # could steal an identical neighbour's identity and record the wrong price.
    reserved={tuple(x['cell']):x['id'] for x in flow['listings'] if x['status'] in ('listed','missing')
              and live.get(tuple(x['cell']),{}).get('raw')
              and item_fingerprint(live[tuple(x['cell'])]['raw'])==x['fingerprint']}
    for listing in flow["listings"]:
        if listing["status"] not in ("listed","missing"): continue
        matches = [cell for cell,r in live.items() if cell not in claimed and reserved.get(cell) in (None,listing['id']) and r.get("raw")
                   and item_fingerprint(r["raw"]) == listing["fingerprint"]]
        preferred = tuple(listing["cell"])
        if preferred in matches: cell = preferred
        elif len(matches) == 1: cell = matches[0]
        else: cell = None
        if cell:
            claimed.add(cell)
            observed=(live[cell].get('item') or {}).get('price',{})
            old=listing['price']
            if observed.get('status')!='Copied price':
                raise RuntimeError('An existing listing price could not be copied')
            if any(observed.get(k)!=old.get(k) for k in ('currency','numerator','denominator')):
                listing.update(price=observed,changed=stamp,raw=live[cell]['raw'])
            listing.update(status="listed", cell=list(cell), seen=stamp, missing_since=None, epoch=flow["epoch"])
        elif len(matches) > 1:
            raise RuntimeError("Identical merchant items moved. Check the listing positions before resuming")
        else:
            listing['status']='sold'
            product=next((p['name'] for p in state['catalog']['products'] if p['id']==listing['product_id']),listing['name'])
            event = dict(id=listing["id"], product_id=listing["product_id"], name=listing["name"],
                         product_name=product, time=now(), detected=stamp,
                         price=copy.deepcopy(listing['price']), status='sold',
                         evidence='Absent from verified Merchant scan; treated as sold at the last recorded price')
            flow["sales"].append(event)
            log(state,'Sold: '+product+' for '+listing['price']['amount']+' '+listing['price']['currency'])
    # Existing items are observed, not treated as newly listed or immediately repriced.
    for cell,record in live.items():
        item = record.get("item") or {}
        price = item.get("price", {})
        if cell in claimed or not item.get("product_id") or price.get("status") != "Copied price": continue
        fingerprint = item_fingerprint(record["raw"])
        flow["listings"].append(dict(id=uuid.uuid4().hex, product_id=item["product_id"], name=item["name"],
            fingerprint=fingerprint, raw=record["raw"], cell=list(cell), price=price, listed=stamp, changed=stamp,
            seen=stamp, status="listed", epoch=flow["epoch"], missing_since=None))
    return flow["listings"]


def direct_listing_cell(state, product):
    """Merchant cell for a product listed straight from a finished craft, or
    None when its listing target is met or tab 5 has no free cell. Counts as
    listing_candidates does: the latest full merchant scan and known listings."""
    config = state["workflow_config"]
    policy = config.get("policies", {}).get(product["id"]) or {}
    if not config.get("sell") or not policy.get("enabled"): return None
    merchant = (state.get("merchant") or {}).get("snapshot") or {}
    # A listing marks the scan "Needs rescan after listing transfer"; the item it
    # placed is in the known listings below, which count and occupy its cell.
    if (merchant.get("state") not in ("Scan finished", "Needs rescan after listing transfer")
            or len(merchant.get("records", [])) != 144): return None
    flow = initialize(state)
    listed = [x for x in flow["listings"] if x["status"] in ("listed", "missing")]
    occupied = {tuple(x["cell"]) for x in listed}
    count = sum((r.get("item") or {}).get("product_id") == product["id"] for r in merchant["records"] if r.get("raw"))
    count = max(count, sum(x["product_id"] == product["id"] for x in listed))
    if count >= product.get("listing_target", 0): return None
    empty = [(r["row"], r["column"]) for r in merchant["records"]
             if r["status"] == "Empty" and (r["row"], r["column"]) not in occupied]
    return empty[0] if empty else None


def listing_candidates(state):
    config = state["workflow_config"]
    if not config["sell"]: return []
    from .merchant import classify
    merchant = state["merchant"]["snapshot"]
    flow = initialize(state)
    # The merchant scan can predate this run's own placements (it is taken
    # before each listing is placed). Known listings therefore also count, and
    # their cells are never offered as empty destinations.
    listed = [x for x in flow["listings"] if x["status"] in ("listed", "missing")]
    occupied = {tuple(x["cell"]) for x in listed}
    counts = Counter((r.get("item") or {}).get("product_id") for r in merchant["records"] if r.get("raw"))
    for product_id, number in Counter(x["product_id"] for x in listed).items():
        counts[product_id] = max(counts[product_id], number)
    empty = [r for r in merchant["records"] if r["status"] == "Empty" and (r["row"], r["column"]) not in occupied]
    if not empty: return []
    result = []
    for record in state["snapshots"]["4"]["records"]:
        if not record.get("raw"): continue
        item = classify(record["raw"], state["catalog"])
        if not item.get("product_id"): continue
        product = next(p for p in state["catalog"]["products"] if p["id"] == item["product_id"])
        if not config["policies"][product["id"]]["enabled"] or counts[product["id"]] >= product["listing_target"]: continue
        result.append(dict(product=product, source=record, destination=empty[0]))
    return result
