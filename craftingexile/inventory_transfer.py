"""Bounded, supervised transfers. No crafting, tab navigation or recovery clicks."""
from __future__ import annotations

import base64
import copy
import hashlib

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from .inventory import Grid, now, tab_role
from .inventory_reader import ReadOnlyReader, copy_mode
from .inventory_vision import difference, encode_image, grid_rect, compare_grid
from .windows import WindowsBackend, BackendError, ClipboardReadTimeout, key_pressed
from .workflow_actions import wait_action


def fingerprint(raw):
    text = "\n".join(line.strip() for line in raw.splitlines() if line.strip())
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def phase_label(phase):
    return {"idle": "Not started", "ready": "Ready", "staged": "Item in inventory",
            "pickup_pending": "Picking up", "placement_pending": "Placing item",
            "attention": "Needs review", "complete": "Stored", "recovered": "Recovered manually",
            "crafting": "Crafting", "craft_stopped": "Craft stopped", "product_ready": "Product verified"}.get(phase, phase)


def inside(point, rect):
    x, y, w, h = rect
    return x <= point[0] < x + w and y <= point[1] < y + h


def setup_geometry(state):
    setup = state.get("transfer_setup", {})
    grid = Grid(tuple(state["grid"]["first"]), tuple(state["grid"]["last"]))
    grid.validate()
    point, neutral = setup.get("point"), setup.get("neutral")
    if not point or not neutral:
        raise ValueError("Capture the inventory slot and inspection point first")
    width = round((grid.last[0] - grid.first[0]) / 11) - 6
    height = round((grid.last[1] - grid.first[1]) / 11) - 6
    rect = (point[0] - width // 2, point[1] - height // 2, width, height)
    stash = grid_rect(grid)
    # The complete staging cell must be outside the stash, including its edges.
    if not (rect[0] + width + 6 < stash[0] or rect[0] - 6 > stash[0] + stash[2]
            or rect[1] + height + 6 < stash[1] or rect[1] - 6 > stash[1] + stash[3]):
        raise ValueError("Choose an inventory slot outside the stash grid")
    expanded = (rect[0] - width, rect[1] - height, width * 3, height * 3)
    expanded_stash = (stash[0] - width, stash[1] - height, stash[2] + width * 2, stash[3] + height * 2)
    if inside(neutral, expanded) or inside(neutral, expanded_stash):
        raise ValueError("The inspection point must be clear of the stash and inventory slot")
    return grid, tuple(point), tuple(neutral), rect


def pixels(image):
    from .inventory_vision import rgb_values
    patch = image.scaled(32, 32, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return rgb_values(patch)


def same_image(a, b):
    mean, fraction = difference(pixels(a), pixels(b))
    return a.size() == b.size() and mean <= 1.5 and fraction <= .003


class TransferBackend(ReadOnlyReader):
    """Ctrl+C plus exactly two pre-authorized left clicks per leg."""
    def __init__(self, stop_event, route, *, advanced_copy=False):
        super().__init__(stop_event, advanced_copy=advanced_copy)
        self.route = [tuple(p) for p in route]
        if len(self.route) != 2 or self.route[0] == self.route[1]:
            raise ValueError("A transfer leg needs two distinct positions")
        self._mouse_allowed = False

    def read(self, point):
        if len(self.route) == 1:
            raise BackendError('Cannot copy item text between pickup and placement; the item may be held')
        return super().read(point)

    def _send(self, entry):
        if entry.type == 0 and self._mouse_allowed and entry.mi.dwFlags in (2, 4):
            return WindowsBackend._send(self, entry)
        return super()._send(entry)

    def _mouse(self, button, down):
        if not self._mouse_allowed or button != "left":
            raise BackendError("Only the reviewed transfer clicks are allowed")
        return WindowsBackend._mouse(self, button, down)

    def click_item(self, point):
        point = tuple(point)
        if not self.route or point != self.route[0]:
            raise BackendError("Transfer click is outside the reviewed route")
        from .workflow_actions import click_point,wait_action
        actual=click_point(self,point)
        self._move(actual)
        self._check(actual)
        self._check_cursor(actual)
        self._check_modifiers()
        if key_pressed(1) or key_pressed(2):
            raise BackendError("Release the mouse buttons before the transfer")
        self.route.pop(0)  # A failed click is never automatically repeated.
        self._mouse_allowed = True
        try:
            self._mouse("left", True)
            try:
                wait_action(self,.025)
            finally:
                self._mouse("left", False)
        finally:
            self._mouse_allowed = False
        wait_action(self,.25)

    def close(self):
        self._mouse_allowed = True
        try:
            if "left" in self._held_mouse:
                self._mouse("left", False)
        finally:
            self._mouse_allowed = False
            super().close()


class LiveChecks:
    def __init__(self, state, reader):
        self.state, self.reader = state, reader
        self.grid, self.point, self.neutral, self.rect = setup_geometry(state)

    def park(self):
        self.reader._move(self.neutral)
        wait_action(self.reader,.3)

    def images(self, rectangle):
        from .inventory_capture import capture_rect
        self.park()
        a, bounds = capture_rect(self.reader, rectangle)
        wait_action(self.reader,.2)
        b, bounds2 = capture_rect(self.reader, rectangle)
        expected = self.state["empty_reference"]["window_rect"]
        if bounds != bounds2 or bounds != expected:
            raise BackendError("The game window changed. Recalibrate before transferring")
        return a, b, bounds

    def assert_no_text(self, point):
        try:
            raw = self.reader.read(point)
        except ClipboardReadTimeout:
            return
        if raw:
            lines = [line.strip() for line in raw.splitlines() if line.strip() and not line.startswith(("Item Class", "Rarity", "--"))]
            name = (" (" + lines[0][:60] + ")") if lines else ""
            raise BackendError("The destination contains an item" + name + ". No placement was attempted")
        raise BackendError("The clipboard read returned no reliable result")

    def capture_slot(self):
        self.assert_no_text(self.point)
        a, b, bounds = self.images(self.rect)
        values = pixels(a)
        if not same_image(a, b) or max(values) - min(values) < 3 or sum(values) / len(values) < 3:
            raise BackendError("The inventory slot image is moving or blank. Capture it again")
        return dict(image=encode_image(b), rect=list(self.rect), point=list(self.point),
                    neutral=list(self.neutral), window_rect=bounds, grid=copy.deepcopy(self.state["grid"]),
                    accepted=False, captured=now())

    def validate(self):
        profile = self.state.get("empty_reference", {})
        slot = self.state.get("transfer_setup", {}).get("reference", {})
        if not profile.get("accepted") or not profile.get("verified"):
            raise BackendError("An audited empty stash reference is required")
        if not slot.get("accepted"):
            raise BackendError("Review and accept the empty inventory slot first")
        if (slot["grid"] != self.state["grid"] or slot["rect"] != list(self.rect)
                or slot["point"] != list(self.point) or slot["neutral"] != list(self.neutral)
                or slot["window_rect"] != profile["window_rect"]):
            raise BackendError("Transfer calibration changed. Capture the empty slot again")

    def empty(self, location):
        if location["tab"] == "inventory":
            a, b, _ = self.images(self.rect)
            encoded = self.state["transfer_setup"]["reference"]["image"]
            reference = QImage.fromData(base64.b64decode(encoded, validate=True), "PNG")
            empty = not reference.isNull() and same_image(a, b) and same_image(reference, a) and same_image(reference, b)
        else:
            a, b, bounds = self.images(grid_rect(self.grid))
            result = compare_grid(self.state["empty_reference"], a, b, self.grid, bounds)
            empty = result[(location["row"], location["column"])]["empty_candidate"]
            if not empty:
                # A neighbour's tinted border may cross rounded cell bounds.
                # Require the existing strict whole-cell limit AND two matching
                # empty interiors. Never try Ctrl+C while an item may be held.
                from .workflow_vision import empty_interior
                empty = empty_interior(self.state['empty_reference'], a, b, self.grid,
                                       bounds, location['row'], location['column'])
        if not empty:
            label = ('inventory staging slot' if location['tab']=='inventory' else
                     f"{tab_role(location['tab'])} tab row {location['row']}, column {location['column']}")
            raise BackendError('Could not verify an empty cell at '+label+'. Inspect the item and cursor')


def new_session(state, job):
    if job.get("status") != "Preview available" or not job.get("source") or not job.get("destination"):
        raise ValueError("Refresh both whole-tab scans and choose an available work-plan item")
    source = job["source"]
    scan_mode = state['snapshots']['3'].get('advanced_copy')
    if scan_mode is not None and scan_mode != copy_mode(state):
        raise ValueError('The item-copy setting changed. Rescan the bases tab before starting')
    raw = next(r["raw"] for r in state["snapshots"]["3"]["records"]
               if (r["row"], r["column"]) == (source["row"], source["column"]))
    return dict(phase="ready", recipe=job["recipe"], source=copy.deepcopy(source),
                destination=copy.deepcopy(job["destination"]), raw=raw, fingerprint=fingerprint(raw),
                setup=copy.deepcopy(state["transfer_setup"]), grid=copy.deepcopy(state["grid"]),
                reference_id=state["empty_reference"]["id"], advanced_copy=copy_mode(state), events=[])


def run_leg(state, leg, reader, checks, persist):
    """Persist intent before input. Any uncertain input requires manual recovery."""
    session = state["transfer_session"]
    if session.get('advanced_copy', copy_mode(state)) != copy_mode(state):
        raise ValueError('The item-copy setting changed during this job. Restore it before continuing')
    expected_phase = "ready" if leg == 1 else "product_ready" if session.get("purpose") == "craft" else "staged"
    if leg=='park': expected_phase='price_pause'
    if leg=='unpark': expected_phase='parked'
    if leg not in (1, 2, 'park', 'unpark') or session["phase"] != expected_phase:
        raise ValueError("This transfer leg is not available")
    clicked = False

    def record(phase, message):
        session["phase"] = phase
        session["events"].append(dict(time=now(), leg=leg, phase=phase, message=message))
        persist(state)

    point = state["transfer_setup"]["point"]
    staging = dict(tab="inventory", x=point[0], y=point[1])
    source, destination = (session["source"], staging) if leg in (1,'unpark') else (staging, session["source"] if leg=='park' else session["destination"])
    coord = lambda loc: (loc["x"], loc["y"])
    try:
        if (session["setup"] != state["transfer_setup"] or session["grid"] != state["grid"]
                or session["reference_id"] != state.get("empty_reference", {}).get("id")):
            raise BackendError("Calibration changed during this transfer. Recover the item manually")
        checks.validate()
        if fingerprint(reader.read(coord(source))) != session["fingerprint"]:
            raise BackendError("The source item differs from the reviewed item")
        checks.assert_no_text(coord(destination))
        checks.empty(destination)
        # All observations become historical once an input is attempted.
        for snapshot in state.get("snapshots", {}).values():
            snapshot["state"] = "Needs rescan after transfer"
        record("pickup_pending", "Source matched; destination checked. Preparing one pickup")
        clicked = True  # Includes uncertain or refused SendInput results.
        reader.click_item(coord(source))
        checks.empty(source)
        checks.empty(destination)
        record("placement_pending", "Source is empty. Preparing one placement")
        reader.click_item(coord(destination))
        checks.empty(source)
        if fingerprint(reader.read(coord(destination))) != session["fingerprint"]:
            raise BackendError("The placed item could not be verified")
        checks.park()
        phase='staged' if leg in (1,'unpark') else 'parked' if leg=='park' else 'complete'
        record(phase, 'Unfinished item verified back in its source cell' if leg=='park' else
               'Item verified in inventory' if leg in (1,'unpark') else 'Item verified in Results; rescan both tabs')
    except Exception as exc:
        message = str(exc)
        if clicked:
            message += ". Inspect the cursor and both cells. Move or place the item manually if needed; no automatic recovery was attempted"
        try:
            record("attention" if clicked else expected_phase, message)
        except Exception:
            session["phase"] = "attention"
        raise BackendError(message) from exc
    finally:
        reader.close()
