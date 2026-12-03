import copy
import unittest

from craftingexile.merchant_listing import (new_listing, price_spec, item_fingerprint,
    transfer_one, verify_price, validate_session)
from craftingexile.windows import BackendError
from test_inventory import cluster
from test_inventory_plan import state_for_plan
from test_inventory_merchant import config


def state_for_listing():
    state = state_for_plan()
    state["transfer_setup"] = dict(point=[1000, 500], neutral=[900, 300])
    state["merchant"] = config()
    state["merchant"]["snapshot"] = dict(state="Scan finished", records=[])
    raw = cluster(["Life from Death", "Blessed Rebirth"])
    state["snapshots"]["4"]["records"][0].update(raw=raw, status="Read")
    state["merchant_listing"] = new_listing(state, 1, 1, "2.5", "divine")
    return state


class World:
    def __init__(self, state):
        self.raw = state["merchant_listing"]["raw"]
        self.items = {tuple(state["merchant_listing"]["source"]["point"]): self.raw}
        self.held = None
        self.events = []
        self.fail = ""

    def panel(self, leg):
        if self.fail == "panel": raise BackendError("wrong panel")

    def read(self, point):
        return self.items.get(tuple(point), "")

    def assert_no_text(self, point):
        if self.read(point): raise BackendError("occupied")

    def empty(self, loc):
        if self.read(loc["point"]): raise BackendError("not empty")

    def click_item(self, point):
        point = tuple(point)
        self.events.append(("click", point))
        if self.fail == "pickup": raise BackendError("uncertain input")
        if self.held:
            self.items[point], self.held = self.held, None
        else:
            self.held = self.items.pop(point)

    def save(self, state):
        self.events.append(("save", state["merchant_listing"]["phase"]))


class ListingTests(unittest.TestCase):
    def test_one_item_four_clicks_with_durable_intent_and_no_repeat(self):
        state = state_for_listing()
        world = World(state)
        transfer_one(state, "stage", world, world, world.save)
        self.assertEqual(state["merchant_listing"]["phase"], "staged")
        transfer_one(state, "place", world, world, world.save)
        self.assertEqual(state["merchant_listing"]["phase"], "dialog_pending")
        self.assertEqual(world.items, {(-3081, 214): world.raw})
        self.assertIsNone(world.held)
        self.assertEqual(sum(e[0] == "click" for e in world.events), 4)
        for i, event in enumerate(world.events):
            if event[0] == "click": self.assertEqual(world.events[i-1][0], "save")
        with self.assertRaises(ValueError): transfer_one(state, "place", world, world, world.save)

    def test_wrong_panel_source_occupied_destination_and_changed_route_do_not_click(self):
        for cause in ("panel", "source", "occupied", "route", "calibration"):
            state = state_for_listing()
            world = World(state)
            if cause == "panel": world.fail = "panel"
            elif cause == "source": world.items[(100, 100)] = "different"
            elif cause == "occupied": world.items[(1000, 500)] = "other item"
            elif cause == "route": state["merchant_listing"]["destination"]["point"][0] += 1
            else: state["merchant"]["grid"]["first"][0] += 1
            with self.assertRaises(BackendError): transfer_one(state, "stage", world, world, world.save)
            self.assertFalse(any(e[0] == "click" for e in world.events), cause)

    def test_uncertain_pickup_stops_without_placement_or_retry(self):
        state = state_for_listing()
        world = World(state)
        world.fail = "pickup"
        with self.assertRaises(BackendError): transfer_one(state, "stage", world, world, world.save)
        self.assertEqual(state["merchant_listing"]["phase"], "attention")
        with self.assertRaises(ValueError): transfer_one(state, "stage", world, world, world.save)
        self.assertEqual(sum(e[0] == "click" for e in world.events), 1)

    def test_price_readback_requires_same_item_and_exact_currency_value(self):
        for suffix, valid in (("~b/o 2.5 divine", True), ("~b/o 5/2 divine", True),
                              ("~b/o 2.5 chaos", False), ("~b/o 25 divine", False), ("", False)):
            state = state_for_listing()
            state["merchant_listing"]["phase"] = "price_submit_pending"
            raw = state["merchant_listing"]["raw"].rstrip() + "\n--------\nNote: " + suffix
            if valid:
                verify_price(state, raw, lambda s: None)
                self.assertEqual(state["merchant_listing"]["phase"], "complete")
            else:
                with self.assertRaises(BackendError): verify_price(state, raw, lambda s: None)
                self.assertEqual(state["merchant_listing"]["phase"], "price_unverified")
        state = state_for_listing()
        state["merchant_listing"]["phase"] = "price_editing"
        wrong = cluster(["Life from Death", "Blessed Rebirth"]).replace("Item Level: 83", "Item Level: 82")
        # A real affix change must not be hidden by removing a trailing price note.
        wrong = wrong.replace("Blessed Rebirth", "Another Notable") + "\n--------\nNote: ~b/o 2.5 divine"
        with self.assertRaises(BackendError): verify_price(state, wrong, lambda s: None)

    def test_price_input_rejects_zero_negative_expression_and_unknown_currency(self):
        for amount, currency in (("0", "chaos"), ("-2", "divine"), ("2e3", "chaos"), ("2\n3", "divine"), ("1", "mirror")):
            with self.assertRaises(ValueError): price_spec(amount, currency)

    def test_only_finished_products_and_the_merchant_role_can_be_selected(self):
        state = state_for_listing()
        state.pop("merchant_listing")
        state["snapshots"]["4"]["records"][0]["raw"] = cluster(rarity="Normal")
        with self.assertRaises(ValueError): new_listing(state, 1, 1, "1", "chaos")
        state["merchant"]["tab"] = "6"
        with self.assertRaises(ValueError): new_listing(state, 1, 1, "1", "chaos")


if __name__ == "__main__": unittest.main()
