"""Merchant UI and mapping fixtures. No live game input."""
from .merchant import new_snapshot, scan_cells, report, copied_price
from .inventory_catalog_ui import LIFE_EXAMPLE
from .windows import ClipboardReadTimeout


def check_merchant(window, app, result, render_dir):
    config = dict(version=1, tab="5", grid=dict(first=[-3081, 214], last=[-2513, 782]),
                  neutral=[-2160, 553], window_rect=[-3128, -8, -1192, 1088])
    raw = LIFE_EXAMPLE + "\nNote: ~b/o 5 divine"
    # Remove the example's existing price note so the fixture has one price.
    raw = "\n".join(line for line in LIFE_EXAMPLE.splitlines() if not line.startswith("Note: ")) + "\nNote: ~b/o 5 divine"
    class Reader:
        def __init__(self): self.index = 0
        def _check(self): pass
        def read(self, point):
            self.index += 1
            if self.index in (1, 2): return raw
            raise ClipboardReadTimeout("fixture empty")
    snapshot = new_snapshot(config)
    visual = {(r, c): dict(empty_candidate=not (r == 1 and c in (1, 2))) for r in range(1, 13) for c in range(1, 13)}
    scan_cells(Reader(), snapshot, window.state["catalog"], visual)
    config["snapshot"] = snapshot
    window.state["merchant"] = config
    page = window.merchant_page
    page.last_message = "Example observations for UI testing. No merchant items were read or listed."
    page.refresh()
    summary = report(snapshot, window.state["catalog"])
    assert summary["complete"] and summary["empty"] == 142
    assert sum(p["observed"] for p in summary["products"]) == 2
    assert copied_price(raw)["currency"] == "divine"
    window.navigation.setCurrentWidget(page)
    if render_dir:
        for width, height in ((1280, 820), (980, 720)):
            window.resize(width, height)
            for _ in range(3): app.processEvents()
            assert (window.width(), window.height()) == (width, height)
            path = render_dir / f"merchant-products-{width}.png"
            assert window.grab().save(str(path))
            result["renders"].append(str(path))
    result["checks"].append("Merchant tab fixture: separate counts, adjacent identical products, copied Divine price and 142 empty cells; no live input")
