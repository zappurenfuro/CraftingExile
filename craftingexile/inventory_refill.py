"""Bounded storage refill with verified tab selection and fresh stock scans."""
import base64
import copy
import time

from PySide6.QtGui import QImage

from .inventory import Grid, TABS, tab_role, now, new_snapshot, scan_cells
from .inventory_capture import capture_rect, capture_grid, game_rect
from .inventory_vision import grid_rect, encode_image, compare_grid
from .inventory_transfer import (TransferBackend, LiveChecks, same_image, setup_geometry,
                                 new_session, run_leg, pixels)
from .inventory_reader import ReadOnlyReader, copy_mode
from .inventory_craft import craft_one, pin_assignment, validate_config, CraftBackend
from .inventory_plan import make_plan
from .windows import BackendError, CraftCancelled, cursor_position
from .workflow_actions import wait_action

TAB_NAMES = {**TABS, 'currency': 'Currency'}
SAFE_PHASES = {None, "idle", "ready", "complete", "recovered"}


def tab_name_region(state):
    """Return the visual tab-button band as physical (x, y, width, height).

    This needs only the recorded stash grid, so the picker can show its target
    before a tab reference exists. The lower edge stops at the item grid.
    """
    grid = Grid(tuple(state['grid']['first']), tuple(state['grid']['last']))
    x, y, width, _ = grid_rect(grid)
    return x + 8, y - 36, width - 16, 36


def header_rect(state, point):
    grid, _, _, _ = setup_geometry(state)
    x, y, width, _ = grid_rect(grid)
    # A real tab label can sit only 13px above the grid in a maximized window.
    # The old fixed 15px gap rejected its centre and most of the button's lower
    # half. Keep the entire click above the cells, independently of the crop.
    if not x + 8 <= point[0] < x + width - 8 or not y - 100 <= point[1] < y:
        raise ValueError("Click the tab name just above the stash squares.")
    references = state.get("refill_tabs", {})
    if references:
        rect = next(iter(references.values()))["rect"]
        if rect[1] + rect[3] > y:
            raise ValueError("The saved tab picture includes item cells. Record the tabs again.")
        row_top, row_bottom = rect[1], rect[1] + rect[3]
        if row_bottom > y - 36:
            # Older references keep their exact pixels. A second button on the
            # same row may be clicked lower than the first, including below the
            # legacy centred crop, without moving that shared reference image.
            row_top, row_bottom = min(row_top, y - 36), y
        if not row_top <= point[1] < row_bottom:
            raise ValueError("Keep the three tab names visible together above the stash squares.")
        return tuple(rect)
    # Anchor ordinary tab captures to the grid rather than the exact click Y.
    # Never include item pixels, which change when the tab's contents change.
    top = y - 24 if point[1] >= y - 36 else min(point[1] - 12, y - 24)
    return (x, top, width, 24)


def decode_header(reference):
    image = QImage.fromData(base64.b64decode(reference["image"], validate=True), "PNG")
    if image.isNull() or (image.width(), image.height()) != tuple(reference["rect"][2:]):
        raise ValueError("Invalid tab reference. Capture the selected tab again")
    return image


def selected_tab(images, references):
    a, b = images
    if not same_image(a, b):
        raise BackendError("The tab row is moving or covered. No item was moved")
    matches = [key for key, ref in references.items() if same_image(decode_header(ref), a) and same_image(decode_header(ref), b)]
    if len(matches) != 1:
        raise BackendError("Could not identify one selected tab. Recapture the tab references if the row changed")
    return matches[0]


def capture_tab_reference(state, key, point, stop):
    rect = header_rect(state, point)
    reader = ReadOnlyReader(stop, advanced_copy=copy_mode(state))
    try:
        reader._move(tuple(state["transfer_setup"]["neutral"]))
        reader._wait(.4)
        a, bounds = capture_rect(reader, rect)
        reader._wait(.2)
        b, bounds2 = capture_rect(reader, rect)
        values = pixels(a)
        if bounds != bounds2 or bounds != state["empty_reference"]["window_rect"]:
            raise BackendError("The game window changed. Recalibrate before capturing tabs")
        if not same_image(a, b) or max(values) - min(values) < 10:
            raise BackendError("The tab row is moving or blank. Capture it again with the stash visible")
        for other, ref in state.get("refill_tabs", {}).items():
            if other != key and (same_image(decode_header(ref), b) or abs(ref["point"][0] - point[0]) < 12):
                raise BackendError("This looks like an already captured tab. Select the requested tab in the game first")
        return dict(point=list(point), rect=list(rect), image=encode_image(b), window_rect=bounds,
                    grid=copy.deepcopy(state["grid"]), accepted=False, captured=now())
    finally:
        reader.close()


def validate_refill(state):
    if state.get("transfer_session", {}).get("phase") not in SAFE_PHASES:
        raise ValueError("Finish or manually recover the item from the previous cycle before starting refill")
    setup_geometry(state)
    profile = state.get("empty_reference", {})
    if not profile.get("accepted") or not profile.get("verified"):
        raise ValueError("An audited empty stash reference is required")
    slot = state["transfer_setup"].get("reference", {})
    if not slot.get("accepted"):
        raise ValueError("Confirm the empty inventory cell on Inventory cell first")
    refs = state.get("refill_tabs", {})
    if set(refs) != set(TAB_NAMES):
        raise ValueError("Capture and confirm the bases, products and currency tabs")
    for key, ref in refs.items():
        if not ref.get("accepted") or ref["grid"] != state["grid"] or ref["window_rect"] != profile["window_rect"]:
            raise ValueError("Tab calibration changed. Capture all three selected tabs again")
        if tuple(ref["rect"]) != header_rect(state, ref["point"]):
            raise ValueError("Tab references must share the same visible row")
        if selected_tab((decode_header(ref), decode_header(ref)), refs) != key:
            raise ValueError("Selected tab references are not distinct")
    validate_config(state["craft_config"])
    maximum = state.get("refill_config", {}).get("max_items", 3)
    if type(maximum) is not int or not 1 <= maximum <= 100:
        raise ValueError("Set the item limit between 1 and 100")


class TabClickBackend(TransferBackend):
    def __init__(self, stop, point, neutral):
        super().__init__(stop, [point, neutral])
        self.route = [tuple(point)]  # One tab click; no second click is available.


class LiveRefill:
    def __init__(self, state, stop):
        self.state, self.stop = state, stop
        self.expected = self.hwnd = None

    def adopt(self, reader):
        if hasattr(reader, 'settings'):
            reader.settings['advanced_copy'] = copy_mode(self.state)
        reader._expected_cursor, reader._game_hwnd = self.expected, self.hwnd
        reader._check()
        if self.expected is not None and cursor_position() != self.expected:
            raise BackendError("The mouse moved between refill operations. Refill stopped")
        return reader

    def remember(self, reader):
        self.expected, self.hwnd = reader._expected_cursor, reader._game_hwnd

    def select(self, key):
        ref = self.state["refill_tabs"][key]
        reader = self.adopt(TabClickBackend(self.stop, ref["point"], self.state["transfer_setup"]["neutral"]))
        try:
            if game_rect() != ref["window_rect"]:
                raise BackendError("The game window moved. Recalibrate before refilling")
            reader.click_item(ref["point"])
            reader._move(tuple(self.state["transfer_setup"]["neutral"]))
            wait_action(reader,.4)
            deadline=time.monotonic()+4
            while True:
                reader._check()
                a, bounds = capture_rect(reader, ref["rect"])
                wait_action(reader,.2)
                b, bounds2 = capture_rect(reader, ref["rect"])
                if bounds != bounds2 or bounds != ref["window_rect"]:
                    raise BackendError('The game window changed while selecting a stash tab')
                try: current=selected_tab((a,b),self.state['refill_tabs'])
                except BackendError: current=None
                if current==key: break
                if time.monotonic()>=deadline:
                    raise BackendError('The '+tab_role(key)+' tab could not be verified. Refresh its saved picture in Setup; no item input was sent')
                wait_action(reader,.3)
        finally:
            self.remember(reader)
            reader.close()

    def scan(self, tab):
        reader = self.adopt(ReadOnlyReader(self.stop))
        try:
            grid, _, neutral, _ = setup_geometry(self.state)
            reader._move(neutral)
            wait_action(reader,.3)
            a, bounds = capture_grid(reader, grid)
            wait_action(reader,.2)
            b, bounds2 = capture_grid(reader, grid)
            if bounds != bounds2:
                raise BackendError("The game window changed during the stock scan")
            visual = compare_grid(self.state["empty_reference"], a, b, grid, bounds)
            snapshot = new_snapshot(tab, grid, [(r, c) for r in range(1, 13) for c in range(1, 13)])
            snapshot.update(scan_mode="fast", visual_image=encode_image(b), reference_id=self.state["empty_reference"]["id"],
                            advanced_copy=copy_mode(self.state),
                            tab_verification="selected-tab image matched")
            cache=getattr(self,'scan_cache',None)
            context=repr((self.state['grid'],bounds,self.state['empty_reference']['id'],copy_mode(self.state)))
            cached=cache.reusable(tab,a,b,visual,context) if cache is not None else None
            empties=cache.reusable_empty(tab,a,b,visual,context) if cache is not None else None
            result=scan_cells(reader, snapshot, visual=visual,cached_raw=cached,cached_empty=empties)
            if cache is not None:
                cache.remember(tab,result,b,context)
                self._scan_capture=(tab,b,context)  # Remembered again once retries resolve every cell.
            return result
        finally:
            self.remember(reader)
            reader.close()

    def empty_inventory(self):
        reader = self.adopt(ReadOnlyReader(self.stop))
        try:
            checks = LiveChecks(self.state, reader)
            checks.validate()
            checks.assert_no_text(checks.point)
            checks.empty(dict(tab="inventory"))
        finally:
            self.remember(reader)
            reader.close()

    def transfer(self, leg, persist):
        session = self.state["transfer_session"]
        point = self.state["transfer_setup"]["point"]
        cell = session["source"] if leg in (1,'park','unpark') else session["destination"]
        cache=getattr(self,'scan_cache',None)
        if cache is not None: cache.invalidate(cell['tab'],cell['row'],cell['column'])
        route = [(cell["x"], cell["y"]), point] if leg in (1,'unpark') else [point, (cell["x"], cell["y"])]
        reader = self.adopt(TransferBackend(self.stop, route))
        try:
            run_leg(self.state, leg, reader, LiveChecks(self.state, reader), persist)
        finally:
            self.remember(reader)
            reader.close()

    def craft(self, config, persist, emit, yield_check=None):
        backends = []
        def factory(*args):
            backend = self.adopt(CraftBackend(*args))
            backends.append(backend)
            return backend
        try:
            return craft_one(self.state, self.stop, persist, emit, backend_factory=factory, config_override=config,yield_check=yield_check)
        except Exception as exc:
            self.state["transfer_session"]["phase"] = "craft_stopped"
            self.state["transfer_session"].setdefault("craft", {})["error"] = str(exc)
            persist(self.state)
            raise
        finally:
            if backends:
                self.remember(backends[0])


def run_refill(state, stop, persist, emit=lambda text: None, adapter=None, planner=make_plan):
    validate_refill(state)
    limits = copy.deepcopy(state["craft_config"])
    maximum = state.get("refill_config", {}).get("max_items", 3)
    run = dict(started=now(), status="running", phase="Starting", limits=limits, max_items=maximum,
               cycles=[], attempts={}, counts={}, log=[], plan=None)
    state["refill_run"] = run
    adapter = adapter or LiveRefill(state, stop)

    def check():
        if stop.is_set():
            raise CraftCancelled("Refill stopped by user")

    def step(message):
        check()
        run["phase"] = message
        run["log"].append(dict(time=now(), message=message))
        persist(state)  # Also journals tab-click intent before any input.
        emit(message)

    def finish(status, reason):
        run.update(status=status, phase=reason, finished=now())
        run["log"].append(dict(time=now(), message=reason))
        persist(state)
        emit(reason)
        return run

    try:
        step("Checking the inventory staging cell")
        adapter.empty_inventory()
        while True:
            for tab in ("3", "4"):
                step("Selecting " + TAB_NAMES[tab])
                adapter.select(tab)
                step("Scanning " + TAB_NAMES[tab])
                state["snapshots"][tab] = adapter.scan(tab)
                persist(state)
            plan = planner(state)
            run["plan"] = plan
            shortages = [p for p in plan["stock"] if p["shortfall"] > 0]
            if not shortages:
                return finish("complete", "All storage targets are met")
            if len(run["cycles"]) >= maximum:
                return finish("limited", "Item limit reached; storage counts have been refreshed")
            remaining = copy.deepcopy(limits)
            if remaining["total_limit"]:
                remaining["total_limit"] -= sum(run["attempts"].values())
                if remaining["total_limit"] <= 0:
                    return finish("limited", "Total run currency limit reached")
            for key, entry in remaining["currencies"].items():
                entry["limit"] = max(0, entry["limit"] - run["attempts"].get(key, 0))
            available = [j for j in plan["jobs"] if j["status"] == "Preview available"]
            if not available:
                issues = list(dict.fromkeys(issue for job in plan["jobs"] for issue in job["issues"]))
                if plan["unassigned"]:
                    issues.append("Some products need an enabled recipe assignment")
                return finish("blocked", "No next craft: " + "; ".join(issues or ["No eligible bases or empty storage cells"]))
            job = next((j for j in available if remaining["currencies"].get(j["first_action"], {}).get("limit", 0)), None)
            if job is None:
                return finish("limited", "The next recipes need currencies whose run limits are exhausted or disabled")
            step("Preparing item " + str(len(run["cycles"]) + 1) + ": " + job["recipe"])
            state["transfer_session"] = new_session(state, job)
            pin_assignment(state, state["transfer_session"], job["recipe_id"])
            persist(state)
            step("Selecting bases tab for pickup")
            adapter.select("3")
            step("Moving one base to inventory")
            adapter.transfer(1, persist)
            step("Selecting currency tab")
            adapter.select("currency")
            step("Crafting one item: " + job["recipe"])
            attempts_before, counts_before = copy.deepcopy(run["attempts"]), copy.deepcopy(run["counts"])
            def craft_save(current):
                craft = current["transfer_session"].get("craft", {})
                for name, previous in (("attempts", attempts_before), ("counts", counts_before)):
                    run[name] = {key: previous.get(key, 0) + craft.get(name, {}).get(key, 0)
                                 for key in set(previous) | set(craft.get(name, {}))}
                persist(current)
            result = adapter.craft(remaining, craft_save,
                                   lambda event: emit(event["message"]) if event["type"] == "log" else None)
            craft_save(state)
            if result["status"] != "success" or state["transfer_session"]["phase"] != "product_ready":
                return finish("stopped", "Craft stopped with item in inventory: " + result["message"])
            step("Selecting products tab for storage")
            adapter.select("4")
            step("Storing " + state["transfer_session"]["craft"]["product"]["name"])
            adapter.transfer(2, persist)
            run["cycles"].append(copy.deepcopy(state["transfer_session"]))
            persist(state)
            # Rescan before every decision, including the final completion check.
    except Exception as exc:
        run.update(status="stopped", phase=str(exc), finished=now())
        run["log"].append(dict(time=now(), message=str(exc)))
        try:
            persist(state)
        except Exception:
            pass
        emit(str(exc))
        return run
