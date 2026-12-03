"""Read-only mapping of the user's selected Merchant Shop tab.

No listing, item movement, price input, earnings collection, or sales inference.
"""
import copy
import time
import re
from collections import Counter
from fractions import Fraction

from PySide6.QtGui import QImage

from .inventory import Grid, now
from .inventory_catalog import match_item
from .inventory_capture import capture_rect, capture_grid, game_rect
from .inventory_reader import ReadOnlyReader
from .inventory_transfer import same_image, inside
from .inventory_vision import grid_rect, reference_profile, compare_grid, encode_image
from .core import parse_item
from .windows import BackendError, ClipboardReadTimeout
from .workflow_actions import wait_action


def merchant_grid(config):
    # Legacy role ID, not the tab's visible name or its position in the game.
    # The captured identity pixels below bind the actual user-selected tab.
    if config.get("tab") != "5":
        raise ValueError("Configure the Merchant tab in setup first")
    grid = Grid(tuple(config["grid"]["first"]), tuple(config["grid"]["last"]))
    grid.validate()
    bounds = config.get("window_rect", [])
    if len(bounds) != 4 or any(type(v) is not int for v in bounds):
        raise ValueError("Capture the merchant calibration in the game first")
    neutral = config.get("neutral")
    if not neutral or inside(neutral, grid_rect(grid)):
        raise ValueError("The inspection point must be outside the merchant grid")
    x, y, w, h = grid_rect(grid)
    if not (bounds[0] <= x and bounds[1] <= y and x+w <= bounds[2] and y+h <= bounds[3]
            and bounds[0] <= neutral[0] < bounds[2] and bounds[1] <= neutral[1] < bounds[3]):
        raise ValueError("Merchant positions must be inside the calibrated game window")
    return grid


def identity_regions(config):
    x, y, w, h = grid_rect(merchant_grid(config))
    sx, sy = w / 12, h / 12
    return dict(title=[round(x+3.7*sx), round(y-2.2*sy), round(4.8*sx), round(.65*sy)],
                tabs=[x, round(y-1.4*sy), w, round(1.35*sy)])


def decode_patch(ref):
    import base64
    image = QImage.fromData(base64.b64decode(ref["image"], validate=True), "PNG")
    if image.isNull() or [image.width(), image.height()] != ref["rect"][2:]:
        raise ValueError("Invalid merchant panel reference; capture it again")
    return image


def check_bounds(reader, config):
    reader._check()
    if game_rect() != config["window_rect"]:
        raise BackendError("PoE's window bounds changed. Merchant mapping stopped without recalibrating")


class PanelNotReady(BackendError):
    pass


def pair(reader, config, rect):
    check_bounds(reader, config)
    reader._move(tuple(config["neutral"]))
    wait_action(reader,.15)
    a, bounds = capture_rect(reader, rect)
    wait_action(reader,.15)
    b, second_bounds = capture_rect(reader, rect)
    if bounds != second_bounds or bounds != config["window_rect"]:
        raise BackendError("PoE's window bounds changed during merchant verification")
    if not same_image(a, b):
        raise PanelNotReady("Merchant panel changed or is covered. Keep your selected Shop tab visible")
    return a, b


def capture_identity(config, stop):
    reader = ReadOnlyReader(stop)
    try:
        refs = {}
        for name, rect in identity_regions(config).items():
            _, image = pair(reader, config, rect)
            refs[name] = dict(rect=rect, image=encode_image(image))
        return dict(accepted=False, captured=now(), grid=copy.deepcopy(config["grid"]),
                    window_rect=list(config["window_rect"]), **refs)
    finally:
        reader.close()


def validate_identity(config):
    merchant_grid(config)
    ref = config.get("identity", {})
    if not ref.get("accepted") or ref.get("grid") != config["grid"] or ref.get("window_rect") != config["window_rect"]:
        raise ValueError("Capture and confirm the Merchant title and your selected Shop tab first")
    for name, rect in identity_regions(config).items():
        if ref[name]["rect"] != rect:
            raise ValueError("Merchant calibration changed. Capture the panel reference again")
        decode_patch(ref[name])


def verify_identity(reader, config, wait_seconds=None):
    validate_identity(config)
    if wait_seconds is None: wait_seconds=getattr(reader,'merchant_wait_seconds',0)
    deadline=time.monotonic()+wait_seconds
    notified=False
    while True:
        try:
            for name in ("title", "tabs"):
                ref = config["identity"][name]
                a, b = pair(reader, config, ref["rect"])
                if not all(same_image(decode_patch(ref), image) for image in (a, b)):
                    raise PanelNotReady("Your Merchant tab is not fully visible or does not match its reference")
            return
        except PanelNotReady:
            reader._check()
            if time.monotonic()>=deadline: raise
            if not notified:
                getattr(reader,'panel_notice',lambda message:None)('Waiting for your Merchant tab to become visible; no item or price input sent')
                notified=True
            wait_action(reader,.4)


def capture_empty(config, stop):
    reader = ReadOnlyReader(stop)
    try:
        verify_identity(reader, config)
        _, image = pair(reader, config, grid_rect(merchant_grid(config)))
        profile = reference_profile(image, merchant_grid(config), config["window_rect"])
        profile["scope"] = "merchant:5"
        return profile
    finally:
        reader.close()


def copied_price(raw):
    notes = [line.strip()[6:] for line in raw.splitlines() if line.strip().startswith("Note: ")]
    result = dict(status="Not copied", text="", amount=None, currency=None)
    if not notes:
        return result
    result.update(status="Unrecognized note", text=" | ".join(notes))
    if len(notes) != 1:
        return result
    match = re.fullmatch(r"~(b/o|price)\s+(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s+(chaos|divine)", notes[0], re.I)
    if not match:
        return result
    try:
        parts = match[2].split("/")
        value = Fraction(parts[0]) / (Fraction(parts[1]) if len(parts) == 2 else 1)
        if value <= 0:
            return result
    except (ValueError, ZeroDivisionError):
        return result
    return dict(status="Copied price", text=notes[0], amount=match[2], currency=match[3].lower(),
                numerator=value.numerator, denominator=value.denominator, mode=match[1].lower())


def classify(raw, catalog):
    item = parse_item(raw)
    result = dict(name=item.name, base=item.base, item_class=item.item_class, kind="Other item cell",
                  product_id=None, product_name="", price=copied_price(raw), reason="Not a matched cluster product")
    if item.item_class == "Jewels" and "Cluster Jewel" in item.base:
        matched = match_item(raw, catalog)
        if matched["ambiguous"]:
            result.update(kind="Ambiguous", reason="Matches more than one product; excluded from counts")
        elif matched["excluded"]:
            result.update(kind="Excluded", reason=", ".join(matched["excluded"]))
        elif matched["product_id"]:
            result.update(kind="Product", product_id=matched["product_id"],
                          product_name=matched["products"][0]["name"], reason="Matches saved product definition")
        else:
            result.update(kind="Unmatched cluster")
    return result


def new_snapshot(config):
    merchant_grid(config)
    return dict(scope="merchant", tab="5", started=now(), finished=None, state="Scanning",
                grid=copy.deepcopy(config["grid"]), window_rect=list(config["window_rect"]), records=[],
                read_only=True, prices_source="Ctrl+C item Note, when present", sales_inferred=False)


def scan_cells(reader, snapshot, catalog, visual=None, guard=lambda: None, emit=lambda record: None):
    grid = Grid(tuple(snapshot["grid"]["first"]), tuple(snapshot["grid"]["last"]))
    try:
        for row in range(1, 13):
            guard()
            for col in range(1, 13):
                reader._check()
                point = grid.point(row, col)
                record = dict(row=row, column=col, x=point[0], y=point[1], checked=now(),
                              status="Unread", raw="", item=None, reason="")
                candidate = (visual or {}).get((row, col), {}).get("empty_candidate", False)
                try:
                    raw = reader.read(point)
                except ClipboardReadTimeout:
                    record.update(status="Empty" if candidate else "Unread",
                                  reason="Two empty-reference image matches and no copied text" if candidate else
                                  "No fresh item text; empty status is not confirmed")
                else:
                    record["raw"] = raw
                    try:
                        record.update(item=classify(raw, catalog), status="Read")
                    except ValueError as exc:
                        record["reason"] = str(exc)
                    if candidate:
                        # A copied item overrides a visual empty prediction. Invalidate
                        # all earlier empty classifications from this reference.
                        snapshot["reference_contradicted"] = True
                        visual = None
                        for previous in snapshot["records"]:
                            if previous["status"] == "Empty":
                                previous.update(status="Unread", reason="Empty reference contradicted copied text")
                snapshot["records"].append(record)
                emit(record)
        guard()
        snapshot["state"] = "Scan finished"
    except Exception as exc:
        snapshot.update(state="Interrupted", error=str(exc))
        raise
    finally:
        snapshot["finished"] = now()
    return snapshot


def live_scan(config, catalog, stop, snapshot=None, emit=lambda record: None, *, advanced_copy=False):
    validate_identity(config)
    snapshot = snapshot if snapshot is not None else new_snapshot(config)
    snapshot['advanced_copy'] = advanced_copy is True
    reader = ReadOnlyReader(stop, advanced_copy=advanced_copy)
    try:
        verify_identity(reader, config)
        a, b = pair(reader, config, grid_rect(merchant_grid(config)))
        snapshot["image"] = encode_image(b)
        profile = config.get("empty_reference", {})
        visual = None
        if profile.get("accepted") and profile.get("scope") == "merchant:5":
            visual = compare_grid(profile, a, b, merchant_grid(config), config["window_rect"])
        original_check = reader._check
        def check(position=None):
            original_check(position)
            if game_rect() != config["window_rect"]:
                raise BackendError("Game bounds changed during merchant scan")
        reader._check = check
        scan_cells(reader, snapshot, catalog, visual, lambda: verify_identity(reader, config), emit)
        return snapshot
    except Exception as exc:
        snapshot.update(state="Interrupted", finished=now(), error=str(exc))
        raise
    finally:
        reader.close()


def report(snapshot, catalog):
    records = copy.deepcopy(snapshot.get("records", []))
    for record in records:
        if record.get("raw") and record.get("status") == "Read":
            record["item"] = classify(record["raw"], catalog)
    observed = Counter(r["item"]["product_id"] for r in records if r.get("item") and r["item"].get("product_id"))
    priced = Counter(r["item"]["product_id"] for r in records if r.get("item") and r["item"].get("product_id")
                     and r["item"]["price"]["status"] == "Copied price")
    return dict(complete=snapshot.get("state") == "Scan finished" and len(records) == 144,
                checked=len(records), empty=sum(r["status"] == "Empty" for r in records),
                unread=sum(r["status"] == "Unread" for r in records),
                occupied_cells=sum(r["status"] == "Read" for r in records), records=records,
                products=[dict(id=p["id"], name=p["name"], observed=observed[p["id"]], priced=priced[p["id"]],
                               target=p["listing_target"]) for p in catalog["products"]])
