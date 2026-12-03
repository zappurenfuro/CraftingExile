import copy
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from craftingexile.inventory_craft import (CraftBackend, craft_one, default_config, pin_assignment,
                                         product_decision, validate_config)
from craftingexile.inventory_transfer import fingerprint, run_leg
from craftingexile.core import Decision, decide, parse_item
from craftingexile.runner import ReplayBackend
from craftingexile.windows import BackendError
from test_inventory import cluster
from test_inventory_transfer import transfer_state, World


def notable(name):
    return '{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is ' + name


NORMAL = cluster(rarity="Normal")
MAGIC = cluster(rarity="Magic", extra=notable("Life from Death"))
PRODUCT = cluster(rarity="Rare", extra=notable("Life from Death") + "\n" + notable("Blessed Rebirth"))


def craft_state():
    state = transfer_state()
    pin_assignment(state, state["transfer_session"], state["catalog"]["recipes"][0]["id"])
    state["transfer_session"].update(phase="staged", raw=NORMAL, fingerprint=fingerprint(NORMAL))
    config = default_config()
    for entry in config["currencies"].values():
        entry["positions"] = [[50, 50]]
    state["craft_config"] = config
    return state


class Factory:
    def __init__(self, frames):
        self.frames = frames
        self.backend = None
    def __call__(self, settings, currencies, point, stop, before, expected, log):
        class Replay(ReplayBackend):
            def apply_currency(self, key, position=None):
                before(key)
                return super().apply_currency(key, position)
        self.backend = Replay(self.frames, point, currencies, stop)
        return self.backend


class CraftTests(unittest.TestCase):
    def run_craft(self, state=None, frames=None, persist=None, emit=lambda e: None):
        state = state or craft_state()
        factory = Factory(frames or [NORMAL, MAGIC, PRODUCT])
        result = craft_one(state, threading.Event(), persist or (lambda s: None), emit,
                           factory, lambda s, b: None)
        return state, factory.backend, result

    def test_single_item_success_updates_transfer_identity_and_persists_attempts(self):
        saved = []
        state, backend, result = self.run_craft(persist=lambda s: saved.append(copy.deepcopy(s)))
        session = state["transfer_session"]
        self.assertEqual(result["status"], "success")
        self.assertEqual(session["phase"], "product_ready")
        self.assertEqual(session["craft"]["product"]["id"], "life")
        self.assertEqual(session["fingerprint"], fingerprint(PRODUCT))
        self.assertEqual([a[0] for a in backend.actions], ["transmutation", "regal"])
        self.assertEqual(session["craft"]["attempts"], {"transmutation": 1, "regal": 1})
        pending = [s["transfer_session"]["craft"]["pending"] for s in saved]
        self.assertIn("regal", pending)
        self.assertTrue(backend.released)

    def test_zero_means_disabled_and_total_limit_prevents_next_spend(self):
        for cap, total, expected in ((0, 100, 0), (5, 1, 1)):
            state = craft_state()
            state["craft_config"]["currencies"]["transmutation"]["limit"] = cap
            state["craft_config"]["total_limit"] = total
            state, backend, result = self.run_craft(state)
            self.assertEqual(result["status"], "stopped")
            self.assertEqual(len(backend.actions), expected)
            self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")

    def test_storage_cannot_skip_craft(self):
        state = craft_state()
        with self.assertRaises(ValueError):
            run_leg(state, 2, None, None, lambda s: None)

    def test_verified_product_can_be_stored_and_base_cannot_replace_it(self):
        state, _, _ = self.run_craft()
        world = World(state)
        point = tuple(state["transfer_setup"]["point"])
        world.items = {point: PRODUCT}
        run_leg(state, 2, world, world, lambda s: None)
        self.assertEqual(state["transfer_session"]["phase"], "complete")
        self.assertEqual(len(world.clicks), 2)
        state, _, _ = self.run_craft()
        world = World(state)
        world.items = {point: NORMAL}
        with self.assertRaisesRegex(BackendError, "source item differs"):
            run_leg(state, 2, world, world, lambda s: None)
        self.assertFalse(world.clicks)

    def test_cancel_after_one_currency_never_stores_or_spends_again(self):
        state, stop = craft_state(), threading.Event()
        factory = Factory([NORMAL, MAGIC, PRODUCT])
        result = craft_one(state, stop, lambda s: None,
            lambda e: stop.set() if e["type"] == "count" else None, factory, lambda s,b: None)
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(len(factory.backend.actions), 1)
        self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")

    def test_no_automatic_resume_after_stop(self):
        state = craft_state()
        state["transfer_session"]["phase"] = "craft_stopped"
        with self.assertRaises(ValueError):
            self.run_craft(state)

    def test_failure_to_save_intent_does_not_apply_currency(self):
        def persist(state):
            if state["transfer_session"]["craft"]["pending"]:
                raise OSError("disk full")
        state = craft_state()
        factory = Factory([NORMAL, MAGIC, PRODUCT])
        with self.assertRaisesRegex(OSError, "disk full"):
            craft_one(state, threading.Event(), persist, backend_factory=factory, preflight=lambda s,b: None)
        self.assertFalse(factory.backend.actions)
        self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")

    def test_final_reread_mismatch_disables_storage(self):
        factory = Factory([NORMAL, MAGIC, PRODUCT])
        def wrap(*args):
            backend = factory(*args)
            read = backend.read_item
            backend.read_item = lambda p=None: NORMAL if backend.released else read(p)
            return backend
        state = craft_state()
        with self.assertRaisesRegex(BackendError, "final product"):
            craft_one(state, threading.Event(), lambda s: None, backend_factory=wrap, preflight=lambda s,b: None)
        self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")

    def test_invalid_transition_never_accepts_product(self):
        state, backend, result = self.run_craft(frames=[NORMAL, PRODUCT])
        self.assertEqual(result["status"], "error")
        self.assertEqual(len(backend.actions), 1)
        self.assertEqual(state["transfer_session"]["phase"], "craft_stopped")

    def test_product_overrides_weights_and_unwanted_weight_match_is_not_success(self):
        session = craft_state()["transfer_session"]
        self.assertEqual(product_decision(session, PRODUCT, Decision("scouring", "weight low")).action, "success")
        unwanted = cluster(rarity="Rare", extra=notable("Eldritch Inspiration") + "\n" + notable("Wasting Affliction"))
        session["assignment"]["recipe"]["allow_scour"] = True
        self.assertEqual(product_decision(session, unwanted, Decision("success", "weight matched")).action, "scouring")
        session["assignment"]["recipe"]["allow_scour"] = False
        self.assertEqual(product_decision(session, unwanted, Decision("success", "weight matched")).action, "stop")

    def test_ambiguous_and_unlinked_products_are_kept_for_review(self):
        session = craft_state()["transfer_session"]
        session["assignment"]["products"] = []
        self.assertEqual(product_decision(session, PRODUCT, Decision("scouring", "")).action, "stop")
        product = copy.deepcopy(session["catalog"]["products"][0])
        product["id"] = "duplicate"
        session["catalog"]["products"].append(product)
        self.assertEqual(product_decision(session, PRODUCT, Decision("scouring", "")).action, "stop")

    def test_first_live_read_requires_exact_staged_identity(self):
        backend = CraftBackend({}, {}, (100, 100), threading.Event(), lambda k: None, fingerprint(NORMAL), lambda t: None)
        with patch("craftingexile.windows.WindowsBackend.read_item", return_value=MAGIC):
            with self.assertRaisesRegex(BackendError, "differs"):
                backend.read_item((100, 100))
        self.assertTrue(backend.first_read)
        with self.assertRaises(BackendError):
            backend.apply_currency("regal", (100, 100))
        with patch("craftingexile.windows.WindowsBackend.read_item", return_value=NORMAL):
            backend.read_item((100, 100))
        with self.assertRaises(BackendError):
            backend.apply_currency("regal", (200, 100))

    def test_calibration_change_and_missing_positions_block_start(self):
        state = craft_state()
        state["transfer_setup"]["point"] = [500, 100]
        with self.assertRaisesRegex(ValueError, "Calibration"):
            self.run_craft(state)
        with self.assertRaisesRegex(ValueError, "Capture a position"):
            validate_config(default_config())

    def test_recipe_and_product_edits_do_not_change_pinned_session(self):
        state = craft_state()
        state["catalog"]["products"][0]["notables"] = ["Different"]
        state["catalog"]["recipes"][0]["recipe"]["magic_target_weight"] = 99
        state, _, result = self.run_craft(state)
        self.assertEqual(result["status"], "success")

    def test_ui_start_requires_confirmation_and_countdown_can_be_cancelled(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.inventory_app import InventoryWindow
        from craftingexile.storage import atomic_json
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as temp:
            state = craft_state()
            state.pop("empty_reference")  # Pure UI fixture; no game capture.
            path = Path(temp) / "inventory.json"
            atomic_json(path, state)
            window = InventoryWindow(path)
            page = window.craft_page
            self.assertFalse(page.start.isEnabled())
            self.assertFalse(window.transfer_page.second.isEnabled())
            page.confirm.setChecked(True)
            self.assertTrue(page.start.isEnabled())
            page.begin("craft")
            self.assertTrue(page.timer.isActive())
            self.assertIsNone(window.worker)
            self.assertIs(window.navigation.currentWidget(), page)
            window.stop()
            self.assertFalse(page.timer.isActive())
            self.assertFalse(window.busy)
            window.close()


if __name__ == "__main__":
    unittest.main()
