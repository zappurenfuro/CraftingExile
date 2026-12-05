"""Qt integration checks: no Windows input or game interaction."""
import os
import json
import tempfile
import time
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_temp = tempfile.TemporaryDirectory()
os.environ["CRAFTINGEXILE_DATA_DIR"] = _temp.name

from PySide6.QtWidgets import QApplication
from craftingexile.app import MainWindow, ChainDialog, SettingsDialog
from craftingexile.demo import DEMO_ITEMS, DEMO_RECIPE
from craftingexile.runner import ReplayBackend, run_craft
from craftingexile.storage import default_state
from craftingexile.locations import location_markers, LocationOverlay
from PySide6.QtCore import Qt


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.window.hotkeys.stop()

    def tearDown(self):
        self.window.close()

    def test_recipe_group_and_regal_roundtrip(self):
        r = dict(DEMO_RECIPE, mode="regal", magic_rules=DEMO_RECIPE["rules"],
                 rare_rules=DEMO_RECIPE["rules"], group_rules=DEMO_RECIPE["rules"],
                 aug_before_regal=True, regal_group=True, magic_target_weight=2, rare_target_weight=3,exalt_affix="P")
        self.window.load_recipe(r)
        result = self.window.recipe()
        self.assertEqual(result["mode"], "regal")
        self.assertEqual(result["exalt_affix"],"P")
        self.assertTrue(result["aug_before_regal"])
        self.assertEqual(result["magic_target_weight"], 2)
        self.assertEqual(result["group_rules"][0]["text"], r["rules"][0]["text"])
        self.assertTrue(self.window.rule_tabs.isTabEnabled(2))
        self.assertEqual(self.window.rule_tabs.tabText(2), "Exalt / Annul weights")

    def test_exalt_upgrade_option_roundtrip(self):
        r = dict(DEMO_RECIPE, mode="regal", magic_rules=DEMO_RECIPE["rules"], rare_rules=DEMO_RECIPE["rules"],
                 group_rules=DEMO_RECIPE["rules"], regal_group=True, exalt=True, exalt_upgrade=True)
        self.window.load_recipe(r)
        self.assertTrue(self.window.exalt_upgrade.isChecked())
        self.assertTrue(self.window.recipe()["exalt_upgrade"])
        self.assertIn("toward fuller groups", self.window.recipe_summary.text())
        self.window.load_recipe(dict(r, exalt_upgrade=False))
        self.assertFalse(self.window.recipe()["exalt_upgrade"])
        self.window.group_check.setChecked(False)
        self.assertEqual(self.window.rule_tabs.tabText(2), "Rare affixes")

    def test_demo_completes_same_runner(self):
        self.window.locations_btn.setChecked(True)
        self.window.run_demo()
        self.assertFalse(self.window.location_overlays)
        self.assertFalse(self.window.locations_btn.isEnabled())
        trace_path=self.window.trace_file
        deadline=time.monotonic()+5
        while self.window.running and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.01)
        self.app.processEvents()
        self.assertFalse(self.window.running)
        self.assertTrue(self.window.locations_btn.isEnabled())
        self.assertIn("2", self.window.count_label.text())
        self.assertIn("Life from Death", self.window.item_text.toPlainText())
        self.assertTrue(any("Completed 1/1" in line for line in self.window.log_lines))
        trace=[json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(trace[0]["type"],"start")
        self.assertEqual(trace[0]["recipe"],self.window.recipe())
        final_item=[e for e in trace if e["type"]=="item"][-1]
        self.assertEqual(final_item["decision"]["action"],"success")
        self.assertTrue(final_item["evaluation"]["matched"])
        self.assertIn("Life from Death",final_item["raw"])
        self.assertEqual(trace[-1]["type"],"done")

    def test_basic_group_recovery_weights_roundtrip(self):
        r = dict(DEMO_RECIPE, use_groups=True, weight_rules=[{"text": "Life from Death", "weight": 4}])
        self.window.load_recipe(r)
        self.assertTrue(self.window.rule_tabs.isTabVisible(4))
        self.assertEqual(self.window.recipe()["weight_rules"][0]["weight"], "4")
        self.window.group_check.setChecked(False)
        self.assertFalse(self.window.rule_tabs.isTabVisible(4))

    def test_chain_roundtrip_negative_coords(self):
        self.window.state_data["chain_area"]={"left":-1727,"top":590,"width":54,"height":114,"columns":1,"rows":3}
        self.window.state_data["chain_positions"]=[]
        dialog=ChainDialog(self.window)
        self.assertEqual(dialog.selected_points(),[[-1700,609],[-1700,647],[-1700,685]])
        dialog.commit()
        self.assertEqual(len(self.window.state_data["chain_positions"]),3)

    def test_dialogs_construct(self):
        for cls in (ChainDialog,SettingsDialog):
            dialog=cls(self.window);self.assertTrue(dialog.windowTitle());dialog.close()

    def test_random_position_settings_toggle_and_persist(self):
        dialog=SettingsDialog(self.window)
        dialog.fields["random_click_position"].setChecked(True)
        self.assertTrue(dialog.fields["click_radius"].isEnabled())
        dialog.fields["click_radius"].setValue(4)
        dialog.commit()
        self.assertTrue(self.window.state_data["settings"]["random_click_position"])
        self.assertEqual(self.window.state_data["settings"]["click_radius"],4)

    def test_copy_mode_can_be_selected_and_persisted(self):
        self.window.state_data["settings"]["advanced_copy"]=False
        dialog=SettingsDialog(self.window)
        self.assertFalse(dialog.fields["advanced_copy"].isChecked())
        dialog.fields["advanced_copy"].setChecked(True);dialog.commit()
        self.assertTrue(self.window.state_data["settings"]["advanced_copy"])
        dialog=SettingsDialog(self.window)
        dialog.fields["advanced_copy"].setChecked(False);dialog.commit()
        self.assertFalse(self.window.state_data["settings"]["advanced_copy"])

    def test_item_preview_match(self):
        self.window.load_recipe(DEMO_RECIPE)
        self.window.item_text.setPlainText(DEMO_ITEMS[-1]);self.window.check_item()
        self.assertIn("MATCH",self.window.match_info.text())

    def test_location_markers_include_backups_negative_coords_and_shared_item(self):
        state={"currencies":{"alteration":{"positions":[[-1200,300],[-1100,300]]}},
               "item_position":[-900,500],"chain_positions":[[-900,500],[-900,540]]}
        markers=dict(location_markers(state))
        self.assertEqual(len(markers),4)
        self.assertEqual(markers[(-1200,300)],"Orb of Alteration 1")
        self.assertEqual(markers[(-900,500)],"Item / Chain 1")

    def test_overlay_toggle_preview_cancel_and_close(self):
        self.window.state_data["currencies"]={"alteration":{"positions":[[-1200,300]]}}
        self.window.positions_page.reload()
        self.window.locations_btn.setChecked(True)
        self.assertTrue(self.window.location_overlays)
        overlay=self.window.location_overlays[0]
        self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        table=self.window.positions_page.table
        alt_row=next(r for r in range(table.rowCount()) if table.item(r,0).data(Qt.ItemDataRole.UserRole)=="alteration")
        table.item(alt_row,1).setText("-1000")
        table.item(alt_row,2).setText("350")
        table.selectRow(alt_row)
        self.window.positions_page.add_backup()
        backup_row=table.rowCount()-1
        table.item(backup_row,1).setText("-950")
        table.item(backup_row,2).setText("350")
        self.assertIn(((-1000,350),"Orb of Alteration 1"),self.window.location_overlays[0].markers)
        self.window.positions_page.reload()
        self.assertIn(((-1200,300),"Orb of Alteration"),self.window.location_overlays[0].markers)
        self.assertEqual(self.window.state_data["currencies"]["alteration"]["positions"],[[-1200,300]])
        self.window.locations_btn.setChecked(False)
        self.assertFalse(self.window.location_overlays)

    def test_native_overlay_coordinates_account_for_monitor_scale(self):
        from unittest.mock import patch
        overlay=LocationOverlay(self.app.primaryScreen(),[])
        def convert(hwnd, pointer):
            pointer._obj.x+=1920
            pointer._obj.y-=100
            return 1
        overlay._screen_to_client=convert
        with patch.object(overlay,"devicePixelRatioF",return_value=1.5):
            point=overlay.local_point((-1770,400))
        self.assertEqual((point.x(),point.y()),(100,200))
        overlay.close()

    def test_compact_roundtrip_preserves_recipe_counts_and_controls(self):
        self.window.show();self.window.resize(1120,900);self.app.processEvents()
        before=self.window.recipe();original_size=self.window.size()
        start=self.window.start_btn
        self.window.on_event({"type":"count","counts":{"alteration":100,"regal":200},"total":300})
        self.window.compact_btn.setChecked(True);self.app.processEvents()
        self.assertTrue(self.window.compact_mode)
        self.assertFalse(self.window.workspace.isVisible())
        self.assertLess(self.window.width(),600)
        self.assertIs(self.window.start_btn,start)
        self.assertEqual(self.window.recipe(),before)
        self.window.usage.toggle.setChecked(True);self.app.processEvents()
        self.assertEqual(self.window.usage.values["alteration"].text(),"100")
        self.assertEqual(self.window.usage.values["regal"].text(),"200")
        self.window.compact_btn.setChecked(False);self.app.processEvents()
        self.assertEqual(self.window.size(),original_size)
        self.assertEqual(self.window.recipe(),before)
        self.assertEqual(self.window.usage.counts,{"alteration":100,"regal":200})

    def test_compact_currency_expansion_resizes_and_collapses(self):
        self.window.show();self.window.compact_btn.setChecked(True);self.app.processEvents()
        collapsed=self.window.height()
        self.window.usage.toggle.setChecked(True);self.app.processEvents()
        self.assertGreater(self.window.height(),collapsed)
        self.window.usage.toggle.setChecked(False);self.app.processEvents()
        self.assertEqual(self.window.height(),collapsed)

    def test_compact_collapse_measures_after_pending_layout_updates(self):
        # Regression: on the native backend the resize ran before the hidden
        # currency list's layout request, so the window kept its expanded height.
        self.window.show();self.window.compact_btn.setChecked(True);self.app.processEvents()
        collapsed=self.window.height()
        self.window.usage.toggle.setChecked(True);self.app.processEvents()
        self.assertGreater(self.window.height(),collapsed)
        self.window.usage.toggle.blockSignals(True)
        self.window.usage.toggle.setChecked(False)
        self.window.usage.toggle.blockSignals(False)
        self.window.usage.set_expanded(False)
        self.window.fit_compact()
        self.assertEqual(self.window.height(),collapsed)

    def test_compact_text_updates_keep_geometry_and_button_positions(self):
        self.window.show();self.window.compact_btn.setChecked(True);self.app.processEvents()
        before=self.window.geometry()
        buttons=(self.window.start_btn,self.window.chain_btn,self.window.stop_btn)
        positions=[b.mapTo(self.window,b.rect().topLeft()) for b in buttons]
        for expanded in (False,True):
            self.window.usage.toggle.setChecked(expanded);self.app.processEvents()
            before=self.window.geometry()
            positions=[b.mapTo(self.window,b.rect().topLeft()) for b in buttons]
            for message in ('Short message', 'A long error message with many words. '*30, 'x'*2000, 'line\n'*40):
                self.window.append_log(message)
                self.window.set_status(message,'error')
                self.window.compact_recipe.setText(message)
                self.window.on_event({'type':'done','status':'error','message':message,'counts':{'alteration':123456},'currency_used':123456})
                self.app.processEvents();self.app.processEvents()
                self.assertEqual(self.window.geometry(),before)
                self.assertEqual([b.mapTo(self.window,b.rect().topLeft()) for b in buttons],positions)
                self.assertEqual(self.window.compact_message.toolTip(),message)
                self.assertIn(message,self.window.log_lines[-1])

    def test_compact_buttons_fill_row_evenly(self):
        self.window.show();self.window.compact_btn.setChecked(True);self.app.processEvents()
        buttons=(self.window.start_btn,self.window.chain_btn,self.window.stop_btn)
        widths=[b.width() for b in buttons]
        self.assertLessEqual(max(widths)-min(widths),1)
        self.assertEqual(buttons[0].x(),0)
        self.assertEqual(buttons[-1].geometry().right()+1,self.window.run_buttons.width())
        self.assertGreater(self.window.run_buttons.width(),self.window.width()-50)

    def test_compact_buttons_use_same_start_stop_and_chain_routes(self):
        from unittest.mock import patch
        self.window.compact_btn.setChecked(True)
        with patch.object(self.window,'start_run') as start:
            self.window.start_btn.click();self.window.chain_btn.click()
            self.assertEqual([call.args for call in start.call_args_list],[(False,),(True,)])
        self.window.running=True;self.window.stop_btn.setEnabled(True)
        self.window.stop_btn.click()
        self.assertTrue(self.window.stop_event.is_set())
        self.window.running=False

    def test_compact_replay_keeps_counts_after_completion_and_resets_next_run(self):
        self.window.compact_btn.setChecked(True)
        self.window.usage.toggle.setChecked(True)
        self.window.usage.update_counts({'regal':200})
        self.window.run_demo()
        self.assertEqual(self.window.usage.counts,{})
        self.assertFalse(self.window.start_btn.isEnabled())
        self.assertTrue(self.window.stop_btn.isEnabled())
        self.window.compact_btn.setChecked(False);self.window.compact_btn.setChecked(True)
        self.assertFalse(self.window.start_btn.isEnabled())
        deadline=time.monotonic()+5
        while self.window.running and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.01)
        self.assertEqual(self.window.usage.counts,{'transmutation':1,'alteration':1})
        self.assertEqual(self.window.usage.values['regal'].text(),'0')
        self.assertTrue(self.window.usage.toggle.isChecked())
        self.assertTrue(self.window.start_btn.isEnabled())
        self.assertFalse(self.window.stop_btn.isEnabled())

    def test_tools_setup_disabled_while_running_but_log_remains_available(self):
        self.window.running=True;self.window.sync_tools()
        self.assertTrue(all(not action.isEnabled() for action in self.window.setup_actions))
        self.assertFalse(self.window.location_action.isEnabled())
        log=next(a for a in self.window.tools_btn.menu().actions() if a.text()=='Log')
        self.assertTrue(log.isEnabled())
        self.window.running=False;self.window.sync_tools()
        self.assertTrue(all(action.isEnabled() for action in self.window.setup_actions))


if __name__ == "__main__": unittest.main()
