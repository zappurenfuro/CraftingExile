"""Read-only stash observations. No crafting decisions or game inputs here."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import re

from .core import parse_item

VERSION = "0.9.0"
# Saved identifiers name roles, not the order or text of the player's tabs.
TABS = {"3": "Bases", "4": "Results"}


def tab_role(tab):
    return {**TABS, 'currency': 'Currency', '5': 'Merchant',
            'merchant': 'Merchant', 'inventory': 'Inventory'}.get(str(tab), 'Unassigned')


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Grid:
    # Physical screen coordinates of cell centres, not grid edges.
    first: tuple[int, int]
    last: tuple[int, int]
    rows: int = 12
    columns: int = 12

    def validate(self):
        if self.rows != 12 or self.columns != 12:
            raise ValueError("This prototype supports standard 12 by 12 stash tabs")
        dx, dy = self.last[0] - self.first[0], self.last[1] - self.first[1]
        if not (110 <= dx <= 2200 and 110 <= dy <= 2200):
            raise ValueError("Capture the centres of the top-left and bottom-right stash cells")
        if abs(dx - dy) > max(dx, dy) * 0.08:
            raise ValueError("The stash grid must be square. Check both captured cell centres")

    def point(self, row, column):
        if not 1 <= row <= self.rows or not 1 <= column <= self.columns:
            raise ValueError("Cell is outside the stash grid")
        return (round(self.first[0] + (column - 1) * (self.last[0] - self.first[0]) / (self.columns - 1)),
                round(self.first[1] + (row - 1) * (self.last[1] - self.first[1]) / (self.rows - 1)))


def identify(raw, tab):
    """Group actual notables, without claiming a recipe or a saleable result."""
    if tab not in TABS:
        raise ValueError("Choose the Bases or Results stash role")
    item = parse_item(raw)
    base_match = re.search(r"\b(Small|Medium|Large) Cluster Jewel\b", item.base)
    details = dict(name=item.name, base=base_match.group(0) if base_match else item.base,
                   rarity=item.rarity, item_level=item.item_level, notables=[],
                   family="", passives=None, kind="Other item", group="", counted=False,
                   note="Only cluster jewels are counted in this prototype")
    if not base_match or "jewel" not in item.item_class.casefold():
        return details
    families = []
    collecting = False
    for mod in item.mods:
        if not mod.enchant:
            collecting = False
            continue
        match = re.fullmatch(r"Adds (\d+) Passive Skills", mod.text)
        if match:
            details["passives"] = int(match.group(1))
        if mod.text.startswith("Added Small Passive Skills grant:"):
            value = mod.text.partition(":")[2].strip()
            if value:
                families.append(value)
            collecting = True
        elif collecting and not mod.text.startswith(("Adds ", "1 Added ", "(")):
            families.append(mod.text)
        else:
            collecting = False
    details["family"] = "; ".join(families)
    details["notables"] = sorted({m.text.removeprefix("1 Added Passive Skill is ")
                                  for m in item.mods if not (m.enchant or m.implicit)
                                  and m.text.startswith("1 Added Passive Skill is ")})
    if not details["family"] or details["passives"] is None or item.item_level is None:
        details.update(kind="Needs review", note="Missing cluster enchantment, passive count or item level")
    elif not item.identified or item.rarity == "Unique" or item.corrupted or "Mirrored" in raw.splitlines():
        details.update(kind="Needs review", note="Unidentified, unique, corrupted or mirrored cluster; excluded from stock counts")
    elif tab == "3":
        details.update(kind="Base", counted=True,
                       group=f"{details['base']} | {details['family']} | {details['passives']} passives | ilvl {item.item_level}",
                       note="Base observed; recipe compatibility has not been checked")
    elif item.rarity == "Rare" and len(details["notables"]) >= 2:
        details.update(kind="Product", counted=True, group=" + ".join(details["notables"]),
                       note="Observed notable combination; other affixes and recipe requirements are not checked")
    else:
        details.update(kind="Needs review", note="Product stock requires an identified rare cluster with at least two notables")
    return details


def new_snapshot(tab, grid, cells):
    grid.validate()
    if tab not in TABS:
        raise ValueError("Choose the Bases or Results stash role")
    selected = sorted(set(tuple(c) for c in cells))
    if not selected:
        raise ValueError("Select at least one cell")
    for r, c in selected:
        grid.point(r, c)
    return dict(tab=tab, role=TABS[tab], started=now(), finished=None,
                tab_verification="user confirmed", state="Scanning",
                grid=dict(first=list(grid.first), last=list(grid.last)),
                selected=[list(cell) for cell in selected], records=[])


def scan_cells(reader, snapshot, on_record=lambda record: None, visual=None, cached_raw=None, cached_empty=None):
    """A failed clipboard read is unknown, never evidence that a slot is empty."""
    from .windows import ClipboardReadTimeout
    grid = Grid(tuple(snapshot["grid"]["first"]), tuple(snapshot["grid"]["last"]))
    try:
        for row, column in snapshot["selected"]:
            point = grid.point(row, column)
            record = dict(row=row, column=column, x=point[0], y=point[1], checked=now(),
                          status="Unread", raw="", item=None, reason="")
            if visual:
                record["visual"] = visual[(row, column)]
            empty_candidate = record.get("visual", {}).get("empty_candidate", False)
            if cached_empty and (row, column) in cached_empty:
                # Two failed copies proved this cell empty earlier in this
                # uninterrupted run, and its pixels have not changed since.
                reader._check()
                record.update(status="Empty", empty_reused=True,
                              reason="Unchanged since two failed copies proved it empty earlier in this run")
                snapshot["records"].append(record)
                on_record(record)
                continue
            if snapshot.get("scan_mode") == "fast" and empty_candidate:
                reader._check()
                record.update(status="Empty", reason="Matches the audited empty reference in two captures; clipboard skipped")
                snapshot["records"].append(record)
                on_record(record)
                continue
            try:
                if cached_raw and (row,column) in cached_raw:
                    reader._check()
                    raw=cached_raw[(row,column)]
                    record['copy_reused']=True
                    record['reason']='Unchanged cell during uninterrupted workflow; previous clipboard text reused'
                else:
                    raw = reader.read(point)
            except ClipboardReadTimeout:
                if empty_candidate:
                    record.update(status="Empty", reason="Matches empty reference in two captures and returned no item text")
                else:
                    record["reason"] = "No fresh item text. The cell may be empty or the copy may have failed"
            else:
                record["raw"] = raw
                try:
                    record["item"] = identify(raw, snapshot["tab"])
                    record["status"] = "Read"
                except ValueError as exc:
                    record["reason"] = str(exc)
            snapshot["records"].append(record)
            on_record(record)
        snapshot["state"] = "Scan finished"
    except Exception:
        snapshot["state"] = "Interrupted"
        raise
    finally:
        snapshot["finished"] = now()
        if snapshot.get("scan_mode") == "audit":
            from .inventory_vision import finish_audit
            snapshot["visual_audit"] = finish_audit(snapshot)
        reader.close()
    return snapshot


def counts(snapshot):
    return Counter(r["item"]["group"] for r in snapshot.get("records", [])
                   if r.get("item") and r["item"]["counted"])
