"""Randomization keeps route authorization and small-control boundaries intact."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch

from craftingexile.workflow_actions import input_settings,click_point,wait_action
from craftingexile.workflow_live import LiveWorkflow,PriceInput
from craftingexile.workflow_price_fallback import OverlayInput
from craftingexile.inventory_reader import ReadOnlyReader
from craftingexile.inventory_transfer import TransferBackend
from craftingexile.inventory_craft import CraftBackend
from craftingexile.windows import BackendError

SETTINGS={'random_click_position':True,'random_delay':True,'click_radius':8}


class WorkflowActionTests(unittest.TestCase):
    def quiet(self,backend):
        for name in ('_move','_check','_check_cursor','_check_modifiers','_wait','_mouse'):
            setattr(backend,name,Mock())
        backend.settings.update(SETTINGS)
        return backend

    def test_all_game_backends_receive_the_same_settings_including_crafting(self):
        live=LiveWorkflow.__new__(LiveWorkflow);live.input_settings=input_settings(SETTINGS)
        live.bounds=[0,0,1920,1080];live.desktop=Mock()
        stop=threading.Event()
        readers=[ReadOnlyReader(stop),PriceInput(stop),TransferBackend(stop,[(100,100),(200,200)]),
                 CraftBackend({}, {},(100,100),stop,Mock(),'expected',Mock())]
        with patch('craftingexile.inventory_refill.LiveRefill.adopt',side_effect=lambda reader:reader),patch('craftingexile.workflow_live.game_rect',return_value=live.bounds):
            for reader in readers:
                reader._check=Mock();live.adopt(reader)
                for key,value in SETTINGS.items():self.assertEqual(reader.settings[key],value)
                with patch('craftingexile.windows.random.randint',return_value=8):
                    self.assertEqual(reader._click_point((100,100)),(108,108))

    def test_transfer_offsets_clicks_but_keeps_exact_authorized_route(self):
        backend=self.quiet(TransferBackend(threading.Event(),[(100,100),(200,200)]))
        with patch('craftingexile.inventory_transfer.key_pressed',return_value=False),patch('craftingexile.workflow_actions.random.randint',side_effect=lambda a,b:b):
            backend.click_item((100,100))
            self.assertEqual(backend.route,[(200,200)])
            backend._move.assert_called_once_with((108,108))
            backend._check_cursor.assert_called_once_with((108,108))
            with self.assertRaises(BackendError):backend.click_item((208,208))
            backend.click_item((200,200))
            self.assertEqual(backend._move.call_args.args[0],(208,208))
        self.assertEqual(backend._mouse.call_count,4)

    def test_price_controls_cap_offset_and_do_not_accumulate_drift(self):
        backend=self.quiet(PriceInput(threading.Event()))
        with patch('craftingexile.workflow_live.key_pressed',return_value=False),patch('craftingexile.workflow_actions.random.randint',side_effect=lambda a,b:b) as rng:
            backend.click_once((760,655));backend.click_once((760,655))
        self.assertEqual([c.args[0] for c in backend._move.call_args_list],[(763,658)]*2)
        self.assertTrue(all(c.args==(-3,3) for c in rng.call_args_list))

    def test_overlay_uses_settings_and_checkbox_safe_radius(self):
        live=SimpleNamespace(stop=threading.Event(),expected=None,input_settings=SETTINGS,overlay_hwnd=2)
        with patch('craftingexile.workflow_price_fallback.WindowFocus'):
            backend=OverlayInput(live,1)
        self.assertEqual({k:backend.settings[k] for k in SETTINGS},SETTINGS)
        self.quiet(backend)
        with patch('craftingexile.workflow_price_fallback.window_under_point',return_value=2),patch('craftingexile.workflow_price_fallback.key_pressed',return_value=False),patch('craftingexile.workflow_actions.random.randint',side_effect=lambda a,b:b):
            backend.click((674,265))
        backend._move.assert_called_once_with((676,267))

    def test_delay_randomized_once_and_disabled_is_exact(self):
        backend=SimpleNamespace(settings=SETTINGS,_wait=Mock())
        from craftingexile.windows import RANDOM_DELAY_SPREAD
        self.assertEqual(RANDOM_DELAY_SPREAD,.07)
        with patch('craftingexile.workflow_actions.random.uniform',return_value=.93) as rng:
            wait_action(backend,.4)
        self.assertAlmostEqual(backend._wait.call_args.args[0],.372);rng.assert_called_once_with(1-RANDOM_DELAY_SPREAD,1+RANDOM_DELAY_SPREAD)
        backend.settings=input_settings({})
        with patch('craftingexile.workflow_actions.random.uniform') as rng:
            wait_action(backend,.4)
        backend._wait.assert_called_with(.4);rng.assert_not_called()

    def test_disabled_click_randomization_and_invalid_radius(self):
        reader=ReadOnlyReader(threading.Event())
        with patch('craftingexile.workflow_actions.random.randint') as rng:
            self.assertEqual(click_point(reader,(50,60)),(50,60));rng.assert_not_called()
        for value in (0,9,True,2.5):
            with self.assertRaises(BackendError):input_settings({'click_radius':value})

if __name__=='__main__':unittest.main()
