"""Bounded, cancellable crafting orchestration shared by live and replay runs."""
from __future__ import annotations

from collections import Counter
import math
import re
import threading
import time

from .windows import BackendError, CraftCancelled, key_pressed
from .craftlog import currency_label, matching_snapshot, roll_log_lines
from .workflow_perf import perf_of

# After an unchanged read, keep re-reading (never spending) for this long
# before the stack-consumption check, pausing briefly between reads.
UNCHANGED_WINDOW = 0.9
UNCHANGED_PAUSE = 0.05
UNCHANGED_MAX_REREADS = 20
# A currency the stack proves unused is tried again at most this many times in a row.
NOT_APPLIED_RETRIES = 3
# Currencies that can reroll to identical text; others always change the item.
IDENTICAL_POSSIBLE = {"alteration", "chaos", "blessed", "ichor", "ember"}
# A used currency that must change the item gets this long for a late update.
LATE_UPDATE_WINDOW = 3.0


class CraftYield(Exception):
    """Cooperative handoff after the current item/transition was verified."""


def _nonnegative_int(value, label, default=0):
    if value is None or value == "":
        return default
    try:
        number = float(value)
        if not math.isfinite(number) or number < 0 or number != int(number):
            raise ValueError
        return int(number)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{label} must be a non-negative whole number.") from exc


def run_craft(backend, recipe, positions, settings, stop_event=None, on_event=None, decision_hook=None):
    """Run one recipe over positions, stopping on errors or exhausted limits.

    ``positions`` is an ordered list of desktop coordinate pairs. Empty lists
    use ``backend.item_position``. Events are ordinary dictionaries. ``item``
    events contain the parsed Item object and raw ``text``; ``count`` events
    carry ``counts`` and ``total``. Exactly one final ``done`` event is emitted.
    A failure never retries a currency action. Unchanged outcomes are re-read
    without spending. Identical rerolls require verified stack consumption and
    a further item read before any next decision.
    ``decision_hook`` optionally replaces the decision after identity/transition
    validation. The development inventory cycle uses it for exact product goals;
    ordinary crafting leaves the hook unset.
    """
    from .core import parse_item, decide, validate_recipe

    stop_event = stop_event or getattr(backend, "stop_event", None) or threading.Event()
    emit = on_event or (lambda event: None)
    counts = Counter()
    completed = 0
    targets = []
    started = time.monotonic()
    status, message = "error", "Run did not start."
    used = 0
    perf = perf_of(backend)
    last_action = None

    def log(text, detail=False):
        # ``detail`` marks routine per-roll lines; consumers may keep them
        # separately from durable status messages. The text is unchanged.
        emit({"type": "log", "message": text, **({"detail": True} if detail else {})})

    def check_stop():
        if stop_event.is_set():
            raise CraftCancelled("Stopped by user.")
        if getattr(backend, "is_live", False):
            stop_key = settings.get("stop_hotkey", settings.get("stop_key", "F1"))
            if key_pressed(stop_key) or key_pressed("ESCAPE"):
                stop_event.set()
                raise CraftCancelled("Stopped by user.")

    def paused_wait(seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            check_stop()
            if stop_event.wait(min(0.05, max(0, deadline - time.monotonic()))):
                raise CraftCancelled("Stopped by user.")

    try:
        errors = validate_recipe(recipe)
        if errors:
            raise BackendError("Recipe needs attention: " + "; ".join(errors))
        targets = list(positions or [backend.item_position])
        if not targets:
            raise BackendError("Set an item position or chain area first.")
        for pos in targets:
            if not isinstance(pos, (tuple, list)) or len(pos) != 2:
                raise BackendError("Every chain position must have an X and Y coordinate.")
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in pos):
                raise BackendError("Chain coordinates must be finite numbers.")
        action_limit = _nonnegative_int(settings.get("max_actions", 1000), "Maximum actions")
        currency_limit = _nonnegative_int(settings.get("currency_limit", 1000), "Currency limit")
        # Normal crafting retains its action cap; workflow explicitly opts into unlimited totals.
        if action_limit <= 0 and not settings.get('allow_unlimited_actions',False):
            raise BackendError("Maximum actions must be at least 1.")
        limits = {}
        for key, entry in getattr(backend, "currencies", {}).items():
            if isinstance(entry, dict):
                limits[key] = _nonnegative_int(entry.get("limit", 0), f"{key} limit")
        delay = float(settings.get("start_delay", 3)) if getattr(backend, "is_live", False) else 0
        if not math.isfinite(delay) or delay < 0 or delay > 60:
            raise BackendError("Start delay must be between 0 and 60 seconds.")
        check_stop()
        if delay:
            stop_key = settings.get("stop_hotkey", settings.get("stop_key", "F1"))
            log(f"Starting in {delay:g} seconds. Focus Path of Exile; {stop_key} or Escape stops crafting.")
            paused_wait(delay)
        for index, position in enumerate(targets):
            check_stop()
            emit({"type": "progress", "index": index + 1, "total": len(targets), "position": tuple(position), "completed": completed})
            log(f"Start crafting for item at position: {tuple(position)} (item {index + 1}/{len(targets)})")
            raw = backend.read_item(position)
            initial_item = None
            known_base = None
            previous_item = None
            pending_action = None
            context = {"last_action": None, "actions": 0, "counts": counts}
            not_applied = 0
            while True:
                check_stop()
                item = parse_item(raw)
                if initial_item is None:
                    initial_item = item
                else:
                    _validate_identity(initial_item, item, known_base)
                if previous_item is not None:
                    _validate_transition(previous_item, item, pending_action)
                    if hasattr(backend, "confirm_action"):
                        backend.confirm_action(pending_action, position)
                    previous_item, pending_action = None, None
                known_base = known_base or _stable_base(item)
                decision = decide(item, recipe, context)
                if decision_hook is not None:
                    decision = decision_hook(item, raw, decision)
                action = decision.action
                snapshot = matching_snapshot(item, recipe)
                emit({"type": "item", "item": item, "text": raw, "index": index + 1,
                      "evaluation": snapshot, "decision": {"action": action, "reason": decision.reason}})
                for line in roll_log_lines(item, snapshot):
                    log(line, detail=True)
                if decision.reason.startswith("Exalt skipped:"):
                    log(decision.reason, detail=True)
                if action == "success":
                    if hasattr(backend, "finish_item"):
                        backend.finish_item()
                    completed += 1
                    log("Found good item")
                    log(f"Item {index + 1} matched the recipe.")
                    emit({"type": "progress", "index": index + 1, "total": len(targets),
                          "position": tuple(position), "completed": completed})
                    break
                if action == "stop":
                    raise CraftCancelled(decision.reason)
                if action == 'yield':
                    check_stop()
                    raise CraftYield(decision.reason)
                if not isinstance(action, str) or not action:
                    raise BackendError("The recipe produced an invalid currency action.")
                _expected_rarities(action, item)
                check_stop()
                if action_limit and used >= action_limit:
                    raise CraftCancelled(f"Maximum action limit reached ({action_limit}).")
                if currency_limit and used >= currency_limit:
                    raise CraftCancelled(f"Currency limit reached ({currency_limit}).")
                if limits.get(action, 0) and counts[action] >= limits[action]:
                    raise CraftCancelled(f"{action} limit reached ({limits[action]}).")
                previous = _fingerprint(raw)
                log(f"Using {currency_label(action)}", detail=True)
                action_started = perf.now()
                if last_action is not None:
                    # Wall time between consecutive currency actions, including
                    # decisions, logging and both journal saves.
                    perf.add("craft.action.cycle", action_started - last_action)
                last_action = action_started
                backend.apply_currency(action, position)
                applied = perf.now()
                perf.add("craft.action.apply", applied - action_started)
                previous_item, pending_action = item, action
                counts[action] += 1
                used += 1
                context_before = {"last_action": context["last_action"], "actions": context["actions"]}
                context.update(last_action=action, actions=context["actions"] + 1)
                emit({"type": "count", "currency": action, "counts": dict(counts), "total": used})
                check_stop()
                raw = backend.read_item(position)
                perf.since("craft.action.first_read", applied)
                if _fingerprint(raw) == previous:
                    perf.count("craft.unchanged.first_read")
                    # Re-read only; never spend another currency to resolve
                    # uncertainty. Live reads repeat quickly for about the same
                    # window the former two 0.15 s pauses gave the game.
                    live = getattr(backend, "is_live", False)
                    deadline = time.monotonic() + UNCHANGED_WINDOW
                    rereads, changed = 0, False
                    while True:
                        paused_wait(UNCHANGED_PAUSE if live else 0)
                        check_stop()
                        perf.count("craft.unchanged.rereads")
                        raw = backend.read_item(position)
                        rereads += 1
                        if _fingerprint(raw) != previous:
                            changed = True
                            break
                        if rereads >= UNCHANGED_MAX_REREADS or (time.monotonic() >= deadline if live else rereads >= 2):
                            break
                    if not changed:
                        perf.count("craft.unchanged.consumption_checks")
                        classify = getattr(backend, "classify_unchanged", None)
                        if classify is not None:
                            outcome = classify(action, position)
                        else:
                            verify = getattr(backend, "verify_unchanged_consumption", None)
                            outcome = "consumed" if verify and verify(action, position) else "unknown"
                        if outcome == "not_consumed":
                            # The stack proves the click had no effect. Copy the
                            # item once more: only a still-unchanged item may be
                            # tried again, so a late update can never be doubled.
                            check_stop()
                            raw = backend.read_item(position)
                            if _fingerprint(raw) != previous:
                                raise BackendError("The item changed although its currency stack did not. Stopped before spending again.")
                            # Proven unused: undo the use count (the attempt stays recorded).
                            counts[action] -= 1
                            used -= 1
                            if not counts[action]:
                                del counts[action]
                            context.update(context_before)
                            emit({"type": "count", "currency": action, "counts": dict(counts), "total": used})
                            previous_item, pending_action = None, None
                            not_applied += 1
                            if not_applied > NOT_APPLIED_RETRIES:
                                raise BackendError(f"{currency_label(action)} had no effect {not_applied} times in a row; no currency was used. Stopped before trying again.")
                            perf.count("craft.fallback.not_applied_retries")
                            log(f"{currency_label(action)} had no effect and was not used; trying again ({not_applied}/{NOT_APPLIED_RETRIES}).")
                            previous_item, pending_action = None, None
                            perf.since("craft.action.total", action_started)
                            continue
                        if outcome != "consumed":
                            raise BackendError("Item text did not change after applying currency and currency consumption could not be confirmed. Stopped before spending again.")
                        if action in IDENTICAL_POSSIBLE:
                            # The stack check may coincide with a delayed game
                            # update. Re-hover and read again; never decide from the
                            # pre-verification text. Keep the first changed result.
                            for _ in range(2):
                                paused_wait(0.15 if live else 0)
                                check_stop()
                                raw = backend.read_item(position)
                                if _fingerprint(raw) != previous:
                                    break
                            log("Currency consumption verified; evaluating the freshly copied item.")
                        else:
                            # This currency always changes the item, and it was
                            # used: the game's update is late. Wait for it; never
                            # decide (or spend) on the old text.
                            late_deadline = time.monotonic() + LATE_UPDATE_WINDOW
                            while True:
                                paused_wait(0.1 if live else 0)
                                check_stop()
                                raw = backend.read_item(position)
                                if _fingerprint(raw) != previous:
                                    perf.count("craft.fallback.late_updates")
                                    log("Currency was used and the item update arrived late; evaluating the fresh item.")
                                    break
                                if not live or time.monotonic() >= late_deadline:
                                    raise BackendError(f"{currency_label(action)} was used but the item did not change. Stopped before spending again.")
                not_applied = 0
                perf.since("craft.action.total", action_started)
        status, message = "success", f"Completed {completed}/{len(targets)} items."
    except CraftYield as exc:
        status, message = 'yielded', str(exc)
    except CraftCancelled as exc:
        status, message = "stopped", str(exc)
    except Exception as exc:
        status, message = "error", str(exc)
        emit({"type": "error", "message": message, "log_on_done": True})
    finally:
        if hasattr(backend, "release_all"):
            try:
                backend.release_all()
            except Exception as exc:
                status, message = "error", f"Input cleanup failed: {exc}"
                emit({"type": "error", "message": message, "log_on_done": True})
        warning = getattr(backend, "cleanup_warning", None)
        if warning:
            if warning not in message:
                message += " " + warning
            if status in ("success", 'yielded'):
                status = "error"
    result = {"status": status, "message": message, "completed": completed,
              "total": len(targets), "currency_used": used, "counts": dict(counts),
              "elapsed": time.monotonic() - started}
    if counts:
        log("Total currency used:")
        for key, count in counts.items():
            log(f" - {currency_label(key)}: {count}")
    else:
        log("No Currency Used")
    log(f"Craft time: {result['elapsed']:.2f} seconds")
    log(message)
    emit({"type": "done", **result})
    return result


def _fingerprint(text):
    return "\n".join(line.rstrip() for line in str(text).replace("\r\n", "\n").strip().splitlines())


def _stable_base(item):
    """Only normal and rare headers expose an unambiguous base here.

    The parser's Magic base field can be a full generated name. It must not be
    compared literally across Alterations. A known normal/rare base is checked
    as a whole phrase inside a later Magic name, without guessing affix names.
    """
    if item.rarity not in {"Normal", "Rare"}:
        return None
    base = str(getattr(item, "base", "")).strip()
    if item.rarity == "Normal" and base.startswith("Superior "):
        base = base[len("Superior "):]
    return base.casefold() or None


def _validate_identity(initial, current, known_base):
    if initial.item_class and current.item_class != initial.item_class:
        raise BackendError("The item class changed while crafting. Check the item position.")
    if initial.item_level is not None and current.item_level != initial.item_level:
        raise BackendError("The item level changed or became unreadable while crafting. Check the item position.")
    if known_base:
        base = _stable_base(current)
        if base is not None and base != known_base:
            raise BackendError("The item base changed while crafting. Check the item position.")
        if base is None and not re.search(r"(?<!\w)" + re.escape(known_base) + r"(?!\w)", current.base.casefold()):
            raise BackendError("The Magic item name no longer contains the known item base. Check the item position.")
    sockets = getattr(initial, "properties", {}).get("Sockets")
    if sockets is not None and getattr(current, "properties", {}).get("Sockets") != sockets:
        raise BackendError("The item sockets changed while crafting. Check the item position.")


def _expected_rarities(action, item):
    transitions = {
        "transmutation": ({"Normal"}, {"Magic"}),
        "alteration": ({"Magic"}, {"Magic"}),
        "augmentation": ({"Magic"}, {"Magic"}),
        "regal": ({"Magic"}, {"Rare"}),
        "scouring": ({"Magic", "Rare"}, {"Normal"}),
        "alchemy": ({"Normal"}, {"Rare"}),
        "chaos": ({"Rare"}, {"Rare"}),
        "exalted": ({"Rare"}, {"Rare"}),
        "annulment": ({"Magic", "Rare"}, {item.rarity}),
        "blessed": ({"Normal", "Magic", "Rare"}, {item.rarity}),
        "ichor": ({"Normal", "Magic", "Rare"}, {item.rarity}),
        "ember": ({"Normal", "Magic", "Rare"}, {item.rarity}),
    }
    if action not in transitions:
        raise BackendError(f"No verified rarity contract exists for {action}; no currency applied.")
    allowed_before, expected = transitions[action]
    if item.rarity not in allowed_before:
        raise BackendError(f"{action} cannot be used on a {item.rarity} item; no currency applied.")
    if action == "scouring" and any(m.fractured and not (m.implicit or getattr(m, "enchant", False)) for m in item.mods):
        expected = {"Magic"}
    return expected


def _validate_transition(before, after, action):
    expected = _expected_rarities(action, before)
    if after.rarity not in expected:
        raise BackendError(f"Unexpected rarity after {action}: expected {' or '.join(sorted(expected))}, read {after.rarity}. Stopped before spending again.")
    if action == "scouring" and after.rarity == "Magic":
        explicit = [m for m in after.mods if not (m.implicit or getattr(m, "enchant", False))]
        if not explicit or any(not m.fractured for m in explicit):
            raise BackendError("Scouring did not leave only known fractured modifiers. Stopped before spending again.")


class ReplayBackend:
    """Read a supplied finite sequence; currency actions advance exactly once.

    ``frames`` may be a list of item strings for a single target, or a mapping
    from ``(x, y)`` tuples to item-string lists for chain tests. A replay never
    generates item outcomes and never calls Windows APIs.
    """
    is_live = False

    def __init__(self, frames, item_position=(0, 0), currencies=None, stop_event=None):
        self.item_position = tuple(item_position)
        self.stop_event = stop_event or threading.Event()
        self.currencies = currencies or {}
        self.actions = []
        self.released = False
        self._frames = ({tuple(k): list(v) for k, v in frames.items()} if isinstance(frames, dict)
                        else {self.item_position: list(frames)})
        self._indices = {key: 0 for key in self._frames}

    def read_item(self, position=None):
        if self.stop_event.is_set():
            raise CraftCancelled("Stopped by user.")
        pos = tuple(position if position is not None else self.item_position)
        if pos not in self._frames or not self._frames[pos]:
            raise BackendError(f"No replay item supplied for {pos}.")
        self.item_position = pos
        return self._frames[pos][self._indices[pos]]

    def apply_currency(self, key, position=None):
        if self.stop_event.is_set():
            raise CraftCancelled("Stopped by user.")
        pos = tuple(position if position is not None else self.item_position)
        if pos not in self._frames or self._indices[pos] + 1 >= len(self._frames[pos]):
            raise BackendError("Replay has no next item outcome. No live currency was spent.")
        self.actions.append((key, pos))
        self._indices[pos] += 1

    def release_all(self):
        self.released = True
