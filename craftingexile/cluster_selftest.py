"""Packaged checks with temporary profiles and explicitly simulated game evidence.

Nothing in this module runs on a normal launch. Real input/capture entry points
are blocked while the fixture drives the shipping widgets and recipe engine.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import traceback
from contextlib import ExitStack
from unittest.mock import patch, Mock


def require(value, message):
    if not value: raise AssertionError(message)


def normal_item():
    return ('Item Class: Jewels\nRarity: Normal\nMedium Cluster Jewel\n--------\n'
            'Item Level: 83\n--------\nAdds 5 Passive Skills (enchant)\n'
            '1 Added Passive Skill is a Jewel Socket (enchant)\n'
            'Added Small Passive Skills grant: Minions have 12% increased maximum Life (enchant)')


def fixture_frame():
    from PySide6.QtGui import QImage, QColor
    from .inventory_vision import encode_image
    image = QImage(1920, 1080, QImage.Format.Format_RGB32); image.fill(QColor(30, 32, 36))
    return dict(image=encode_image(image), viewport=dict(origin=[0, 0], size=[1920, 1080], bounds=[0, 0, 1920, 1080]))


def fixture_snapshot(state, tab, raw=None):
    from .inventory import Grid, new_snapshot, scan_cells
    from .windows import ClipboardReadTimeout
    grid = Grid(tuple(state['grid']['first']), tuple(state['grid']['last']))
    cells = [(row, column) for row in range(1, 13) for column in range(1, 13)]
    snapshot = new_snapshot(tab, grid, cells)
    snapshot.update(scan_mode='fast', reference_id=state['empty_reference']['id'])
    visual = {cell: dict(empty_candidate=not (raw and cell == (1, 1)), stable=True) for cell in cells}
    # Exercise the production snapshot and scan boundaries. Only the clipboard
    # is simulated, so saved/live coordinate formats cannot be hidden by fixtures.
    reader = Mock()
    def read(point):
        if raw and point == grid.point(1, 1): return raw
        raise ClipboardReadTimeout('Offline empty cell')
    reader.read.side_effect = read
    return scan_cells(reader, snapshot, visual=visual)


def exercise_calibration(window):
    """Inject only the external reads, then use normal accept/save/check methods."""
    from PySide6.QtGui import QImage, QColor, QPainter
    from .inventory import Grid, now
    from .inventory_vision import encode_image, reference_profile
    from .onboarding import required_currencies
    from .storage import CURRENCIES
    guide = window.guide; state = window.inventory; frame = fixture_frame()
    guide.game_calibration.apply_result('window', frame)
    require(not guide.current_issues('game'), 'The checked fixture window did not pass')
    guide.next()
    require(guide.saved['stage'] == 'recipe', 'Prepare did not lead to recipe selection')
    require(guide.filters.family.count() > 2, 'Fresh enchantment dropdown is empty')
    guide.next()
    require(guide.product_rows, 'Recipe did not derive any finished product')
    guide.product_rows[0].check.setChecked(True)
    guide.next()
    require(guide.saved['stage'] == 'spaces', guide.feedback.text())
    stash = guide.stash_calibration
    stash.apply_result('screen', frame)
    for name, point in (('first', [100, 200]), ('last', [650, 750]),
                        ('point', [1400, 650]), ('neutral', [900, 100])):
        require(stash.store_point(name, point), 'Could not save fixture ' + name)
    grid = Grid(tuple(state['grid']['first']), tuple(state['grid']['last']))
    empty = QImage(600, 600, QImage.Format.Format_RGB32); empty.fill(QColor(30, 32, 36))
    bounds = frame['viewport']['bounds']
    def accept(task, candidate, **extra):
        stash.apply_result(task, dict(candidate=candidate, **extra))
        require(stash.candidate is not None, 'No review before accepting ' + task)
        stash.accept_candidate()
        require(stash.candidate is None, stash.status.text())
    reference = reference_profile(empty, grid, bounds)
    # Empty snapshots have the same 144-cell completeness requirement as live reads.
    state['empty_reference'] = copy.deepcopy(reference)
    blank = fixture_snapshot(state, '3')
    accept('empty_3', reference, empty_snapshot=blank)
    slot = QImage(44, 44, QImage.Format.Format_RGB32); slot.fill(QColor(30, 32, 36))
    accept('slot', dict(image=encode_image(slot), grid=copy.deepcopy(state['grid']), window_rect=bounds,
                       point=[1400, 650], neutral=[900, 100], accepted=False))
    for i, key in enumerate(('3', '4', 'currency')):
        if key == '4':
            accept('empty_4', reference_profile(empty, grid, bounds), empty_snapshot=fixture_snapshot(state, '4'))
        header = QImage(600, 24, QImage.Format.Format_RGB32); header.fill(QColor(20, 20, 20))
        painter = QPainter(header); painter.fillRect(i*100+10, 3, 60, 18, QColor(160, 120, 50)); painter.end()
        accept('tab_' + key, dict(point=[100+i*100, 150], rect=[75, 138, 600, 24], image=encode_image(header),
                                 grid=copy.deepcopy(state['grid']), window_rect=bounds, accepted=False))
    require(not guide.current_issues('spaces'), '; '.join(guide.current_issues('spaces')))
    guide.next(); require(guide.saved['stage'] == 'currency', guide.feedback.text())
    currency = guide.currency_calibration; currency.apply_result('screen', frame)
    for i, key in enumerate(required_currencies(state)):
        currency.apply_result('currency:' + key, dict(currency=key, evidence=dict(
            point=[100+i*50, 400], window_rect=bounds, name=CURRENCIES[key][0], count=100, checked=now())))
    require(not guide.current_issues('currency'), '; '.join(guide.current_issues('currency')))
    guide.next(); require(guide.saved['stage'] == 'stock', guide.feedback.text())
    loaded = fixture_snapshot(state, '3', normal_item()); loaded['visual_audit'] = dict(passed=True)
    guide.stock_calibration.apply_result('audit', dict(snapshot=loaded))
    guide.stock_calibration.apply_result('stock', dict(snapshots={'3': loaded, '4': fixture_snapshot(state, '4')},
        setup_audit=dict(finished=now(), window_rect=bounds, staging_empty=True)))
    require(not guide.current_issues('stock'), '; '.join(guide.current_issues('stock')))
    guide.next(); require(guide.saved['stage'] == 'trial', guide.feedback.text())


def exercise_craft(state):
    """Real planner, pinned assignment, craft runner and workflow completion; fake I/O."""
    from .inventory_plan import make_plan
    from .inventory_transfer import new_session, run_leg
    from .inventory_craft import pin_assignment, craft_one
    from .inventory_catalog_ui import LIFE_EXAMPLE
    from .runner import ReplayBackend
    from .workflow_engine import WorkflowEngine
    from .inventory import now
    plan = make_plan(state)
    job = next(j for j in plan['jobs'] if j['status'] == 'Preview available')
    state['transfer_session'] = new_session(state, job)
    pin_assignment(state, state['transfer_session'], job['recipe_id'])
    state['workflow']['job'] = dict(kind='craft')
    state['cluster_setup']['first_run'] = dict(active=True, started=now(), crafts_before=state['workflow']['crafts'])
    stop = threading.Event(); live = Mock(); live.perf = None
    class World:
        """In-memory cells; run_leg still validates identities before/after moves."""
        def __init__(self):
            source = state['transfer_session']['source']
            self.items = {('3', source['x'], source['y']): normal_item()}
            self.tab = '3'; self.held = None; self.clicks = []
        def key(self, point):
            return ('inventory' if list(point) == state['transfer_setup']['point'] else self.tab, *point)
        def read(self, point): return self.items.get(self.key(point), '')
        def validate(self): require(self.held is None, 'An item is already held')
        def assert_no_text(self, point): require(not self.read(point), 'Destination occupied')
        def empty(self, location): self.assert_no_text((location['x'], location['y']))
        def click_item(self, point):
            key = self.key(point); self.clicks.append(key)
            if self.held is None: self.held = self.items.pop(key)
            else: self.items[key], self.held = self.held, None
        def park(self): pass
        def close(self): pass
    world = World()
    live.select.side_effect = lambda tab: setattr(world, 'tab', tab)
    live.transfer.side_effect = lambda leg, persist: run_leg(state, leg, world, world, persist)
    magic = normal_item().replace('Rarity: Normal', 'Rarity: Magic') + '\n--------\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Life from Death'
    augmented = magic + '\n{ Suffix Modifier "of the Pupil" (Tier: 3) }\nAdded Small Passive Skills also grant: +2 to Intelligence'
    finished = augmented.replace('Rarity: Magic', 'Rarity: Rare') + '\n{ Prefix Modifier "Notable" (Tier: 1) }\n1 Added Passive Skill is Blessed Rebirth'
    def craft(config, persist, emit, **kwargs):
        def factory(settings, currencies, point, stopped, before, expected, log):
            class Replay(ReplayBackend):
                def apply_currency(self, key, position=None):
                    before(key); return super().apply_currency(key, position)
            return Replay([normal_item(), magic, augmented, finished], point, currencies, stopped)
        result = craft_one(state, stop, persist, emit, factory, lambda s, b: None, config_override=config)
        world.items[('inventory', *state['transfer_setup']['point'])] = state['transfer_session']['raw']
        return result
    live.craft.side_effect = craft
    live.scan.side_effect = lambda tab: fixture_snapshot(state, tab, world.items.get((tab, 100, 200)))
    engine = WorkflowEngine(state, stop, lambda current: None, live, Mock())
    engine.price_gate = lambda: False
    engine.run()
    require(state['cluster_setup']['first_run'].get('finished'), state['workflow']['reason'])
    require(state['workflow']['crafts'] == 1 and state['transfer_session']['phase'] == 'complete', 'Trial did not complete one placement')
    require(state['transfer_session']['craft']['result']['status'] == 'success', 'Replay recipe failed')
    require(world.held is None and len(world.clicks) == 4 and ('4', 100, 200) in world.items,
            'The verified fixture item was not placed in the Results cell')
    return state['transfer_session']['craft']['result']


def run(destination):
    from .cluster_window import ClusterWindow
    result = dict(build=f'CraftingExileWorkflow-{ClusterWindow.DEV_VERSION}', packaged=bool(getattr(sys, 'frozen', False)),
                  passed=False, checks=[], desktop_input=False, screen_capture=False, network_access=False,
                  fixture_evidence=True, live_game_verified=False)
    window = None
    try:
        with tempfile.TemporaryDirectory(prefix='crafting-exile-cluster-check-') as temporary, ExitStack() as stack:
            root = Path(temporary)
            stack.enter_context(patch.dict(os.environ, {'QT_QPA_PLATFORM': 'offscreen', 'CRAFTINGEXILE_DATA_DIR': str(root/'userdata')}))
            from PySide6.QtWidgets import QApplication
            from PySide6.QtGui import QFont, QFontDatabase
            from PySide6.QtCore import Qt
            from PySide6.QtTest import QTest
            from .cluster_window import ClusterWindow
            from .cluster_setup_model import ready_issues
            from .inventory_catalog import match_item
            from .inventory_catalog_ui import LIFE_EXAMPLE
            from .theme import STYLE
            existing_app = QApplication.instance()
            app = existing_app or QApplication([])
            from . import theme
            theme.load_bundled_fonts()
            if existing_app is None:
                app.setStyle('Fusion')
            font = theme.app_font(13)
            blocked = AssertionError('An offline check attempted a real external operation')
            for name in ('craftingexile.workflow_app.focus_game', 'craftingexile.workflow_app.LiveWorkflow',
                         'craftingexile.workflow_app.MarketClient', 'craftingexile.workflow_app.PhysicalInputMonitor',
                         'craftingexile.cluster_calibration.perform_calibration', 'craftingexile.windows._api',
                         'craftingexile.windows_privileges.request_elevation',
                         'craftingexile.workflow_capture.DesktopCapture'):
                stack.enter_context(patch(name, side_effect=blocked))
            stack.enter_context(patch.object(ClusterWindow, 'poll_hotkeys'))
            stack.enter_context(patch.object(ClusterWindow, 'guard_tick'))
            path = root/'workflow-data/inventory.json'
            window = ClusterWindow(path)
            window.setStyleSheet(theme.STYLE); window.setFont(font)
            for timer in (window.hotkeys, window.guard_timer, window.status_timer): timer.stop()
            window.show(); app.processEvents()
            require(theme.HEADING_FONT == 'Plus Jakarta Sans' and theme.UI_FONT == 'Plus Jakarta Sans' and theme.MONO_FONT == 'JetBrains Mono',
                    f'Bundled fonts did not load: {theme.HEADING_FONT}, {theme.UI_FONT}, {theme.MONO_FONT}')
            require(window.theme_combo.count() == 2 and window.theme_combo.currentData() == 'dark_graphite',
                    'Default Dark Graphite 2-theme selector missing')
            window.apply_color_theme('neutral_light', persist=True); app.processEvents()
            require(theme.CURRENT_THEME == 'neutral_light' and window.state_data['settings']['color_theme'] == 'neutral_light',
                    'Color theme switch did not persist')
            window.apply_color_theme('dark_graphite', persist=True); app.processEvents()
            result['checks'].append('Bundled Plus Jakarta Sans/JetBrains Mono fonts and 2 flat workbench themes verified')
            guide = window.guide
            require(window.workspace.currentWidget() is guide and guide.saved['stage'] == 'game', 'Fresh launch missed setup')
            require(not window.inventory.get('empty_reference') and not window.inventory.get('snapshots'), 'Personal screen data was bundled')
            require(not window.inventory['workflow_config']['account'] and not window.inventory['workflow_config']['sell'], 'Sales must start optional and blank')
            require(len(window.inventory['catalog']['recipes']) == 1 and not window.inventory['catalog']['products'], 'Fresh example seed is incorrect')
            require(window.state_data['settings']['advanced_copy'], 'Fresh workflow needs modifier metadata')
            require(ready_issues(window.inventory, window.state_data), 'Fresh profile falsely passed readiness')
            QTest.mouseClick(guide.next_btn, Qt.MouseButton.LeftButton); app.processEvents()
            require(guide.saved['stage'] == 'game' and guide.feedback.text(), 'Missing window did not give actionable validation')
            result['checks'].append('Fresh launch uses the original sidebar and blocks missing game setup without external input')
            guide.sell.setChecked(True); guide.account.setText('Wrong account'); guide.league.setText('Example league'); guide.save()
            require(any('tag' in x or 'account' in x for x in guide.current_issues('game')), 'Account tag validation missing')
            guide.sell.setChecked(False); guide.account.clear(); guide.league.clear(); guide.save()
            result['checks'].append('Selling is optional; enabling it requires account, league, connection and merchant setup')
            exercise_calibration(window); app.processEvents()
            require(not ready_issues(window.inventory, window.state_data), '; '.join(ready_issues(window.inventory, window.state_data)))
            require(match_item(LIFE_EXAMPLE, window.inventory['catalog'])['product_id'], 'Example product disagrees with recipe')
            result['checks'].append('All six setup stages accept injected capture/stock evidence through the actual save and review controls')
            window.resize(480, 720); app.processEvents()
            require(window.sidebar.isVisible() and guide.next_btn.isVisible(), 'Narrow setup lost its navigation')
            guide.back_btn.setFocus(); QTest.keyClick(guide.back_btn, Qt.Key.Key_Space); app.processEvents()
            require(guide.saved['stage'] == 'stock', 'Keyboard Back did not work')
            guide.next_btn.setFocus(); QTest.keyClick(guide.next_btn, Qt.Key.Key_Space); app.processEvents()
            require(guide.saved['stage'] == 'trial', 'Keyboard Continue did not work')
            guide.pause(); require(window.workspace.currentIndex() == 0, 'Save and close exposed unfinished workflow')
            window.show_workspace(5); require(window.workspace.currentWidget() is guide and guide.saved['stage'] == 'trial', 'Cluster Workflow did not resume unfinished setup')
            window.open_guide(); require(guide.saved['stage'] == 'trial', 'Help did not resume the saved step')
            result['checks'].append('Keyboard Back/Continue, 480px sidebar, Save and close, and Help preserve progress')
            exercise_craft(window.inventory); guide.refresh(); app.processEvents()
            require('ready' in guide.result_title.text(), 'Verified replay craft did not show the result')
            guide.next(); require(window.inventory['cluster_setup']['completed'], 'Delivered replay item did not complete guidance')
            result['checks'].append('Real recipe runner and workflow journal finish one simulated craft, verify placement and stop')
            window.close(); app.processEvents(); window = ClusterWindow(path)
            window.setStyleSheet(theme.STYLE); window.setFont(font)
            for timer in (window.hotkeys, window.guard_timer, window.status_timer): timer.stop()
            require(window.workspace.currentIndex() == 5 and window.inventory['cluster_setup']['completed'], 'Completed guidance reappeared on restart')
            window.open_guide(); require(window.workspace.currentWidget() is window.guide, 'Completed guide cannot reopen from Help')
            require(window.inventory['workflow']['crafts'] == 1, 'Reopening reset craft history')
            result['checks'].append('Restart preserves settings and history; completed guidance stays quiet and remains reopenable')
            from .cluster_products import apply_selection, product_options
            plans = copy.deepcopy(window.inventory)
            first = next(r for r in plans['catalog']['recipes'] if r.get('enabled'))
            lower = copy.deepcopy(first['filters']); lower.update(ilvl_min=68, ilvl_max=83)
            apply_selection(plans, first['id'], first['selected_option_ids'], filters=lower, storage_target=1)
            second = copy.deepcopy(first)
            second.update(id='second-level-range', name='Second cluster range', enabled=False, products=[])
            second['filters'] = dict(lower, ilvl_min=84, ilvl_max=100)
            plans['catalog']['recipes'].append(second)
            apply_selection(plans, second['id'], [o['id'] for o in product_options(second)], storage_target=2)
            restored = json.loads(json.dumps(plans))
            require(len([r for r in restored['catalog']['recipes'] if r.get('enabled')]) == 2,
                    'Adding a second recipe disabled the first')
            require(sorted(p['storage_target'] for p in restored['catalog']['products']) == [1, 2],
                    'Recipe targets did not remain independent')
            result['checks'].append('Multiple recipes remain enabled with independent base ranges and targets after serialization')
            window.close(); app.processEvents(); window = None
        result['passed'] = True
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        if window is not None:
            for name in ('hotkeys', 'guard_timer', 'status_timer'):
                timer = getattr(window, name, None)
                if timer: timer.stop()
            window.hide()
        path = Path(destination); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0 if result['passed'] else 1
