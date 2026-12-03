# UI and Theme Notes

## Layout

- Left sidebar (`246px`, collapses to `60px` on narrow windows) grouped into **AUTOMATION** (`Cluster Workflow`, `Run`), **CONFIGURATION** (`Recipe`, `Positions`), and **SYSTEM** (`Log`, `Settings`), with the **COLOR THEME** and **ACTIVE PROFILE** switchers pinned at the bottom.
- First-time setup runs across 6 stages inside **Cluster Workflow** and stays out of the way once finished, opening straight into the overview.
- Overview shows 4 counters (`Bases Ready`, `Stored in Results`, `Active Listings`, `Session Crafts`), active recipes and targets on the left, and the latest verified jewel card plus recent activity on the right.

## Fonts

Bundled under `assets/fonts/` (SIL OFL 1.1) and loaded at startup via `QFontDatabase.addApplicationFont`:

- Headings and jewel titles: `Fraunces` (SemiBold, Bold)
- Body and controls: `Plus Jakarta Sans` (Regular, Medium, SemiBold, Bold)
- Numbers, hotkeys, and logs: `JetBrains Mono` (Regular, Medium, SemiBold, Bold)

## Color themes

Switchable live from the sidebar and saved per profile:

1. **Swiss Alabaster** (default): flat light (`#F4F5F7` canvas, `#ECEEF2` sidebar, `#FFFFFF` cards, `#16181D` text)
2. **Nordic Slate Matte**: flat cool light (`#E1E5EB` canvas, `#D6DCE4` sidebar, `#F8F9FB` cards, `#223044` accent)
3. **Snow Country Frost**: light gradient (`#E8EBF0` to `#AAB2BE` with translucent white cards)
4. **Snow Country Midnight**: dark gradient (`#161A22` to `#5F6777` with dark translucent cards)
5. **Obsidian Linear**: flat dark (`#111318` canvas, `#0B0D10` sidebar, `#171A21` cards)
6. **Graphite & Gold**: flat dark with warm gold accent (`#151518` canvas, `#101012` sidebar, `#1D1D21` cards, `#DFC48C` accent)
7. **Shrine Gate**: dark plum/red gradient (`#0E101B` to `#7E4542` with `#E4B0A6` accent)

PoE rarity colors (`#d4d6dc`, `#8888ff`, `#f5e6a8`, `#d8843f`) and modifier blue (`#9bb0fa`) are kept inside the dark item card across all themes.
