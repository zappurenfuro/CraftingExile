"""Supervised one-product listing. No loops, navigation, recovery or repricing."""
import copy
import re
from fractions import Fraction

from .inventory import now
from .inventory_transfer import fingerprint, setup_geometry, LiveChecks, same_image
from .inventory_refill import selected_tab
from .inventory_capture import capture_rect, game_rect
from .inventory_vision import grid_rect, compare_grid
from .merchant import merchant_grid, verify_identity, pair, classify, copied_price
from .windows import BackendError
from .workflow_price_input import whole_price_amount


class PriceVerificationError(BackendError):
    """Submission completed but its result must not be accepted or retried automatically."""


def item_fingerprint(raw):
    # A price note adds its own separator. Ignore only that trailing section.
    lines = raw.strip().splitlines()
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].strip().startswith("Note:"):
        lines.pop()
        while lines and lines[-1].strip() in ("", "--------"):
            lines.pop()
    return fingerprint("\n".join(lines))


def price_spec(amount, currency):
    amount = str(amount).strip()
    if currency not in ("chaos", "divine") or not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,3})?", amount):
        raise ValueError("Use a positive Chaos or Divine amount, with up to three decimal places")
    value = Fraction(amount)
    if value <= 0:
        raise ValueError("The listing price must be greater than zero")
    return dict(amount=amount, currency=currency, numerator=value.numerator, denominator=value.denominator)


def merchant_price_spec(amount, currency):
    return price_spec(whole_price_amount(amount), currency)


def new_listing(state, row, column, amount, currency, destination=(1, 1)):
    if state.get("merchant_listing", {}).get("phase") not in (None, "complete", "returned", "sold", "skipped"):
        raise ValueError("A listing test already exists. Inspect it before starting another")
    # A craft parked in its Bases cell, or not started yet, leaves the staging
    # slot empty; the listing verifies that slot before using it.
    if state.get("transfer_session", {}).get("phase") not in (None, "idle", "complete", "recovered", "parked", "ready"):
        raise ValueError("Finish the previous storage transfer first")
    config = state["merchant"]
    dest = merchant_grid(config).point(*destination)
    grid, point, _, _ = setup_geometry(state)
    snapshot = state["snapshots"]["4"]
    if snapshot.get("state") != "Scan finished":
        raise ValueError("Scan product storage before selecting an item")
    record = next(r for r in snapshot["records"] if (r["row"], r["column"]) == (row, column))
    raw = record.get("raw", "")
    item = classify(raw, state["catalog"])
    if item["kind"] != "Product":
        raise ValueError("Choose a finished product matching exactly one definition")
    return dict(version=1, phase="ready", created=now(), raw=raw, fingerprint=item_fingerprint(raw),
        product_id=item["product_id"], product_name=item["product_name"], name=item["name"],
        price=price_spec(amount, currency),
        source=dict(tab="4", row=row, column=column, point=list(grid.point(row, column))),
        staging=dict(tab="inventory", point=list(point)),
        destination=dict(tab="5", row=destination[0], column=destination[1], point=list(dest)),
        calibration=copy.deepcopy(dict(grid=state["grid"], setup=state["transfer_setup"],
                                      merchant_grid=config["grid"], bounds=config["window_rect"])), events=[])


def listing_from_inventory(state, raw, storage_cell, price, destination):
    """A finished craft that is still in inventory staging, listed directly.

    ``storage_cell`` is the verified-empty Results cell its craft reserved. It is
    used only if the listing must return the product to storage.
    """
    item = classify(raw, state["catalog"])
    if item["kind"] != "Product":
        raise ValueError("Choose a finished product matching exactly one definition")
    config = state["merchant"]
    dest = merchant_grid(config).point(*destination)
    grid, point, _, _ = setup_geometry(state)
    row, column = storage_cell["row"], storage_cell["column"]
    return dict(version=1, phase="staged", created=now(), raw=raw, fingerprint=item_fingerprint(raw),
        product_id=item["product_id"], product_name=item["product_name"], name=item["name"], price=price,
        source=dict(tab="4", row=row, column=column, point=list(grid.point(row, column))),
        staging=dict(tab="inventory", point=list(point)),
        destination=dict(tab="5", row=destination[0], column=destination[1], point=list(dest)),
        calibration=copy.deepcopy(dict(grid=state["grid"], setup=state["transfer_setup"],
                                      merchant_grid=config["grid"], bounds=config["window_rect"])),
        from_inventory=True,
        events=[dict(time=now(), phase="staged", message="Finished craft handed over in inventory staging")])


def record_event(state, persist, phase, message, **details):
    session = state["merchant_listing"]
    session["phase"] = phase
    session["events"].append(dict(time=now(), phase=phase, message=message, **details))
    persist(state)


def validate_session(state):
    session = state["merchant_listing"]
    merchant_grid(state["merchant"])
    expected = dict(grid=state["grid"], setup=state["transfer_setup"],
                    merchant_grid=state["merchant"]["grid"], bounds=state["merchant"]["window_rect"])
    if session["calibration"] != expected:
        raise BackendError("Listing calibration changed; inspect the item before continuing")
    grid, point, _, _ = setup_geometry(state)
    source, destination = session["source"], session["destination"]
    if (source["tab"] != "4" or destination["tab"] != "5"
            or source["point"] != list(grid.point(source["row"], source["column"]))
            or destination["point"] != list(merchant_grid(state["merchant"]).point(destination["row"], destination["column"]))
            or session["staging"] != dict(tab="inventory", point=list(point))):
        raise BackendError("The recorded transfer route changed")
    if item_fingerprint(session["raw"]) != session["fingerprint"]:
        raise BackendError("The selected item record changed")
    if session["price"] != price_spec(session["price"]["amount"], session["price"]["currency"]):
        raise BackendError("The recorded price is invalid")


def transfer_one(state, leg, reader, checks, persist):
    session = state["merchant_listing"]
    # "return" puts a staged product back into its product storage cell.
    expected = "ready" if leg == "stage" else "staged" if leg in ("place", "return") else None
    if not expected or session["phase"] != expected:
        raise ValueError("This listing transfer is not available")
    source, dest = ((session["source"], session["staging"]) if leg == "stage"
                    else (session["staging"], session["source"]) if leg == "return"
                    else (session["staging"], session["destination"]))
    attempted = False
    try:
        validate_session(state)
        checks.panel(leg)
        if item_fingerprint(reader.read(source["point"])) != session["fingerprint"]:
            raise BackendError("The source item differs from the selected product")
        checks.assert_no_text(dest["point"])
        checks.empty(dest)
        checks.panel(leg)
        state["snapshots"]["4"]["state"] = "Needs rescan after listing transfer"
        state["merchant"].get("snapshot", {})["state"] = "Needs rescan after listing transfer"
        record_event(state, persist, "pickup_pending", "Verified source and empty destination", leg=leg)
        attempted = True
        reader.click_item(source["point"])
        checks.empty(source)
        checks.empty(dest)
        checks.panel(leg)
        record_event(state, persist, "placement_pending", "Source is empty; placing the same item", leg=leg)
        reader.click_item(dest["point"])
        if leg == "place":
            # Faustus opens a central price dialog; the item does not occupy the
            # merchant cell until List Item is submitted. The modal also dims
            # the inventory, so empty-cell references cannot be used here.
            record_event(state, persist, "dialog_pending", "Placement sent; inspect the listing dialog before price input")
            return
        checks.empty(source)
        raw = reader.read(dest["point"])
        if item_fingerprint(raw) != session["fingerprint"]:
            raise BackendError("The placed item could not be verified")
        checks.panel(leg)
        session["last_raw"] = raw
        if leg == "return":
            record_event(state, persist, "returned", "Product verified back in product storage")
        else:
            record_event(state, persist, "staged", "Product verified in inventory")
    except Exception as exc:
        record_event(state, persist, "attention" if attempted else expected, str(exc), leg=leg)
        raise


def verify_price(state, raw, persist):
    session = state["merchant_listing"]
    if session["phase"] not in ("price_editing", "price_submit_pending", "price_unverified"):
        raise ValueError("No price edit is awaiting verification")
    validate_session(state)
    price, expected = copied_price(raw), session["price"]
    correct = (item_fingerprint(raw) == session["fingerprint"] and price.get("status") == "Copied price"
               and all(price.get(k) == expected[k] for k in ("currency", "numerator", "denominator")))
    session["verified_raw"] = raw
    session["observed_price"] = price
    if not correct:
        record_event(state, persist, "price_unverified", "Copied item or price differs; no further input sent")
        if item_fingerprint(raw) != session['fingerprint']:
            raise PriceVerificationError('The listed item does not match the requested item; inspect it before resuming')
        observed = (f"{price['amount']} {price['currency']}" if price.get('status') == 'Copied price'
                    else 'an unreadable price')
        raise PriceVerificationError(f"Price mismatch: requested {expected['amount']} {expected['currency']}, "
                                     f"but PoE returned {observed}. No automatic retry sent")
    record_event(state, persist, "complete", "Same product and requested price verified from fresh Ctrl+C text")
    return price


def listing_summary(session):
    if not session:
        return "No listing test recorded."
    price = session["price"]
    phase = {"complete": "Listed and verified", "ready": "Ready", "staged": "In inventory",
             "dialog_pending": "Inspect price dialog", "price_editing": "Editing price",
             "price_submit_pending": "Checking listing", "price_unverified": "Price needs review",
             "attention": "Transfer needs review"}.get(session["phase"], session["phase"].replace("_", " "))
    return (f"{phase}: {session['name']} · {session['product_name']}\n"
            f"Merchant tab, row {session['destination']['row']}, column {session['destination']['column']} · "
            f"{price['amount']} {price['currency']}")


class ListingChecks(LiveChecks):
    def panel(self, leg):
        if leg == "return":
            leg = "stage"  # Same panel: the assigned Results stash.
        if leg == "place":
            verify_identity(self.reader, self.state["merchant"])
        elif leg == "stage":
            ref = self.state["refill_tabs"]["4"]
            a, b, bounds = self.images(ref["rect"])
            if bounds != ref["window_rect"] or selected_tab((a, b), self.state["refill_tabs"]) != "4":
                raise BackendError("Your Results tab is not selected")
        else:
            raise ValueError("Unknown listing leg")
        if game_rect() != self.state["merchant"]["window_rect"]:
            raise BackendError("PoE bounds changed; no resizing is performed")
        self.validate()

    def empty(self, location):
        if location["tab"] != "5":
            return super().empty(location)
        config = self.state["merchant"]
        profile = config.get("empty_reference", {})
        if not profile.get("accepted") or profile.get("scope") != "merchant:5":
            raise BackendError("A confirmed empty merchant reference is required")
        grid = merchant_grid(config)
        a, b = pair(self.reader, config, grid_rect(grid))
        visual = compare_grid(profile, a, b, grid, config["window_rect"])
        if not visual[(location["row"], location["column"])]["empty_candidate"]:
            raise BackendError("Merchant destination is not visibly empty")
