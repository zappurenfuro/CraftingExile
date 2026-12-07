# Crafting Exile

Windows desktop tool for Path of Exile crafting and cluster jewel workflows, written in Python 3.13 and PySide6.

Fresh installs start blank with no saved accounts, screen coordinates, or personal recipes. One example recipe (`MIN LIFE` / `Ex: Medium Cluster: Minion Life`: Blessed Rebirth + Life from Death) is included so you can test item parsing and walk through setup.

## Features

- **Craft With Mods and Cluster Workflow**: basic alteration/chaos/alch/eldritch crafting, Regal-group rules, chain crafting, inline recipe toggles, and a 6-step setup flow for multi-recipe cluster jewel runs.
- **Built-in Ledger**: earnings totals (Chaos and Divine), per-recipe measured craft time and currency cost (`By recipe`), 3x12 Faustus shop grid with active listings, and recent sales right inside the main app, plus a standalone read-only Monitor (`CraftingExileMonitor`) for second-PC setups.
- **Flat workbench themes**: 2 high-contrast themes (`Dark Graphite` default and `Neutral Light`) switchable live from the sidebar and saved per profile, paired with bundled `Plus Jakarta Sans` and `JetBrains Mono` fonts under `assets/fonts/`.
- **Multiple profiles**: keep separate setups in the sidebar `Profile` switcher without overwriting each other.
- **Stop guards and hotkeys**: `F6` starts, `F7` runs chain craft, `F8` or `Esc` stops. Runs stop automatically if Path of Exile loses focus, the mouse moves, a limit is hit, or item/currency text cannot be read. Includes a contextual recovery banner for unfinished jobs, a collapsible live activity drawer, a compact sidecar mode, and an offline replay demo.

## Download (Windows portable build)

1. Grab `CraftingExile-1.5.0-win64.zip` (and optionally `CraftingExileMonitor-1.1.0-win64.zip`) from [Releases](https://github.com/zappurenfuro/CraftingExile/releases/latest).
2. Unzip it somewhere writable and keep the `_internal` folder next to the exe.
3. Run `CraftingExile-1.5.0.exe`.

On first launch the app creates `userdata/` and `workflow-data/` next to the exe. Open **Cluster Workflow** to walk through calibration, or go straight to **Positions** and **Recipe** to configure things manually.

## Running from source

Requires Windows and Python 3.13.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-workflow.txt
.\.venv\Scripts\python.exe onboarding_dev.py
```

Run the test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Build a portable folder with PyInstaller:

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build-onboarding-dev.ps1 -BuildName CraftingExileWorkflow-1.5.0-dev
```

Run the packaged offline checks (no game input):

```powershell
.\dist\CraftingExileWorkflow-1.5.0-dev\CraftingExileWorkflow-1.5.0-dev.exe --self-test build\selftest.json
```

## Local files and privacy

Profiles, coordinates, logs, and custom recipes stay on disk and are ignored by `.gitignore` (`userdata/`, `workflow-data/`, `profiles/`, `logs/`, `recipes/`). Only the `MIN LIFE` example in `assets/basic_presets.json` and the PoE mod list in `assets/mod_catalog.json` are committed.

UI layout and theme notes are in [DESIGN.md](DESIGN.md). Third-party licenses (PySide6, Qt, SIL OFL fonts, and libraries) are in [licenses/](licenses/).
