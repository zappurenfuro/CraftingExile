"""Development setup: focus without changing geometry, then capture tab labels.

No item transfers or currency operations are available through this module.
"""
import copy
import ctypes
from ctypes import wintypes as W
import re
import time

from .windows import BackendError, CraftCancelled, _api, _process_name, _window_title, cursor_position
from .inventory_capture import game_rect
from .inventory_refill import (TAB_NAMES, SAFE_PHASES, TabClickBackend,
                               capture_tab_reference, header_rect, LiveRefill)
from .inventory import now


class FocusDenied(BackendError):
    """A valid, unchanged game window did not finish taking foreground focus."""


class WindowFocus:
    def __init__(self):
        self.user = _api().user32
        callback = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self.callback_type = callback
        for name, args, result in [
            ("EnumWindows", [callback, W.LPARAM], W.BOOL),
            ("IsWindowVisible", [W.HWND], W.BOOL),
            ("IsIconic", [W.HWND], W.BOOL),
            ("IsZoomed", [W.HWND], W.BOOL),
            ("GetWindowRect", [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL),
            ("SetForegroundWindow", [W.HWND], W.BOOL),
        ]:
            fn = getattr(self.user, name)
            fn.argtypes, fn.restype = args, result

    def candidates(self):
        windows = []
        @self.callback_type
        def collect(hwnd, _):
            if (self.user.IsWindowVisible(hwnd)
                    and "path of exile" in _window_title(hwnd).casefold()
                    and re.fullmatch(r"PathOfExile(?:_x64)?(?:Steam|EGS)?\.exe", _process_name(hwnd), re.I)):
                windows.append(hwnd)
            return True
        if not self.user.EnumWindows(collect, 0):
            raise BackendError("Could not find the game window")
        return windows

    def geometry(self, hwnd):
        rect = W.RECT()
        if not self.user.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise BackendError("Could not read the game window bounds")
        return [rect.left, rect.top, rect.right, rect.bottom], bool(self.user.IsZoomed(hwnd)), bool(self.user.IsIconic(hwnd))

    def foreground(self):
        return self.user.GetForegroundWindow()

    def focus(self, hwnd):
        # Deliberately no ShowWindow, SW_RESTORE, resize, or synthetic Alt key.
        self.user.SetForegroundWindow(hwnd)


def focus_preserving_geometry(expected_bounds, api=None, *, timeout=1.5, stop=None):
    """Activate the game automatically and verify its cross-process handoff.

    Windows may return from SetForegroundWindow before the game's input queue
    processes activation. Call this while handling the user's app action so
    Windows can associate activation with that input. At most three requests
    handle a transient refusal; no clicks, keyboard input or input-queue joins
    are used. A timeout of zero makes one immediate activation attempt.
    """
    def check_cancelled():
        if stop is not None and stop.is_set():
            raise CraftCancelled('Setup cancelled while waiting for game focus')

    check_cancelled()
    api = api or WindowFocus()
    candidates = api.candidates()
    if len(candidates) != 1:
        raise BackendError("Exactly one visible Path of Exile window is required")
    hwnd = candidates[0]
    before = api.geometry(hwnd)
    if before[2]:
        raise BackendError("Path of Exile is minimized. Restore it to its calibrated layout first")
    if before[0] != expected_bounds:
        raise BackendError("PoE does not match the saved window bounds. No window or calibration was changed")
    started = time.monotonic()
    deadline = started + max(0, timeout)
    attempts, retry_at = 0, started
    while True:
        check_cancelled()
        if api.geometry(hwnd) != before:
            raise BackendError("The game window geometry changed while focusing. Setup stopped")
        if api.foreground() == hwnd:
            if api.geometry(hwnd) != before:
                raise BackendError("The game window geometry changed while focusing. Setup stopped")
            check_cancelled()
            return hwnd
        current = time.monotonic()
        if attempts == 0 or (attempts < 3 and retry_at <= current < deadline):
            api.focus(hwnd)
            attempts += 1
            retry_at = current + .25
            continue
        remaining = deadline - current
        if remaining <= 0:
            raise FocusDenied("Windows did not allow game focus. Close any open game menu or dialog, then retry this check.")
        time.sleep(min(.025, remaining))


def validate_setup(state):
    if state.get("transfer_session", {}).get("phase") not in SAFE_PHASES:
        raise ValueError("Finish or recover the previous inventory item before tab setup")
    profile = state.get("empty_reference", {})
    if not profile.get("accepted") or not profile.get("verified"):
        raise ValueError("A confirmed and audited empty stash reference is required")
    setup = state.get("refill_setup", {})
    if setup.get("grid") != state["grid"] or setup.get("window_rect") != profile["window_rect"]:
        raise ValueError("Save the tab positions for this calibration first")
    points = setup.get("points", {})
    if set(points) != set(TAB_NAMES):
        raise ValueError("Set all three tab label positions first")
    scratch = copy.deepcopy(state)
    scratch.pop("refill_tabs", None)
    rect = None
    for key, point in points.items():
        if len(point) != 2 or any(type(v) is not int for v in point):
            raise ValueError("Tab positions must contain integer screen coordinates")
        current = header_rect(scratch, point)
        if rect is not None and current != rect:
            raise ValueError("Tab labels must share the same row")
        rect = current
    if any(abs(a[0] - b[0]) < 12 for i, a in enumerate(points.values()) for b in list(points.values())[i+1:]):
        raise ValueError("Each tab needs a distinct position")
    return points


def capture_setup(state, stop, emit=lambda text: None):
    points = validate_setup(state)
    working = copy.deepcopy(state)
    working["refill_tabs"] = {}
    bounds = working["empty_reference"]["window_rect"]
    expected = hwnd = None
    for key in TAB_NAMES:
        emit("Capturing " + TAB_NAMES[key])
        reader = TabClickBackend(stop, points[key], working["transfer_setup"]["neutral"])
        try:
            reader._expected_cursor, reader._game_hwnd = expected, hwnd
            reader._check()
            if expected is not None and cursor_position() != expected:
                raise BackendError("The mouse moved between tab captures. Setup stopped")
            if game_rect() != bounds:
                raise BackendError("The game window changed. Tab setup stopped before clicking")
            reader.click_item(points[key])
            reader._move(tuple(working["transfer_setup"]["neutral"]))
            reader._wait(.4)
            expected, hwnd = reader._expected_cursor, reader._game_hwnd
        finally:
            reader.close()
        if cursor_position() != expected:
            raise BackendError("The mouse moved before tab capture. Setup stopped")
        working["refill_tabs"][key] = capture_tab_reference(working, key, points[key], stop)
    # All references remain unconfirmed until their previews have been reviewed.
    return working["refill_tabs"]


def scan_stock(state, stop, persist, emit=lambda text: None):
    from .inventory_refill import validate_refill
    validate_refill(state)
    adapter = LiveRefill(state, stop)
    emit("Checking the empty inventory staging cell")
    adapter.empty_inventory()
    for key in ("3", "4"):
        emit("Scanning " + TAB_NAMES[key])
        adapter.select(key)
        snapshot = adapter.scan(key)
        if snapshot.get("state") != "Scan finished":
            raise BackendError("Stock scan did not finish; no item was moved")
        state["snapshots"][key] = snapshot
        persist(state)
    state["setup_audit"] = dict(finished=now(), window_rect=game_rect(),
                                staging_empty=True, items_moved=0, currency_used=0)
    persist(state)
    emit("Setup checked. Both stash tabs scanned; no items moved or currency used.")
