# UI and Theme Notes

## Layout

- Flat left sidebar (`224px`, collapses to `56px` on narrow windows) separated by a single `1px` hairline into operational views (`Cluster Workflow`, `Ledger`, `Run`) and configuration (`Recipe`, `Positions`, `Log`, `Settings`), with `Theme` and `Profile` controls at the bottom.
- **Cluster Workflow** opens into a flat command bar (`Resume`, `Pause`, `Cursor empty`, `F8`, `Setup`, `New session`), a contextual recovery banner shown only when an unfinished craft or listing needs attention, 4 flat tabs (`Overview`, `Products`, `Settings`, `Limits`), and a collapsible bottom `Activity` drawer.
- **Overview** uses a single inline metric strip (`Crafts`, `Bases`, `Stored`, `Listed`, `Chaos`, `Divine`) above an asymmetric 2-pane split: a flat `Recipes & stock` table with inline On/Off toggles on the left, and a right context rail with the dark PoE `ItemCard`, `3x12` Faustus `Merchant shop` strip, and session currency counts.
- **Ledger** puts earnings totals, per-recipe craft cost and timing (`By recipe`), active listings with the `3x12` shop grid, and recent sales inside the main app. Standalone `CraftingExileMonitor` shares the same dark graphite palette for Duo setups.

## Fonts

Bundled under `assets/fonts/` (SIL OFL 1.1) and loaded at startup via `QFontDatabase.addApplicationFont`:

- Headings, UI controls, and labels: `Plus Jakarta Sans` (Regular, Medium, SemiBold, Bold)
- Tabular figures, prices, coordinates, hotkeys, and logs: `JetBrains Mono` (Regular, Medium, SemiBold, Bold)

## Color themes

Two flat workbench themes switchable live from the sidebar and saved per profile (older saved theme IDs map automatically to dark or light):

1. **Dark Graphite** (default): `#131518` canvas, `#101214` sidebar, `#1A1D21` surface, `#262A31` hairlines, `#E6E8EC` text, `#C8A258` Chaos brass accent, `#B8C4D4` Divine silver accent.
2. **Neutral Light**: `#F6F7F8` canvas, `#EFF1F4` sidebar, `#FFFFFF` surface, `#DCE0E5` hairlines, `#181B20` text, `#9A7228` Chaos brass accent, `#526074` Divine slate accent.

PoE rarity colors (`#d4d6dc`, `#8888ff`, `#f5e6a8`, `#d8843f`) and modifier blue (`#9bb0fa`) stay inside the dark item card across both themes.
