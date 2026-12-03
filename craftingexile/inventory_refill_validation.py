"""Packaged refill simulation. Contains no live input or desktop capture."""
import copy
import threading
from unittest.mock import patch

from PySide6.QtGui import QImage, QColor, QPainter

from .inventory import identify, now
from .inventory_vision import encode_image
from .inventory_refill import TAB_NAMES, run_refill
from .inventory_craft import craft_one, default_config
from .runner import ReplayBackend
from .storage import atomic_json


def check_refill(window, app, report, render_dir=None):
    from .inventory_validation import example
    state = window.state
    state.pop("transfer_session", None)
    normal = example(rarity="Normal")
    magic = example(rarity="Magic") + '\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death'
    product = example(rarity="Rare") + '\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Blessed Rebirth'
    for p in state["catalog"]["products"]:
        p["storage_target"] = 2 if p["id"] == "life" else 0
    for tab, snapshot in state["snapshots"].items():
        snapshot.update(state="Scan finished", finished=now(), started=now())
        for record in snapshot["records"]:
            occupied = tab == "3" and record["row"] == 1 and record["column"] <= 3
            record.update(raw=normal if occupied else "", item=identify(normal, tab) if occupied else None,
                          status="Read" if occupied else "Empty", visual=dict(empty_candidate=not occupied))
    state["refill_tabs"] = {}
    for index, key in enumerate(TAB_NAMES):
        image = QImage(600, 24, QImage.Format.Format_RGB32)
        image.fill(QColor(24, 24, 24))
        painter = QPainter(image)
        for slot, text in enumerate(("3", "4", "Currency")):
            painter.fillRect(10 + slot * 100, 2, 90, 20, QColor(95, 78, 40) if slot == index else QColor(40, 40, 40))
            painter.setPen(QColor(235, 235, 235))
            painter.drawText(20 + slot * 100, 17, text)
        painter.end()
        state["refill_tabs"][key] = dict(point=[100 + index * 100, 50], rect=[75, 38, 600, 24],
            image=encode_image(image), accepted=True, grid=copy.deepcopy(state["grid"]), window_rect=[0, 0, 1920, 1080])
    state["refill_config"] = dict(max_items=3)
    state["craft_config"] = default_config()
    for entry in state["craft_config"]["currencies"].values():
        entry["positions"] = [[50, 50]]
    page = window.refill_page
    window.navigation.setCurrentWidget(page)
    page.refresh()
    page.confirm.setChecked(True)
    with patch("craftingexile.inventory_setup.focus_preserving_geometry"):
        page.begin("run")
    assert page.timer.isActive() and window.worker is None
    assert window.navigation.currentWidget() is page
    window.stop()
    assert not window.busy and not page.timer.isActive()

    def render(title):
        if render_dir:
            for width, height in [(1280, 820), (980, 720)]:
                window.resize(width, height)
                for _ in range(3):
                    app.processEvents()
                assert (window.width(), window.height()) == (width, height)
                path = render_dir / f"refill-{title}-{width}.png"
                assert window.grab().save(str(path))
                report["renders"].append(str(path))
    page.status.setText("Simulation setup. No game input is sent.")
    render("ready")
    world = copy.deepcopy(state["snapshots"])
    stop = threading.Event()
    class Simulated:
        def empty_inventory(self): pass
        def select(self, tab): pass
        def scan(self, tab):
            snapshot = copy.deepcopy(world[tab])
            snapshot.update(finished=now(), state="Scan finished")
            return snapshot
        def transfer(self, leg, persist):
            session = state["transfer_session"]
            loc = session["source"] if leg == 1 else session["destination"]
            record = next(r for r in world[loc["tab"]]["records"] if (r["row"], r["column"]) == (loc["row"], loc["column"]))
            if leg == 1:
                record.update(status="Empty", raw="", item=None, visual=dict(empty_candidate=True))
                session["phase"] = "staged"
            else:
                assert session["phase"] == "product_ready"
                record.update(status="Read", raw=product, item=identify(product, "4"), visual=dict(empty_candidate=False))
                session["phase"] = "complete"
            persist(state)
        def craft(self, config, persist, emit):
            def factory(settings, currencies, point, stop, before, expected, log):
                class SimulatedCraft(ReplayBackend):
                    def apply_currency(self, key, position=None):
                        before(key)
                        return super().apply_currency(key, position)
                return SimulatedCraft([normal, magic, product], point, currencies, stop)
            return craft_one(state, stop, persist, emit, factory, lambda s,b: None, config_override=config)
    run = run_refill(state, stop, lambda s: atomic_json(window.data_file, s), adapter=Simulated())
    assert run["status"] == "complete" and len(run["cycles"]) == 2
    assert run["attempts"] == {"transmutation": 2, "regal": 2}
    assert all(s["state"] == "Scan finished" for s in state["snapshots"].values())
    page.confirm.setChecked(False)
    page.refresh()
    page.status.setText("Simulation complete: two products stored, four currency attempts. No live input was sent.")
    render("complete")
    report["checks"].append("Simulated storage refill: automatic scan/plan/craft/store loop, shared budgets, final stock scan and countdown cancellation")
