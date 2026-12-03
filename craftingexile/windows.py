"""Windows input adapter for user-started crafting sessions.

Importing this module never sends input. Every operation checks both the game
process and foreground window; a failed or ambiguous read stops the operation.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import random
import re
import threading
import time

from .workflow_perf import perf_of


class BackendError(RuntimeError):
    """A read or input could not be safely completed."""


class CraftCancelled(BackendError):
    """The user interrupted the session."""


class ClipboardReadTimeout(BackendError):
    """Copy produced no fresh text; eligible for a bounded read-only retry."""


CURRENCY_NAMES = {
    "transmutation": ("Orb of Transmutation",),
    "alteration": ("Orb of Alteration",),
    "augmentation": ("Orb of Augmentation",),
    "regal": ("Regal Orb",),
    "scouring": ("Orb of Scouring",),
    "alchemy": ("Orb of Alchemy",),
    "chaos": ("Chaos Orb",),
    "exalted": ("Exalted Orb",),
    "annulment": ("Orb of Annulment",),
    "blessed": ("Blessed Orb",),
    "ichor": ("Lesser Eldritch Ichor", "Greater Eldritch Ichor", "Grand Eldritch Ichor", "Exceptional Eldritch Ichor"),
    "ember": ("Lesser Eldritch Ember", "Greater Eldritch Ember", "Grand Eldritch Ember", "Exceptional Eldritch Ember"),
}

VK = {"F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73,
      "F5": 0x74, "F6": 0x75, "F7": 0x76, "F8": 0x77,
      "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
      "ESC": 0x1B, "ESCAPE": 0x1B, "SPACE": 0x20,
      "CONTROL": 0x11, "CTRL": 0x11, "ALT": 0x12, "SHIFT": 0x10}
_api_instance = None
# "Randomize delays" varies each delay by at most this fraction either way.
RANDOM_DELAY_SPREAD = 0.07
# Routine per-action notice; the workflow keeps it out of its durable event log.
_KNOWN_STACK = re.compile(r": using the known stack count \(\d+\) at \(-?\d+, -?\d+\)\.$")


def routine_log(text):
    return bool(_KNOWN_STACK.search(str(text)))


class _API:
    """Load APIs lazily so pure/replay tests also run off Windows."""

    def __init__(self):
        if os.name != "nt":
            raise BackendError("Live crafting is available on Windows only.")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.kernel32
        signatures = {
            "GetCursorPos": ([ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
            "SetCursorPos": ([ctypes.c_int, ctypes.c_int], wintypes.BOOL),
            "GetForegroundWindow": ([], wintypes.HWND),
            "WindowFromPoint": ([wintypes.POINT], wintypes.HWND),
            "GetAncestor": ([wintypes.HWND, wintypes.UINT], wintypes.HWND),
            "GetWindowTextLengthW": ([wintypes.HWND], ctypes.c_int),
            "GetWindowTextW": ([wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            "GetWindowThreadProcessId": ([wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
            "GetAsyncKeyState": ([ctypes.c_int], ctypes.c_short),
            "OpenClipboard": ([wintypes.HWND], wintypes.BOOL),
            "CloseClipboard": ([], wintypes.BOOL),
            "EmptyClipboard": ([], wintypes.BOOL),
            "GetClipboardData": ([wintypes.UINT], wintypes.HANDLE),
            "GetClipboardSequenceNumber": ([], wintypes.DWORD),
            "IsClipboardFormatAvailable": ([wintypes.UINT], wintypes.BOOL),
            "SendInput": ([wintypes.UINT, ctypes.c_void_p, ctypes.c_int], wintypes.UINT),
        }
        for name, (args, result) in signatures.items():
            fn = getattr(u, name)
            fn.argtypes, fn.restype = args, result
        for name, args, result in [
            ("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
            ("CloseHandle", [wintypes.HANDLE], wintypes.BOOL),
            ("QueryFullProcessImageNameW", [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.BOOL),
            ("GlobalLock", [wintypes.HGLOBAL], ctypes.c_void_p),
            ("GlobalUnlock", [wintypes.HGLOBAL], wintypes.BOOL),
            ("GlobalSize", [wintypes.HGLOBAL], ctypes.c_size_t),
        ]:
            fn = getattr(k, name)
            fn.argtypes, fn.restype = args, result


def _api():
    global _api_instance
    if _api_instance is None:
        _api_instance = _API()
    return _api_instance


def _keycode(key):
    if isinstance(key, int):
        return key
    name = str(key).strip().upper()
    if name in VK:
        return VK[name]
    if len(name) == 1 and name.isascii() and name.isalnum():
        return ord(name)
    raise ValueError(f"Unsupported hotkey: {key}")


def key_pressed(key: str) -> bool:
    if os.name != "nt":
        return False
    return bool(_api().user32.GetAsyncKeyState(_keycode(key)) & 0x8000)


def cursor_position() -> tuple[int, int]:
    pt = wintypes.POINT()
    if not _api().user32.GetCursorPos(ctypes.byref(pt)):
        raise BackendError("Windows could not read the mouse position.")
    return pt.x, pt.y


def window_under_point(position) -> int:
    x, y = _point(position)
    u = _api().user32
    hwnd = u.WindowFromPoint(wintypes.POINT(x, y))
    return int(u.GetAncestor(hwnd, 2) or hwnd or 0)


def _window_title(hwnd):
    u = _api().user32
    buf = ctypes.create_unicode_buffer(u.GetWindowTextLengthW(hwnd) + 1)
    u.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def _process_name(hwnd):
    a = _api()
    pid = wintypes.DWORD()
    a.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = a.kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        if not a.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return Path(buf.value).name
    finally:
        a.kernel32.CloseHandle(handle)


def foreground_window() -> int:
    """The foreground window handle, or 0 while Windows reports none.

    GetForegroundWindow returns NULL for a moment during focus handoffs (for
    example while Awakened PoE Trade reapplies its settings). ctypes turns that
    into None, which must never reach int().
    """
    return int(_api().user32.GetForegroundWindow() or 0)


def foreground_is_game(title="Path of Exile") -> bool:
    if os.name != "nt":
        return False
    hwnd = _api().user32.GetForegroundWindow()
    if not hwnd or not title.strip() or title.casefold() not in _window_title(hwnd).casefold():
        return False
    return bool(re.fullmatch(r"PathOfExile(?:_x64)?(?:Steam|EGS)?\.exe", _process_name(hwnd), re.IGNORECASE))


def _point(position):
    if not isinstance(position, (tuple, list)) or len(position) != 2:
        raise BackendError("A screen position needs two coordinates.")
    try:
        return int(position[0]), int(position[1])
    except (ValueError, TypeError, OverflowError) as exc:
        raise BackendError("A screen position contains an invalid coordinate.") from exc


# ULONG_PTR must be pointer-sized, unlike DWORD on 64-bit Windows.
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [("type", wintypes.DWORD), ("union", INPUTUNION)]


class WindowsBackend:
    is_live = True

    def __init__(self, settings, currencies, item_position, stop_event=None, log_callback=None):
        self.settings = dict(settings)
        self.currencies = currencies
        self.item_position = _point(item_position)
        self.stop_event = stop_event or threading.Event()
        self.log = log_callback or (lambda message: None)
        self._held_keys = set()
        self._held_mouse = set()
        self._selection = None
        self._pending = None
        self._currency_alt_active = False
        self.cleanup_warning = None
        self._game_hwnd = None
        self._remaining = {}
        # Stack counts read this run, keyed by (currency, stack position) and
        # decremented only by confirmed outcomes. Reselecting a known stack
        # skips the stack copy. Any uncertain use drops that stack's entry.
        self._stack_counts = {}
        self._expected_cursor = None
        self._aimed = None
        self._validate_click_randomization()

    def _validate_click_randomization(self):
        enabled = self.settings.get("random_click_position", False)
        radius = self.settings.get("click_radius", 3)
        if not isinstance(enabled, bool):
            raise BackendError("Random click position must be enabled or disabled with a boolean value.")
        if isinstance(radius, bool) or not isinstance(radius, int) or not 1 <= radius <= 8:
            raise BackendError("Click radius must be a whole number from 1 to 8 pixels.")
        return enabled, radius

    def _click_point(self, nominal):
        center = _point(nominal)
        enabled, radius = self._validate_click_randomization()
        if not enabled:
            return center
        # Every offset starts from the calibrated center, never from the
        # previous randomized point. Stored stack/item coordinates stay exact.
        return center[0] + random.randint(-radius, radius), center[1] + random.randint(-radius, radius)

    def _on_target(self, point, nominal):
        """Whether ``point`` is the center or an allowed click offset of ``nominal``."""
        if point is None:
            return False
        enabled, radius = self._validate_click_randomization()
        point, nominal = _point(point), _point(nominal)
        if not enabled:
            return point == nominal
        return max(abs(point[0] - nominal[0]), abs(point[1] - nominal[1])) <= radius

    def _aim(self, nominal):
        """Move once, straight to a fresh click point for ``nominal``.

        Formerly a click moved to the center and then again to its offset.
        A re-randomization on the same target stays inside the item or stack
        (at most 8 pixels), so its hover cannot change and a short settle is
        enough; moving onto a different target keeps the full move delay.
        """
        nominal = _point(nominal)
        actual = self._click_point(nominal)
        same_target = self._on_target(self._expected_cursor, nominal)
        self._move(actual, settle=self.JITTER_SETTLE if same_target else None)
        self._aimed = (nominal, actual)
        return actual

    def _hover(self, nominal):
        """Hover ``nominal`` for a read. A click point already on it is kept."""
        current = self._expected_cursor
        if current is not None and current != _point(nominal) and self._on_target(current, nominal):
            self._check(current)
            self._check_cursor(current)
            return current
        self._move(nominal)
        return _point(nominal)

    @staticmethod
    def _currency_label(key):
        if key == "ichor":
            return "Eldritch Ichor"
        if key == "ember":
            return "Eldritch Ember"
        return CURRENCY_NAMES.get(key, (key,))[0]

    def _check(self, position=None):
        stop_key = self.settings.get("stop_hotkey", self.settings.get("stop_key", "F1"))
        if self.stop_event.is_set() or key_pressed(stop_key) or key_pressed("ESCAPE"):
            self.stop_event.set()
            raise CraftCancelled("Stopped by user.")
        title = self.settings.get("target_title", "Path of Exile")
        if not foreground_is_game(title):
            raise BackendError("Path of Exile must stay in the foreground. Crafting stopped.")
        hwnd = foreground_window()
        if self._game_hwnd is None:
            self._game_hwnd = hwnd
        elif hwnd != self._game_hwnd:
            raise BackendError("The game window changed. Crafting stopped.")
        if position is not None and window_under_point(position) != hwnd:
            raise BackendError("The configured position is outside the visible game window or covered by another window.")

    def _wait(self, seconds, check_foreground=True):
        delay = max(0, float(seconds))
        deadline = time.monotonic() + delay
        while True:
            if check_foreground:
                self._check()
            elif self.stop_event.is_set():
                raise CraftCancelled("Stopped by user.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self.stop_event.wait(min(0.025, remaining)):
                raise CraftCancelled("Stopped by user.")

    def _vary(self, seconds):
        delay = max(0.0, float(seconds))
        if self.settings.get("random_delay"):
            delay *= random.uniform(1 - RANDOM_DELAY_SPREAD, 1 + RANDOM_DELAY_SPREAD)
        return delay

    def _delay(self, name, default):
        return self._vary(self.settings.get(name, default))

    def _move(self, position, settle=None):
        pos = _point(position)
        self._check(pos)
        if self._expected_cursor is not None and cursor_position() != self._expected_cursor:
            raise BackendError("The mouse moved between crafting operations. Crafting stopped before moving it again.")
        # Repeated Shift-held currency and clipboard reads often share the
        # same point. No movement means no post-move settling delay is needed.
        if self._expected_cursor == pos:
            return
        if not _api().user32.SetCursorPos(*pos):
            raise BackendError("Windows refused the mouse movement.")
        self._expected_cursor = pos
        self._wait(self._delay("move_delay", 0.05) if settle is None else self._vary(settle))
        self._check(pos)
        self._check_cursor(pos)

    def _check_cursor(self, position):
        if cursor_position() != _point(position):
            raise BackendError("The mouse moved away from the configured position. Crafting stopped.")

    def _check_modifiers(self, allowed_owned=()):
        allowed = set(allowed_owned)
        for name, code in (("CTRL", 0x11), ("ALT", 0x12), ("SHIFT", 0x10)):
            pressed = key_pressed(name)
            if code in self._held_keys:
                if code not in allowed:
                    raise BackendError(f"Unexpected owned {name} modifier at this input boundary.")
                if not pressed:
                    raise BackendError(f"The held {name} modifier was released unexpectedly. Crafting stopped.")
            elif pressed:
                raise BackendError(f"Release {name} before crafting. No further input was sent.")

    def _owned_shift(self):
        return {0x10} if self._selection and self._selection["active"] and 0x10 in self._held_keys else set()

    def _release_keys(self, keys):
        errors = []
        for key in keys:
            if key in self._held_keys:
                try:
                    self._key(key, False)
                except BackendError as exc:
                    errors.append(str(exc))
        if errors:
            raise BackendError("Could not release injected keys: " + "; ".join(errors))

    def _send(self, entry):
        if _api().user32.SendInput(1, ctypes.byref(entry), ctypes.sizeof(INPUT)) != 1:
            raise BackendError("Windows refused input. Run the game and CraftingExile at the same privilege level.")

    def _key(self, code, down):
        entry = INPUT(type=1)
        entry.ki = KEYBDINPUT(code, 0, 0 if down else 2, 0, 0)
        self._send(entry)
        (self._held_keys.add if down else self._held_keys.discard)(code)

    def _mouse(self, button, down):
        entry = INPUT(type=0)
        flags = {("left", True): 2, ("left", False): 4, ("right", True): 8, ("right", False): 16}
        entry.mi = MOUSEINPUT(0, 0, 0, flags[(button, down)], 0, 0)
        self._send(entry)
        (self._held_mouse.add if down else self._held_mouse.discard)(button)

    def _click(self, button, position, after=None):
        nominal = _point(position)
        aimed = self._aimed
        self._aimed = None
        if aimed and aimed[0] == nominal and aimed[1] == self._expected_cursor:
            actual = aimed[1]  # Already at this click's verified random point.
        else:
            self._check(nominal)
            self._check_cursor(nominal)
            actual = self._click_point(nominal)
            if actual != nominal:
                self._move(actual)
        self._check(actual)
        self._check_cursor(actual)
        allowed = self._owned_shift() if button == "left" else set()
        if button == "left" and self._currency_alt_active:
            allowed.add(0x12)
        self._check_modifiers(allowed)
        self._mouse(button, True)
        if button == "right" and self._selection is not None:
            self._selection["active"] = True
        if button == "left" and self._pending is not None:
            self._pending["input_sent"] = True
            if not self.settings.get("hold_shift", True) and self._selection:
                self._selection["active"] = False
        try:
            self._wait(0.025)
        finally:
            self._mouse(button, False)
        self._wait(self._delay("click_delay", 0.08) if after is None else self._vary(after))

    def _clipboard_open(self):
        deadline = time.monotonic() + 0.75
        while not _api().user32.OpenClipboard(None):
            if time.monotonic() >= deadline:
                raise BackendError("The clipboard is busy. Close clipboard tools and try again.")
            self._wait(0.025)

    def _clipboard_clear(self):
        self._clipboard_open()
        try:
            if not _api().user32.EmptyClipboard():
                raise BackendError("Could not clear the clipboard before reading.")
        finally:
            _api().user32.CloseClipboard()

    def _clipboard_text(self):
        a = _api()
        self._clipboard_open()
        try:
            if not a.user32.IsClipboardFormatAvailable(13):
                return ""
            handle = a.user32.GetClipboardData(13)
            if not handle:
                return ""
            pointer = a.kernel32.GlobalLock(handle)
            if not pointer:
                raise BackendError("Windows could not lock clipboard text.")
            try:
                size = a.kernel32.GlobalSize(handle)
                if size > 2 * 1024 * 1024:
                    raise BackendError("Clipboard content is too large to be an item.")
                return ctypes.wstring_at(pointer, size // 2).split("\0", 1)[0]
            finally:
                a.kernel32.GlobalUnlock(handle)
        finally:
            a.user32.CloseClipboard()

    COPY_POLL = 0.01
    JITTER_SETTLE = 0.03  # Re-randomizing on the same item or stack; see _aim.
    PICKUP_SETTLE = 0.12  # Extra wait after picking up a currency, before the item click.
    # Wait after the currency click on the item, before the item read. 1.0.29
    # tried 0.04 s: 27% of first reads returned the old text (2 in 1,592 at
    # 0.08 s), and the rereads cost more than the saving. Keep 0.08 s.
    APPLY_SETTLE = 0.08
    # Ctrl+C is ignored while the game waits for a currency result. Resend
    # quickly (read-only) so the text arrives as soon as the game is ready.
    QUICK_RESENDS = (0.06, 0.12, 0.18, 0.24, 0.32, 0.42, 0.55)

    def _copy(self, position, advanced):
        """Copy the hovered item, watching the clipboard for the whole budget.

        After a currency use the game often answers Ctrl+C later than the first
        resend point. A late answer is accepted as soon as it lands: the
        clipboard is cleared once per copy, never between chords, and polling
        never pauses for fixed recovery waits. While nothing has arrived, the
        read-only chord is resent on the short QUICK_RESENDS schedule: the game
        ignores Ctrl+C until a pending currency result arrives, then answers at
        once. The text is used as soon as the clipboard sequence changes; the
        timeout keeps its former length (``clipboard_delay`` plus the budget).
        A randomized click point already on the item is read where it is.
        """
        budget = max(0.0, float(self.settings.get("clipboard_timeout", 1.5)))
        perf = perf_of(self)
        begun = perf.now()
        position = self._hover(position)
        self._clipboard_clear()
        baseline = _api().user32.GetClipboardSequenceNumber()
        self._send_copy_chord(position, advanced, recovery=False)
        chord_at = perf.now()
        arrival = []
        budget += self._delay("clipboard_delay", 0.12)
        resend_at = tuple(t for t in self.QUICK_RESENDS if t < budget)
        started = time.monotonic()
        seen = baseline
        resends = 0
        while True:
            self._check(position)
            current = _api().user32.GetClipboardSequenceNumber()
            if current != seen:
                if not arrival:
                    arrival.append(perf.now())
                seen = current
                text = self._clipboard_text()
                if text.strip():
                    self._record_copy(perf, begun, chord_at, arrival, resends, True)
                    return text
            elapsed = time.monotonic() - started
            # Every scheduled resend falls inside the budget (filtered above).
            if resends < len(resend_at) and elapsed >= resend_at[resends]:
                resends += 1
                if resends == 4:  # Normal while a currency result is pending; note only slow reads.
                    self.log(f"Copy not received after {resend_at[3]:.2f} s; still retrying without applying currency.")
                self._send_copy_chord(position, advanced, recovery=True)
                continue
            if elapsed >= budget:
                self._record_copy(perf, begun, chord_at, arrival, resends, False)
                raise ClipboardReadTimeout("No fresh item text arrived after a copy attempt. Check the item position, game language, and copy-item hotkey.")
            self._wait(self.COPY_POLL)

    def _record_copy(self, perf, begun, chord_at, arrival, resends, received):
        if not perf.enabled:
            return
        try:
            scope = getattr(self, "perf_scope", "read")
            end = perf.now()
            perf.add(f"{scope}.copy.total", end - begun)
            if resends:
                perf.count(f"{scope}.copy.resends", resends)
            if received:
                if arrival:
                    # First clipboard change after the first chord, and how long
                    # the text then waited (fixed wait and polling) before use.
                    perf.add(f"{scope}.copy.arrival", arrival[0] - chord_at)
                    perf.add(f"{scope}.copy.idle_after_arrival", end - arrival[0])
            else:
                perf.count(f"{scope}.copy.timeouts")
                perf.add(f"{scope}.copy.timeout_wait", end - begun)
        except Exception:
            pass

    def _send_copy_chord(self, position, advanced, recovery=False):
        self._check(position)
        self._check_cursor(position)
        # Preserve only the Shift we own for the selected currency. Ctrl and
        # Alt are temporary copy keys and must never leak into a later click.
        self._check_modifiers(self._owned_shift())
        keys = [0x11, 0x12, ord("C")] if advanced else [0x11, ord("C")]
        acquired = []
        try:
            for key in keys:
                self._check(position)
                self._check_cursor(position)
                if recovery and key == ord("C"):
                    # Give the game a frame to observe Ctrl before C on retries.
                    self._wait(0.025)
                self._key(key, True)
                acquired.append(key)
            self._wait(0.06 if recovery else 0.03)
        finally:
            self._release_keys(reversed(acquired))

    def read_item(self, position=None):
        target = _point(position if position is not None else self.item_position)
        if self._selection and target != self._selection["target"]:
            self.cancel_selection()
        self.item_position = target
        text = self._copy(self.item_position, advanced=self.settings.get("advanced_copy", False))
        if not re.search(r"^Rarity:\s*(Normal|Magic|Rare|Unique)\s*$", text, re.MULTILINE):
            raise BackendError("The target did not copy as a craftable English item. No currency was applied.")
        return text

    @staticmethod
    def _stack_count(text, key):
        aliases = CURRENCY_NAMES.get(key)
        if aliases is None:
            raise BackendError(f"Unsupported currency: {key}")
        names = {line.strip().casefold() for line in text.splitlines()}
        if not any(name.casefold() in names for name in aliases):
            raise BackendError(f"The configured {key} position does not contain that currency.")
        match = re.search(r"^Stack Size:[ \t]*(.+?)[ \t]*/[ \t]*(.+?)[ \t]*\r?$", text, re.MULTILINE)
        if not match:
            raise BackendError(f"Could not read the {key} stack size.")
        numbers = []
        for field in match.groups():
            field = field.strip()
            # PoE uses the Windows locale's thousands separator, including in
            # English item text. Require complete, consistent three-digit groups.
            if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?P<sep>[,. \u00a0\u202f])[0-9]{3}(?:(?P=sep)[0-9]{3})*", field):
                raise BackendError(f"Could not read the {key} stack size.")
            numbers.append(int(re.sub(r"[,. \u00a0\u202f]", "", field)))
        if numbers[1] <= 0:
            raise BackendError(f"Could not read the {key} stack size.")
        # Currency stash tabs can hold more than the item's ordinary stack maximum.
        return numbers[0]

    def apply_currency(self, key, position=None):
        target = _point(position if position is not None else self.item_position)
        perf = perf_of(self)
        started = perf.now()
        scope = getattr(self, "perf_scope", "read")
        self._check(target)
        if self.cleanup_warning:
            raise BackendError(self.cleanup_warning)
        if self._pending is not None:
            raise BackendError("The previous currency click has not been verified. No further currency applied.")
        if self._selection and (self._selection["key"] != key or self._selection["target"] != target):
            self.cancel_selection()
        if self._selection and self._selection["active"] and self._selection["remaining"] > 0:
            try:
                result = self._apply_selected(target)
            except Exception:
                self.release_all()
                raise
            perf.since(f"{scope}.currency.retained", started)
            return result
        entry = self.currencies.get(key, {})
        positions = entry.get("positions", []) if isinstance(entry, dict) else []
        positions = [p for p in positions if isinstance(p, (tuple, list)) and len(p) == 2]
        if not positions:
            raise BackendError(f"Set a position for {key} in Currency setup first.")
        last_error = "No readable stack"
        display = self._currency_label(key)
        for attempt in range(self.STACK_READ_ROUNDS):
            result = self._select_and_apply(key, target, positions, display, perf, started, scope)
            if result is not self._UNREADABLE:
                if isinstance(result, BackendError):
                    raise result
                return result
            if attempt + 1 < self.STACK_READ_ROUNDS:
                # A stack copy can be ignored while the game is still busy.
                # Reading is safe to repeat; nothing was clicked.
                self.log(f"{display}: no stack could be read; checking again ({attempt + 1}/{self.STACK_READ_ROUNDS - 1}).")
                perf.count(f"{scope}.fallback.stack_rereads")
                self._wait(0.4)
        raise BackendError(f"No usable {key} stack remains. {self._last_stack_error}")

    _UNREADABLE = object()
    STACK_READ_ROUNDS = 3

    def _select_and_apply(self, key, target, positions, display, perf, started, scope):
        """One pass over the stacks. Returns the apply result, an error to
        raise (every stack known empty), or _UNREADABLE when a read failed."""
        last_error = "No readable stack"
        unreadable = False
        for index, pos in enumerate(positions):
            self._check()
            stack = (key, _point(pos))
            known = self._stack_counts.get(stack)
            if known is not None:
                if known <= 0:
                    continue
                count = known
                self.log(f"{display}: using the known stack count ({count}) at {tuple(pos)}.")
            else:
                if index:
                    self.log(f"{display}: checking alternate stack {index + 1}/{len(positions)} at {tuple(pos)}.")
                self.log(f"Checking {display} stack size at {tuple(pos)}.")
                try:
                    count = self._stack_count(self._copy(pos, advanced=False), key)
                    self.log(f"Stack size of {display}: {count}.")
                    self._stack_counts[stack] = count
                    if count <= 0:
                        self.log(f"{display}: stack at {tuple(pos)} is empty.")
                        continue
                except CraftCancelled:
                    raise
                except BackendError as exc:
                    # A focus/position failure must never become an alternate-stack click.
                    self._check(target)
                    last_error = str(exc)
                    unreadable = True
                    self.log(f"Could not read {display} stack at {tuple(pos)}: {exc}")
                    continue
            try:
                self._aim(pos)  # One move, straight to this click's point.
                self._selection = {"key": key, "position": _point(pos), "target": target,
                                   "remaining": count, "active": False}
                self._click("right", pos)
                self._selection["active"] = True
                if self.settings.get("hold_shift", True):
                    self._check_modifiers()
                    self._key(0x10, True)
                # The game confirms a currency pickup before it accepts the
                # item click. 1.0.22 shortened this gap and one Augmentation
                # click was ignored; keep the gap 1.0.21 used without misses.
                self._wait(self._vary(self.PICKUP_SETTLE))
                result = self._apply_selected(target)
            except Exception:
                self.release_all()
                raise
            # Includes any cancellation of the previous currency and stack reads.
            perf.since(f"{scope}.currency.{'reselect_read_stack' if known is None else 'reselect'}", started)
            return result
        self._last_stack_error = last_error
        return self._UNREADABLE if unreadable else BackendError(f"No usable {key} stack remains. {last_error}")

    def _apply_selected(self, target):
        selection = self._selection
        if not selection or not selection["active"] or selection["remaining"] < 1:
            raise BackendError("No verified currency selection is available.")
        if self.settings.get("hold_shift", True) and 0x10 not in self._held_keys:
            raise BackendError("The repeated-currency selection no longer owns Shift.")
        self._aim(target)
        self._check_modifiers(self._owned_shift())
        use_alt = self.settings.get("hold_alt_currency", False) and selection["key"] in {"scouring", "augmentation", "exalted"}
        self._pending = {"key": selection["key"], "target": target, "input_sent": False}
        try:
            if use_alt:
                self._key(0x12, True)
                self._currency_alt_active = True
            self._click("left", target, after=self.APPLY_SETTLE)
            # Also set after the call for backend substitutes used by tests.
            self._pending["input_sent"] = True
            if not self.settings.get("hold_shift", True):
                selection["active"] = False
            self.item_position = target
        finally:
            self._currency_alt_active = False
            self._release_keys([0x12])

    def confirm_action(self, key, position=None):
        """Commit the local stack estimate only after runner outcome checks."""
        target = _point(position if position is not None else self.item_position)
        if not self._pending or not self._pending["input_sent"] or self._pending["key"] != key or self._pending["target"] != target:
            raise BackendError("Currency confirmation does not match the pending input.")
        self._selection["remaining"] -= 1
        self._remaining[key] = self._selection["remaining"]
        self._stack_counts[(key, self._selection["position"])] = self._selection["remaining"]
        self._pending = None
        if self._selection["remaining"] <= 0 or not self._selection["active"]:
            # The known last stack use (or unshifted use) already clears the
            # game selection. Escape here could instead open the game menu.
            if self._selection["remaining"] <= 0:
                self.log(f"{self._currency_label(key)}: selected stack exhausted.")
            self._selection = None
            self._release_keys([0x10])

    def verify_unchanged_consumption(self, key, position=None):
        """Prove an identical reroll using the originally selected stack.

        Never click currency here. A disappeared final stack cannot be verified
        from empty clipboard text, so that case remains an explicit stop.
        Confirmation is still deferred to the runner's final item validation.
        """
        target = _point(position if position is not None else self.item_position)
        self._check(target)
        selection, pending = self._selection, self._pending
        if key not in {"alteration", "chaos", "blessed", "ichor", "ember"}:
            return False
        if (not selection or not pending or not pending["input_sent"]
                or pending["key"] != key or pending["target"] != target
                or selection["remaining"] <= 1):
            return False
        # Cancel while the cursor is known to have currency left. Keep a local
        # copy of the uncommitted transaction; cancel_selection clears ownership.
        self.cancel_selection()
        if self.cleanup_warning:
            raise BackendError(self.cleanup_warning)
        self.log(f"Item text repeated; checking the {self._currency_label(key)} stack before continuing.")
        self._stack_counts.pop((key, selection["position"]), None)
        remaining = self._stack_count(self._copy(selection["position"], advanced=False), key)
        if remaining != selection["remaining"] - 1:
            self.log(f"Currency use not confirmed: stack was {selection['remaining']}, now {remaining}.")
            return False
        selection["active"] = False
        self._selection, self._pending = selection, pending
        self.log(f"Confirmed one {self._currency_label(key)} consumed ({selection['remaining']} -> {remaining}); reading the item again.")
        return True

    def classify_unchanged(self, key, position=None):
        """After unchanged item text, read the selected stack to learn whether
        the currency was used. Never clicks currency.

        Returns "consumed" (stack down by exactly one; the selection is kept
        unconfirmed for the runner, as verify_unchanged_consumption does),
        "not_consumed" (stack unchanged; the click had no effect, the pending
        use is cleared and the fresh count kept), or "unknown" (the last orb of
        a stack, or any other count). Only "not_consumed" may lead to a retry,
        and the runner also requires a fresh unchanged item read first.
        """
        target = _point(position if position is not None else self.item_position)
        self._check(target)
        selection, pending = self._selection, self._pending
        if (not selection or not pending or not pending["input_sent"]
                or pending["key"] != key or pending["target"] != target
                or selection["remaining"] <= 1):
            return "unknown"
        self.cancel_selection()
        if self.cleanup_warning:
            raise BackendError(self.cleanup_warning)
        display = self._currency_label(key)
        self.log(f"Item text unchanged; checking the {display} stack before continuing.")
        stack = (key, selection["position"])
        self._stack_counts.pop(stack, None)
        remaining = self._stack_count(self._copy(selection["position"], advanced=False), key)
        if remaining == selection["remaining"] - 1:
            selection["active"] = False
            self._selection, self._pending = selection, pending
            self.log(f"Confirmed one {display} consumed ({selection['remaining']} -> {remaining}); reading the item again.")
            return "consumed"
        if remaining == selection["remaining"]:
            self._stack_counts[stack] = remaining
            self._selection, self._pending = None, None
            self.log(f"{display} was not used (stack still {remaining}); the click had no effect.")
            return "not_consumed"
        self.log(f"Currency use not confirmed: stack was {selection['remaining']}, now {remaining}.")
        return "unknown"

    def finish_item(self):
        self.cancel_selection()
        if self.cleanup_warning:
            raise BackendError(self.cleanup_warning)

    def cancel_selection(self):
        """Cancel only a retained, nonempty selection in the same game HWND."""
        selection = self._selection
        pending = self._pending
        failure = None
        if selection and pending and pending.get("input_sent"):
            # The last click on this stack was never confirmed; read it fresh next time.
            self._stack_counts.pop((selection["key"], selection["position"]), None)
        try:
            self._release_keys([0x12, 0x11])
            if selection and selection["active"]:
                uncertain_last = pending and pending["input_sent"] and selection["remaining"] <= 1
                same_window = (foreground_is_game(self.settings.get("target_title", "Path of Exile"))
                               and int(_api().user32.GetForegroundWindow() or 0) == self._game_hwnd)
                if uncertain_last:
                    self.cleanup_warning = "The last-stack click could not be confirmed. Inputs were released; check the game's currency cursor before restarting."
                elif same_window:
                    # A user-held Escape already requests cancellation. Never
                    # claim or release that physical key. Retain owned Shift
                    # until cancellation to avoid sending Escape after Shift-up
                    # may already have dismissed the currency cursor.
                    self._check_modifiers(self._owned_shift())
                    if not key_pressed("ESCAPE"):
                        self._key(0x1B, True)
                        self._release_keys([0x1B])
                else:
                    self.cleanup_warning = "Focus left the original game window. Inputs were released; check the game's currency cursor before restarting."
        except BackendError as exc:
            failure = exc
        finally:
            try:
                self._release_keys([0x10])
            except BackendError as exc:
                failure = exc
            self._selection = None
            self._pending = None
        if failure:
            self.cleanup_warning = "Input cleanup could not be confirmed: " + str(failure)
        if self.cleanup_warning:
            self.log(self.cleanup_warning)
        if failure:
            raise BackendError(self.cleanup_warning) from failure

    def release_all(self):
        errors = []
        for button in tuple(self._held_mouse):
            try:
                self._mouse(button, False)
            except BackendError as exc:
                errors.append(str(exc))
        for key in tuple(self._held_keys - {0x10}):
            try:
                self._key(key, False)
            except BackendError as exc:
                errors.append(str(exc))
        try:
            self.cancel_selection()
        except BackendError as exc:
            errors.append(str(exc))
        if errors:
            self.cleanup_warning = "Input cleanup needs attention: " + "; ".join(errors)
            self.log(self.cleanup_warning)

