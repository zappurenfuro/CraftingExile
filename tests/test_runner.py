import ctypes
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from craftingexile.runner import ReplayBackend, run_craft, _validate_transition
from craftingexile.core import parse_item
from craftingexile.windows import BackendError, CraftCancelled, WindowsBackend, INPUT, _point


def item(life, suffix=False):
    return ("Item Class: Rings\nRarity: Magic\nHealthy Iron Ring\n--------\n"
            "Item Level: 84\n--------\n"
            '{ Prefix Modifier "Healthy" (Tier: 4) — Life }\n'
            f"+{life} to maximum Life\n" +
            ('{ Suffix Modifier "of Fire" (Tier: 4) — Fire, Resistance }\n+10% to Fire Resistance\n' if suffix else ""))


RECIPE = {"mode": "basic", "method": "alteration", "target_weight": 1,
          "use_augment": False, "rules": [{"text": "+# to maximum Life", "value": "50", "weight": 1, "affix": "P"}]}
SETTINGS = {"max_actions": 20, "currency_limit": 20, "start_delay": 0}


class RunnerTests(unittest.TestCase):
    def run_replay(self, frames, *, recipe=None, settings=None, currencies=None, positions=None):
        backend = ReplayBackend(frames, currencies=currencies)
        events = []
        result = run_craft(backend, recipe or RECIPE, positions or [], settings or SETTINGS, on_event=events.append)
        return backend, events, result

    def test_existing_match_spends_nothing(self):
        backend, events, result = self.run_replay([item(60)])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["currency_used"], 0)
        self.assertFalse(backend.actions)
        self.assertTrue(backend.released)
        self.assertEqual(sum(e["type"] == "done" for e in events), 1)

    def test_alterations_until_matching_roll(self):
        backend, events, result = self.run_replay([item(5), item(20), item(60)])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["counts"], {"alteration": 2})
        self.assertEqual(len(backend.actions), 2)
        self.assertEqual([e["total"] for e in events if e["type"] == "count"], [1, 2])

    def test_global_currency_limit_stops_before_next_action(self):
        backend, _, result = self.run_replay([item(5), item(20), item(60)], settings={**SETTINGS, "currency_limit": 1})
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("Currency limit", result["message"])

    def test_action_limit_always_enforced(self):
        backend, _, result = self.run_replay([item(5), item(20), item(60)], settings={**SETTINGS, "currency_limit": 0, "max_actions": 1})
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("action limit", result["message"])

    def test_per_currency_limit(self):
        backend, _, result = self.run_replay([item(5), item(20), item(60)], currencies={"alteration": {"limit": 1}})
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("alteration limit", result["message"])

    def test_unchanged_roll_stops_without_another_action(self):
        backend, _, result = self.run_replay([item(5), item(5), item(60)])
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("did not change", result["message"])

    def test_invalid_clipboard_never_applies_currency(self):
        backend, _, result = self.run_replay(["not an item", item(60)])
        self.assertEqual(result["status"], "error")
        self.assertFalse(backend.actions)

    def test_cancelled_before_start_has_no_reads_or_clicks(self):
        stop = threading.Event()
        stop.set()
        backend = ReplayBackend([item(5), item(60)], stop_event=stop)
        result = run_craft(backend, RECIPE, [], SETTINGS, stop)
        self.assertEqual(result["status"], "stopped")
        self.assertFalse(backend.actions)
        self.assertTrue(backend.released)

    def test_cancel_after_currency_does_not_read_or_spend_again(self):
        stop = threading.Event()
        backend = ReplayBackend([item(5), item(20), item(60)], stop_event=stop)
        events = []
        def event(e):
            events.append(e)
            if e["type"] == "count":
                stop.set()
        result = run_craft(backend, RECIPE, [], SETTINGS, stop, event)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(backend.actions), 1)

    def test_escape_during_countdown_cancels_before_read(self):
        backend = ReplayBackend([item(5), item(60)])
        backend.is_live = True
        read = backend.read_item
        calls = 0
        def keys(key):
            nonlocal calls
            calls += 1
            return key == "ESCAPE" and calls > 2
        with patch("craftingexile.runner.key_pressed", side_effect=keys), \
                patch.object(backend, "read_item", wraps=read) as read_spy:
            result = run_craft(backend, RECIPE, [], {**SETTINGS, "start_delay": 2})
        self.assertEqual(result["status"], "stopped")
        read_spy.assert_not_called()

    def test_chain_uses_supplied_order_and_global_limit(self):
        positions = [(-300, 200), (-300, 240)]
        backend, events, result = self.run_replay(
            {positions[0]: [item(5), item(60)], positions[1]: [item(8), item(70)]},
            positions=positions)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["completed"], 2)
        self.assertEqual([p for _, p in backend.actions], positions)
        self.assertEqual([e["index"] for e in events if e["type"] == "progress"], [1, 1, 2, 2])
        self.assertEqual([e["completed"] for e in events if e["type"] == "progress"], [0, 1, 1, 2])

    def test_chain_currency_limit_does_not_reset_between_items(self):
        positions = [(1, 2), (3, 4)]
        backend, _, result = self.run_replay(
            {positions[0]: [item(5), item(60)], positions[1]: [item(8), item(70)]},
            positions=positions, settings={**SETTINGS, "currency_limit": 1})
        self.assertEqual(result["completed"], 1)
        self.assertEqual(len(backend.actions), 1)
        self.assertEqual(result["status"], "stopped")

    def test_exhausted_replay_does_not_count_unperformed_action(self):
        backend, _, result = self.run_replay([item(5)])
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["currency_used"], 0)
        self.assertFalse(backend.actions)

    def test_no_unbounded_max_actions(self):
        backend, _, result = self.run_replay([item(5), item(60)], settings={**SETTINGS, "max_actions": 0})
        self.assertEqual(result["status"], "error")
        self.assertFalse(backend.actions)

    def test_invalid_recipe_refused_before_backend_access(self):
        backend, _, result = self.run_replay([item(5)], recipe={"mode": "basic", "rules": []})
        self.assertEqual(result["status"], "error")
        self.assertFalse(backend.actions)

    def test_wrong_item_class_after_action_stops(self):
        backend, _, result = self.run_replay([item(5), item(60).replace("Rings", "Boots")])
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("item class changed", result["message"])

    def test_same_class_wrong_item_level_stops_before_success(self):
        backend, _, result = self.run_replay([item(5), item(60).replace("Level: 84", "Level: 83")])
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("item level changed", result["message"])

    def test_alteration_cannot_silently_become_rare(self):
        changed = item(60).replace("Rarity: Magic", "Rarity: Rare")
        backend, _, result = self.run_replay([item(5), changed])
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(backend.actions), 1)
        self.assertIn("Unexpected rarity after alteration", result["message"])

    def test_magic_generated_name_changes_are_allowed(self):
        backend, _, result = self.run_replay([item(5), item(60).replace("Healthy Iron Ring", "Vigorous Iron Ring")])
        self.assertEqual(result["status"], "success")

    def test_known_normal_base_remains_in_magic_name(self):
        normal = "Item Class: Rings\nRarity: Normal\nIron Ring\n--------\nItem Level: 84\n"
        backend, _, result = self.run_replay([normal, item(60).replace("Iron Ring", "Coral Ring")])
        self.assertEqual(result["status"], "error")
        self.assertEqual(backend.actions[0][0], "transmutation")
        self.assertIn("known item base", result["message"])

    def test_normal_superior_prefix_is_not_part_of_base_identity(self):
        normal = "Item Class: Rings\nRarity: Normal\nSuperior Iron Ring\n--------\nItem Level: 84\n"
        backend, _, result = self.run_replay([normal, item(60)])
        self.assertEqual(result["status"], "success")

    def test_rarity_transition_contracts(self):
        magic = parse_item(item(5))
        rare = parse_item(item(15).replace("Rarity: Magic\nHealthy Iron Ring", "Rarity: Rare\nDoom Coil\nIron Ring"))
        normal = parse_item("Item Class: Rings\nRarity: Normal\nIron Ring\n--------\nItem Level: 84\n")
        for action, before, after in [("transmutation", normal, magic), ("regal", magic, rare),
                                      ("scouring", rare, normal), ("scouring", magic, normal),
                                      ("chaos", rare, rare), ("alteration", magic, magic)]:
            with self.subTest(action=action, before=before.rarity):
                _validate_transition(before, after, action)
        for action, before, after in [("transmutation", normal, normal), ("regal", magic, magic),
                                      ("scouring", rare, rare), ("chaos", rare, magic),
                                      ("alteration", magic, rare)]:
            with self.subTest(action=action, invalid=True):
                with self.assertRaisesRegex(BackendError, "Unexpected rarity"):
                    _validate_transition(before, after, action)

    def test_scouring_fractured_item_keeps_only_fractures(self):
        before = parse_item(item(5, suffix=True).replace("Rarity: Magic", "Rarity: Rare").replace("maximum Life", "maximum Life (fractured)"))
        after = parse_item(item(5).replace("maximum Life", "maximum Life (fractured)"))
        _validate_transition(before, after, "scouring")
        with self.assertRaisesRegex(BackendError, "only known fractured"):
            _validate_transition(before, parse_item(item(5, suffix=True).replace("maximum Life", "maximum Life (fractured)")), "scouring")

    def test_backend_failure_is_reported_and_released(self):
        class Broken(ReplayBackend):
            def read_item(self, position=None):
                raise BackendError("Clipboard unavailable")
        backend = Broken([item(5)])
        events = []
        result = run_craft(backend, RECIPE, [], SETTINGS, on_event=events.append)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["message"], "Clipboard unavailable")
        self.assertTrue(backend.released)
        self.assertEqual([e["type"] for e in events][-2:], ["log", "done"])

    def test_cleanup_failure_cannot_report_success(self):
        class BrokenCleanup(ReplayBackend):
            def release_all(self):
                raise BackendError("Fake release failure")
        backend = BrokenCleanup([item(60)])
        events = []
        result = run_craft(backend, RECIPE, [], SETTINGS, on_event=events.append)
        self.assertEqual(result["status"], "error")
        self.assertIn("Input cleanup failed", result["message"])
        self.assertEqual(sum(e["type"] == "done" for e in events), 1)


class WindowsPureTests(unittest.TestCase):
    def setUp(self):
        # No test in this class may reach the real Win32 loader or input APIs.
        self.api_block = patch("craftingexile.windows._api", side_effect=AssertionError("Real Win32 access in unit test"))
        self.keys_block = patch("craftingexile.windows.key_pressed", return_value=False)
        self.api_block.start(); self.keys_block.start()
        self.addCleanup(self.api_block.stop); self.addCleanup(self.keys_block.stop)

    def test_stack_identity_and_number(self):
        text = "Rarity: Currency\nOrb of Alteration\n--------\nStack Size: 4,861/5,000\n"
        self.assertEqual(WindowsBackend._stack_count(text, "alteration"), 4861)
        with self.assertRaises(BackendError):
            WindowsBackend._stack_count(text, "regal")

    def test_unreadable_stack_is_an_error_not_zero(self):
        with self.assertRaisesRegex(BackendError, "stack size"):
            WindowsBackend._stack_count("Orb of Alteration\n", "alteration")

    def test_locale_grouped_currency_stacks(self):
        for separator in (",", ".", " ", "\u00a0", "\u202f"):
            for count, expected in (("2" + separator + "877", 2877),
                                    ("1" + separator + "234" + separator + "567", 1234567)):
                with self.subTest(separator=separator, count=count):
                    text = "Rarity: Currency\r\nOrb of Alteration\r\nStack Size: " + count + "/20\r\n"
                    self.assertEqual(WindowsBackend._stack_count(text, "alteration"), expected)
        self.assertEqual(WindowsBackend._stack_count("Orb of Alteration\nStack Size: 0/5.000\n", "alteration"), 0)

    def test_malformed_stack_counts_are_rejected(self):
        for value in ("2.87/20", "2,87/20", "1,234.567/20", "1..234/20",
                      "-2/20", "2/0", "2/20 junk", "2/2.5", "2/20/30"):
            with self.subTest(value=value), self.assertRaisesRegex(BackendError, "stack size"):
                WindowsBackend._stack_count("Orb of Alteration\nStack Size: " + value + "\n", "alteration")

    def test_currency_substring_does_not_pass_identity(self):
        with self.assertRaises(BackendError):
            WindowsBackend._stack_count("Replica Orb of Alteration\nStack Size: 1/20", "alteration")

    def test_negative_screen_coordinates_supported(self):
        self.assertEqual(_point([-1700, 609]), (-1700, 609))

    def test_input_structure_native_size_on_windows(self):
        import os
        if os.name == "nt":
            self.assertEqual(ctypes.sizeof(INPUT), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)

    def test_bad_currency_positions_never_send_input(self):
        backend = WindowsBackend(SETTINGS, {}, (1, 2))
        with patch.object(backend, "_check"), patch.object(backend, "_send") as send:
            with self.assertRaises(BackendError):
                backend.apply_currency("alteration")
            send.assert_not_called()

    def test_alternate_stack_after_unreadable_first_stack(self):
        backend = WindowsBackend({**SETTINGS, "hold_shift": False}, {"alteration": {"positions": [(1, 2), (3, 4)]}}, (8, 9))
        copies = ["Nothing here", "Orb of Alteration\nStack Size: 3/20"]
        with patch.object(backend, "_check"), patch.object(backend, "_copy", side_effect=copies), \
                patch.object(backend, "_move") as move, patch.object(backend, "_click") as click, \
                patch.object(backend, "release_all"):
            backend.apply_currency("alteration")
            self.assertEqual(move.call_args_list[0].args, ((3, 4),))
            self.assertEqual(click.call_args_list[0].args, ("right", (3, 4)))
            self.assertEqual(click.call_args_list[1].args, ("left", (8, 9)))

    def test_all_unreadable_stacks_never_click(self):
        backend = WindowsBackend(SETTINGS, {"alteration": {"positions": [(1, 2), (3, 4)]}}, (8, 9))
        with patch.object(backend, "_check"), patch.object(backend, "_copy", return_value="Bad"), \
                patch.object(backend, "_click") as click:
            with self.assertRaisesRegex(BackendError, "No usable"):
                backend.apply_currency("alteration")
            click.assert_not_called()

    def test_cancel_during_copy_does_not_try_alternate(self):
        backend = WindowsBackend(SETTINGS, {"alteration": {"positions": [(1, 2), (3, 4)]}}, (8, 9))
        with patch.object(backend, "_check"), patch.object(backend, "_copy", side_effect=CraftCancelled("Stop")) as copy, \
                patch.object(backend, "_click") as click:
            with self.assertRaises(CraftCancelled):
                backend.apply_currency("alteration")
            self.assertEqual(copy.call_count, 1)
            click.assert_not_called()

    def test_copy_releases_every_pressed_key_after_cancellation(self):
        backend = WindowsBackend(SETTINGS, {}, (1, 2))
        sent = []
        def key(code, down):
            sent.append((code, down))
            (backend._held_keys.add if down else backend._held_keys.discard)(code)
        fake_api = SimpleNamespace(user32=SimpleNamespace(GetClipboardSequenceNumber=lambda: 1))
        with patch("craftingexile.windows._api", return_value=fake_api), \
                patch.object(backend, "_move"), patch.object(backend, "_clipboard_clear"), \
                patch.object(backend, "_check"), patch.object(backend, "_check_cursor"), \
                patch.object(backend, "_check_modifiers"), patch.object(backend, "_key", side_effect=key), \
                patch.object(backend, "_wait", side_effect=CraftCancelled("Stop")):
            with self.assertRaises(CraftCancelled):
                backend._copy((1, 2), advanced=True)
        self.assertEqual(sent, [(0x11, True), (0x12, True), (ord("C"), True),
                                (ord("C"), False), (0x12, False), (0x11, False)])
        self.assertFalse(backend._held_keys)

    def test_no_fresh_clipboard_is_explicit_error(self):
        backend = WindowsBackend({**SETTINGS, "clipboard_timeout": 0}, {}, (1, 2))
        fake_api = SimpleNamespace(user32=SimpleNamespace(GetClipboardSequenceNumber=lambda: 1))
        with patch("craftingexile.windows._api", return_value=fake_api), \
                patch.object(backend, "_move"), patch.object(backend, "_clipboard_clear"), \
                patch.object(backend, "_check"), patch.object(backend, "_check_cursor"), \
                patch.object(backend, "_check_modifiers"), patch.object(backend, "_key"), \
                patch.object(backend, "_wait"):
            with self.assertRaisesRegex(BackendError, "No fresh item text"):
                backend._copy((1, 2), advanced=True)


if __name__ == "__main__":
    unittest.main()
