"""Conservative empty-reference comparison. Visual evidence is not item identity."""
import base64
from functools import lru_cache
import uuid
from statistics import median

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage

from .inventory import Grid, now

try:
    import numpy as _np
except ImportError:
    _np = None


def grid_rect(grid):
    grid.validate()
    sx = (grid.last[0] - grid.first[0]) / 11
    sy = (grid.last[1] - grid.first[1]) / 11
    left, top = round(grid.first[0] - sx / 2), round(grid.first[1] - sy / 2)
    right, bottom = round(grid.last[0] + sx / 2), round(grid.last[1] + sy / 2)
    return left, top, right - left, bottom - top


def encode_image(image):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Could not encode the stash capture")
    return base64.b64encode(bytes(buffer.data())).decode("ascii")


@lru_cache(maxsize=16)
def _decode_image_cached(encoded):
    image = QImage.fromData(base64.b64decode(encoded, validate=True), "PNG")
    if image.isNull() or not 100 <= image.width() <= 2500 or not 100 <= image.height() <= 2500:
        raise ValueError("The reference image has invalid dimensions")
    return image


def decode_image(encoded):
    if not isinstance(encoded, str) or len(encoded) > 32_000_000:
        raise ValueError("Invalid reference image")
    return _decode_image_cached(encoded)


def rgb_values(image):
    """Extract flat R, G, B channel values (0..255) without per-pixel Python calls."""
    if image.format() not in (QImage.Format.Format_ARGB32, QImage.Format.Format_RGB32):
        image = image.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = image.width(), image.height()
    stride = image.bytesPerLine()
    raw = bytes(image.constBits())[:h * stride]
    if _np is not None:
        arr = _np.frombuffer(raw, dtype=_np.uint8).reshape(h, stride)[:, :w * 4].reshape(h, w, 4)
        # Little-endian Format_ARGB32 stores bytes as B, G, R, A.
        return _np.ascontiguousarray(arr[:, :, 2::-1]).astype(_np.int32).ravel()
    result = []
    for y in range(h):
        row_start = y * stride
        for x in range(w):
            i = row_start + x * 4
            result.extend((raw[i + 2], raw[i + 1], raw[i]))
    return result


def samples(image, row, column):
    # Exclude grid lines. Keep a dense central patch rather than a single pixel.
    x0, x1 = round((column - 1) * image.width() / 12), round(column * image.width() / 12)
    y0, y1 = round((row - 1) * image.height() / 12), round(row * image.height() / 12)
    patch = image.copy(x0 + 3, y0 + 3, max(1, x1 - x0 - 6), max(1, y1 - y0 - 6))
    patch = patch.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return rgb_values(patch)


def difference(a, b):
    if _np is not None and isinstance(a, _np.ndarray) and isinstance(b, _np.ndarray):
        if a.dtype != _np.float64 and b.dtype != _np.float64:
            diff = _np.abs(a.astype(_np.int32, copy=False) - b.astype(_np.int32, copy=False))
        else:
            diff = _np.abs(a - b)
        return float(diff.mean()), float((diff > 12).mean())
    differences = [abs(x - y) for x, y in zip(a, b)]
    return sum(differences) / len(differences), sum(d > 12 for d in differences) / len(differences)


def reference_profile(image, grid, window_rect):
    rect = grid_rect(grid)
    if (image.width(), image.height()) != rect[2:]:
        raise ValueError("The capture size does not match the calibrated grid")
    values = samples(image, 6, 6)
    if float(max(values)) - float(min(values)) < 3 or float(sum(values)) / len(values) < 3:
        raise ValueError("The capture appears blank or black. Use a visible game window and capture again")
    patches = [samples(image, row, col) for row in range(1, 13) for col in range(1, 13)]
    typical = _np.median(_np.stack(patches), axis=0) if _np is not None else [median(v) for v in zip(*patches)]
    unusual = [divmod(index, 12) for index, patch in enumerate(patches)
               if (lambda d: d[0] > 8 and d[1] > .08)(difference(typical, patch))]
    if unusual:
        cells = ", ".join(f"({row+1}, {col+1})" for row, col in unusual[:6])
        raise ValueError("Some cells differ strongly from the empty background: " + cells +
                         ". Check for items, tooltips or search highlights and capture again")
    return dict(version=1, id=uuid.uuid4().hex, captured=now(), grid=dict(first=list(grid.first), last=list(grid.last)),
                window_rect=list(window_rect), image=encode_image(image), accepted=False, verified=False)


def _validate_compare(profile, first, second, grid, window_rect):
    if not profile.get("accepted"):
        raise ValueError("Confirm the empty-tab picture on Empty cells first")
    if profile["grid"] != dict(first=list(grid.first), last=list(grid.last)):
        raise ValueError("Grid coordinates changed. Capture a new empty-grid reference")
    if list(window_rect) != profile["window_rect"]:
        raise ValueError("The game window moved or changed size. Capture a new empty-grid reference")
    reference = decode_image(profile["image"])
    if any(image.size() != reference.size() for image in (first, second)):
        raise ValueError("Capture dimensions changed")
    return reference


def _compare_one(reference, first, second, row, column):
    baseline, a, b = [samples(image, row, column) for image in (reference, first, second)]
    mean, fraction = difference(baseline, a)
    mean2, fraction2 = difference(baseline, b)
    motion, motion_fraction = difference(a, b)
    stable = motion <= 1.5 and motion_fraction <= .003
    looks_empty = stable and max(mean, mean2) <= 1.5 and max(fraction, fraction2) <= .003
    return dict(label="Empty candidate" if looks_empty else "Changed" if stable else "Uncertain",
                empty_candidate=looks_empty, stable=stable,
                difference=round(max(mean, mean2), 3))


def compare_cell(profile, first, second, grid, window_rect, row, column):
    """Compare a single cell against the empty-grid reference without scanning all 144."""
    reference = _validate_compare(profile, first, second, grid, window_rect)
    return _compare_one(reference, first, second, row, column)


def compare_grid(profile, first, second, grid, window_rect):
    reference = _validate_compare(profile, first, second, grid, window_rect)
    results = {}
    for row in range(1, 13):
        for column in range(1, 13):
            results[(row, column)] = _compare_one(reference, first, second, row, column)
    return results


def finish_audit(snapshot):
    """A completed full audit with visible items is required before skipping cells."""
    records = snapshot.get("records", [])
    false_empty = [r for r in records if r.get("raw") and r.get("visual", {}).get("empty_candidate")]
    if false_empty:
        for r in records:
            if r["status"] == "Empty":
                r.update(status="Unread", reason="Empty-reference audit failed; this cell needs another read")
    passed = (snapshot.get("scan_mode") == "audit" and snapshot.get("state") == "Scan finished"
              and len(records) == 144 and len({(r["row"], r["column"]) for r in records}) == 144
              and any(r["status"] == "Read" for r in records)
              and any(r["status"] == "Empty" for r in records) and not false_empty)
    return dict(passed=passed, false_empty_cells=[[r["row"], r["column"]] for r in false_empty],
                note="Full audit passed; fast scans are available" if passed else
                     "Reference contradicted copied item text. Capture a new empty reference" if false_empty else
                     "A full audit with at least one readable item and one empty cell is required")
