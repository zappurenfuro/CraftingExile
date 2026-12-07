"""Flat workbench theme system: Dark Graphite (default) and Neutral Light.

Typography: Plus Jakarta Sans for UI/headings, JetBrains Mono for tabular numerals,
coordinates, prices, hotkeys, and logs. Game rarity colors stay inside QFrame#itemCard.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPen, QPixmap

from .storage import asset_path

# Game world, item card only (always high-contrast dark PoE tooltip)
RARITY = {'Normal': '#d4d6dc', 'Magic': '#8888ff', 'Rare': '#f5e6a8', 'Unique': '#d8843f'}
MOD_BLUE = '#9bb0fa'

HEADING_FONT = 'Plus Jakarta Sans'
UI_FONT = 'Plus Jakarta Sans'
MONO_FONT = 'JetBrains Mono'
_FONTS_LOADED = False

DEFAULT_THEME = 'dark_graphite'

# Map retired theme IDs from older saved profiles to their flat workbench equivalents.
LEGACY_THEME_MAP = {
    'swiss_alabaster': 'neutral_light',
    'nordic_slate_matte': 'neutral_light',
    'snow_country_frost': 'neutral_light',
    'snow_country_midnight': 'dark_graphite',
    'obsidian_linear': 'dark_graphite',
    'graphite_gold': 'dark_graphite',
    'shrine_gate': 'dark_graphite',
}


@dataclass(frozen=True)
class ThemeSpec:
    id: str
    name: str
    mode: str  # 'dark' or 'light'
    swatch_fill: str
    swatch_ring: str
    page_bg: str
    side_bg: str
    panel_bg: str
    sub_bg: str
    field_bg: str
    raised_bg: str
    hover_bg: str
    pressed_bg: str
    popup_bg: str
    side: str
    page: str
    panel: str
    raised: str
    hover: str
    field: str
    text: str
    text_2: str
    text_3: str
    disabled: str
    line: str
    line_strong: str
    card_border: str
    accent: str
    accent_bg: str
    accent_hover: str
    accent_hover_bg: str
    on_accent: str
    nav_on_bg: str
    nav_on_fg: str
    nav_on_border: str
    positive: str
    positive_bg: str
    positive_border: str
    accent_soft_bg: str
    accent_soft_border: str
    negative: str
    negative_text: str
    stop_bg: str
    stop_hover: str
    stop_border: str
    row_alt: str
    select_bg: str
    scroll_handle: str
    scroll_hover: str
    pri_dis_bg: str
    pri_dis_fg: str
    kbd_bg: str
    kbd_fg: str
    kbd_border: str
    tab_on_bg: str
    tab_on_fg: str
    chk_bg: str
    chk_check_asset: str
    divine: str


THEMES: list[ThemeSpec] = [
    ThemeSpec(
        id='dark_graphite',
        name='Dark Graphite',
        mode='dark',
        swatch_fill='#131518',
        swatch_ring='#c8a258',
        page_bg='#131518',
        side_bg='#101214',
        panel_bg='#1a1d21',
        sub_bg='#16191d',
        field_bg='#14171b',
        raised_bg='#1f2328',
        hover_bg='#262b32',
        pressed_bg='#181b20',
        popup_bg='#1a1d21',
        side='#101214',
        page='#131518',
        panel='#1a1d21',
        raised='#1f2328',
        hover='#262b32',
        field='#14171b',
        text='#e6e8ec',
        text_2='#9aa2ae',
        text_3='#6d7582',
        disabled='#4c535e',
        line='#262a31',
        line_strong='#343a43',
        card_border='#262a31',
        accent='#c8a258',
        accent_bg='#c8a258',
        accent_hover='#d5b26c',
        accent_hover_bg='#d5b26c',
        on_accent='#12110e',
        nav_on_bg='#21252b',
        nav_on_fg='#e6e8ec',
        nav_on_border='#2e333c',
        positive='#4ea879',
        positive_bg='rgba(78,168,121,0.12)',
        positive_border='rgba(78,168,121,0.34)',
        accent_soft_bg='rgba(200,162,88,0.12)',
        accent_soft_border='rgba(200,162,88,0.34)',
        negative='#d96459',
        negative_text='#e57a70',
        stop_bg='rgba(217,100,89,0.10)',
        stop_hover='rgba(217,100,89,0.18)',
        stop_border='rgba(217,100,89,0.42)',
        row_alt='#16191d',
        select_bg='rgba(230,232,236,0.08)',
        scroll_handle='rgba(230,232,236,0.18)',
        scroll_hover='rgba(230,232,236,0.32)',
        pri_dis_bg='#252930',
        pri_dis_fg='#5b626e',
        kbd_bg='#1a1d21',
        kbd_fg='#9aa2ae',
        kbd_border='#343a43',
        tab_on_bg='#21252b',
        tab_on_fg='#e6e8ec',
        chk_bg='#c8a258',
        chk_check_asset='check.svg',
        divine='#b8c4d4',
    ),
    ThemeSpec(
        id='neutral_light',
        name='Neutral Light',
        mode='light',
        swatch_fill='#f6f7f8',
        swatch_ring='#9a7228',
        page_bg='#f6f7f8',
        side_bg='#eff1f4',
        panel_bg='#ffffff',
        sub_bg='#f2f4f7',
        field_bg='#ffffff',
        raised_bg='#ffffff',
        hover_bg='#e9ecef',
        pressed_bg='#dfe3e8',
        popup_bg='#ffffff',
        side='#eff1f4',
        page='#f6f7f8',
        panel='#ffffff',
        raised='#ffffff',
        hover='#e9ecef',
        field='#ffffff',
        text='#16181d',
        text_2='#4e5663',
        text_3='#76808f',
        disabled='#a3acb8',
        line='#dce0e5',
        line_strong='#c4cad3',
        card_border='#dce0e5',
        accent='#9a7228',
        accent_bg='#9a7228',
        accent_hover='#83601f',
        accent_hover_bg='#83601f',
        on_accent='#ffffff',
        nav_on_bg='#e4e8ee',
        nav_on_fg='#16181d',
        nav_on_border='#cfd5df',
        positive='#1f7a4c',
        positive_bg='rgba(31,122,76,0.10)',
        positive_border='rgba(31,122,76,0.30)',
        accent_soft_bg='rgba(154,114,40,0.10)',
        accent_soft_border='rgba(154,114,40,0.30)',
        negative='#b83a30',
        negative_text='#a53027',
        stop_bg='rgba(184,58,48,0.08)',
        stop_hover='rgba(184,58,48,0.14)',
        stop_border='rgba(184,58,48,0.36)',
        row_alt='#f8f9fb',
        select_bg='rgba(22,24,29,0.07)',
        scroll_handle='rgba(22,24,29,0.18)',
        scroll_hover='rgba(22,24,29,0.32)',
        pri_dis_bg='#dde1e7',
        pri_dis_fg='#8b94a3',
        kbd_bg='#ffffff',
        kbd_fg='#4e5663',
        kbd_border='#c4cad3',
        tab_on_bg='#e4e8ee',
        tab_on_fg='#16181d',
        chk_bg='#9a7228',
        chk_check_asset='check-white.svg',
        divine='#475569',
    ),
]

THEMES_BY_ID: dict[str, ThemeSpec] = {t.id: t for t in THEMES}
CURRENT_THEME: str = DEFAULT_THEME


def normalize_theme_id(theme_id: str | None) -> str:
    if not theme_id:
        return DEFAULT_THEME
    key = str(theme_id).strip().lower()
    if key in THEMES_BY_ID:
        return key
    return LEGACY_THEME_MAP.get(key, DEFAULT_THEME)


def get_theme(theme_id: str | None = None) -> ThemeSpec:
    return THEMES_BY_ID[normalize_theme_id(theme_id or CURRENT_THEME)]


def load_bundled_fonts() -> tuple[str, str, str]:
    """Register bundled Plus Jakarta Sans and JetBrains Mono fonts offline."""
    global _FONTS_LOADED
    if not _FONTS_LOADED:
        font_dir = asset_path('fonts')
        if font_dir.is_dir():
            for name in (
                'PlusJakartaSans-Regular.ttf',
                'PlusJakartaSans-Medium.ttf',
                'PlusJakartaSans-SemiBold.ttf',
                'PlusJakartaSans-Bold.ttf',
                'JetBrainsMono-Regular.ttf',
                'JetBrainsMono-Medium.ttf',
                'JetBrainsMono-SemiBold.ttf',
                'JetBrainsMono-Bold.ttf',
            ):
                p = font_dir / name
                if p.is_file():
                    QFontDatabase.addApplicationFont(str(p))
        _FONTS_LOADED = True
    return HEADING_FONT, UI_FONT, MONO_FONT


def app_font(size: int = 13) -> QFont:
    load_bundled_fonts()
    f = QFont(UI_FONT)
    f.setPixelSize(size)
    return f


def swatch_icon(theme_id: str, size: int = 14) -> QIcon:
    t = get_theme(theme_id)
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(2)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(t.swatch_fill))
    p.setPen(QPen(QColor(t.swatch_ring), 1.8))
    p.drawEllipse(2, 2, size - 4, size - 4)
    p.end()
    return QIcon(pm)


def build_tab_style(theme_id: str | None = None) -> str:
    t = get_theme(theme_id)
    return f"""
QTabWidget::pane {{ border:0; background:transparent; margin-top:4px; }}
QTabBar {{ background:transparent; border-bottom:1px solid {t.line}; }}
QTabBar::tab {{
    background:transparent; color:{t.text_2}; border:0; border-bottom:2px solid transparent; border-radius:0;
    padding:7px 14px; margin-right:6px; font-weight:500; font-size:12.5px;
}}
QTabBar::tab:hover {{ color:{t.text}; }}
QTabBar::tab:selected {{
    background:transparent; color:{t.text}; border-bottom:2px solid {t.accent}; font-weight:600;
}}
"""


def build_menubar_style(theme_id: str | None = None) -> str:
    t = get_theme(theme_id)
    return (
        f"QMenuBar {{ background:{t.side}; color:{t.text_2}; border-bottom:1px solid {t.line}; padding:2px 6px; }}"
        f"QMenuBar::item {{ padding:4px 10px; border-radius:4px; }}"
        f"QMenuBar::item:selected {{ background:{t.hover}; color:{t.text}; }}"
    )


def build_stylesheet(theme_id: str | None = None) -> str:
    t = get_theme(theme_id)
    is_light = t.mode == 'light'
    chev_down = asset_path('chevron-down-dark.svg' if is_light else 'chevron-down.svg').as_posix()
    chev_up = asset_path('chevron-up-dark.svg' if is_light else 'chevron-up.svg').as_posix()
    chev_down_dim = asset_path('chevron-down-dim-light.svg' if is_light else 'chevron-down-dim.svg').as_posix()
    chev_up_dim = asset_path('chevron-up-dim-light.svg' if is_light else 'chevron-up-dim.svg').as_posix()
    checkmark = asset_path(t.chk_check_asset).as_posix()
    menu_check = asset_path('check.svg' if is_light else 'check-light.svg').as_posix()

    return f"""
QMainWindow, QDialog {{ background:{t.page_bg}; }}
QWidget {{ color:{t.text}; font-family:'{UI_FONT}', 'Segoe UI Variable Text', 'Segoe UI'; font-size:13px; }}
QLabel {{ background:transparent; }}

QWidget#sidebar {{ background:{t.side_bg}; }}
QFrame#sidebarEdge {{ background:{t.line}; border:0; }}
QFrame#runBar {{ background:{t.side_bg}; border:0; border-top:1px solid {t.line}; }}
QFrame#runPanel {{ background:{t.side_bg}; border:0; }}
QFrame#cmdBar {{ background:transparent; border:0; border-bottom:1px solid {t.line}; }}
QFrame#recoveryBanner {{ background:{t.stop_bg}; border:0; border-bottom:1px solid {t.stop_border}; }}
QFrame#activityDrawer {{ background:{t.side_bg}; border:0; border-top:1px solid {t.line}; }}
QFrame#contextRail {{ background:transparent; border:0; border-left:1px solid {t.line}; }}

QFrame#panel, QFrame#setupCard {{
    background:{t.panel_bg};
    border:1px solid {t.card_border};
    border-radius:6px;
}}
QFrame#setupCard[tone="success"] {{ border-color:{t.positive_border}; }}
QFrame#setupCard[tone="accent"] {{ border-color:{t.accent_soft_border}; }}
QFrame#setupCard[tone="error"] {{ border-color:{t.stop_border}; }}
QFrame#kpiCard, QFrame#recipeSubCard, QFrame#sideCard {{
    background:transparent;
    border:0;
}}
QFrame#setupGuidance {{
    background:{t.panel_bg};
    border:1px solid {t.accent_soft_border};
    border-radius:5px;
}}

QFrame#stepper {{ border:0; border-bottom:1px solid {t.line}; }}
QFrame#rule {{ background:{t.line}; border:0; min-height:1px; max-height:1px; }}

/* High-contrast Path of Exile item tooltip stays dark across both themes */
QFrame#itemCard {{
    background:#101114;
    border:1px solid #353026;
    border-radius:5px;
}}
QFrame#itemCard QLabel {{ color:#e4e6eb; }}
QFrame#itemCard QLabel#muted {{ color:#8b929e; }}
QFrame#itemCard QLabel#meta {{ color:#8b929e; }}
QFrame#itemCard[rarity="Magic"] {{ border-color:rgba(136,136,255,0.46); }}
QFrame#itemCard[rarity="Rare"] {{ border-color:rgba(245,230,168,0.42); }}
QFrame#itemCard[rarity="Unique"] {{ border-color:rgba(216,132,63,0.52); }}
QFrame#cardRule {{ background:rgba(255,255,255,0.12); border:0; min-height:1px; max-height:1px; }}
QFrame#itemCard[rarity="Magic"] QFrame#cardRule {{ background:rgba(136,136,255,0.28); }}
QFrame#itemCard[rarity="Rare"] QFrame#cardRule {{ background:rgba(245,230,168,0.24); }}

QLabel#brand {{ font-size:14px; font-weight:700; color:{t.text}; }}
QLabel#title {{ font-size:18px; font-weight:700; color:{t.text}; }}
QLabel#heading {{ font-size:15px; font-weight:600; color:{t.text}; }}
QLabel#section {{ font-size:13.5px; font-weight:600; color:{t.text}; }}
QLabel#subtitle {{ color:{t.text_2}; font-size:12.5px; }}
QLabel#muted {{ color:{t.text_3}; font-size:12px; }}
QLabel#mono {{ color:{t.text}; font-size:12.5px; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#monoMuted {{ color:{t.text_3}; font-size:12px; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#meta {{ color:{t.text_3}; font-size:12px; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#figure {{ color:{t.text}; font-size:20px; font-weight:700; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#chaosFigure {{ color:{t.accent}; font-size:26px; font-weight:700; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#divineFigure {{ color:{t.divine}; font-size:22px; font-weight:600; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#fieldLabel {{ color:{t.text_2}; font-weight:500; }}
QLabel#status {{ color:{t.text}; }}
QLabel#status[tone="success"] {{ color:{t.positive}; }}
QLabel#status[tone="error"] {{ color:{t.negative_text}; }}
QLabel#status[tone="running"] {{ color:{t.positive}; }}
QLabel#dot {{ background:{t.disabled}; border-radius:4px; min-width:7px; max-width:7px; min-height:7px; max-height:7px; }}
QLabel#dot[tone="running"] {{ background:{t.positive}; }}
QLabel#dot[tone="success"] {{ background:{t.positive}; }}
QLabel#dot[tone="error"] {{ background:{t.negative}; }}
QLabel#result {{ color:{t.text_2}; font-family:'{MONO_FONT}', 'Consolas'; font-size:12px; }}
QLabel#result[tone="success"] {{ color:{t.positive}; }}
QLabel#countdown {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:38px; font-weight:700; color:{t.accent}; }}

QPushButton, QToolButton {{
    background:{t.raised_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:5px;
    padding:5px 12px; min-height:20px; font-weight:500; font-size:12.5px;
}}
QPushButton:hover, QToolButton:hover {{ background:{t.hover_bg}; border-color:{t.line_strong}; }}
QPushButton:pressed, QToolButton:pressed {{ background:{t.pressed_bg}; }}
QPushButton:focus, QToolButton:focus {{ border-color:{t.accent}; }}
QPushButton:checked {{ background:{t.hover_bg}; border-color:{t.line_strong}; }}
QPushButton:disabled, QToolButton:disabled {{ color:{t.disabled}; background:{t.sub_bg}; border-color:{t.line}; }}

QPushButton#primary {{
    background:{t.accent_bg}; color:{t.on_accent}; border:1px solid {t.accent}; font-weight:600;
}}
QPushButton#primary:hover {{ background:{t.accent_hover_bg}; border-color:{t.accent_hover}; }}
QPushButton#primary:focus {{ border-color:{t.text}; }}
QPushButton#primary:disabled {{ background:{t.pri_dis_bg}; color:{t.pri_dis_fg}; border-color:{t.pri_dis_bg}; }}

QPushButton#stop {{
    background:{t.stop_bg}; color:{t.negative_text}; border:1px solid {t.stop_border};
}}
QPushButton#stop:hover {{ background:{t.stop_hover}; }}
QPushButton#stop:disabled {{ color:{t.disabled}; background:{t.sub_bg}; border-color:{t.line}; }}

QPushButton#quiet {{
    background:transparent; border:1px solid transparent; color:{t.text_2}; padding:5px 9px; font-weight:500;
}}
QPushButton#quiet:hover {{ background:{t.select_bg}; color:{t.text}; }}
QPushButton#quiet:focus {{ border-color:{t.accent}; }}
QPushButton#quiet:disabled {{ color:{t.disabled}; background:transparent; }}

QPushButton#nav {{
    background:transparent; border:1px solid transparent; border-radius:5px;
    padding:0 10px; min-height:32px; max-height:32px; text-align:left;
    color:{t.text_2}; font-weight:500; font-size:13px;
}}
QPushButton#nav:hover {{ background:{t.select_bg}; color:{t.text}; }}
QPushButton#nav:checked {{
    background:{t.nav_on_bg}; color:{t.nav_on_fg};
    border:1px solid {t.nav_on_border}; font-weight:600;
}}
QPushButton#nav:focus {{ border-color:{t.accent}; }}

QPushButton#step {{
    background:transparent; border:0; border-bottom:2px solid transparent; border-radius:0;
    padding:7px 0 9px 0; margin-right:20px; color:{t.text_2}; font-weight:500;
}}
QPushButton#step:hover {{ color:{t.text}; }}
QPushButton#step:checked {{ color:{t.text}; border-bottom-color:{t.accent}; font-weight:600; }}
QPushButton#step:disabled {{ color:{t.disabled}; }}
QPushButton#step:focus {{ color:{t.accent}; }}

QPushButton[hasMenu="true"] {{ padding-right:26px; }}
QPushButton::menu-indicator {{ image:url({chev_down}); subcontrol-origin:padding; subcontrol-position:right center; width:12px; height:12px; right:8px; }}
QPushButton::menu-indicator:disabled {{ image:url({chev_down_dim}); }}
QToolButton#disclosure {{ background:transparent; border:0; color:{t.text_2}; padding:4px 0; text-align:left; font-weight:500; }}
QToolButton#disclosure:hover {{ color:{t.text}; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background:{t.field_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:4px;
    padding:4px 8px; min-height:20px;
    selection-background-color:{t.select_bg}; selection-color:{t.text};
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color:{t.accent_soft_border}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color:{t.accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color:{t.disabled}; background:{t.sub_bg}; border-color:{t.line}; }}
QLineEdit {{ placeholder-text-color:{t.text_3}; }}
QSpinBox, QDoubleSpinBox {{ font-family:'{MONO_FONT}', 'Consolas'; padding-right:22px; }}
QAbstractSpinBox::up-button {{ subcontrol-origin:border; subcontrol-position:top right; width:18px; border:0; background:transparent; margin:2px 2px 0 0; }}
QAbstractSpinBox::down-button {{ subcontrol-origin:border; subcontrol-position:bottom right; width:18px; border:0; background:transparent; margin:0 2px 2px 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{t.hover_bg}; }}
QAbstractSpinBox::up-arrow {{ image:url({chev_up}); width:10px; height:10px; }}
QAbstractSpinBox::down-arrow {{ image:url({chev_down}); width:10px; height:10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image:url({chev_up_dim}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image:url({chev_down_dim}); }}
QComboBox {{ combobox-popup: 0; padding-right:26px; }}
QComboBox::drop-down {{ subcontrol-origin:padding; subcontrol-position:center right; width:24px; border:0; }}
QComboBox::down-arrow {{ image:url({chev_down}); width:12px; height:12px; }}
QComboBox::down-arrow:disabled {{ image:url({chev_down_dim}); }}
QComboBox QAbstractItemView {{
    background:{t.popup_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:0px;
    selection-background-color:{t.select_bg}; selection-color:{t.text};
    padding:3px; outline:0;
}}
QComboBox QAbstractItemView::item {{
    min-height:26px; padding:3px 8px; border-radius:3px;
}}
QComboBox QAbstractItemView::item:hover {{
    background:{t.hover_bg}; color:{t.text};
}}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox, QTableWidget QComboBox, QTableWidget QLineEdit {{
    padding:2px 6px; min-height:20px; border-radius:4px;
}}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox {{ padding-right:20px; }}
QTableWidget QComboBox {{ padding-right:22px; }}

QCheckBox {{ spacing:8px; background:transparent; color:{t.text}; }}
QCheckBox:disabled {{ color:{t.disabled}; }}
QCheckBox::indicator {{ width:15px; height:15px; border:1.5px solid {t.line_strong}; border-radius:3px; background:{t.field_bg}; }}
QCheckBox::indicator:hover {{ border-color:{t.accent}; }}
QCheckBox::indicator:focus {{ border-color:{t.accent}; }}
QCheckBox::indicator:checked {{ background:{t.chk_bg}; border-color:{t.chk_bg}; image:url({checkmark}); }}
QCheckBox::indicator:disabled {{ border-color:{t.line}; background:{t.sub_bg}; }}
QCheckBox::indicator:checked:disabled {{ background:{t.disabled}; border-color:{t.disabled}; }}

QTableWidget, QListWidget, QPlainTextEdit {{
    background:{t.field_bg}; color:{t.text};
    border:1px solid {t.line}; border-radius:4px;
    gridline-color:{t.line}; alternate-background-color:{t.row_alt};
    selection-background-color:{t.select_bg}; selection-color:{t.text}; outline:0;
}}
QTableWidget#flatTable {{
    background:transparent; border:0; border-radius:0; gridline-color:transparent;
}}
QTableWidget#flatTable::item {{
    padding:0 8px; border-bottom:1px solid {t.line};
}}
QTableWidget:focus, QListWidget:focus, QPlainTextEdit:focus {{ border-color:{t.line_strong}; }}
QTableWidget::item {{ padding:0 8px; border:0; }}
QTableWidget::item:focus {{ border:1px solid {t.accent_soft_border}; }}
QListWidget::item:focus {{ border:1px solid {t.accent_soft_border}; }}
QListWidget::item {{ padding:6px 10px; border:0; border-radius:4px; }}
QListWidget::item:selected {{ background:{t.select_bg}; color:{t.text}; font-weight:600; }}
QListWidget::item:hover {{ background:{t.hover_bg}; }}
QTableWidget:disabled, QListWidget:disabled {{ color:{t.disabled}; }}
QTableWidget::indicator {{ width:15px; height:15px; border:1.5px solid {t.line_strong}; border-radius:3px; background:{t.field_bg}; }}
QTableWidget::indicator:checked {{ background:{t.chk_bg}; border-color:{t.chk_bg}; image:url({checkmark}); }}
QHeaderView {{ background:transparent; border:0; }}
QHeaderView::section {{
    background:transparent; color:{t.text_3}; border:0; border-bottom:1px solid {t.line};
    padding:0 8px; min-height:30px; font-size:12px; font-weight:600;
}}
QTableCornerButton::section {{ background:transparent; border:0; }}
QPlainTextEdit {{ padding:6px; }}
QPlainTextEdit#log {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:12px; color:{t.text_2}; background:{t.sub_bg}; border:0; }}
QPlainTextEdit#itemText {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:12px; color:{t.text}; }}

QTabWidget::pane {{ border:0; background:transparent; }}
QStackedWidget {{ background:transparent; }}
QScrollArea {{ background:transparent; border:0; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QScrollBar:vertical {{ background:transparent; width:9px; margin:2px; }}
QScrollBar:horizontal {{ background:transparent; height:9px; margin:2px; }}
QScrollBar::handle:vertical {{ background:{t.scroll_handle}; min-height:24px; border-radius:4px; }}
QScrollBar::handle:horizontal {{ background:{t.scroll_handle}; min-width:24px; border-radius:4px; }}
QScrollBar::handle:hover {{ background:{t.scroll_hover}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
QSplitter::handle {{ background:transparent; }}

QProgressBar {{ background:{t.sub_bg}; border:1px solid {t.line}; border-radius:3px; }}
QProgressBar::chunk {{ background:{t.accent_bg}; border-radius:2px; }}

QToolTip {{ background:{t.popup_bg}; color:{t.text}; border:1px solid {t.line_strong}; border-radius:0px; padding:6px 9px; }}
QMenu {{ background:{t.popup_bg}; color:{t.text}; border:1px solid {t.line_strong}; border-radius:0px; padding:4px; }}
QMenu::item {{ padding:6px 24px 6px 28px; border-radius:3px; }}
QMenu::item:selected {{ background:{t.select_bg}; color:{t.text}; }}
QMenu::item:disabled {{ color:{t.disabled}; }}
QMenu::indicator {{ width:14px; height:14px; left:8px; }}
QMenu::indicator:checked {{ image:url({menu_check}); }}
QMenu::separator {{ height:1px; background:{t.line}; margin:4px 8px; }}
QMessageBox QLabel {{ color:{t.text}; }}
QWidget#usageDetails {{ background:transparent; }}
QLabel#currencyName {{ color:{t.text_2}; }}
QLabel#currencyNumber {{ font-family:'{MONO_FONT}', 'Consolas'; color:{t.text}; }}

QFrame#stepperBar {{ background:transparent; border:0; border-bottom:1px solid {t.line}; border-radius:0; }}
QPushButton#stageStep {{
    background:transparent; border:0; border-bottom:2px solid transparent; border-radius:0;
    padding:7px 10px; min-height:22px; color:{t.text_3}; font-size:12.5px; font-weight:500;
}}
QPushButton#stageStep:hover {{ color:{t.text}; }}
QPushButton#stageStep[state="active"] {{
    background:transparent; border-bottom:2px solid {t.accent}; color:{t.text}; font-weight:600;
}}
QPushButton#stageStep[state="done"] {{
    background:transparent; color:{t.positive}; font-weight:600;
}}
QPushButton#stageStep[state="done"]:hover {{ color:{t.text}; }}
QPushButton#stageStep:disabled {{ color:{t.disabled}; background:transparent; }}

QLabel#badge {{
    background:{t.accent_soft_bg}; color:{t.text_2};
    border:1px solid {t.accent_soft_border}; border-radius:4px;
    padding:2px 8px; min-height:18px; font-size:12px; font-weight:600;
}}
QLabel#badge[tone="success"] {{ background:{t.positive_bg}; color:{t.positive}; border-color:{t.positive_border}; }}
QLabel#badge[tone="active"] {{ background:{t.positive_bg}; color:{t.positive}; border-color:{t.positive_border}; }}
QLabel#badge[tone="error"] {{ background:{t.stop_bg}; color:{t.negative_text}; border-color:{t.stop_border}; }}

QLabel#substepChip {{
    background:{t.sub_bg}; color:{t.text_3}; border:1px solid {t.line};
    border-radius:4px; padding:3px 8px; font-size:12px;
}}
QLabel#substepChip[state="active"] {{
    background:{t.nav_on_bg}; color:{t.nav_on_fg}; border-color:{t.accent_soft_border}; font-weight:600;
}}
QLabel#substepChip[state="done"] {{
    background:{t.positive_bg}; color:{t.positive}; border-color:{t.positive_border}; font-weight:600;
}}
QLabel#routeNode {{
    background:{t.sub_bg}; color:{t.text}; border:1px solid {t.line_strong};
    border-radius:4px; padding:4px 9px; font-size:12px; font-weight:500;
}}
QLabel#routeArrow {{ color:{t.accent}; font-size:13px; font-weight:700; }}
QLabel#specPill {{
    background:{t.sub_bg}; color:{t.text_2}; border:1px solid {t.line};
    border-radius:4px; padding:2px 7px; font-size:11.5px; font-family:'{MONO_FONT}', 'Consolas';
}}
QLabel#kbd {{
    background:{t.kbd_bg}; color:{t.kbd_fg}; border:1px solid {t.kbd_border};
    border-radius:4px; padding:2px 6px; font-size:11.5px; font-family:'{MONO_FONT}', 'Consolas'; font-weight:600;
}}
"""


def set_theme(theme_id: str | None = None) -> ThemeSpec:
    """Update active theme tokens and module-level STYLE for the given theme id."""
    global CURRENT_THEME, SIDE, PAGE, PANEL, RAISED, HOVER, FIELD
    global TEXT, TEXT_2, TEXT_3, DISABLED, LINE, LINE_STRONG
    global ACCENT, ACCENT_HOVER, ON_ACCENT, POSITIVE, NEGATIVE, NEGATIVE_TEXT
    global NAV_ON_FG, DIVINE, STYLE

    spec = get_theme(theme_id or DEFAULT_THEME)
    CURRENT_THEME = spec.id
    SIDE = spec.side
    PAGE = spec.page
    PANEL = spec.panel
    RAISED = spec.raised
    HOVER = spec.hover
    FIELD = spec.field
    TEXT = spec.text
    TEXT_2 = spec.text_2
    TEXT_3 = spec.text_3
    DISABLED = spec.disabled
    LINE = spec.line
    LINE_STRONG = spec.line_strong
    ACCENT = spec.accent
    ACCENT_HOVER = spec.accent_hover
    ON_ACCENT = spec.on_accent
    POSITIVE = spec.positive
    NEGATIVE = spec.negative
    NEGATIVE_TEXT = spec.negative_text
    NAV_ON_FG = spec.nav_on_fg
    DIVINE = spec.divine
    STYLE = build_stylesheet(spec.id)
    return spec


# Initialize default theme tokens at import time (Dark Graphite)
SIDE = PAGE = PANEL = RAISED = HOVER = FIELD = ''
TEXT = TEXT_2 = TEXT_3 = DISABLED = LINE = LINE_STRONG = ''
ACCENT = ACCENT_HOVER = ON_ACCENT = POSITIVE = NEGATIVE = NEGATIVE_TEXT = ''
NAV_ON_FG = DIVINE = ''
STYLE = ''
set_theme(DEFAULT_THEME)
