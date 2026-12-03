"""Exercise Win32 event sequences against a fake OS; never send desktop input."""
import ctypes
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from craftingexile import windows
from craftingexile.runner import run_craft


class FakeWindows:
    def __init__(self):
        self.keys = set()
        self.buttons = set()
        self.events = []
        self.position = (0, 0)
        self.sequence = 1
        self.clipboard = ""
        self.focused = True
        self.hwnd = 1
        self.hook = None
        self.stacks = {(10, 20): ["Orb of Alteration", 3],
                       (30, 40): ["Orb of Augmentation", 2],
                       (50, 60): ["Orb of Alteration", 3]}
        self.selected = None
        self.roll = 0
        self.user32 = self

    def GetAsyncKeyState(self, code):
        return 0x8000 if code in self.keys else 0

    def GetForegroundWindow(self):
        return self.hwnd

    def WindowFromPoint(self, point):
        return 1

    def GetAncestor(self, hwnd, mode):
        return hwnd

    def GetCursorPos(self, output):
        output._obj.x, output._obj.y = self.position
        return 1

    def SetCursorPos(self, x, y):
        self.position = (x, y)
        self.events.append(("move", self.position))
        return 1

    def GetClipboardSequenceNumber(self):
        return self.sequence

    def clear(self):
        self.sequence += 1
        self.clipboard = ""

    def copy(self):
        if self.position in self.stacks:
            name, count = self.stacks[self.position]
            self.clipboard = f"Rarity: Currency\n{name}\nStack Size: {count}/5000" if count else ""
        else:
            self.clipboard = ("Item Class: Rings\nRarity: Magic\nHealthy Iron Ring\n--------\n"
                              "Item Level: 84\n--------\n"
                              '{ Prefix Modifier "Healthy" (Tier: 4) }\n'
                              f"+{5 + self.roll * 30} to maximum Life\n")
        self.sequence += 1

    def stack_at_position(self):
        return next((p for p in self.stacks if abs(p[0] - self.position[0]) <= 8 and abs(p[1] - self.position[1]) <= 8), None)

    def SendInput(self, count, pointer, size):
        event = ctypes.cast(pointer, ctypes.POINTER(windows.INPUT)).contents
        if event.type == 1:
            code, down = event.ki.wVk, not bool(event.ki.dwFlags & 2)
            self.events.append(("key", code, down, frozenset(self.keys)))
            (self.keys.add if down else self.keys.discard)(code)
            if down and code == ord("C") and 0x11 in self.keys:
                self.copy()
            if down and code == 0x1B:
                self.selected = None
        else:
            flags = event.mi.dwFlags
            button, down = {2: ("left", True), 4: ("left", False), 8: ("right", True), 16: ("right", False)}[flags]
            self.events.append(("mouse", button, down, self.position, frozenset(self.keys)))
            (self.buttons.add if down else self.buttons.discard)(button)
            if down and button == "right" and self.stack_at_position() is not None:
                self.selected = self.stack_at_position()
            if down and button == "left" and self.selected:
                self.stacks[self.selected][1] -= 1
                self.roll += 1
                if self.stacks[self.selected][1] <= 0 or 0x10 not in self.keys:
                    self.selected = None
        if self.hook:
            self.hook(self.events[-1])
        return 1


class CurrencyLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeWindows()
        self.stop = threading.Event()
        self.logs = []
        self.settings = {"hold_shift": True, "hold_alt_currency": False, "stop_hotkey": "F8", "clipboard_timeout": 0.01}
        self.backend = windows.WindowsBackend(self.settings, {
            "alteration": {"positions": [(10, 20), (50, 60)]},
            "augmentation": {"positions": [(30, 40)]},
        }, (100, 200), self.stop, self.logs.append)
        self.patches = [patch("craftingexile.windows._api", return_value=self.fake),
                        patch("craftingexile.windows.foreground_is_game", side_effect=lambda *args: self.fake.focused),
                        patch.object(self.backend, "_clipboard_clear", side_effect=self.fake.clear),
                        patch.object(self.backend, "_clipboard_text", side_effect=lambda: self.fake.clipboard),
                        patch.object(self.backend, "_wait", side_effect=lambda *args, **kw: self.backend._check())]
        for p in self.patches:
            p.start(); self.addCleanup(p.stop)
        # A missing API patch must fail rather than constructing a real DLL.
        dll = patch("ctypes.WinDLL", side_effect=AssertionError("Real Win32 DLL loading is forbidden in lifecycle tests"))
        dll.start(); self.addCleanup(dll.stop)

    def mouse_downs(self, button):
        return [e for e in self.fake.events if e[0] == "mouse" and e[1:3] == (button, True)]

    def test_same_position_skips_move_and_settle_but_checks_user_drift(self):
        self.backend._move((100,200))
        before=len(self.fake.events)
        with patch.object(self.backend,"_wait") as wait:
            self.backend._move((100,200))
            wait.assert_not_called()
        self.assertEqual(len(self.fake.events),before)
        self.fake.position=(101,200)
        with self.assertRaisesRegex(windows.BackendError,"mouse moved"):
            self.backend._move((100,200))

    def key_downs(self, key):
        return [e for e in self.fake.events if e[0] == "key" and e[1:3] == (key, True)]

    def apply_and_confirm(self, key, position=None):
        self.backend.apply_currency(key, position)
        self.backend.read_item(position)
        self.backend.confirm_action(key, position)

    def test_repeat_reuses_selected_currency_and_owned_shift(self):
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("alteration")
        self.assertEqual(len(self.mouse_downs("right")), 1)
        self.assertEqual(len(self.mouse_downs("left")), 2)
        self.assertEqual(len(self.key_downs(0x10)), 1)
        self.assertEqual(self.fake.keys, {0x10})
        self.assertEqual(self.backend._selection["remaining"], 1)
        self.assertTrue(all(e[4] == {0x10} for e in self.mouse_downs("left")))

    def test_advanced_copy_retains_shift_but_releases_ctrl_alt(self):
        self.backend.settings["advanced_copy"]=True
        self.backend.apply_currency("alteration")
        self.backend.read_item()
        self.assertEqual(self.fake.keys, {0x10})
        c = self.key_downs(ord("C"))[-1]
        self.assertEqual(c[3], {0x10, 0x11, 0x12})
        self.assertEqual(self.backend._held_keys, {0x10})

    def test_normal_copy_is_default_and_never_presses_alt(self):
        self.backend.read_item()
        self.assertFalse(self.key_downs(0x12))
        self.assertEqual(self.key_downs(ord("C"))[-1][3],{0x11})
        self.assertFalse(self.fake.keys)

    def test_user_normal_copy_retains_prefix_counts_and_stops_on_match(self):
        from pathlib import Path
        from craftingexile.core import parse_item
        text=(Path(__file__).resolve().parents[1]/"assets/regression-normal-copy.txt").read_text(encoding="utf-8")
        with patch.object(self.fake,"copy",side_effect=lambda: (setattr(self.fake,"clipboard",text),setattr(self.fake,"sequence",self.fake.sequence+1))):
            copied=self.backend.read_item()
        item=parse_item(copied)
        self.assertEqual((item.prefix_count,item.suffix_count),(2,2))
        self.assertTrue(item.affixes_known)
        self.assertFalse(self.key_downs(0x12))
        self.assertIn("Life from Death",copied)

    def test_normal_copy_missing_metadata_stops_without_alt_fallback(self):
        from craftingexile.core import parse_item,decide
        text='Item Class: Jewels\nRarity: Magic\nMedium Cluster Jewel\n--------\nItem Level: 83\n--------\n1 Added Passive Skill is Feasting Fiends\n'
        with patch.object(self.fake,"copy",side_effect=lambda: (setattr(self.fake,"clipboard",text),setattr(self.fake,"sequence",self.fake.sequence+1))):
            copied=self.backend.read_item()
        recipe={"mode":"regal","magic_rules":[{"text":"1 Added Passive Skill is Life from Death","affix":"P"}],"rare_rules":[{"text":"1 Added Passive Skill is Blessed Rebirth","affix":"P"}]}
        self.assertEqual(decide(parse_item(copied),recipe).action,"stop")
        self.assertFalse(self.key_downs(0x12))
        self.assertFalse(self.mouse_downs("left"))

    def test_normal_copy_with_shift_reuses_selection_without_alt(self):
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("alteration")
        self.assertFalse(self.key_downs(0x12))
        self.assertEqual(self.key_downs(ord("C"))[-1][3],{0x10,0x11})
        self.assertEqual(len(self.mouse_downs("right")),1)
        self.assertEqual(self.fake.keys,{0x10})

    def test_stack_estimate_requires_verified_outcome(self):
        self.backend.apply_currency("alteration")
        self.assertEqual(self.backend._selection["remaining"], 3)
        with self.assertRaisesRegex(windows.BackendError, "not been verified"):
            self.backend.apply_currency("alteration")
        self.backend.confirm_action("alteration")
        self.assertEqual(self.backend._selection["remaining"], 2)

    def test_switch_cancels_and_revalidates_stack(self):
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("augmentation")
        self.assertEqual(len(self.key_downs(0x1B)), 1)
        self.assertEqual([e[3] for e in self.mouse_downs("right")], [(10, 20), (30, 40)])
        self.assertTrue(all(not e[4] for e in self.mouse_downs("right")))
        self.assertEqual(self.backend._selection["key"], "augmentation")

    def test_confirmed_exhaustion_never_sends_escape(self):
        self.fake.stacks[(10, 20)][1] = 1
        self.apply_and_confirm("alteration")
        self.assertEqual(self.fake.keys, set())
        self.assertIsNone(self.backend._selection)
        self.assertFalse(self.key_downs(0x1B))
        self.apply_and_confirm("alteration")
        self.assertEqual(self.mouse_downs("right")[-1][3], (50, 60))

    def test_new_chain_target_cancels_before_reading_next_item(self):
        self.apply_and_confirm("alteration")
        self.backend.finish_item()
        self.backend.read_item((100, 240))
        self.assertEqual(len(self.key_downs(0x1B)), 1)
        self.assertFalse(self.fake.keys)
        self.assertIsNone(self.backend._selection)

    def test_direct_target_change_cancels_old_selection(self):
        self.apply_and_confirm("alteration")
        self.backend.read_item((100, 240))
        self.assertFalse(self.fake.keys)
        self.assertIsNone(self.backend._selection)

    def test_finish_releases_owned_keys_once_and_cancels(self):
        self.apply_and_confirm("alteration")
        self.backend.release_all(); self.backend.release_all()
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.fake.buttons)
        self.assertEqual(len(self.key_downs(0x1B)), 1)
        self.assertIn(0x10, self.key_downs(0x1B)[0][3])

    def test_optional_alt_only_wraps_selected_currency_click(self):
        self.backend.settings["hold_alt_currency"] = True
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("augmentation")
        clicks = self.mouse_downs("left")
        self.assertEqual(clicks[0][4], {0x10})
        self.assertEqual(clicks[1][4], {0x10, 0x12})
        self.assertEqual(self.fake.keys, {0x10})
        self.assertTrue(all(0x11 not in e[4] for e in clicks))

    def test_per_click_fallback_does_not_hold_shift_or_escape(self):
        self.backend.settings["hold_shift"] = False
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("alteration")
        self.assertEqual(len(self.mouse_downs("right")), 2)
        self.assertFalse(self.key_downs(0x10))
        self.assertFalse(self.key_downs(0x1B))
        self.assertFalse(self.fake.keys)

    def test_foreign_modifier_is_never_released_or_allowed(self):
        self.fake.keys.add(0x11)
        with self.assertRaisesRegex(windows.BackendError, "Release CTRL"):
            self.backend.read_item()
        self.backend.release_all()
        self.assertEqual(self.fake.keys, {0x11})
        self.assertFalse(self.mouse_downs("left"))

    def test_lost_owned_shift_prevents_next_click(self):
        self.apply_and_confirm("alteration")
        self.fake.keys.remove(0x10)
        with self.assertRaisesRegex(windows.BackendError, "released unexpectedly"):
            self.backend.apply_currency("alteration")
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_stop_during_click_releases_mouse_and_keys(self):
        def hook(event):
            if event[:3] == ("mouse", "left", True):
                self.stop.set()
        self.fake.hook = hook
        with self.assertRaises(windows.CraftCancelled):
            self.backend.apply_currency("alteration")
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.fake.buttons)
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_focus_loss_does_not_escape_into_another_window(self):
        self.apply_and_confirm("alteration")
        self.fake.focused = False; self.fake.hwnd = 2
        self.backend.release_all()
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.key_downs(0x1B))
        self.assertIn("Focus left", self.backend.cleanup_warning)

    def test_uncertain_last_stack_click_reports_without_escape(self):
        self.fake.stacks[(10, 20)][1] = 1
        self.backend.apply_currency("alteration")
        self.backend.release_all()
        self.assertFalse(self.key_downs(0x1B))
        self.assertFalse(self.fake.keys)
        self.assertIn("could not be confirmed", self.backend.cleanup_warning)

    def test_copy_cancellation_releases_temporary_keys_and_final_shift(self):
        self.backend.apply_currency("alteration")
        def hook(event):
            if event[:3] == ("key", ord("C"), True):
                self.stop.set()
        self.fake.hook = hook
        with self.assertRaises(windows.CraftCancelled):
            self.backend.read_item()
        self.assertEqual(self.fake.keys, {0x10})
        self.backend.release_all()
        self.assertFalse(self.fake.keys)

    def test_cursor_drift_is_detected_before_repositioning_or_clicking(self):
        self.apply_and_confirm("alteration")
        moves_before = len([e for e in self.fake.events if e[0] == "move"])
        self.fake.position = (101, 201)
        with self.assertRaisesRegex(windows.BackendError, "between crafting operations"):
            self.backend.apply_currency("alteration")
        self.assertEqual(len([e for e in self.fake.events if e[0] == "move"]), moves_before)
        self.assertEqual(len(self.mouse_downs("left")), 1)
        self.assertFalse(self.fake.keys)

    def test_right_click_failure_is_cancelled_at_input_boundary(self):
        def hook(event):
            if event[:3] == ("mouse", "right", False):
                self.stop.set()
        self.fake.hook = hook
        with self.assertRaises(windows.CraftCancelled):
            self.backend.apply_currency("alteration")
        self.assertEqual(len(self.mouse_downs("right")), 1)
        self.assertFalse(self.mouse_downs("left"))
        self.assertEqual(len(self.key_downs(0x1B)), 1)
        self.assertFalse(self.fake.keys)

    def test_owned_key_release_failure_is_reported(self):
        self.apply_and_confirm("alteration")
        send = self.backend._send
        def fail_shift_up(entry):
            if entry.type == 1 and entry.ki.wVk == 0x10 and entry.ki.dwFlags & 2:
                raise windows.BackendError("Fake key-up failure")
            return send(entry)
        with patch.object(self.backend, "_send", side_effect=fail_shift_up):
            self.backend.release_all()
        self.assertIn("Fake key-up failure", self.backend.cleanup_warning)
        self.assertIn(0x10, self.backend._held_keys)
        self.backend.release_all()
        self.assertFalse(self.fake.keys)

    def test_missing_clipboard_recovers_preserving_shift(self):
        self.backend.apply_currency("alteration")
        original_copy = self.fake.copy
        calls = 0
        def miss_once():
            nonlocal calls
            calls += 1
            if calls == 1:
                self.fake.clipboard = ""; self.fake.sequence += 1
            else:
                original_copy()
        with patch.object(self.fake, "copy", side_effect=miss_once):
            text = self.backend.read_item()
        self.assertIn("Rarity: Magic", text)
        self.assertEqual(calls, 2)
        self.assertEqual(self.fake.keys, {0x10})
        self.assertEqual(len(self.mouse_downs("left")), 1)
        # A quick resend is routine while a currency result is pending; only
        # reads still waiting after four resends are logged.
        self.assertFalse(any("retrying" in line for line in self.logs))

    def test_persistent_missing_clipboard_stops_after_three_chords(self):
        self.backend.apply_currency("alteration")
        with patch.object(self.fake, "copy") as copy:
            with self.assertRaises(windows.ClipboardReadTimeout):
                self.backend.read_item()
        self.assertEqual(copy.call_count, 3)
        self.assertEqual(len(self.mouse_downs("left")), 1)
        self.assertEqual(self.fake.keys, {0x10})

    def count_stack_reads(self):
        reads = {}
        original = self.fake.copy
        def copy():
            if self.fake.position in self.fake.stacks:
                reads[self.fake.position] = reads.get(self.fake.position, 0) + 1
            original()
        return reads, patch.object(self.fake, "copy", side_effect=copy)

    def test_switching_back_to_a_known_stack_skips_the_stack_read(self):
        reads, counting = self.count_stack_reads()
        with counting:
            self.apply_and_confirm("alteration")
            self.apply_and_confirm("augmentation")
            self.apply_and_confirm("alteration")
            self.apply_and_confirm("augmentation")
        self.assertEqual(reads, {(10, 20): 1, (30, 40): 1})
        self.assertTrue(any("known stack count (2)" in line for line in self.logs))
        self.assertEqual(self.fake.stacks[(10, 20)][1], 1)
        self.assertEqual(self.backend._stack_counts[("alteration", (10, 20))], 1)
        self.assertEqual(self.backend._stack_counts[("augmentation", (30, 40))], 0)

    def test_known_empty_stack_moves_to_alternate_without_reading(self):
        reads, counting = self.count_stack_reads()
        with counting:
            for _ in range(3):
                self.apply_and_confirm("alteration")
            self.apply_and_confirm("augmentation")
            self.apply_and_confirm("alteration")
        # The first alteration stack ran out; the alternate is read once and used.
        self.assertEqual(reads, {(10, 20): 1, (30, 40): 1, (50, 60): 1})
        self.assertEqual(self.fake.stacks[(50, 60)][1], 2)

    def test_unconfirmed_click_forces_a_fresh_stack_read(self):
        reads, counting = self.count_stack_reads()
        with counting:
            self.apply_and_confirm("alteration")
            self.backend.apply_currency("alteration")
            self.backend.cancel_selection()
            self.backend.cleanup_warning = None
            self.apply_and_confirm("alteration")
        self.assertEqual(reads[(10, 20)], 2)

    def chord_times_with_fake_clock(self):
        clock = [0.0]
        def monotonic():
            clock[0] += 0.001
            return clock[0]
        chords = []
        def hook(event):
            if event[:3] == ("key", ord("C"), True):
                chords.append(clock[0])
        self.fake.hook = hook
        return monotonic, chords

    def test_copy_resend_schedule_is_short_first_and_bounded(self):
        # Ctrl+C is ignored while a currency result is pending, so read-only
        # resends follow quickly; the timeout keeps clipboard_delay + budget.
        self.backend.settings.update(clipboard_timeout=1.5, clipboard_delay=0.1)
        monotonic, chords = self.chord_times_with_fake_clock()
        with patch.object(self.fake, "copy"), patch("craftingexile.windows.time.monotonic", side_effect=monotonic):
            with self.assertRaises(windows.ClipboardReadTimeout):
                self.backend.read_item()
        self.assertEqual(len(chords), 1 + len(windows.WindowsBackend.QUICK_RESENDS))
        for chord, due in zip(chords[1:], windows.WindowsBackend.QUICK_RESENDS):
            self.assertGreaterEqual(chord - chords[0], due)
            self.assertLess(chord - chords[0], due + 0.05)
        self.assertEqual(sum("still retrying" in line for line in self.logs), 1)

    def test_late_copy_is_accepted_without_resending_or_clearing(self):
        # Regression: the game often answers after the first resend point.
        # A late answer must be read as soon as it lands, not discarded.
        self.backend.settings["clipboard_timeout"] = 1.5
        self.backend.apply_currency("alteration")
        clears = []
        original_clear = self.fake.clear
        clear = patch.object(self.backend, "_clipboard_clear", side_effect=lambda: (clears.append(1), original_clear()))
        clear.start(); self.addCleanup(clear.stop)
        original = self.fake.copy
        reads = 0
        def sequence():
            nonlocal reads
            reads += 1
            if reads == 4:
                original()
            return self.fake.sequence
        monotonic, chords = self.chord_times_with_fake_clock()
        with patch.object(self.fake, "copy"), patch.object(self.fake, "GetClipboardSequenceNumber", side_effect=sequence):
            self.assertIn("Rarity: Magic", self.backend.read_item())
        self.assertEqual(len(chords), 1)
        self.assertEqual(len(clears), 1)
        self.assertFalse(any("retrying" in line for line in self.logs))

    def test_original_copy_arriving_after_resend_is_kept(self):
        self.backend.settings["clipboard_timeout"] = 1.5
        self.backend.apply_currency("alteration")
        clears = []
        original_clear = self.fake.clear
        clear = patch.object(self.backend, "_clipboard_clear", side_effect=lambda: (clears.append(1), original_clear()))
        clear.start(); self.addCleanup(clear.stop)
        original = self.fake.copy
        monotonic, chords = self.chord_times_with_fake_clock()
        delivered = []
        def sequence():
            # The first chord's text lands just after the resend went out.
            if len(chords) == 2 and not delivered:
                delivered.append(1)
                original()
            return self.fake.sequence
        with patch.object(self.fake, "copy"), patch.object(self.fake, "GetClipboardSequenceNumber", side_effect=sequence), \
                patch("craftingexile.windows.time.monotonic", side_effect=monotonic):
            self.assertIn("Rarity: Magic", self.backend.read_item())
        self.assertEqual(len(chords), 2)
        self.assertEqual(len(clears), 1)
        self.assertEqual(len(self.mouse_downs("left")), 1)
        self.assertEqual(self.fake.keys, {0x10})

    def test_third_copy_recovers_without_alt_or_extra_currency(self):
        self.backend.apply_currency("alteration")
        original = self.fake.copy
        calls = 0
        def copy():
            nonlocal calls
            calls += 1
            if calls == 3:
                original()
        with patch.object(self.fake, "copy", side_effect=copy):
            self.assertIn("Rarity: Magic", self.backend.read_item())
        self.assertEqual(calls, 3)
        self.assertEqual(len(self.mouse_downs("left")), 1)
        self.assertFalse(self.key_downs(0x12))
        self.assertEqual(self.fake.keys, {0x10})

    def run_identical_case(self, max_actions=20):
        recipe = {"mode": "basic", "method": "alteration", "target_weight": 1,
                  "use_augment": False,
                  "rules": [{"text": "+# to maximum Life", "value": "30", "weight": 1, "affix": "P"}]}
        events = []
        result = run_craft(self.backend, recipe, [(100, 200)],
                           {"start_delay": 0, "max_actions": max_actions, "currency_limit": 20, "stop_hotkey": "F8"},
                           self.stop, events.append)
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.fake.buttons)
        return result, events

    def test_identical_consumed_roll_continues_and_counts_once(self):
        def hook(event):
            if event[:3] == ("mouse", "left", True) and len(self.mouse_downs("left")) == 1:
                self.fake.roll = 0
        self.fake.hook = hook
        result, events = self.run_identical_case()
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(result["counts"], {"alteration": 2})
        self.assertEqual(len(self.mouse_downs("left")), 2)
        self.assertEqual(len(self.mouse_downs("right")), 2)  # reselect after stack check
        self.assertEqual(self.backend._remaining["alteration"], 1)
        self.assertTrue(any("Confirmed one" in line for line in self.logs))
        self.assertFalse(self.key_downs(0x12))

    def test_click_without_effect_is_retried_only_while_provably_unused(self):
        # Every click is ignored: the stack and the item stay unchanged. Each
        # retry follows a stack read and a fresh item copy proving nothing was
        # used; after three retries the run stops instead of clicking again.
        def hook(event):
            if event[:3] == ("mouse", "left", True):
                self.fake.roll = 0
                self.fake.stacks[(10, 20)][1] = 3
        self.fake.hook = hook
        result, events = self.run_identical_case()
        self.assertEqual(result["status"], "error", result)
        self.assertIn("had no effect 4 times in a row; no currency was used", result["message"])
        self.assertEqual(len(self.mouse_downs("left")), 4)
        self.assertEqual(result["currency_used"], 0)
        self.assertEqual(result["counts"], {})
        self.assertEqual(sum("was not used (stack still 3)" in line for line in self.logs), 4)

    def test_ignored_click_is_retried_and_crafting_continues(self):
        clicks = []
        def hook(event):
            if event[:3] == ("mouse", "left", True):
                clicks.append(1)
                if len(clicks) == 1:  # The game ignores only the first click.
                    self.fake.roll = 0
                    self.fake.stacks[(10, 20)][1] = 3
        self.fake.hook = hook
        result, events = self.run_identical_case()
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(len(self.mouse_downs("left")), 2)
        self.assertEqual(result["counts"], {"alteration": 1})
        self.assertTrue(any("had no effect and was not used; trying again (1/3)" in e.get("message", "") for e in events))

    def test_late_match_after_stack_check_is_not_rolled_over(self):
        def hook(event):
            if event[:3] == ("mouse", "left", True):
                self.fake.roll = 0
            if (event[:3] == ("key", ord("C"), True) and self.fake.position == (10, 20)
                    and self.mouse_downs("left")):
                self.fake.roll = 2  # game result arrives during verification
        self.fake.hook = hook
        result, events = self.run_identical_case()
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(len(self.mouse_downs("left")), 1)
        self.assertIn("+65 to maximum Life", [e for e in events if e["type"] == "item"][-1]["text"])

    def test_identical_consumed_roll_still_respects_limit(self):
        self.fake.hook = lambda e: setattr(self.fake, "roll", 0) if e[:3] == ("mouse", "left", True) else None
        result, _ = self.run_identical_case(max_actions=1)
        self.assertEqual(result["status"], "stopped", result)
        self.assertIn("action limit", result["message"])
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_matching_second_read_after_verification_stops(self):
        original = self.fake.copy
        verifying = False
        item_reads = 0
        def copy():
            nonlocal verifying, item_reads
            if self.fake.position == (10, 20) and self.mouse_downs("left"):
                verifying = True
            elif verifying and self.fake.position == (100, 200):
                item_reads += 1
                if item_reads == 2:
                    self.fake.roll = 2
            original()
        self.fake.hook = lambda e: setattr(self.fake, "roll", 0) if e[:3] == ("mouse", "left", True) else None
        with patch.object(self.fake, "copy", side_effect=copy):
            result, _ = self.run_identical_case()
        self.assertEqual(result["status"], "success", result)
        self.assertEqual(item_reads, 2)
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_missing_item_after_consumption_proof_never_spends_again(self):
        original = self.fake.copy
        verified = False
        def copy():
            nonlocal verified
            if self.fake.position == (10, 20) and self.mouse_downs("left"):
                verified = True
            if not verified or self.fake.position != (100, 200):
                original()
        self.fake.hook = lambda e: setattr(self.fake, "roll", 0) if e[:3] == ("mouse", "left", True) else None
        with patch.object(self.fake, "copy", side_effect=copy):
            result, _ = self.run_identical_case()
        self.assertEqual(result["status"], "error", result)
        self.assertIn("No fresh item text", result["message"])
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_cancel_during_consumption_verification_releases_inputs(self):
        def hook(event):
            if event[:3] == ("mouse", "left", True):
                self.fake.roll = 0
            if (event[:3] == ("key", ord("C"), True) and self.fake.position == (10, 20)
                    and self.mouse_downs("left")):
                self.stop.set()
        self.fake.hook = hook
        result, _ = self.run_identical_case()
        self.assertEqual(result["status"], "stopped", result)
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_unexpected_stack_drop_does_not_prove_identical_roll(self):
        self.backend.apply_currency("alteration")
        self.fake.stacks[(10, 20)][1] = 1  # drop of two, not one
        self.assertFalse(self.backend.verify_unchanged_consumption("alteration"))
        self.assertFalse(self.fake.keys)
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_unreadable_stack_does_not_prove_identical_roll(self):
        self.backend.apply_currency("alteration")
        self.fake.stacks[(10, 20)][0] = "Chaos Orb"
        with self.assertRaisesRegex(windows.BackendError, "does not contain"):
            self.backend.verify_unchanged_consumption("alteration")
        self.assertFalse(self.fake.keys)
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_last_stack_identical_roll_remains_unconfirmed(self):
        self.fake.stacks[(10, 20)][1] = 1
        self.backend.apply_currency("alteration")
        self.assertFalse(self.backend.verify_unchanged_consumption("alteration"))
        self.backend.release_all()
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.key_downs(0x1B))
        self.assertIn("last-stack", self.backend.cleanup_warning)

    def test_augment_unchanged_does_not_use_identical_reroll_recovery(self):
        self.backend.apply_currency("augmentation")
        self.assertFalse(self.backend.verify_unchanged_consumption("augmentation"))
        self.backend.release_all()
        self.assertEqual(len(self.mouse_downs("left")), 1)

    def test_focus_failure_during_copy_is_not_retried(self):
        self.backend.apply_currency("alteration")
        calls = len(self.key_downs(ord("C")))
        def hook(event):
            if event[:3] == ("key", ord("C"), True):
                self.fake.focused = False
        self.fake.hook = hook
        with self.assertRaisesRegex(windows.BackendError, "foreground"):
            self.backend.read_item()
        self.assertEqual(len(self.key_downs(ord("C"))) - calls, 1)
        self.backend.release_all()
        self.assertFalse(self.fake.keys)

    def test_real_runner_confirms_and_finishes_retained_selection(self):
        recipe = {"mode": "basic", "method": "alteration", "target_weight": 1,
                  "use_augment": False,
                  "rules": [{"text": "+# to maximum Life", "value": "50", "weight": 1, "affix": "P"}]}
        events = []
        result = run_craft(self.backend, recipe, [(100, 200)],
                           {"start_delay": 0, "max_actions": 20, "currency_limit": 20, "stop_hotkey": "F8"},
                           self.stop, events.append)
        self.assertEqual(result["status"], "success", result["message"])
        self.assertEqual(result["counts"], {"alteration": 2})
        self.assertEqual(len(self.mouse_downs("right")), 1)
        self.assertEqual(len(self.mouse_downs("left")), 2)
        self.assertEqual(self.backend._remaining["alteration"], 1)
        self.assertFalse(self.fake.keys)
        self.assertIsNone(self.backend._selection)
        self.assertEqual(sum(e["type"] == "done" for e in events), 1)

    def test_random_clicks_are_bounded_without_changing_calibration(self):
        self.backend.settings.update(random_click_position=True, click_radius=3)
        nominal_currencies = {key: list(entry["positions"]) for key, entry in self.backend.currencies.items()}
        with patch("craftingexile.windows.random.randint", side_effect=[-3, 3, 2, -2, -1, 1]) as randint:
            self.apply_and_confirm("alteration")
            self.apply_and_confirm("alteration")
        self.assertEqual(self.mouse_downs("right")[0][3], (7, 23))
        self.assertEqual([e[3] for e in self.mouse_downs("left")], [(102, 198), (99, 201)])
        self.assertEqual(self.backend.item_position, (100, 200))
        self.assertEqual(self.backend._selection["target"], (100, 200))
        self.assertEqual(self.backend._selection["position"], (10, 20))
        self.assertEqual({key: list(entry["positions"]) for key, entry in self.backend.currencies.items()}, nominal_currencies)
        self.assertTrue(all(call.args == (-3, 3) for call in randint.call_args_list))
        # Read where the last click landed: one move per click, no return to center.
        self.assertEqual(self.backend._expected_cursor, (99, 201))
        self.assertNotIn(("move", (100, 200)), self.fake.events)
        self.assertEqual(self.fake.keys, {0x10})
        self.assertEqual(len(self.mouse_downs("right")), 1)

    def test_random_position_disabled_preserves_exact_clicks(self):
        with patch("craftingexile.windows.random.randint", side_effect=AssertionError("Random positions should be disabled")):
            self.apply_and_confirm("alteration")
        self.assertEqual(self.mouse_downs("right")[0][3], (10, 20))
        self.assertEqual(self.mouse_downs("left")[0][3], (100, 200))
        self.assertEqual([e[1] for e in self.fake.events if e[0] == "move"],
                         [(10, 20), (100, 200)])

    def test_random_offsets_start_from_center_not_previous_offset(self):
        self.backend.settings.update(random_click_position=True, click_radius=3)
        with patch("craftingexile.windows.random.randint", return_value=3):
            self.apply_and_confirm("alteration")
            self.apply_and_confirm("alteration")
        self.assertEqual([e[3] for e in self.mouse_downs("left")], [(103, 203), (103, 203)])

    def test_random_target_outside_game_is_refused_before_click(self):
        self.backend.settings.update(random_click_position=True, click_radius=3)
        def point_window(point):
            return 2 if (point.x, point.y) == (103, 203) else 1
        with patch.object(self.fake, "WindowFromPoint", side_effect=point_window), \
                patch("craftingexile.windows.random.randint", side_effect=[0, 0, 3, 3]):
            with self.assertRaisesRegex(windows.BackendError, "outside the visible game"):
                self.backend.apply_currency("alteration")
        self.assertFalse(self.mouse_downs("left"))
        self.assertNotIn(("move", (103, 203)), self.fake.events)
        self.assertFalse(self.fake.keys)

    def test_click_radius_validation_happens_without_windows_access(self):
        for radius in (0, 9, -1, True, 3.5, "3", None):
            with self.subTest(radius=radius), patch("craftingexile.windows._api", side_effect=AssertionError("No OS access during configuration validation")):
                with self.assertRaisesRegex(windows.BackendError, "1 to 8"):
                    windows.WindowsBackend({"click_radius": radius}, {}, (1, 2))
        with self.assertRaisesRegex(windows.BackendError, "boolean"):
            windows.WindowsBackend({"random_click_position": "false"}, {}, (1, 2))

    def test_random_position_supports_negative_desktop_coordinates(self):
        self.backend.settings.update(random_click_position=True, click_radius=8)
        self.fake.stacks[(-100, -200)] = ["Orb of Alteration", 3]
        self.backend.currencies["alteration"]["positions"] = [(-100, -200)]
        with patch("craftingexile.windows.random.randint", side_effect=[-8, 8, 8, -8]):
            self.apply_and_confirm("alteration", (-500, -600))
        self.assertEqual(self.mouse_downs("right")[0][3], (-108, -192))
        self.assertEqual(self.mouse_downs("left")[0][3], (-492, -608))
        self.assertEqual(self.backend.item_position, (-500, -600))

    def test_currency_stack_read_and_exhaustion_are_logged(self):
        self.fake.stacks[(10, 20)][1] = 1
        self.apply_and_confirm("alteration")
        self.apply_and_confirm("alteration")
        self.assertIn("Checking Orb of Alteration stack size at (10, 20).", self.logs)
        self.assertIn("Stack size of Orb of Alteration: 1.", self.logs)
        self.assertIn("Orb of Alteration: selected stack exhausted.", self.logs)
        self.assertTrue(any("alternate stack 2/2" in line for line in self.logs))


if __name__ == "__main__":
    unittest.main()
