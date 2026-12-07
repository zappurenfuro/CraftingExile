"""Line icons drawn from Lucide path data (ISC licence, see licenses/Lucide-LICENSE.txt).

Icons are rendered at runtime in the colour of the text role they sit next to,
so every icon shares one size and one 1.5 stroke and adapts cleanly across light
and dark themes.
"""
from PySide6.QtCore import QByteArray
from PySide6.QtGui import QIcon, QPixmap

PATHS = {
    'recipe': '<path d="m3 17 2 2 4-4"/><path d="m3 7 2 2 4-4"/><path d="M13 6h8"/><path d="M13 12h8"/><path d="M13 18h8"/>',
    'positions': '<circle cx="12" cy="12" r="10"/><path d="M22 12h-4"/><path d="M6 12H2"/><path d="M12 6V2"/><path d="M12 22v-4"/>',
    'run': '<path d="M6 3l14 9-14 9z"/>',
    'log': '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M10 9H8"/><path d="M16 13H8"/><path d="M16 17H8"/>',
    'settings': '<path d="M21 4h-7"/><path d="M10 4H3"/><path d="M21 12h-9"/><path d="M8 12H3"/><path d="M21 20h-5"/><path d="M12 20H3"/><path d="M14 2v4"/><path d="M8 10v4"/><path d="M16 18v4"/>',
    'compact': '<path d="M4 14h6v6"/><path d="M20 10h-6V4"/><path d="M14 10l7-7"/><path d="M3 21l7-7"/>',
    'full': '<path d="M15 3h6v6"/><path d="M9 21H3v-6"/><path d="M21 3l-7 7"/><path d="M3 21l7-7"/>',
    'tools': '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
    'plus': '<path d="M5 12h14"/><path d="M12 5v14"/>',
    'crosshair': '<circle cx="12" cy="12" r="10"/><path d="M22 12h-4"/><path d="M6 12H2"/><path d="M12 6V2"/><path d="M12 22v-4"/>',
    'eye': '<path d="M2.06 12.35a1 1 0 0 1 0-.7 10.75 10.75 0 0 1 19.88 0 1 1 0 0 1 0 .7 10.75 10.75 0 0 1-19.88 0"/><circle cx="12" cy="12" r="3"/>',
    'search': '<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    'chevron-right': '<path d="m9 18 6-6-6-6"/>',
    'chevron-down': '<path d="m6 9 6 6 6-6"/>',
    'chevron-left': '<path d="m15 18-6-6 6-6"/>',
    'square-dashed': '<path d="M5 3a2 2 0 0 0-2 2"/><path d="M19 3a2 2 0 0 1 2 2"/><path d="M21 19a2 2 0 0 1-2 2"/><path d="M5 21a2 2 0 0 1-2-2"/><path d="M9 3h1"/><path d="M9 21h1"/><path d="M14 3h1"/><path d="M14 21h1"/><path d="M3 9v1"/><path d="M21 9v1"/><path d="M3 14v1"/><path d="M21 14v1"/>',
    'grid': '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    'clipboard': '<rect width="8" height="4" x="8" y="2" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
    'layers': '<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/>',
    'sparkles': '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>',
    'shield': '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
    'refresh': '<polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>',
    'ledger': '<path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>',
}

MUTED = '#737b8b'
SECONDARY = '#4b5260'
PRIMARY = '#16181d'
ON_ACCENT = '#ffffff'


def _role(color, fallback):
    return fallback if color is None else color


def pixmap(name, color=None, size=16):
    from . import theme
    c = _role(color, theme.TEXT_2)
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="{s}" height="{s}" viewBox="0 0 24 24" fill="none" '
           'stroke="{c}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">{p}</svg>'
           ).format(s=size * 2, c=c, p=PATHS[name])
    result = QPixmap()
    result.loadFromData(QByteArray(svg.encode('utf-8')), 'SVG')
    result.setDevicePixelRatio(2)
    return result


def icon(name, color=None, active=None, disabled=None, size=16):
    """Checked and hovered states switch cleanly to the active icon colour."""
    from . import theme
    c_norm = _role(color, theme.TEXT_2)
    c_act = _role(active, theme.TEXT)
    c_dis = _role(disabled, theme.DISABLED)
    result = QIcon()
    normal = pixmap(name, c_norm, size)
    bright = pixmap(name, c_act, size)
    result.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(bright, QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(bright, QIcon.Mode.Active, QIcon.State.Off)
    result.addPixmap(bright, QIcon.Mode.Active, QIcon.State.On)
    result.addPixmap(pixmap(name, c_dis, size), QIcon.Mode.Disabled, QIcon.State.Off)
    result.addPixmap(pixmap(name, c_dis, size), QIcon.Mode.Disabled, QIcon.State.On)
    return result
