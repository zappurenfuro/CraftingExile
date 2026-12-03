"""Session-only screenshot reuse; no capture backend or desktop input runs."""
import copy
import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from craftingexile.cluster_calibration import ClusterCalibration
from craftingexile.storage import CURRENCIES
from test_cluster_calibration import Owner, VIEWPORT, picture, colored_picture


class PictureReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = Owner()
        self.owner.inventory['workflow_config']['viewport'] = copy.deepcopy(VIEWPORT)
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.cancel(); widget.close(); widget.deleteLater()
        self.owner.close(); self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def make(self, kind, owner=None):
        widget = ClusterCalibration(owner or self.owner, kind)
        self.widgets.append(widget)
        return widget

    def frame(self, viewport=None, color=None):
        return dict(viewport=copy.deepcopy(viewport or VIEWPORT),
                    image=colored_picture(1920, 1080, color) if color else picture())

    def test_new_panel_requests_one_picture_without_loading_an_old_profile(self):
        stash = self.make('stash')
        self.assertIsNone(stash.frame)
        self.assertEqual(stash.capture.text(), 'Take picture')
        self.assertIn('One picture is enough', stash.picture_hint.text())
        self.assertEqual(self.owner._cluster_picture_cache, {})

    def test_game_check_picture_is_reused_for_stash_positions(self):
        game, stash = self.make('game'), self.make('stash')
        frame = self.frame()
        game.apply_result('window', frame)
        stash.refresh()
        self.assertEqual(stash.frame, frame)
        self.assertEqual(stash.capture.text(), 'Retake picture')
        self.assertIn('stash and inventory', stash.picture_hint.text())
        with patch.object(stash, 'begin') as capture:
            self.assertTrue(stash.store_point('first', [-1880, 181]))
            self.assertTrue(stash.store_point('last', [-1312, 746]))
            self.assertTrue(stash.store_point('point', [-500, 625]))
            self.assertEqual(stash.frame['image'], frame['image'])
            self.assertEqual(stash.capture.text(), 'Retake picture')
            capture.assert_not_called()

    def test_one_currency_picture_covers_subsequent_stacks(self):
        currency = self.make('currency')
        currency.set_required_currencies(['alteration', 'regal'])
        frame = self.frame()
        currency.apply_result('screen', frame)
        currency.apply_result('currency:alteration', dict(currency='alteration', evidence=dict(
            point=[-1800, 300], window_rect=VIEWPORT['bounds'], count=100,
            name=CURRENCIES['alteration'][0], checked='fixture')))
        self.assertEqual(currency.step, 'currency:regal')
        self.assertEqual(currency.frame['image'], frame['image'])
        self.assertEqual(currency.capture.text(), 'Retake picture')
        self.assertIn('all stacks', currency.picture_hint.text())
        self.assertNotIn('Take a picture', currency.instruction.text())

    def test_new_merchant_and_currency_panels_do_not_use_stash_pixels(self):
        self.make('game').apply_result('window', self.frame())
        self.make('stash').apply_result('screen', self.frame(color='#224433'))
        for kind in ('merchant', 'currency'):
            widget = self.make(kind)
            self.assertIsNone(widget.frame, kind)
            self.assertEqual(widget.capture.text(), 'Take picture')

    def test_recreated_widget_reuses_its_panel_picture_only_in_same_session(self):
        stash = self.make('stash')
        frame = self.frame(color='#224433')
        stash.apply_result('screen', frame)
        reopened = self.make('stash')
        self.assertEqual(reopened.frame['image'], frame['image'])
        self.assertEqual(reopened.capture.text(), 'Retake picture')
        self.assertNotIn(frame['image'], json.dumps(self.owner.inventory))
        other = Owner()
        try:
            other.inventory = copy.deepcopy(self.owner.inventory)
            fresh = self.make('stash', other)
            self.assertIsNone(fresh.frame)
            self.assertEqual(fresh.capture.text(), 'Take picture')
        finally:
            self.widgets.remove(fresh); fresh.close(); fresh.deleteLater()
            other.close(); other.deleteLater()

    def test_game_geometry_change_discards_other_panel_pictures(self):
        game, stash, currency, merchant = [self.make(k) for k in ('game', 'stash', 'currency', 'merchant')]
        for widget in (stash, currency, merchant): widget.apply_result('screen', self.frame())
        changed = dict(origin=[0, 0], size=[1920, 1080], bounds=[-8, -8, 1928, 1048], detected='new')
        game.apply_result('window', self.frame(changed, '#221144'))
        for widget in (currency, merchant):
            widget.refresh()
            self.assertIsNone(widget.frame)
            self.assertEqual(widget.capture.text(), 'Take picture')
        stash.refresh()
        self.assertEqual(stash.frame['viewport'], changed)
        self.assertEqual(stash.frame['image'], game.frame['image'])

    def test_new_timestamp_keeps_same_geometry_picture_usable(self):
        game, stash = self.make('game'), self.make('stash')
        stash.apply_result('screen', self.frame(color='#224433'))
        previous_image = stash.frame['image']
        repeated = dict(VIEWPORT, detected='new observation')
        game.apply_result('window', self.frame(repeated))
        stash.refresh()
        self.assertEqual(stash.frame['image'], previous_image)
        self.assertEqual(stash.frame['viewport'], repeated)
        self.assertTrue(stash.store_point('first', [-1880, 181]))

    def test_reuse_does_not_replace_a_candidate_review_with_the_full_frame(self):
        stash = self.make('stash')
        stash.apply_result('screen', self.frame())
        stash.saved.setdefault('steps', {})['stash'] = 'slot'
        stash.candidate = {'task': 'slot'}
        stash.picker.set_frame(picture(44, 44), interactive=False)
        stash.refresh()
        self.assertEqual(stash.picker.image.width(), 44)
        self.assertTrue(stash.picture_hint.isHidden())
        self.assertEqual(stash.capture.text(), 'Retake picture')

    def test_failed_picture_save_does_not_create_reusable_cache(self):
        stash = self.make('stash'); self.owner.fail = True
        stash.apply_result('screen', self.frame())
        self.assertIsNone(stash.frame)
        self.assertFalse(self.owner._cluster_picture_cache)
        self.assertEqual(stash.capture.text(), 'Take picture')


if __name__ == '__main__': unittest.main()
