"""Packaged smoke test and representative renders. Never reads the game."""
import argparse
import json
import os
from pathlib import Path
import tempfile


def example(notables=(), family="Minions have 12% increased maximum Life", rarity="Rare"):
    return (f"Item Class: Jewels\nRarity: {rarity}\nTest Jewel\nMedium Cluster Jewel\n--------\n"
            "Item Level: 83\n--------\nAdds 5 Passive Skills (enchant)\n"
            "1 Added Passive Skill is a Jewel Socket (enchant)\n"
            f"Added Small Passive Skills grant: {family} (enchant)\n--------\n" +
            "\n".join("1 Added Passive Skill is " + notable for notable in notables))


def populate(window):
    from .inventory import Grid, new_snapshot, scan_cells
    from .windows import ClipboardReadTimeout

    class Reader:
        def __init__(self, texts):
            self.texts = iter(texts)

        def read(self, point):
            text = next(self.texts)
            if text is None:
                raise ClipboardReadTimeout("Example unread cell")
            return text

        def close(self):
            pass

    life = example(["Life from Death", "Blessed Rebirth"])
    chaos = "12% increased Chaos Damage over Time"
    tolerance = example(["Low Tolerance", "Eldritch Inspiration"], chaos)
    wasting = example(["Low Tolerance", "Wasting Affliction"], chaos)
    for tab, texts in [("3", [example(rarity="Normal")] * 4 + [example(family=chaos, rarity="Magic")] * 3 + [None]),
                       ("4", [life, life, life, tolerance, tolerance, wasting, example(["Life from Death"]), None])]:
        snapshot = new_snapshot(tab, Grid((70, 260), (620, 810)), [(1, c) for c in range(1, 9)])
        scan_cells(Reader(texts), snapshot)
        window.state["snapshots"][tab] = snapshot
    for spins, values in zip(window.coordinates, [(70, 260), (620, 810)]):
        for spin, value in zip(spins, values):
            spin.setValue(value)


def check_transfer(window, app, report, render_dir=None):
    """Exercise the transfer page and transaction using a tiny simulated inventory."""
    import copy
    from .inventory import now, identify
    from .inventory_plan import make_plan
    from .inventory_transfer import new_session, run_leg, setup_geometry
    from .inventory_vision import encode_image, decode_image
    from .storage import atomic_json
    state = window.state
    grid = state["empty_reference"]["grid"]
    state["grid"] = copy.deepcopy(grid)
    for spins, values in zip(window.coordinates, [grid["first"], grid["last"]]):
        for spin, value in zip(spins, values):
            spin.setValue(value)
    state["empty_reference"]["verified"] = True
    raw = example(rarity="Normal")
    for tab in ("3", "4"):
        records = []
        for row in range(1, 13):
            for col in range(1, 13):
                occupied = tab == "3" and (row, col) == (1, 1)
                records.append(dict(row=row, column=col, x=100+(col-1)*50, y=100+(row-1)*50,
                                    checked=now(), raw=raw if occupied else "", item=identify(raw, tab) if occupied else None,
                                    status="Read" if occupied else "Empty", reason="Simulated cell",
                                    visual=dict(empty_candidate=not occupied)))
        state["snapshots"][tab] = dict(tab=tab, grid=copy.deepcopy(grid), started=now(), finished=now(),
                                      state="Scan finished", scan_mode="fast", reference_id=state["empty_reference"]["id"], records=records)
    state["transfer_setup"] = dict(point=[1000, 500], neutral=[800, 800])
    _, point, neutral, rect = setup_geometry(state)
    slot_image = decode_image(state["empty_reference"]["image"]).copy(3, 3, rect[2], rect[3])
    state["transfer_setup"]["reference"] = dict(image=encode_image(slot_image), accepted=True, rect=list(rect),
        point=list(point), neutral=list(neutral), grid=copy.deepcopy(grid), window_rect=[0, 0, 1920, 1080])
    page = window.transfer_page
    window.navigation.setCurrentWidget(page)
    page.refresh()
    assert page.choice.count() > 0
    assert not page.first.isEnabled()
    page.confirm.setChecked(True)
    assert page.first.isEnabled()
    page.begin(1)
    assert page.timer.isActive() and window.busy and window.worker is None
    assert window.navigation.currentWidget() is page
    window.stop()
    assert not page.timer.isActive() and not window.busy
    report["checks"].append("Transfer confirmation, countdown and cancellation without input")

    def render(title):
        if render_dir:
            for width, height in [(1280, 820), (980, 720)]:
                window.resize(width, height)
                app.processEvents()
                assert (window.width(), window.height()) == (width, height)
                path = render_dir / f"transfer-{title}-{width}.png"
                assert window.grab().save(str(path))
                report["renders"].append(str(path))

    page.status.setText("Simulated item for UI testing. No live transfer is being performed.")
    render("ready")
    session = state["transfer_session"]
    item_source = (session["source"]["x"], session["source"]["y"])

    class Simulation:
        def __init__(self):
            self.items = {item_source: raw}
            self.held = None
            self.clicks = 0
        def read(self, point):
            return self.items.get(tuple(point), "")
        def validate(self):
            pass
        def assert_no_text(self, point):
            assert not self.items.get(tuple(point))
        def empty(self, location):
            assert not self.items.get((location["x"], location["y"]))
        def click_item(self, point):
            self.clicks += 1
            if self.held:
                self.items[point], self.held = self.held, None
            else:
                self.held = self.items.pop(point)
        def park(self):
            pass
        def close(self):
            pass

    world = Simulation()
    persist = lambda state: atomic_json(window.data_file, state)
    run_leg(state, 1, world, world, persist)
    page.confirm.setChecked(False)
    page.refresh()
    assert page.phase() == "staged" and not page.first.isEnabled() and not page.second.isEnabled()
    page.confirm.setChecked(True)
    assert page.second.isEnabled() and not page.setup_box.isEnabled()
    page.status.setText("Simulated result: item verified in inventory. Open Results before starting step 2.")
    render("staged")
    run_leg(state, 2, world, world, persist)
    assert world.clicks == 4 and world.held is None and page.phase() == "complete"
    assert all(s["state"] == "Needs rescan after transfer" for s in state["snapshots"].values())
    assert all(j["status"] != "Preview available" for j in make_plan(state)["jobs"])
    report["checks"].append("Simulated two-leg transfer, staged controls, identity retention and scan invalidation")
    page.confirm.setChecked(False)
    page.refresh()
    page.status.setText("Simulated result: item verified in Results. Rescan both tabs before another transfer.")
    render("complete")
    state["transfer_session"]["phase"] = "attention"
    state["transfer_session"]["events"].append(dict(message="Simulation: destination changed after pickup. Inspect the cursor and recover the item manually."))
    page.refresh()
    page.status.setText("Simulation: transfer stopped after pickup. Inspect the cursor and both cells before recovery.")
    assert not page.first.isEnabled() and not page.second.isEnabled()
    render("attention")
    page.recovered.setChecked(True)
    page.reset()
    assert page.phase() == "recovered"
    report["checks"].append("Manual-recovery confirmation and blocked restart after uncertain input")


def check_craft(window, app, report, render_dir=None):
    import threading
    from .inventory_craft import default_config, pin_assignment, craft_one
    from .inventory_transfer import fingerprint
    from .runner import ReplayBackend
    from .storage import atomic_json
    state = window.state
    session = state["transfer_session"]
    assignment = next(r for r in state["catalog"]["recipes"] if r["enabled"])
    pin_assignment(state, session, assignment["id"])
    normal = example(rarity="Normal")
    magic = example(rarity="Magic") + '\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death'
    product = example(rarity="Rare") + '\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Blessed Rebirth'
    session.update(phase="staged", raw=normal, fingerprint=fingerprint(normal))
    state["craft_config"] = default_config()
    for entry in state["craft_config"]["currencies"].values():
        entry["positions"] = [[50, 50]]
    page = window.craft_page
    page.load_config()
    page.refresh()
    window.navigation.setCurrentWidget(page)
    assert not page.start.isEnabled()
    page.confirm.setChecked(True)
    assert page.start.isEnabled()
    page.begin("craft")
    assert page.timer.isActive() and window.worker is None
    window.stop()
    assert not page.timer.isActive() and not window.busy

    def render(title):
        if render_dir:
            for width, height in [(1280, 820), (980, 720)]:
                window.resize(width, height)
                app.processEvents()
                assert (window.width(), window.height()) == (width, height)
                path = render_dir / f"craft-{title}-{width}.png"
                assert window.grab().save(str(path))
                report["renders"].append(str(path))

    page.status.setText("Simulated staged item. No game input is sent during this test.")
    render("ready")
    instances = []
    def factory(settings, currencies, point, stop, before, expected, log):
        class Simulated(ReplayBackend):
            def apply_currency(self, key, position=None):
                before(key)
                return super().apply_currency(key, position)
        backend = Simulated([normal, magic, product], point, currencies, stop)
        instances.append(backend)
        return backend
    result = craft_one(state, threading.Event(), lambda s: atomic_json(window.data_file, s),
                       backend_factory=factory, preflight=lambda s, b: None)
    assert result["status"] == "success" and session["phase"] == "product_ready"
    assert [key for key, point in instances[0].actions] == ["transmutation", "regal"]
    page.confirm.setChecked(False)
    page.refresh()
    page.status.setText("Simulated verified product: Life from Death + Blessed Rebirth. Storage requires a separate start.")
    render("product")
    window.transfer_page.refresh()
    window.transfer_page.confirm.setChecked(True)
    assert window.transfer_page.second.isEnabled()
    session["phase"] = "craft_stopped"
    page.refresh()
    window.transfer_page.refresh()
    assert not page.start.isEnabled() and not window.transfer_page.second.isEnabled()
    page.status.setText("Simulated limit stop. Item remains in inventory; storage and restart are disabled.")
    render("stopped")
    report["checks"].append("Simulated one-item craft, durable limits, product verification, countdown cancellation and storage gating")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--report", required=True)
    parser.add_argument("--render-dir")
    args = parser.parse_args()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QFontDatabase, QFont
    from .inventory_app import InventoryWindow
    from .inventory import counts, VERSION
    app = QApplication.instance() or QApplication([])
    for font_file in ("segoeui.ttf", "segoeuib.ttf", "seguisb.ttf", "consola.ttf"):
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font_file)
    app.setStyle("Fusion")
    font = QFont("Segoe UI")
    font.setPixelSize(13)
    app.setFont(font)
    report = {"version": VERSION, "live_game_input": False, "checks": [], "renders": []}
    with tempfile.TemporaryDirectory() as temp:
        window = InventoryWindow(Path(temp) / "inventory.json")
        window.show()
        app.processEvents()
        if args.render_dir:
            render_dir = Path(args.render_dir)
            render_dir.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(render_dir / "empty-1280.png"))
            report["renders"].append(str(render_dir / "empty-1280.png"))
        populate(window)
        assert sum(counts(window.state["snapshots"]["3"]).values()) == 7
        assert sum(counts(window.state["snapshots"]["4"]).values()) == 6
        report["checks"].append("Base and product counts")
        window.tab.setCurrentIndex(1)
        window.refresh()
        window.show_item(0, 0)
        assert window.grid.item(0, 0).text() == "P"
        assert "Row 1, column 1" in window.detail.toPlainText()
        report["checks"].append("Tab switch, grid and copied-item inspection")
        window.result_tabs.setCurrentIndex(0)
        window.save()
        for suffix in ("json", "csv"):
            target = Path(temp) / ("export." + suffix)
            window.export_to(target)
            assert target.stat().st_size > 0
        assert set(json.loads(window.data_file.read_text())["snapshots"]) == {"3", "4"}
        report["checks"].append("Isolated persistence and both exports")
        from .storage import default_recipe
        recipe = default_recipe()
        recipe.update(mode="regal", magic_rules=[{"text": "1 Added Passive Skill is Life from Death"}],
                      rare_rules=[{"text": "1 Added Passive Skill is Life from Death"},
                                  {"text": "1 Added Passive Skill is Blessed Rebirth"}], rare_target_weight=2)
        panel = window.catalog_ui
        added, rejected = panel.import_document(recipe, "Life cluster recipe")
        assert len(added) == 1 and not rejected
        from PySide6.QtCore import Qt
        panel.recipe_filters.family.setCurrentText("Minions have 12% increased maximum Life")
        panel.enabled.setChecked(True)
        panel.product_choices.item(0).setCheckState(Qt.CheckState.Checked)
        panel.save_recipe()
        panel.load_product(0)
        panel.storage_target.setValue(5)
        panel.save_product()
        panel.load_example()
        assert "Final conditions met" in panel.test_output.toPlainText()
        assert panel.stock_table.item(0, 1).text() == "3"
        assert panel.stock_table.item(0, 3).text() == "2"
        report["checks"].append("Product definitions, imported recipe assignment, targets and fixture matching")
        # A synthetic patterned empty grid exercises the visual setup without
        # capturing the desktop or adding observations to the user's files.
        from PySide6.QtGui import QImage, QPainter, QColor
        from .inventory import Grid
        from .inventory_vision import reference_profile, compare_grid, encode_image
        baseline = QImage(600, 600, QImage.Format.Format_RGB32)
        baseline.fill(QColor(22, 22, 22))
        painter = QPainter(baseline)
        for y in range(0, 600, 8):
            painter.fillRect(0, y, 600, 2, QColor(28, 28, 28))
        painter.end()
        visual_grid = Grid((100, 100), (650, 650))
        profile = reference_profile(baseline, visual_grid, [0, 0, 1920, 1080])
        profile["accepted"] = True
        current = baseline.copy()
        painter = QPainter(current)
        painter.fillRect(10, 10, 30, 30, QColor(150, 95, 25))
        painter.end()
        comparison = compare_grid(profile, current, current, visual_grid, [0, 0, 1920, 1080])
        assert not comparison[(1, 1)]["empty_candidate"]
        assert comparison[(12, 12)]["empty_candidate"]
        window.state["empty_reference"] = profile
        window.state["snapshots"]["3"]["visual_image"] = encode_image(current)
        window.vision_page.refresh()
        window.vision_page.info.setText("Synthetic images for UI testing. No live empty-grid reference has been captured")
        report["checks"].append("Empty-reference comparison using synthetic images; no desktop capture")
        window.plan_page.refresh()
        assert window.plan_page.plan["read_only"]
        assert window.plan_page.plan["jobs"]
        assert all(j["destination"] is None for j in window.plan_page.plan["jobs"])
        report["checks"].append("Read-only work-plan preview rejects incomplete scans")
        if args.render_dir:
            window.status.setText("Example observations for UI testing. No live stash scan has been performed")
            for width, height in [(1280, 820), (980, 720)]:
                window.resize(width, height)
                for _ in range(3):
                    app.processEvents()
                assert window.width() == width and window.height() == height
                path = render_dir / f"products-{width}.png"
                assert window.grab().save(str(path))
                report["renders"].append(str(path))
            window.tab.setCurrentIndex(0)
            window.resize(1280, 820)
            app.processEvents()
            path = render_dir / "bases-1280.png"
            assert window.grab().save(str(path))
            report["renders"].append(str(path))
            for index, title in [(1, "definitions"), (2, "recipes"), (3, "matches"), (4, "test-item"), (5, "cell-detection"), (6, "work-plan"), (7, "transfer-test"), (8, "craft-one-item"), (9, "storage-refill")]:
                window.navigation.setCurrentIndex(index)
                for width, height in [(1280, 820), (980, 720)]:
                    window.resize(width, height)
                    for _ in range(3):
                        app.processEvents()
                    assert window.width() == width and window.height() == height
                    path = render_dir / f"{title}-{width}.png"
                    assert window.grab().save(str(path))
                    report["renders"].append(str(path))
        check_transfer(window, app, report, render_dir if args.render_dir else None)
        check_craft(window, app, report, render_dir if args.render_dir else None)
        from .inventory_refill_validation import check_refill
        check_refill(window, app, report, render_dir if args.render_dir else None)
        from .merchant_validation import check_merchant
        check_merchant(window, app, report, render_dir if args.render_dir else None)
        window.close()
    report["passed"] = True
    target = Path(args.report)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0
