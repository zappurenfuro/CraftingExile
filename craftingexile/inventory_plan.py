"""Read-only next-item planning. No runner, backend or game inputs."""
from datetime import datetime, timezone

from .core import decide, parse_item
from .inventory import tab_role
from .inventory_catalog import classify_snapshot, stock_report

MAX_SCAN_AGE_SECONDS = 600


def calibration(value):
    if not value:
        return None
    return tuple(value.get("first", [])), tuple(value.get("last", []))


def snapshot_checks(snapshot, tab, at):
    issues = []
    if not snapshot:
        return [f"Scan the {tab_role(tab)} tab first"], None
    records = snapshot.get("records", [])
    if snapshot.get("state") != "Scan finished" or len(records) != 144 or {(r["row"], r["column"]) for r in records} != {(r, c) for r in range(1, 13) for c in range(1, 13)}:
        issues.append(f"The {tab_role(tab)} tab needs a completed whole-tab scan")
    try:
        timestamp = datetime.fromisoformat(snapshot["finished"])
        if timestamp.tzinfo is None:
            raise ValueError("Missing timezone")
        age = (at - timestamp).total_seconds()
        if age < -5 or age > MAX_SCAN_AGE_SECONDS:
            issues.append(f"Rescan the {tab_role(tab)} tab: observations are older than 10 minutes or have an invalid timestamp")
    except (ValueError, TypeError, KeyError):
        age = None
        issues.append(f"The {tab_role(tab)} tab has no valid scan timestamp")
    return issues, age


def position(record, tab):
    return dict(tab=tab, row=record["row"], column=record["column"], x=record["x"], y=record["y"], checked=record["checked"])


def make_plan(state, at=None):
    at = at or datetime.now(timezone.utc)
    catalog, snapshots = state["catalog"], state.get("snapshots", {})
    stock, _ = stock_report(snapshots, catalog)
    shortages = {p["id"]: p for p in stock if p["shortfall"] > 0}
    scans = {tab: classify_snapshot(snapshots.get(tab, {}), catalog) for tab in ("3", "4")}
    base_issues, base_age = snapshot_checks(scans["3"], "3", at)
    storage_issues, storage_age = snapshot_checks(scans["4"], "4", at)
    reference = state.get("empty_reference") or {}
    storage = scans["4"]
    if (not reference.get("accepted") or not reference.get("verified") or
            storage.get("reference_id") != reference.get("id") or
            storage.get("scan_mode") not in ("audit", "fast")):
        storage_issues.append("Run an audited visual scan of the Results tab before proposing a storage cell")
    if storage and (calibration(storage.get("grid")) != calibration(reference.get("grid")) or calibration(storage.get("grid")) != calibration(state.get("grid"))):
        storage_issues.append("The Results grid does not match the current calibration and reference")
    if scans["3"] and calibration(scans["3"].get("grid")) != calibration(state.get("grid")):
        base_issues.append("The Bases grid does not match the current calibration")
    warnings = []
    for tab, snapshot in scans.items():
        unread = sum(r["status"] == "Unread" for r in snapshot.get("records", []))
        if unread:
            warnings.append(f"{tab_role(tab)}: {unread} unread cells excluded; stock counts may be incomplete")
    destinations = [r for r in storage.get("records", []) if r["status"] == "Empty" and r.get("visual", {}).get("empty_candidate")]
    destinations.sort(key=lambda r: (r["row"], r["column"]))
    if storage_issues:
        destinations = []
    eligible, protected, rejected = {}, [], []
    recipes = [r for r in catalog["recipes"] if r.get("enabled")]
    for record in scans["3"].get("records", []):
        matched = record.get("matching")
        if not matched:
            continue
        if matched["products"] and not matched.get("excluded"):
            protected.append(dict(position=position(record, "3"), products=[p["name"] for p in matched["products"]]))
            continue
        for assignment in recipes:
            match = next(r for r in matched["recipes"] if r["id"] == assignment["id"])
            needed = set(match["base_product_ids"]) & set(shortages)
            if match["reasons"] or not needed:
                continue
            decision = decide(parse_item(record["raw"]), assignment["recipe"])
            if decision.action in ("stop", "success"):
                rejected.append(dict(position=position(record, "3"), recipe=assignment["name"],
                                     reason=decision.reason if decision.action == "stop" else
                                     "Recipe already accepts this item; it must not be recrafted from this preview"))
                continue
            eligible.setdefault(assignment["id"], []).append(dict(record=record, products=sorted(needed),
                                                                   first_action=decision.action, reason=decision.reason))
    assigned = {r["id"]: [] for r in recipes}
    unassigned = []
    for pid, shortage in shortages.items():
        choices = [r for r in recipes if pid in r["products"]]
        if not choices:
            unassigned.append(shortage)
            continue
        # Prefer an assignment with a matching observed base, then saved recipe order.
        selected = next((r for r in choices if any(pid in e["products"] for e in eligible.get(r["id"], []))), choices[0])
        assigned[selected["id"]].append(shortage)
    # Balance current finished stock, including products already listed for sale.
    # Sort before reserving bases/cells so a scarce base goes to the priority job.
    quantities = {p['id']: p['observed'] for p in stock}
    flow = state.get('workflow', {})
    for listing in flow.get('listings', []):
        if listing.get('status') == 'listed' and listing.get('product_id') in quantities:
            quantities[listing['product_id']] += 1
    served = flow.get('refill_served', {})

    def priority_product(assignment):
        needed = {p['id'] for p in assigned[assignment['id']]}
        available = {pid for e in eligible.get(assignment['id'], []) for pid in e['products']} & needed
        return min(available, key=lambda pid: (quantities[pid], pid)) if available else None

    def priority(assignment):
        pid = priority_product(assignment)
        return (quantities[pid] if pid else float('inf'), served.get(assignment['id'], 0))

    recipes = sorted(recipes, key=priority)
    jobs, reserved_bases, reserved_destinations = [], set(), set()
    for assignment in recipes:
        needs = assigned[assignment["id"]]
        if not needs:
            continue
        pids = {p["id"] for p in needs}
        candidates = [e for e in eligible.get(assignment["id"], []) if set(e["products"]) & pids]
        candidates.sort(key=lambda e: (min(quantities[pid] for pid in set(e['products']) & pids),
                                       e["record"]["row"], e["record"]["column"]))
        issues = list(base_issues) + list(storage_issues)
        source = destination = None
        if not candidates:
            issues.append("No eligible observed base for these products")
        elif not base_issues:
            source = next((e for e in candidates if (e["record"]["row"], e["record"]["column"]) not in reserved_bases), None)
            if source:
                reserved_bases.add((source["record"]["row"], source["record"]["column"]))
            else:
                issues.append("Matching bases are already proposed for another recipe")
        if source and not storage_issues:
            destination = next((r for r in destinations if (r["row"], r["column"]) not in reserved_destinations), None)
            if destination:
                reserved_destinations.add((destination["row"], destination["column"]))
            else:
                issues.append("No unreserved visually empty storage cell")
        priority_id = priority_product(assignment)
        jobs.append(dict(recipe_id=assignment["id"], recipe=assignment["name"], needs=needs,
                         priority_product=priority_id,
                         priority_stock=quantities.get(priority_id),
                         observed_bases=len(candidates), source=position(source["record"], "3") if source else None,
                         destination=position(destination, "4") if destination else None,
                         first_action=source["first_action"] if source else None,
                         first_action_reason=source["reason"] if source else None,
                         issues=issues, status="Needs attention" if issues else "Preview available"))
    return dict(version=1, generated=at.isoformat(timespec="seconds"), read_only=True,
                jobs=jobs, stock=stock, unassigned=unassigned, warnings=warnings,
                protected=protected, rejected_bases=rejected,
                scan_ages_seconds={"3": base_age, "4": storage_age},
                input_snapshots={tab: dict(started=scans[tab].get("started"), finished=scans[tab].get("finished")) for tab in scans},
                notes=["Only one next-item attempt is proposed per recipe; outcomes and craft counts are not guaranteed",
                       "Available bases go first to products with the fewest finished items in storage and active listings; equally stocked recipes take turns",
                       "Recompute after every item; keep alternate desired outcomes even above their stock target",
                       "Visually empty cells are candidates only. Source, destination, tab identity and cursor state require live rechecks before any future movement",
                       "No movements, currency use, merchant listings or execution commands are generated"])
