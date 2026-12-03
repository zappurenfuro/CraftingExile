"""Theme system with 7 switchable color palettes and bundled fonts.

Default theme: Swiss Alabaster (flat light).
Bundled fonts: Fraunces (headings), Plus Jakarta Sans (body), JetBrains Mono (numbers and logs).
Game rarity and modifier colors stay inside the dark item card.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPen, QPixmap

from .storage import asset_path

# Game world, item card only (always high-contrast dark PoE tooltip)
RARITY = {'Normal': '#d4d6dc', 'Magic': '#8888ff', 'Rare': '#f5e6a8', 'Unique': '#d8843f'}
MOD_BLUE = '#9bb0fa'

HEADING_FONT = 'Fraunces'
UI_FONT = 'Plus Jakarta Sans'
MONO_FONT = 'JetBrains Mono'
_FONTS_LOADED = False

DEFAULT_THEME = 'swiss_alabaster'


@dataclass(frozen=True)
class ThemeSpec:
    id: str
    name: str
    mode: str  # 'light' or 'dark'
    swatch_fill: str
    swatch_ring: str
    # Core surfaces (may be solid hex or qlineargradient)
    page_bg: str
    side_bg: str
    panel_bg: str
    sub_bg: str
    field_bg: str
    raised_bg: str
    hover_bg: str
    pressed_bg: str
    popup_bg: str
    # Solid fallback colour tokens for Qt painters & legacy callers
    side: str
    page: str
    panel: str
    raised: str
    hover: str
    field: str
    # Text roles
    text: str
    text_2: str
    text_3: str
    disabled: str
    # Lines & borders
    line: str
    line_strong: str
    card_border: str
    # Primary & active navigation accents
    accent: str
    accent_bg: str
    accent_hover: str
    accent_hover_bg: str
    on_accent: str
    nav_on_bg: str
    nav_on_fg: str
    nav_on_border: str
    # Semantic colours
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
    # Subtle table/list selection and scrollbars
    row_alt: str
    select_bg: str
    scroll_handle: str
    scroll_hover: str
    # Primary disabled & keycap
    pri_dis_bg: str
    pri_dis_fg: str
    kbd_bg: str
    kbd_fg: str
    kbd_border: str
    # Tab bar
    tab_on_bg: str
    tab_on_fg: str
    # Checkbox checked state
    chk_bg: str
    chk_check_asset: str


THEMES: list[ThemeSpec] = [
    ThemeSpec(
        id='swiss_alabaster',
        name='Swiss Alabaster',
        mode='light',
        swatch_fill='#f4f5f7',
        swatch_ring='#16181d',
        page_bg='#f4f5f7',
        side_bg='#eceef2',
        panel_bg='#ffffff',
        sub_bg='#f7f8fa',
        field_bg='#ffffff',
        raised_bg='#ffffff',
        hover_bg='#eef0f4',
        pressed_bg='#e4e7ed',
        popup_bg='#ffffff',
        side='#eceef2',
        page='#f4f5f7',
        panel='#ffffff',
        raised='#ffffff',
        hover='#eef0f4',
        field='#ffffff',
        text='#16181d',
        text_2='#4b5260',
        text_3='#737b8b',
        disabled='#a6aebc',
        line='#dfe3ea',
        line_strong='#cfd5df',
        card_border='#dfe3ea',
        accent='#16181d',
        accent_bg='#16181d',
        accent_hover='#2a2e38',
        accent_hover_bg='#2a2e38',
        on_accent='#ffffff',
        nav_on_bg='#16181d',
        nav_on_fg='#ffffff',
        nav_on_border='#16181d',
        positive='#146c43',
        positive_bg='rgba(24,140,86,0.11)',
        positive_border='rgba(24,140,86,0.28)',
        accent_soft_bg='rgba(22,24,29,0.07)',
        accent_soft_border='rgba(22,24,29,0.16)',
        negative='#c9343b',
        negative_text='#b4232a',
        stop_bg='#fdf2f2',
        stop_hover='#fbe4e5',
        stop_border='rgba(201,52,59,0.34)',
        row_alt='#f8f9fb',
        select_bg='rgba(22,24,29,0.08)',
        scroll_handle='rgba(22,24,29,0.18)',
        scroll_hover='rgba(22,24,29,0.32)',
        pri_dis_bg='#d9dde5',
        pri_dis_fg='#8c94a3',
        kbd_bg='#16181d',
        kbd_fg='#ffffff',
        kbd_border='#16181d',
        tab_on_bg='rgba(22,24,29,0.09)',
        tab_on_fg='#16181d',
        chk_bg='#16181d',
        chk_check_asset='check-white.svg',
    ),
    ThemeSpec(
        id='nordic_slate_matte',
        name='Nordic Slate Matte',
        mode='light',
        swatch_fill='#e1e5eb',
        swatch_ring='#223044',
        page_bg='#e1e5eb',
        side_bg='#d6dce4',
        panel_bg='#f8f9fb',
        sub_bg='#eef1f6',
        field_bg='#ffffff',
        raised_bg='#f8f9fb',
        hover_bg='#e6ebf2',
        pressed_bg='#d8dfe9',
        popup_bg='#f8f9fb',
        side='#d6dce4',
        page='#e1e5eb',
        panel='#f8f9fb',
        raised='#f8f9fb',
        hover='#e6ebf2',
        field='#ffffff',
        text='#1a222e',
        text_2='#495566',
        text_3='#6e7a8c',
        disabled='#9ca6b5',
        line='#cdd4de',
        line_strong='#b8c2d0',
        card_border='#cdd4de',
        accent='#223044',
        accent_bg='#223044',
        accent_hover='#31435e',
        accent_hover_bg='#31435e',
        on_accent='#ffffff',
        nav_on_bg='#223044',
        nav_on_fg='#ffffff',
        nav_on_border='#223044',
        positive='#146c43',
        positive_bg='rgba(24,140,86,0.12)',
        positive_border='rgba(24,140,86,0.30)',
        accent_soft_bg='rgba(34,48,68,0.09)',
        accent_soft_border='rgba(34,48,68,0.20)',
        negative='#c9343b',
        negative_text='#ad232a',
        stop_bg='#f8e8e9',
        stop_hover='#f4d9db',
        stop_border='rgba(201,52,59,0.36)',
        row_alt='#f1f4f8',
        select_bg='rgba(34,48,68,0.10)',
        scroll_handle='rgba(34,48,68,0.20)',
        scroll_hover='rgba(34,48,68,0.34)',
        pri_dis_bg='#c9d1dd',
        pri_dis_fg='#7f8b9c',
        kbd_bg='#223044',
        kbd_fg='#ffffff',
        kbd_border='#223044',
        tab_on_bg='rgba(34,48,68,0.11)',
        tab_on_fg='#1a222e',
        chk_bg='#223044',
        chk_check_asset='check-white.svg',
    ),
    ThemeSpec(
        id='snow_country_frost',
        name='Snow Country Frost',
        mode='light',
        swatch_fill='#d6d9de',
        swatch_ring='#252932',
        page_bg='qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0.00 #e8ebf0, stop:0.42 #d6d9de, stop:0.78 #c3cad3, stop:1.00 #aab2be)',
        side_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(255,255,255,0.74), stop:1.00 rgba(228,232,239,0.62))',
        panel_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(255,255,255,0.86), stop:1.00 rgba(255,255,255,0.68))',
        sub_bg='rgba(240,243,247,0.82)',
        field_bg='rgba(255,255,255,0.88)',
        raised_bg='rgba(255,255,255,0.84)',
        hover_bg='rgba(255,255,255,0.96)',
        pressed_bg='rgba(232,236,242,0.92)',
        popup_bg='#f4f6f9',
        side='#dfe3e9',
        page='#d6d9de',
        panel='#f5f7fa',
        raised='#f2f4f8',
        hover='#ffffff',
        field='#ffffff',
        text='#1a1f28',
        text_2='#4a515e',
        text_3='#6b7382',
        disabled='#9aa2b0',
        line='rgba(37,41,50,0.11)',
        line_strong='rgba(37,41,50,0.20)',
        card_border='rgba(255,255,255,0.88)',
        accent='#252932',
        accent_bg='qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0.00 #252932, stop:1.00 #3e4554)',
        accent_hover='#363c49',
        accent_hover_bg='qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0.00 #333946, stop:1.00 #4c5466)',
        on_accent='#ffffff',
        nav_on_bg='rgba(37,41,50,0.93)',
        nav_on_fg='#f5f7fa',
        nav_on_border='rgba(37,41,50,0.93)',
        positive='#157347',
        positive_bg='rgba(24,140,86,0.12)',
        positive_border='rgba(24,140,86,0.28)',
        accent_soft_bg='rgba(37,41,50,0.08)',
        accent_soft_border='rgba(37,41,50,0.16)',
        negative='#c9343b',
        negative_text='#a82229',
        stop_bg='rgba(252,235,236,0.86)',
        stop_hover='rgba(249,220,222,0.95)',
        stop_border='rgba(201,52,59,0.34)',
        row_alt='rgba(235,239,245,0.60)',
        select_bg='rgba(37,41,50,0.10)',
        scroll_handle='rgba(37,41,50,0.22)',
        scroll_hover='rgba(37,41,50,0.36)',
        pri_dis_bg='rgba(170,178,190,0.55)',
        pri_dis_fg='#6b7382',
        kbd_bg='#252932',
        kbd_fg='#f5f7fa',
        kbd_border='#252932',
        tab_on_bg='rgba(37,41,50,0.11)',
        tab_on_fg='#1a1f28',
        chk_bg='#252932',
        chk_check_asset='check-white.svg',
    ),
    ThemeSpec(
        id='snow_country_midnight',
        name='Snow Country Midnight',
        mode='dark',
        swatch_fill='#2a303d',
        swatch_ring='#e4e8ee',
        page_bg='qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0.00 #161a22, stop:0.42 #242934, stop:0.80 #3f4655, stop:1.00 #5f6777)',
        side_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(16,19,26,0.90), stop:1.00 rgba(20,24,32,0.80))',
        panel_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(26,31,41,0.82), stop:1.00 rgba(18,22,30,0.70))',
        sub_bg='rgba(13,16,22,0.66)',
        field_bg='rgba(13,16,22,0.74)',
        raised_bg='rgba(46,53,66,0.78)',
        hover_bg='rgba(62,71,88,0.86)',
        pressed_bg='rgba(32,37,47,0.88)',
        popup_bg='#1e232e',
        side='#141820',
        page='#1f242f',
        panel='#232936',
        raised='#333b4a',
        hover='#424c5f',
        field='#131720',
        text='#f3f5f8',
        text_2='#bac2ce',
        text_3='#8b93a3',
        disabled='#5e6574',
        line='rgba(214,217,222,0.12)',
        line_strong='rgba(214,217,222,0.22)',
        card_border='rgba(214,217,222,0.16)',
        accent='#e4e8ee',
        accent_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 #e4e8ee, stop:1.00 #b9c1cd)',
        accent_hover='#f4f6fa',
        accent_hover_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 #f4f6fa, stop:1.00 #cdd4de)',
        on_accent='#151921',
        nav_on_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 rgba(214,217,222,0.24), stop:1.00 rgba(155,162,172,0.10))',
        nav_on_fg='#ffffff',
        nav_on_border='rgba(214,217,222,0.36)',
        positive='#7be8b4',
        positive_bg='rgba(110,224,169,0.15)',
        positive_border='rgba(110,224,169,0.34)',
        accent_soft_bg='rgba(214,217,222,0.12)',
        accent_soft_border='rgba(214,217,222,0.28)',
        negative='#e37078',
        negative_text='#f4aeb3',
        stop_bg='rgba(56,35,41,0.82)',
        stop_hover='rgba(74,45,53,0.92)',
        stop_border='rgba(227,112,120,0.42)',
        row_alt='rgba(255,255,255,0.03)',
        select_bg='rgba(214,217,222,0.16)',
        scroll_handle='rgba(214,217,222,0.20)',
        scroll_hover='rgba(214,217,222,0.34)',
        pri_dis_bg='rgba(66,73,88,0.55)',
        pri_dis_fg='#7f8796',
        kbd_bg='rgba(255,255,255,0.10)',
        kbd_fg='#f3f5f8',
        kbd_border='rgba(214,217,222,0.26)',
        tab_on_bg='rgba(255,255,255,0.13)',
        tab_on_fg='#ffffff',
        chk_bg='#e4e8ee',
        chk_check_asset='check.svg',
    ),
    ThemeSpec(
        id='obsidian_linear',
        name='Obsidian Linear',
        mode='dark',
        swatch_fill='#111318',
        swatch_ring='#f2f4f8',
        page_bg='#111318',
        side_bg='#0b0d10',
        panel_bg='#171a21',
        sub_bg='#11141a',
        field_bg='#0f1217',
        raised_bg='#1f242e',
        hover_bg='#282e3b',
        pressed_bg='#181c24',
        popup_bg='#1a1e26',
        side='#0b0d10',
        page='#111318',
        panel='#171a21',
        raised='#1f242e',
        hover='#282e3b',
        field='#0f1217',
        text='#f3f5f8',
        text_2='#a4acb9',
        text_3='#6f7785',
        disabled='#4d5360',
        line='#242934',
        line_strong='#323948',
        card_border='#242934',
        accent='#f2f4f8',
        accent_bg='#f2f4f8',
        accent_hover='#ffffff',
        accent_hover_bg='#ffffff',
        on_accent='#0e1014',
        nav_on_bg='#1f242e',
        nav_on_fg='#f3f5f8',
        nav_on_border='#2e3544',
        positive='#6ee0a9',
        positive_bg='rgba(110,224,169,0.13)',
        positive_border='rgba(110,224,169,0.32)',
        accent_soft_bg='rgba(242,244,248,0.10)',
        accent_soft_border='rgba(242,244,248,0.22)',
        negative='#e5484d',
        negative_text='#f4a3a7',
        stop_bg='#291619',
        stop_hover='#361d21',
        stop_border='rgba(229,72,77,0.42)',
        row_alt='#14171d',
        select_bg='rgba(242,244,248,0.12)',
        scroll_handle='rgba(242,244,248,0.16)',
        scroll_hover='rgba(242,244,248,0.28)',
        pri_dis_bg='#242832',
        pri_dis_fg='#616878',
        kbd_bg='#1f242e',
        kbd_fg='#f3f5f8',
        kbd_border='#323948',
        tab_on_bg='#232834',
        tab_on_fg='#ffffff',
        chk_bg='#f2f4f8',
        chk_check_asset='check.svg',
    ),
    ThemeSpec(
        id='graphite_gold',
        name='Graphite & Gold',
        mode='dark',
        swatch_fill='#151518',
        swatch_ring='#dfc48c',
        page_bg='#151518',
        side_bg='#101012',
        panel_bg='#1d1d21',
        sub_bg='#141417',
        field_bg='#111114',
        raised_bg='#26262b',
        hover_bg='#303036',
        pressed_bg='#1c1c20',
        popup_bg='#1f1f24',
        side='#101012',
        page='#151518',
        panel='#1d1d21',
        raised='#26262b',
        hover='#303036',
        field='#111114',
        text='#f4f1ea',
        text_2='#b7b2a8',
        text_3='#7d7970',
        disabled='#57544e',
        line='#2b2b30',
        line_strong='#3c3b40',
        card_border='#2b2b30',
        accent='#dfc48c',
        accent_bg='#dfc48c',
        accent_hover='#ebd3a2',
        accent_hover_bg='#ebd3a2',
        on_accent='#17140e',
        nav_on_bg='#28251e',
        nav_on_fg='#f4f1ea',
        nav_on_border='#4b4230',
        positive='#65cf97',
        positive_bg='rgba(101,207,151,0.13)',
        positive_border='rgba(101,207,151,0.32)',
        accent_soft_bg='rgba(223,196,140,0.14)',
        accent_soft_border='rgba(223,196,140,0.36)',
        negative='#e5484d',
        negative_text='#f2a3a6',
        stop_bg='#2b1719',
        stop_hover='#381e20',
        stop_border='rgba(229,72,77,0.44)',
        row_alt='#17171b',
        select_bg='rgba(223,196,140,0.16)',
        scroll_handle='rgba(244,241,234,0.16)',
        scroll_hover='rgba(244,241,234,0.28)',
        pri_dis_bg='#2c2820',
        pri_dis_fg='#6e6758',
        kbd_bg='#28251e',
        kbd_fg='#dfc48c',
        kbd_border='#4b4230',
        tab_on_bg='rgba(223,196,140,0.15)',
        tab_on_fg='#f4f1ea',
        chk_bg='#dfc48c',
        chk_check_asset='check.svg',
    ),
    ThemeSpec(
        id='shrine_gate',
        name='Shrine Gate',
        mode='dark',
        swatch_fill='#2d1827',
        swatch_ring='#e4b0a6',
        page_bg='qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0.00 #0e101b, stop:0.42 #281625, stop:0.78 #55232c, stop:1.00 #7e4542)',
        side_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(13,13,22,0.92), stop:1.00 rgba(28,16,26,0.82))',
        panel_bg='qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 rgba(32,20,31,0.82), stop:1.00 rgba(20,14,22,0.72))',
        sub_bg='rgba(15,11,18,0.68)',
        field_bg='rgba(14,10,18,0.76)',
        raised_bg='rgba(58,34,48,0.78)',
        hover_bg='rgba(78,44,60,0.88)',
        pressed_bg='rgba(40,22,34,0.90)',
        popup_bg='#241522',
        side='#10101a',
        page='#1b121e',
        panel='#241724',
        raised='#3a2230',
        hover='#4e2c3c',
        field='#110d15',
        text='#f7efec',
        text_2='#d4bcba',
        text_3='#a1868a',
        disabled='#6b555d',
        line='rgba(230,198,194,0.14)',
        line_strong='rgba(230,198,194,0.24)',
        card_border='rgba(230,198,194,0.16)',
        accent='#e4b0a6',
        accent_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 #e4b0a6, stop:1.00 #c4746a)',
        accent_hover='#f0c4bc',
        accent_hover_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 #f0c4bc, stop:1.00 #d6857b)',
        on_accent='#1a0c10',
        nav_on_bg='qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0.00 rgba(212,138,128,0.26), stop:1.00 rgba(124,45,50,0.12))',
        nav_on_fg='#f7efec',
        nav_on_border='rgba(212,138,128,0.42)',
        positive='#7be8b4',
        positive_bg='rgba(110,224,169,0.14)',
        positive_border='rgba(110,224,169,0.34)',
        accent_soft_bg='rgba(228,176,166,0.16)',
        accent_soft_border='rgba(228,176,166,0.36)',
        negative='#e3626a',
        negative_text='#f5a8ad',
        stop_bg='rgba(64,24,34,0.84)',
        stop_hover='rgba(84,32,44,0.92)',
        stop_border='rgba(227,98,106,0.46)',
        row_alt='rgba(255,255,255,0.03)',
        select_bg='rgba(228,176,166,0.18)',
        scroll_handle='rgba(230,198,194,0.20)',
        scroll_hover='rgba(230,198,194,0.34)',
        pri_dis_bg='rgba(66,42,50,0.58)',
        pri_dis_fg='#856c72',
        kbd_bg='rgba(230,198,194,0.12)',
        kbd_fg='#f7efec',
        kbd_border='rgba(230,198,194,0.28)',
        tab_on_bg='rgba(228,176,166,0.16)',
        tab_on_fg='#f7efec',
        chk_bg='#e4b0a6',
        chk_check_asset='check.svg',
    ),
]

THEME_BY_ID: dict[str, ThemeSpec] = {t.id: t for t in THEMES}
CURRENT_THEME: str = DEFAULT_THEME


def get_theme(theme_id: str | None = None) -> ThemeSpec:
    if theme_id and theme_id in THEME_BY_ID:
        return THEME_BY_ID[theme_id]
    return THEME_BY_ID.get(CURRENT_THEME, THEME_BY_ID[DEFAULT_THEME])


def load_bundled_fonts() -> tuple[str, str, str]:
    """Load Fraunces, Plus Jakarta Sans, and JetBrains Mono from assets/fonts once per process."""
    global _FONTS_LOADED, HEADING_FONT, UI_FONT, MONO_FONT
    if _FONTS_LOADED:
        return HEADING_FONT, UI_FONT, MONO_FONT
    fonts_dir = asset_path('fonts')
    loaded_families: set[str] = set()
    if fonts_dir.is_dir():
        for ttf in sorted(fonts_dir.glob('*.ttf')):
            fid = QFontDatabase.addApplicationFont(str(ttf))
            if fid >= 0:
                loaded_families.update(QFontDatabase.applicationFontFamilies(fid))
    HEADING_FONT = 'Fraunces' if 'Fraunces' in loaded_families else 'Georgia'
    UI_FONT = 'Plus Jakarta Sans' if 'Plus Jakarta Sans' in loaded_families else 'Segoe UI'
    MONO_FONT = 'JetBrains Mono' if 'JetBrains Mono' in loaded_families else 'Consolas'
    _FONTS_LOADED = True
    return HEADING_FONT, UI_FONT, MONO_FONT


def app_font(size: int = 13) -> QFont:
    load_bundled_fonts()
    f = QFont(UI_FONT)
    f.setPixelSize(size)
    return f


def swatch_icon(theme_id: str, size: int = 14) -> QIcon:
    """Crisp circular color swatch icon for the sidebar Color Theme selector."""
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
QTabWidget::pane {{ border:0; background:transparent; margin-top:6px; }}
QTabBar {{ background:transparent; }}
QTabBar::tab {{
    background:transparent; color:{t.text_2}; border:0; border-radius:8px;
    padding:7px 14px; margin-right:4px; font-weight:500; font-size:12.5px;
}}
QTabBar::tab:hover {{ color:{t.text}; background:{t.select_bg}; }}
QTabBar::tab:selected {{
    background:{t.tab_on_bg}; color:{t.tab_on_fg}; font-weight:700;
}}
"""


def build_menubar_style(theme_id: str | None = None) -> str:
    t = get_theme(theme_id)
    return (
        f"QMenuBar {{ background:{t.side}; color:{t.text_2}; border-bottom:1px solid {t.line}; padding:2px 6px; }}"
        f"QMenuBar::item {{ padding:4px 10px; border-radius:5px; }}"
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
    item_card_bg = 'qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0.00 #171a22, stop:1.00 #0e1016)'
    item_card_border = 'rgba(22,24,29,0.28)' if is_light else t.line_strong

    return f"""
QMainWindow, QDialog {{ background:{t.page_bg}; }}
QWidget {{ color:{t.text}; font-family:'{UI_FONT}', 'Segoe UI'; font-size:13px; }}
QLabel {{ background:transparent; }}

QWidget#sidebar {{ background:{t.side_bg}; }}
QFrame#sidebarEdge {{ background:{t.line}; border:0; }}
QFrame#runBar {{ background:{t.side_bg}; border:0; border-top:1px solid {t.line}; }}
QFrame#runPanel {{ background:{t.side_bg}; border:0; }}

QFrame#panel, QFrame#setupCard {{
    background:{t.panel_bg};
    border:1px solid {t.card_border};
    border-radius:14px;
}}
QFrame#setupCard[tone="success"] {{ border-color:{t.positive_border}; }}
QFrame#setupCard[tone="accent"] {{ border-color:{t.accent_soft_border}; }}
QFrame#setupCard[tone="error"] {{ border-color:{t.stop_border}; }}

QFrame#kpiCard {{
    background:{t.panel_bg};
    border:1px solid {t.card_border};
    border-radius:13px;
}}
QFrame#recipeSubCard {{
    background:{t.sub_bg};
    border:1px solid {t.line};
    border-radius:11px;
}}
QFrame#sideCard {{
    background:{t.panel_bg};
    border:1px solid {t.card_border};
    border-radius:12px;
}}
QFrame#setupGuidance {{
    background:{t.panel_bg};
    border:1px solid {t.accent_soft_border};
    border-radius:10px;
}}

QFrame#stepper {{ border:0; border-bottom:1px solid {t.line}; }}
QFrame#rule {{ background:{t.line}; border:0; min-height:1px; max-height:1px; }}

/* High-contrast Path of Exile item card stays dark obsidian across all themes */
QFrame#itemCard {{
    background:{item_card_bg};
    border:1px solid {item_card_border};
    border-radius:12px;
}}
QFrame#itemCard QLabel {{ color:#eef0f6; }}
QFrame#itemCard QLabel#muted {{ color:#9ea6b6; }}
QFrame#itemCard QLabel#meta {{ color:#9ea6b6; }}
QFrame#itemCard[rarity="Magic"] {{ border-color:rgba(136,136,255,0.46); }}
QFrame#itemCard[rarity="Rare"] {{ border-color:rgba(245,230,168,0.42); }}
QFrame#itemCard[rarity="Unique"] {{ border-color:rgba(216,132,63,0.52); }}
QFrame#cardRule {{ background:rgba(255,255,255,0.12); border:0; min-height:1px; max-height:1px; }}
QFrame#itemCard[rarity="Magic"] QFrame#cardRule {{ background:rgba(136,136,255,0.28); }}
QFrame#itemCard[rarity="Rare"] QFrame#cardRule {{ background:rgba(245,230,168,0.24); }}

/* Font roles: Fraunces headings, Plus Jakarta Sans body, JetBrains Mono numerals */
QLabel#brand {{ font-family:'{HEADING_FONT}', 'Georgia'; font-size:16px; font-weight:700; color:{t.text}; }}
QLabel#title {{ font-family:'{HEADING_FONT}', 'Georgia'; font-size:23px; font-weight:600; color:{t.text}; }}
QLabel#heading {{ font-family:'{HEADING_FONT}', 'Georgia'; font-size:17px; font-weight:600; color:{t.text}; }}
QLabel#section {{ font-family:'{HEADING_FONT}', 'Georgia'; font-size:14.5px; font-weight:600; color:{t.text}; }}
QLabel#navSection {{ font-size:10px; font-weight:700; color:{t.text_3}; padding:10px 10px 4px 10px; }}
QLabel#sideCardLabel {{ font-size:10px; font-weight:700; color:{t.text_3}; }}
QLabel#subtitle {{ color:{t.text_2}; font-size:12.5px; }}
QLabel#muted {{ color:{t.text_3}; font-size:12px; }}
QLabel#meta {{ color:{t.text_3}; font-size:12px; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#figure {{ color:{t.text}; font-size:22px; font-weight:700; font-family:'{MONO_FONT}', 'Consolas'; }}
QLabel#fieldLabel {{ color:{t.text_2}; font-weight:500; }}
QLabel#status {{ color:{t.text}; }}
QLabel#status[tone="success"] {{ color:{t.positive}; }}
QLabel#status[tone="error"] {{ color:{t.negative_text}; }}
QLabel#status[tone="running"] {{ color:{t.accent}; }}
QLabel#dot {{ background:{t.disabled}; border-radius:4px; min-width:8px; max-width:8px; min-height:8px; max-height:8px; }}
QLabel#dot[tone="running"] {{ background:{t.accent}; }}
QLabel#dot[tone="success"] {{ background:{t.positive}; }}
QLabel#dot[tone="error"] {{ background:{t.negative}; }}
QLabel#result {{ color:{t.text_2}; font-family:'{MONO_FONT}', 'Consolas'; font-size:12px; }}
QLabel#result[tone="success"] {{ color:{t.positive}; }}
QLabel#countdown {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:40px; font-weight:700; color:{t.accent}; }}

QPushButton, QToolButton {{
    background:{t.raised_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:9px;
    padding:7px 13px; min-height:20px; font-weight:600; font-size:12.5px;
}}
QPushButton:hover, QToolButton:hover {{ background:{t.hover_bg}; border-color:{t.accent_soft_border}; }}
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
    background:transparent; border:1px solid transparent; color:{t.text_2}; padding:6px 10px; font-weight:500;
}}
QPushButton#quiet:hover {{ background:{t.select_bg}; color:{t.text}; }}
QPushButton#quiet:focus {{ border-color:{t.accent}; }}
QPushButton#quiet:disabled {{ color:{t.disabled}; background:transparent; }}

QPushButton#nav {{
    background:transparent; border:1px solid transparent; border-radius:9px;
    padding:0 11px; min-height:34px; max-height:34px; text-align:left;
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
    padding:8px 0 10px 0; margin-right:20px; color:{t.text_2}; font-weight:500;
}}
QPushButton#step:hover {{ color:{t.text}; }}
QPushButton#step:checked {{ color:{t.text}; border-bottom-color:{t.accent}; font-weight:600; }}
QPushButton#step:disabled {{ color:{t.disabled}; }}
QPushButton#step:focus {{ color:{t.accent}; }}

QPushButton[hasMenu="true"] {{ padding-right:28px; }}
QPushButton::menu-indicator {{ image:url({chev_down}); subcontrol-origin:padding; subcontrol-position:right center; width:12px; height:12px; right:8px; }}
QPushButton::menu-indicator:disabled {{ image:url({chev_down_dim}); }}
QToolButton#disclosure {{ background:transparent; border:0; color:{t.text_2}; padding:4px 0; text-align:left; font-weight:500; }}
QToolButton#disclosure:hover {{ color:{t.text}; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background:{t.field_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:8px;
    padding:5px 9px; min-height:20px;
    selection-background-color:{t.select_bg}; selection-color:{t.text};
}}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color:{t.accent_soft_border}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color:{t.accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ color:{t.disabled}; background:{t.sub_bg}; border-color:{t.line}; }}
QLineEdit {{ placeholder-text-color:{t.text_3}; }}
QSpinBox, QDoubleSpinBox {{ font-family:'{MONO_FONT}', 'Consolas'; padding-right:24px; }}
QAbstractSpinBox::up-button {{ subcontrol-origin:border; subcontrol-position:top right; width:20px; border:0; background:transparent; margin:2px 2px 0 0; border-top-right-radius:4px; }}
QAbstractSpinBox::down-button {{ subcontrol-origin:border; subcontrol-position:bottom right; width:20px; border:0; background:transparent; margin:0 2px 2px 0; border-bottom-right-radius:4px; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background:{t.hover_bg}; }}
QAbstractSpinBox::up-arrow {{ image:url({chev_up}); width:10px; height:10px; }}
QAbstractSpinBox::down-arrow {{ image:url({chev_down}); width:10px; height:10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image:url({chev_up_dim}); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image:url({chev_down_dim}); }}
QComboBox {{ combobox-popup: 0; padding-right:28px; }}
QComboBox::drop-down {{ subcontrol-origin:padding; subcontrol-position:center right; width:26px; border:0; }}
QComboBox::down-arrow {{ image:url({chev_down}); width:12px; height:12px; }}
QComboBox::down-arrow:disabled {{ image:url({chev_down_dim}); }}
QComboBox QAbstractItemView {{
    background:{t.popup_bg}; color:{t.text};
    border:1px solid {t.line_strong}; border-radius:0px;
    selection-background-color:{t.select_bg}; selection-color:{t.text};
    padding:4px; outline:0;
}}
QComboBox QAbstractItemView::item {{
    min-height:28px; padding:4px 10px; border-radius:5px;
}}
QComboBox QAbstractItemView::item:hover {{
    background:{t.hover_bg}; color:{t.text};
}}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox, QTableWidget QComboBox, QTableWidget QLineEdit {{
    padding:2px 6px; min-height:20px; border-radius:6px;
}}
QTableWidget QSpinBox, QTableWidget QDoubleSpinBox {{ padding-right:22px; }}
QTableWidget QComboBox {{ padding-right:24px; }}

QCheckBox {{ spacing:8px; background:transparent; color:{t.text}; }}
QCheckBox:disabled {{ color:{t.disabled}; }}
QCheckBox::indicator {{ width:15px; height:15px; border:1.5px solid {t.line_strong}; border-radius:4px; background:{t.field_bg}; }}
QCheckBox::indicator:hover {{ border-color:{t.accent}; }}
QCheckBox::indicator:focus {{ border-color:{t.accent}; }}
QCheckBox::indicator:checked {{ background:{t.chk_bg}; border-color:{t.chk_bg}; image:url({checkmark}); }}
QCheckBox::indicator:disabled {{ border-color:{t.line}; background:{t.sub_bg}; }}
QCheckBox::indicator:checked:disabled {{ background:{t.disabled}; border-color:{t.disabled}; }}

QTableWidget, QListWidget, QPlainTextEdit {{
    background:{t.field_bg}; color:{t.text};
    border:1px solid {t.line}; border-radius:10px;
    gridline-color:{t.line}; alternate-background-color:{t.row_alt};
    selection-background-color:{t.select_bg}; selection-color:{t.text}; outline:0;
}}
QTableWidget:focus, QListWidget:focus, QPlainTextEdit:focus {{ border-color:{t.line_strong}; }}
QTableWidget::item {{ padding:0 8px; border:0; }}
QTableWidget::item:focus {{ border:1px solid {t.accent_soft_border}; }}
QListWidget::item:focus {{ border:1px solid {t.accent_soft_border}; }}
QListWidget::item {{ padding:7px 10px; border:0; border-radius:6px; }}
QListWidget::item:selected {{ background:{t.select_bg}; color:{t.text}; font-weight:600; }}
QListWidget::item:hover {{ background:{t.hover_bg}; }}
QTableWidget:disabled, QListWidget:disabled {{ color:{t.disabled}; }}
QTableWidget::indicator {{ width:15px; height:15px; border:1.5px solid {t.line_strong}; border-radius:4px; background:{t.field_bg}; }}
QTableWidget::indicator:checked {{ background:{t.chk_bg}; border-color:{t.chk_bg}; image:url({checkmark}); }}
QHeaderView {{ background:transparent; border:0; }}
QHeaderView::section {{
    background:{t.sub_bg}; color:{t.text_3}; border:0; border-bottom:1px solid {t.line};
    padding:0 8px; min-height:32px; font-size:11.5px; font-weight:600;
}}
QTableCornerButton::section {{ background:{t.sub_bg}; border:0; }}
QPlainTextEdit {{ padding:6px; }}
QPlainTextEdit#log {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:11.5px; color:{t.text_2}; background:{t.sub_bg}; }}
QPlainTextEdit#itemText {{ font-family:'{MONO_FONT}', 'Consolas'; font-size:12px; color:{t.text}; }}

QTabWidget::pane {{ border:0; background:transparent; }}
QStackedWidget {{ background:transparent; }}
QScrollArea {{ background:transparent; border:0; }}
QScrollArea > QWidget > QWidget {{ background:transparent; }}
QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
QScrollBar:horizontal {{ background:transparent; height:10px; margin:2px; }}
QScrollBar::handle:vertical {{ background:{t.scroll_handle}; min-height:24px; border-radius:4px; }}
QScrollBar::handle:horizontal {{ background:{t.scroll_handle}; min-width:24px; border-radius:4px; }}
QScrollBar::handle:hover {{ background:{t.scroll_hover}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
QSplitter::handle {{ background:transparent; }}

QProgressBar {{ background:{t.sub_bg}; border:1px solid {t.line}; border-radius:4px; }}
QProgressBar::chunk {{ background:{t.accent_bg}; border-radius:3px; }}

QToolTip {{ background:{t.popup_bg}; color:{t.text}; border:1px solid {t.line_strong}; border-radius:0px; padding:6px 9px; }}
QMenu {{ background:{t.popup_bg}; color:{t.text}; border:1px solid {t.line_strong}; border-radius:0px; padding:5px; }}
QMenu::item {{ padding:6px 24px 6px 28px; border-radius:4px; }}
QMenu::item:selected {{ background:{t.select_bg}; color:{t.text}; }}
QMenu::item:disabled {{ color:{t.disabled}; }}
QMenu::indicator {{ width:14px; height:14px; left:8px; }}
QMenu::indicator:checked {{ image:url({menu_check}); }}
QMenu::separator {{ height:1px; background:{t.line}; margin:4px 8px; }}
QMessageBox QLabel {{ color:{t.text}; }}
QWidget#usageDetails {{ background:transparent; }}
QLabel#currencyName {{ color:{t.text_2}; }}
QLabel#currencyNumber {{ font-family:'{MONO_FONT}', 'Consolas'; color:{t.text}; }}

QFrame#stepperBar {{ background:{t.panel_bg}; border:1px solid {t.card_border}; border-radius:12px; }}
QPushButton#stageStep {{
    background:transparent; border:1px solid transparent; border-radius:8px;
    padding:7px 11px; min-height:22px; color:{t.text_3}; font-size:12px; font-weight:500;
}}
QPushButton#stageStep:hover {{ background:{t.select_bg}; color:{t.text}; }}
QPushButton#stageStep[state="active"] {{
    background:{t.nav_on_bg}; border-color:{t.nav_on_border}; color:{t.nav_on_fg}; font-weight:600;
}}
QPushButton#stageStep[state="done"] {{
    background:{t.positive_bg}; border-color:{t.positive_border}; color:{t.positive}; font-weight:600;
}}
QPushButton#stageStep[state="done"]:hover {{ border-color:{t.positive}; }}
QPushButton#stageStep:disabled {{ color:{t.disabled}; background:transparent; border-color:transparent; }}

QLabel#badge {{
    background:{t.accent_soft_bg}; color:{t.text_2};
    border:1px solid {t.accent_soft_border}; border-radius:10px;
    padding:3px 10px; min-height:18px; font-size:11.5px; font-weight:600;
}}
QLabel#badge[tone="success"] {{ background:{t.positive_bg}; color:{t.positive}; border-color:{t.positive_border}; }}
QLabel#badge[tone="active"] {{ background:{t.accent_soft_bg}; color:{t.text}; border-color:{t.accent_soft_border}; }}
QLabel#badge[tone="error"] {{ background:{t.stop_bg}; color:{t.negative_text}; border-color:{t.stop_border}; }}

QLabel#substepChip {{
    background:{t.sub_bg}; color:{t.text_3}; border:1px solid {t.line};
    border-radius:7px; padding:4px 9px; font-size:11.5px;
}}
QLabel#substepChip[state="active"] {{
    background:{t.nav_on_bg}; color:{t.nav_on_fg}; border-color:{t.nav_on_border}; font-weight:600;
}}
QLabel#substepChip[state="done"] {{
    background:{t.positive_bg}; color:{t.positive}; border-color:{t.positive_border}; font-weight:600;
}}
QLabel#routeNode {{
    background:{t.sub_bg}; color:{t.text}; border:1px solid {t.line_strong};
    border-radius:7px; padding:5px 10px; font-size:12px; font-weight:600;
}}
QLabel#routeArrow {{ color:{t.accent}; font-size:13px; font-weight:700; }}
QLabel#specPill {{
    background:{t.sub_bg}; color:{t.text_2}; border:1px solid {t.line};
    border-radius:7px; padding:2px 8px; min-height:18px; font-size:11.5px; font-family:'{MONO_FONT}', 'Consolas';
}}
QLabel#kbd {{
    background:{t.kbd_bg}; color:{t.kbd_fg}; border:1px solid {t.kbd_border};
    border-radius:6px; padding:2px 7px; font-size:11px; font-family:'{MONO_FONT}', 'Consolas'; font-weight:700;
}}
"""


def set_theme(theme_id: str | None = None) -> ThemeSpec:
    """Update active theme tokens and module-level STYLE for the given theme id."""
    global CURRENT_THEME, SIDE, PAGE, PANEL, RAISED, HOVER, FIELD
    global TEXT, TEXT_2, TEXT_3, DISABLED, LINE, LINE_STRONG
    global ACCENT, ACCENT_HOVER, ON_ACCENT, POSITIVE, NEGATIVE, NEGATIVE_TEXT
    global NAV_ON_FG, STYLE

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
    STYLE = build_stylesheet(spec.id)
    return spec


# Initialize default theme tokens at import time (Swiss Alabaster)
SIDE = PAGE = PANEL = RAISED = HOVER = FIELD = ''
TEXT = TEXT_2 = TEXT_3 = DISABLED = LINE = LINE_STRONG = ''
ACCENT = ACCENT_HOVER = ON_ACCENT = POSITIVE = NEGATIVE = NEGATIVE_TEXT = ''
NAV_ON_FG = ''
STYLE = ''
set_theme(DEFAULT_THEME)
