"""Portable bench checks using temporary data and no desktop interaction."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _fresh_profile(state):
    config = state['workflow_config']
    flow = state['workflow']
    _require(config['sell'] is False and config['reprice'] is False, 'Selling must start off')
    _require(config['max_crafts'] == 1 and config['max_currency'] == 100, 'Beginner limits were not applied')
    _require(not config['account'] and not config['league'], 'Personal trade settings were bundled')
    _require(not state['catalog']['products'] and not state['catalog']['recipes'], 'Personal catalog was bundled')
    _require(state['grid']['first'] == [0, 0] and state['grid']['last'] == [0, 0], 'Grid was pre-calibrated')
    _require(not state.get('empty_reference') and not state.get('transfer_setup'), 'Screen calibration was bundled')
    _require(not state.get('snapshots') and not flow['sales'] and not flow['listings'], 'Observations or history were bundled')
    _require(flow['status'] == 'paused' and flow['job'] is None, 'A new profile must start paused')


def _stop_timers(window):
    for name in ('hotkeys', 'guard_timer', 'status_timer'):
        timer = getattr(window, name, None)
        if timer is not None: timer.stop()


def _idle(window):
    _require(not window.bench_busy() and window.flow_worker is None,
             'An offline operation started crafting or capture')


def _menu_action(menu, text):
    for action in menu.actions():
        if action.text() == text: return action
        if action.menu():
            found = _menu_action(action.menu(), text)
            if found: return found
    return None


def run(destination):
    """Record only completed checks; never operate the game or portable profile."""
    result = dict(passed=False, build='CraftingExileWorkflow-1.2.0-dev',
                  packaged=bool(getattr(sys, 'frozen', False)), checks=[],
                  desktop_input=False, screen_capture=False, network_access=False)
    window = None
    try:
        from . import bench_model as model, onboarding
        from .storage import default_state
        from .inventory_catalog_ui import LIFE_EXAMPLE
        from .inventory_catalog import match_item

        inventory, user = onboarding.new_inventory(), default_state()
        _fresh_profile(inventory)
        bench = model.ensure_bench(inventory, user)
        _require(bench['mode'] == 'single' and bench['selected_recipe_id'] is None,
                 'A fresh profile must begin with One item and no selected plan')
        _require(user['settings']['max_actions'] == user['settings']['currency_limit'] == 100,
                 'One-item limits were not applied')
        result['checks'].append('Fresh profile has One item, a 100-attempt limit and no personal settings or calibration')
        chosen = model.choose_template(inventory, user, model.LIFE_TEMPLATE)
        _require(match_item(LIFE_EXAMPLE, inventory['catalog'])['recipes'][0]['final_match'],
                 'The starter did not match its verified item fixture')
        _require(model.single_issues(user), 'Missing positions were accepted as ready')
        _require(chosen['enabled'] and not chosen['recipe']['allow_scour'], 'Starter defaults changed unexpectedly')
        result['checks'].append('The starter creates a real catalog plan, matches its fixture and requires actual position setup')

        with tempfile.TemporaryDirectory(prefix='crafting-exile-bench-check-') as temporary:
            root = Path(temporary)
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': 'offscreen',
                                         'CRAFTINGEXILE_DATA_DIR': str(root / 'userdata')}):
                from PySide6.QtGui import QFont
                from PySide6.QtWidgets import QApplication
                from .workflow_app import WorkflowWindow
                from .bench_window import BenchWindow
                from .theme import STYLE
                from .bench_theme import STYLE as BENCH_STYLE

                app = QApplication.instance() or QApplication([])
                app.setStyle('Fusion'); app.setStyleSheet(STYLE + BENCH_STYLE)
                font = QFont('Segoe UI'); font.setPixelSize(13); app.setFont(font)
                blocked = AssertionError('Offline verification attempted an external operation')
                with (patch('craftingexile.monitor_feed.default_feed', return_value=root / 'monitor' / 'status.json'),
                      patch('craftingexile.workflow_app.focus_game', side_effect=blocked),
                      patch('craftingexile.workflow_app.LiveWorkflow', side_effect=blocked),
                      patch('craftingexile.workflow_app.MarketClient', side_effect=blocked),
                      patch('craftingexile.workflow_app.PhysicalInputMonitor', side_effect=blocked),
                      patch('craftingexile.app.WindowsBackend', side_effect=blocked),
                      patch('craftingexile.workflow_capture.DesktopCapture', side_effect=blocked),
                      patch('craftingexile.bench_setup.cursor_position', side_effect=blocked),
                      patch('craftingexile.bench_batch.perform_task', side_effect=blocked),
                      patch.object(WorkflowWindow, 'poll_hotkeys', return_value=None),
                      patch.object(WorkflowWindow, 'guard_tick', return_value=None)):
                    inventory_path = root / 'workflow-data' / 'inventory.json'
                    _require(not inventory_path.exists(), 'Fresh-user check unexpectedly had a saved profile')
                    window = BenchWindow(inventory_path)
                    _stop_timers(window); window.show(); app.processEvents()
                    _fresh_profile(window.inventory)
                    _require(inventory_path.exists(), 'First launch did not create its profile')
                    _require(window.workspace.currentWidget() is window.home_page, 'Fresh launch did not open Craft')
                    _require(window.inventory['bench']['mode'] == 'single'
                             and window.inventory['bench']['selected_recipe_id'] is None,
                             'Fresh launch did not preserve the empty One-item choice')
                    _require(all(not currency['positions'] for currency in window.state_data['currencies'].values()),
                             'Currency positions were bundled')
                    _idle(window)
                    result['checks'].append('The Qt executable boots from a missing profile into the new Craft screen without starting work')

                    home = window.home_page
                    template_index = next(i for i in range(home.plans.count())
                                          if home.plans.itemData(i) == ('template', model.LIFE_TEMPLATE))
                    home.choose_plan(template_index); app.processEvents()
                    selected = window.inventory['bench']['selected_recipe_id']
                    _require(selected and len(window.inventory['catalog']['products']) == 1
                             and len(window.inventory['catalog']['recipes']) == 1,
                             'The plan selector did not save a real product and assignment')
                    summary = model.plan_summary(window.inventory, window.state_data)
                    _require(not summary['edited'] and summary['base'] == 'Medium Cluster Jewel',
                             'The selected plan lost its base requirements after editor serialization')
                    _require(home.primary.text() == 'Connect the game', 'Missing setup did not explain the next task')
                    home.primary.click(); app.processEvents()
                    _require(window.workspace.currentWidget() is window.quick_setup
                             and not window.quick_setup.next.isEnabled(),
                             'Connect the game did not require the first real capture')
                    window.quick_setup.leave(); app.processEvents()
                    reopen = _menu_action(window.more_button.menu(), 'Reopen game setup')
                    _require(reopen is not None, 'Help has no setup reopening action')
                    reopen.trigger(); app.processEvents()
                    _require(window.workspace.currentWidget() is window.quick_setup,
                             'Help did not reopen position setup')
                    _idle(window)
                    result['checks'].append('Actual plan controls save the starter; Connect the game and Help open inline setup without bypassing missing captures')

                    window.bench_home(); window.bench_setup(review=True)
                    setup = window.quick_setup
                    setup.item_text.setPlainText('not a copied item'); setup.check_item()
                    _require(not window.inventory['bench'].get('single_item_check'), 'Bad copied input was accepted')
                    setup.item_text.setPlainText(LIFE_EXAMPLE); setup.check_item()
                    _require(window.inventory['bench']['single_item_check']['action'] == 'success',
                             'The item check did not use the actual selected recipe')
                    setup.leave(); app.processEvents()
                    _require(window.workspace.currentWidget() is home, 'Leaving the item check did not return to Craft')
                    _idle(window)
                    result['checks'].append('Optional copied-item controls reject invalid input, confirm a matching real item and save the draft')

                    window.edit_bench_plan(); app.processEvents()
                    plan = window.plan_page
                    plan.first.setEditText('Life from Death'); plan.second.setEditText('')
                    plan.base_text.setPlainText('not a base'); plan.create_plan()
                    _require(window.workspace.currentWidget() is plan and bool(plan.feedback.text()),
                             'Custom plan errors did not stay at the editable controls')
                    plan.load_example(); plan.go_back(); window.edit_bench_plan()
                    _require(plan.first.currentText() == 'Life from Death' and plan.base_text.toPlainText() == LIFE_EXAMPLE,
                             'Returning to the plan editor lost unfinished inputs')
                    plan.create_plan(); app.processEvents()
                    _require(window.workspace.currentWidget() is home
                             and len(window.inventory['catalog']['recipes']) == 2,
                             'The custom plan did not save through its real controls')
                    selected = window.inventory['bench']['selected_recipe_id']
                    _idle(window)
                    result['checks'].append('The custom plan editor preserves unfinished input, explains invalid bases and saves a real custom plan')

                    home.set_mode('batch'); window.bench_batch_setup(); app.processEvents()
                    _require(window.workspace.currentWidget() is window.batch_setup and model.batch_issues(window.inventory),
                             'Craft and store did not retain its stricter setup requirements')
                    window.bench_home(); home.set_mode('single')
                    for index in (0, 1, 4):
                        window.show_advanced(index); app.processEvents()
                        _require(window.workspace.currentIndex() == index, 'An expert workspace is inaccessible')
                        window.bench_home()
                    window.open_activity(); app.processEvents()
                    _require(window.workspace.currentWidget() is window.activity_page, 'Activity is inaccessible')
                    window.bench_home(); _idle(window)
                    result['checks'].append('Optional storage setup, expert recipe/positions/settings views and Activity remain accessible')

                    window.close(); app.processEvents(); window = None
                    _require((root / 'userdata' / 'state.json').exists(), 'Desktop settings did not persist')
                    saved = json.loads(inventory_path.read_text(encoding='utf-8'))
                    _require(saved['bench']['single_item_draft'] == LIFE_EXAMPLE, 'Closing lost the item draft')
                    window = BenchWindow(inventory_path)
                    _stop_timers(window); window.show(); app.processEvents()
                    _require(window.workspace.currentWidget() is window.home_page
                             and window.inventory['bench']['selected_recipe_id'] == selected
                             and window.inventory['bench']['mode'] == 'single',
                             'Restart lost the craft choice or reopened guidance automatically')
                    window.bench_setup(review=True)
                    _require(window.quick_setup.item_text.toPlainText() == LIFE_EXAMPLE, 'Restart lost the copied-item draft')
                    _idle(window)
                    window.close(); app.processEvents(); window = None
                    result['checks'].append('Restart preserves plans, mode and the item draft; setup appears again only when requested')
        result['passed'] = True
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        if window is not None:
            _stop_timers(window)
            window.hide()
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0 if result['passed'] else 1
