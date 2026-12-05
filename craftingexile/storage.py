from __future__ import annotations

import copy
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

CURRENCIES = {
    "transmutation": ("Orb of Transmutation", "transmuButton"),
    "alteration": ("Orb of Alteration", "altButton"),
    "augmentation": ("Orb of Augmentation", "augButton"),
    "regal": ("Regal Orb", "regalButton"),
    "scouring": ("Orb of Scouring", "scouringButton"),
    "alchemy": ("Orb of Alchemy", "alchemyButton"),
    "chaos": ("Chaos Orb", "chaosButton"),
    "exalted": ("Exalted Orb", "exalButton"),
    "annulment": ("Orb of Annulment", "annulButton"),
    "blessed": ("Blessed Orb", "blessedBtn"),
    "ichor": ("Eldritch Ichor", "ichorButton"),
    "ember": ("Eldritch Ember", "emberButton"),
}
METHODS = [("Magic · Alteration", "alteration"), ("Rare · Chaos", "chaos"),
           ("Rare · Scouring + Alchemy", "alchemy"), ("Implicit · Blessed", "blessed"),
           ("Implicit · Eldritch Ichor", "ichor"), ("Implicit · Eldritch Ember", "ember")]
ORIGINAL_METHODS = {0: "alteration", 1: "ichor", 2: "ember", 6: "chaos", 7: "alchemy", 10: "blessed"}


def asset_path(name):
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return root / "assets" / name


def data_path():
    override = os.environ.get("CRAFTINGEXILE_DATA_DIR")
    if override:
        return Path(override)
    return (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent.parent) / "userdata"


def default_recipe():
    return {"mode": "basic", "method": "alteration", "rules": [], "magic_rules": [],
            "rare_rules": [], "group_rules": [], "weight_rules": [], "target_weight": 1, "magic_target_weight": 1,
            "rare_target_weight": 1, "use_groups": False, "regal_group": False,
            "use_augment": True, "always_augment": False, "aug_before_regal": False, "allow_scour": False,
            "exalt": False, "exalt_min": 1, "exalt_affix": "any", "exalt_upgrade": False,
            "annul": False, "annul_min": 1}


def default_state():
    return {"version": 1, "settings": {"click_delay": .08, "clipboard_delay": .15,
            "move_delay": .05, "start_delay": 3, "random_delay": False,
            "hold_shift": True, "hold_alt_currency": False,
            "advanced_copy": False,
            "random_click_position": False, "click_radius": 3,
            "target_title": "Path of Exile", "max_actions": 1000,
            "currency_limit": 1000, "start_hotkey": "F6", "stop_hotkey": "F8",
            "chain_hotkey": "F7", "always_on_top": False, "sound": True,
            "color_theme": "swiss_alabaster"},
            "currencies": {k: {"positions": [], "limit": 0} for k in CURRENCIES},
            "item_position": None,
            "chain_area": {"left": 0, "top": 0, "width": 600, "height": 300, "columns": 12, "rows": 5},
            "chain_positions": [], "recipe": default_recipe(), "presets": {}, "last_preset": ""}


REPLACE_RETRY_SECONDS = 1.0
_save_local = threading.local()


def atomic_json(path, value, retry_seconds=REPLACE_RETRY_SECONDS, sleep=time.sleep, clock=time.monotonic, compact=False):
    """Write a temporary file, then replace the target in one step.

    Windows refuses the write or replace while another program (for example
    an antivirus or indexing scan) briefly has either file open. Such refusals
    are retried for at most ``retry_seconds``; the target is always either the
    old or the new complete file. Any other error, or a refusal that outlasts
    the budget, is raised as before. Returns the number of retries.
    ``compact`` writes without indentation (smaller and faster; same content).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    text = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) if compact
            else json.dumps(value, ensure_ascii=False, indent=2))
    deadline = clock() + max(0.0, float(retry_seconds))
    delay, retries = 0.01, 0
    _save_local.retries = 0
    while True:
        try:
            temp.write_text(text, encoding="utf-8")
            os.replace(temp, path)
            _save_local.retries = retries
            return retries
        except PermissionError:
            if clock() + delay > deadline:
                _save_local.retries = retries
                raise
            sleep(delay)
            retries += 1
            delay = min(0.1, delay * 2)


def last_save_retries():
    """Retries used by this thread's most recent atomic_json call, read once."""
    retries = getattr(_save_local, "retries", 0)
    _save_local.retries = 0
    return retries


def load_state():
    state = default_state()
    path = data_path() / "state.json"
    if path.exists():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for k in state:
                if k in saved:
                    if k in ("settings", "currencies", "recipe", "chain_area"):
                        state[k].update(saved[k])
                    else:
                        state[k] = saved[k]
        except (ValueError, TypeError, AttributeError):
            # Retain a broken file for inspection before creating a new state.
            import shutil
            shutil.copy2(path, path.with_suffix(".invalid.json"))
    else:
        p = asset_path("basic_presets.json")
        if p.exists():
            for name, old in json.loads(p.read_text(encoding="utf-8")).items():
                state["presets"][name] = import_recipe(old)
        if "MIN LIFE" in state["presets"]:
            state["recipe"] = copy.deepcopy(state["presets"]["MIN LIFE"])
            state["last_preset"] = "MIN LIFE"
    return state


def save_state(state):
    atomic_json(data_path() / "state.json", state)


def legacy_rows(rows):
    if not isinstance(rows, list):
        raise ValueError("Legacy modifier table must be a list of rows.")
    result = []
    for row in rows:
        if isinstance(row, dict) and "text" in row:
            result.append({k: copy.deepcopy(v) for k, v in row.items()
                           if k in ("text", "value", "tier", "weight", "affix", "group")})
        elif isinstance(row, list) and 1 <= len(row) <= 5 and isinstance(row[0], str) and row[0].strip():
            if any(isinstance(v, (list, dict)) for v in row):
                raise ValueError("Unverified legacy group representation; recreate the groups in this app.")
            padded = row + [""] * max(0, 5-len(row))
            result.append({"text": str(padded[0]), "value": str(padded[1]),
                           "tier": str(padded[2]), "weight": str(1 if padded[3] in ("", None) else padded[3]),
                           "affix": str(padded[4]), "group": 1})
        else:
            raise ValueError("Unverified legacy modifier/group row; recreate it in this app.")
    return result


def import_recipe(raw):
    if not isinstance(raw, dict):
        raise ValueError("A recipe must be a JSON object.")
    recipe = default_recipe()
    if "mode" in raw:
        if raw["mode"] not in ("basic", "regal"):
            raise ValueError("Unknown recipe mode.")
        recipe.update({k: copy.deepcopy(v) for k, v in raw.items() if k in recipe or k == "unsupported_method"})
        return recipe
    regal_keys = {"comboBox_rare_regal_tab", "tablemagicRWidget", "tablerareRWidget", "tablegroupRWidget"}
    if regal_keys.intersection(raw):
        method = int(raw.get("comboBox_rare_regal_tab", 0))
        if method not in (0, 1):
            raise ValueError("Unknown legacy Regal method.")
        if method == 1 or raw.get("tablegroupRWidget"):
            raise ValueError("Legacy Regal group separators are unverified; recreate the groups in this app. Native group recipes can be imported.")
        recipe.update(mode="regal", magic_rules=legacy_rows(raw.get("tablemagicRWidget", [])),
                      rare_rules=legacy_rows(raw.get("tablerareRWidget", [])),
                      magic_target_weight=float(raw.get("weightMagic") or 1),
                      rare_target_weight=float(raw.get("weightRare") or 1),
                      use_augment=bool(raw.get("augcheckBox", False)),
                      aug_before_regal=bool(raw.get("augcheckBox_2", False)),
                      exalt=bool(raw.get("exalcheckBox", False)),
                      annul=bool(raw.get("anulcheckBox", False)),
                      exalt_min=float(raw.get("exalEdit") or 0),
                      annul_min=float(raw.get("anulEdit") or 0))
        return recipe
    if not {"comboBox_basicCraft", "tableWidget", "basic_radioButton"}.intersection(raw):
        raise ValueError("This JSON is not a recognized recipe.")
    if raw.get("checkBox_29", False):
        raise ValueError("Legacy Basic group separators are unverified; recreate the groups in this app. Native group recipes can be imported.")
    method = int(raw.get("comboBox_basicCraft", 0))
    recipe.update(method=ORIGINAL_METHODS.get(method, "unsupported"),
                  rules=legacy_rows(raw.get("tableWidget", [])),
                  target_weight=float(raw.get("totalWeightInput") or 1),
                  use_groups=bool(raw.get("checkBox_29", False)),
                  use_augment=bool(raw.get("auguse_checkbox", True)),
                  always_augment=bool(raw.get("checkBox_26", False)),
                  exalt=bool(raw.get("checkBox_exalbasic", False)),
                  annul=bool(raw.get("checkBox_annulbasic", False)),
                  exalt_min=float(raw.get("lineEdit_25") or 0),
                  annul_min=float(raw.get("lineEdit_26") or 0))
    if method not in ORIGINAL_METHODS:
        recipe["unsupported_method"] = method
    return recipe


def import_original_config(state, raw, profile_name=None):
    if not isinstance(raw, dict):
        raise ValueError("Crafter configuration must be a JSON object.")
    profiles = raw.get("User Profile", {})
    if not isinstance(profiles, dict):
        raise ValueError("Crafter profiles must be an object.")
    name = profile_name or raw.get("Current User Profile", "Default")
    if name not in profiles:
        raise ValueError("No matching profile in Crafter configuration.")
    profile = profiles[name]
    if not isinstance(profile, dict):
        raise ValueError("Selected Crafter profile must be an object.")
    # Validate a staged copy, so a malformed point or setting cannot partly
    # replace a working calibration. Import only explicitly supported fields.
    staged = copy.deepcopy(state)
    def point(value):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError("Each calibrated position must contain x and y.")
        try:
            return [int(v) for v in value]
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("Calibrated coordinates must be finite numbers.") from exc

    def finite(value, field, low, high):
        try:
            number = float(value)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid {field}.") from exc
        if not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f"{field} must be between {low} and {high}.")
        return number

    positions = profile.get("Currency position", {})
    if not isinstance(positions, dict):
        raise ValueError("Currency positions must be an object.")
    for key, (_, old_key) in CURRENCIES.items():
        keys = [old_key]
        if profile.get("Use 2nd currency", False):
            if key == "alteration": keys += [f"alt{i}_button" for i in range(2, 10)]
            if key == "augmentation": keys += [f"augButton{i}" for i in range(2, 7)]
            if key in ("exalted", "annulment"): keys += [f"{old_key}{i}" for i in range(2, 10)]
            if key == "chaos": keys += [f"chaosButton_{i}" for i in range(2, 6)]
            if key in ("scouring", "alchemy"): keys += [f"{old_key}_{i}" for i in range(2, 4)]
        pts = []
        for k in keys:
            if k in positions:
                p = point(positions[k])
                if p not in pts:
                    pts.append(p)
        staged["currencies"][key]["positions"] = pts
    item = positions.get("itemButton")
    staged["item_position"] = point(item) if item is not None else None
    area = profile.get("Chain position", [])
    if area:
        if not isinstance(area, list) or len(area) != 6:
            raise ValueError("Chain position must contain left, top, width, height, columns and rows.")
        try:
            values = list(map(int, area))
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("Chain dimensions must be finite numbers.") from exc
        if values[2] <= 0 or values[3] <= 0 or not 1 <= values[4] <= 24 or not 1 <= values[5] <= 24:
            raise ValueError("Chain area must have positive dimensions and 1–24 rows/columns.")
        staged["chain_area"] = dict(zip(("left", "top", "width", "height", "columns", "rows"), values))
    points = profile.get("Chain area", [])
    if not isinstance(points, list):
        raise ValueError("Chain area positions must be a list.")
    staged["chain_positions"] = [point(p) for p in points]
    delays = profile.get("doublespinbox_data", profile.get("doublespinbox", {}))
    if not isinstance(delays, dict):
        raise ValueError("Crafter delay settings must be an object.")
    for old_key, key, low, high in (("doubleSpinBox", "click_delay", .01, 5),
                                   ("doubleSpinBox_3", "start_delay", 0, 30),
                                   ("postMoveDelayDoubleSpinBox", "move_delay", .01, 5)):
        if old_key in delays:
            staged["settings"][key] = finite(delays[old_key], key, low, high)
    switches = profile.get("checkbox", {})
    if not isinstance(switches, dict):
        raise ValueError("Crafter checkbox settings must be an object.")
    for old_key, key in (("randomdelay_checkbox", "random_delay"), ("sound_checkbox", "sound"),
                         ("checkBox_5011", "hold_alt_currency"), ("randomAreaCheckbox", "random_click_position")):
        if old_key in switches:
            if not isinstance(switches[old_key], bool):
                raise ValueError(f"Invalid checkbox value for {old_key}.")
            staged["settings"][key] = switches[old_key]
    # Keep this app's hotkeys: the original Crafter may still be running and
    # its F1/F2 bindings must not start or stop two applications at once.
    state.clear()
    state.update(staged)
    return name
