"""One supervised craft, with pinned product definitions and durable spend limits."""
import copy

from .core import Decision
from .inventory import now
from .inventory_catalog import match_item, validate_assignment
from .inventory_transfer import fingerprint, LiveChecks
from .runner import run_craft
from .storage import CURRENCIES, default_state
from .windows import WindowsBackend, BackendError, CraftCancelled, routine_log
from .workflow_actions import STABLE_CRAFT_TIMINGS
from .workflow_perf import NULL, perf_of
from .inventory_reader import copy_mode


CRAFT_LOG_LIMIT = 400


def default_config():
    caps = dict(transmutation=5, alteration=50, augmentation=20, regal=5, scouring=5)
    return dict(total_limit=100, currencies={key: dict(positions=[], limit=caps.get(key, 0)) for key in CURRENCIES})


def pin_assignment(state, session, recipe_id):
    catalog = copy.deepcopy(state["catalog"])
    assignment = next(r for r in catalog["recipes"] if r["id"] == recipe_id)
    validate_assignment(assignment, catalog["products"])
    match = next(r for r in match_item(session["raw"], catalog)["recipes"] if r["id"] == recipe_id)
    if match["reasons"]:
        raise ValueError("The selected recipe does not accept this base")
    recipe = assignment["recipe"]
    if recipe.get("mode") != "regal" and recipe.get("method", "alteration") not in ("alteration", "chaos", "alchemy"):
        raise ValueError("Cluster Workflow supports Alteration, Regal, Chaos, or Alchemy recipes")
    session.update(purpose="craft", assignment=assignment, catalog=catalog)


def product_decision(session, raw, decision):
    match = match_item(raw, session["catalog"])
    if match["ambiguous"] and not match["excluded"]:
        return Decision("stop", "Multiple products match. Review the product definitions before continuing")
    if match["product_id"]:
        if match["product_id"] in session["assignment"]["products"]:
            if decision.action == "exalted" and decision.keeps_result:
                return decision
            product = next(p for p in match["products"] if p["id"] == match["product_id"])
            definition = next(p for p in session['catalog']['products'] if p['id'] == product['id'])
            if definition.get('generated_from'):
                # A later recipe edit must not let an older product definition
                # override the currently pinned final conditions.
                from .cluster_products import final_conditions
                from .core import evaluate, parse_item
                final = final_conditions(session['assignment']['recipe'])
                item = parse_item(raw)
                if item.rarity != final['rarity'] or not evaluate(item, final['rules'], final['target'], final['use_groups']).matched:
                    return decision if decision.action != 'success' else Decision('stop', 'Review this product after the recipe change')
            return Decision("success", "Product matched: " + product["name"])
        return Decision("stop", "A different defined product matched. Item kept for manual review")
    if decision.action == "success":
        if session["assignment"]["recipe"].get("allow_scour"):
            return Decision("scouring", "Recipe weight matched, but no desired product matched. Restarting with Scouring")
        return Decision("stop", "Recipe weight matched, but no desired product matched. Scouring is disabled")
    return decision


def validate_config(config):
    total = config.get("total_limit")
    if type(total) is not int or not 0 <= total <= 100000:
        raise ValueError("Set a total currency limit between 0 and 100000; 0 means unlimited")
    for key, entry in config.get("currencies", {}).items():
        if key not in CURRENCIES or type(entry.get("limit")) is not int or not 0 <= entry["limit"] <= 100000:
            raise ValueError("Currency limits must be whole numbers; 0 disables that currency")
        for point in entry.get("positions", []):
            if not isinstance(point, (list, tuple)) or len(point) != 2 or any(type(v) is not int for v in point):
                raise ValueError("Currency positions must contain two whole-number coordinates")
        if entry["limit"] and not entry.get("positions"):
            raise ValueError(f"Capture a position for {CURRENCIES[key][0]}, or set its limit to 0")


class CraftBackend(WindowsBackend):
    def __init__(self, settings, currencies, point, stop_event, before_action, expected, log):
        super().__init__(settings, currencies, point, stop_event, log)
        self.before_action = before_action
        self.expected = expected
        self.first_read = True

    def read_item(self, position=None):
        if tuple(position or self.item_position) != self.item_position:
            raise BackendError("Only the staged inventory item may be crafted")
        raw = super().read_item(position)
        if self.first_read:
            if fingerprint(raw) != self.expected:
                raise BackendError("The inventory item differs from the staged base. No currency was applied")
            self.first_read = False
        return raw

    def apply_currency(self, key, position=None):
        if self.first_read or tuple(position or self.item_position) != self.item_position:
            raise BackendError("Read and verify the staged item before applying currency")
        self.before_action(key)  # Persist the attempt before any currency selection or click.
        return super().apply_currency(key, position)


def craft_one(state, stop_event, persist, emit=lambda event: None, backend_factory=CraftBackend, preflight=None, config_override=None, yield_check=None):
    session = state["transfer_session"]
    if session.get("purpose") != "craft" or session["phase"] != "staged":
        raise ValueError("Stage a base in Craft one item mode first")
    if session.get('advanced_copy', copy_mode(state)) != copy_mode(state):
        raise ValueError('The item-copy setting changed during this job. Restore it before continuing')
    config = copy.deepcopy(config_override if config_override is not None else state.get("craft_config", default_config()))
    validate_config(config)
    if (session["setup"] != state["transfer_setup"] or session["grid"] != state["grid"]
            or session["reference_id"] != state.get("empty_reference", {}).get("id")):
        raise ValueError("Calibration changed. Recover the item manually before another test")
    recipe = session["assignment"]["recipe"]
    validate_assignment(session["assignment"], session["catalog"]["products"])
    settings = default_state()["settings"]
    settings.update(start_delay=0, stop_hotkey="F8", max_actions=config["total_limit"],
                    allow_unlimited_actions=config['total_limit']==0,
                    currency_limit=config["total_limit"], advanced_copy=copy_mode(state), random_click_position=False,
                    clipboard_delay=.1, clipboard_timeout=1.2, **STABLE_CRAFT_TIMINGS)
    craft = dict(started=now(), limits=config, attempts={}, counts={}, log=[], final_raw="", pending=None)
    session["craft"] = craft
    perf = NULL  # Replaced by the backend's recorder once it exists.

    def event(event):
        kind = event["type"]
        if kind == "log":
            craft["log"].append(dict(time=now(), message=event["message"]))
            if len(craft["log"]) > CRAFT_LOG_LIMIT:
                del craft["log"][:-CRAFT_LOG_LIMIT]  # Recent lines only; saved every action.
        elif kind == "item":
            # Not saved here: the next save (before the next currency click,
            # or when the craft ends) records it. Until then the journal keeps
            # the previous action as pending, and recovery copies the item
            # fresh in either case. Attempts are always saved before a click.
            craft["final_raw"] = event["text"]
            craft["pending"] = None
        elif kind == "count":
            craft["counts"] = event["counts"]
        emit(event)

    def before_action(key):
        entry = config["currencies"].get(key, {})
        limit = entry.get("limit", 0)
        used = craft["attempts"].get(key, 0)
        if config["total_limit"] and sum(craft["attempts"].values()) >= config["total_limit"]:
            raise CraftCancelled("Total currency limit reached; item left in inventory")
        if not entry.get('unlimited',False) and (not limit or used >= limit):
            if entry.get('session_limit',0)>0:
                spent=entry.get('prior_attempts',0)+used
                raise CraftCancelled(f"{CURRENCIES.get(key, (key,))[0]} limit reached ({spent}/{entry['session_limit']} session attempts). Change it in Workflow > Limits; item left in inventory")
            raise CraftCancelled(f"{CURRENCIES.get(key, (key,))[0]} limit reached ({limit}); item left in inventory")
        craft["attempts"][key] = used + 1
        craft["pending"] = key
        # The attempt is saved before any currency selection or click.
        with perf.time("craft.save.before_currency"):
            persist(state)

    def backend_log(text):
        event(dict(type="log", message=text, **({"detail": True} if routine_log(text) else {})))

    backend = backend_factory(settings, config["currencies"], tuple(state["transfer_setup"]["point"]),
                              stop_event, before_action, session["fingerprint"], backend_log)
    perf = perf_of(backend)
    try:
        if preflight:
            preflight(state, backend)
        else:
            from .inventory_capture import game_rect
            LiveChecks(state, backend).validate()
            backend._check(backend.item_position)
            if game_rect() != state["empty_reference"]["window_rect"]:
                raise BackendError("The game window moved. Recalibrate before crafting")
        session["phase"] = "crafting"
        persist(state)
        def decision_hook(item, raw, decision):
            decision=product_decision(session,raw,decision)
            if decision.action not in ('success','stop') and yield_check and yield_check():
                return Decision('yield','Price check or listing due; craft saved before the next currency action')
            return decision
        result = run_craft(backend, recipe, [backend.item_position], settings, stop_event, event,
                           decision_hook=decision_hook)
        craft["result"] = result
        if result['status']=='yielded':
            raw=backend.read_item(backend.item_position)
            if fingerprint(raw)!=fingerprint(craft['final_raw']):
                raise BackendError('Item changed during price-check handoff; no navigation attempted')
            session.update(phase='price_pause',raw=raw,fingerprint=fingerprint(raw),price_pause=True)
        elif result["status"] != "success":
            session["phase"] = "craft_stopped"
        else:
            # The runner has released the currency selection. Independently copy
            # the result again before changing the transfer's expected identity.
            raw = backend.read_item(backend.item_position)
            match = match_item(raw, session["catalog"])
            if (fingerprint(raw) != fingerprint(craft["final_raw"]) or not match["product_id"]
                    or match["product_id"] not in session["assignment"]["products"]):
                raise BackendError("The final product could not be verified. Leave it in inventory for review")
            product = next(p for p in match["products"] if p["id"] == match["product_id"])
            craft.update(product=product, final_raw=raw)
            session.update(phase="product_ready", raw=raw, fingerprint=fingerprint(raw))
        craft["finished"] = now()
        session["events"].append(dict(time=now(), phase=session["phase"], message=("Verified product: " + craft["product"]["name"] if session["phase"] == "product_ready" else result["message"])))
        persist(state)
        return result
    except Exception as exc:
        session["phase"] = "craft_stopped"
        craft.update(error=str(exc), finished=now())
        try:
            persist(state)
        except Exception:
            pass
        raise
    finally:
        backend.release_all()
