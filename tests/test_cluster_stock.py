"""Regression tests for Cluster Workflow stock-scan result validation."""
import copy
import json
import os
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QColor, QImage

from craftingexile.cluster_stock import validate_stock_result
from craftingexile.inventory_refill import LiveRefill
from test_onboarding import ready_state
from test_inventory import cluster


class StockResultValidationTests(unittest.TestCase):
    def setUp(self):
        self.state = ready_state()
        self.result = {key: copy.deepcopy(self.state[key]) for key in ('snapshots', 'setup_audit')}

    def test_real_scan_result_validates_before_and_after_json_restart(self):
        picture = QImage(600, 600, QImage.Format.Format_RGB32)
        picture.fill(QColor('#263844'))
        visual = {(row, column): {'empty_candidate': (row, column) != (1, 1)}
                  for row in range(1, 13) for column in range(1, 13)}
        reader = Mock(settings={})
        reader.read.return_value = cluster(rarity='Normal')
        bounds = self.state['empty_reference']['window_rect']
        for restarted in (False, True):
            with self.subTest(restarted=restarted):
                state = json.loads(json.dumps(self.state)) if restarted else copy.deepcopy(self.state)
                adapter = LiveRefill(state, threading.Event())
                with patch('craftingexile.inventory_refill.ReadOnlyReader', return_value=reader), \
                     patch('craftingexile.inventory_refill.wait_action'), \
                     patch('craftingexile.inventory_refill.capture_grid', return_value=(picture, bounds)), \
                     patch('craftingexile.inventory_refill.compare_grid', return_value=visual):
                    result = {'setup_audit': copy.deepcopy(self.result['setup_audit']),
                              'snapshots': {key: adapter.scan(key) for key in ('3', '4')}}
                for snapshot in result['snapshots'].values():
                    self.assertEqual(len(snapshot['records']), 144)
                    self.assertEqual(snapshot['records'][0]['status'], 'Read')
                    self.assertEqual(sum(record['status'] == 'Empty' for record in snapshot['records']), 143)
                validate_stock_result(result, state)
                validate_stock_result(json.loads(json.dumps(result)), state)

    def test_legacy_tuple_coordinates_match_current_saved_arrays(self):
        for snapshot in self.result['snapshots'].values():
            snapshot['grid'] = {key: tuple(point) for key, point in snapshot['grid'].items()}
        self.result['setup_audit']['window_rect'] = tuple(self.result['setup_audit']['window_rect'])
        validate_stock_result(self.result, self.state)

    def test_grid_mismatch_is_not_reported_as_unread_cells(self):
        self.result['snapshots']['3']['grid']['first'][0] += 1
        with self.assertRaisesRegex(ValueError, 'Bases scan uses a different stash grid'):
            validate_stock_result(self.result, self.state)

    def test_geometry_normalization_does_not_accept_malformed_coordinates(self):
        for point in (['100', 200], [100, 200, 300], [100.0, 200], [True, 200], None):
            with self.subTest(point=point):
                self.result['snapshots']['3']['grid']['first'] = point
                with self.assertRaisesRegex(ValueError, 'different stash grid'):
                    validate_stock_result(self.result, self.state)

    def test_window_change_still_blocks_the_scan(self):
        self.result['setup_audit']['window_rect'][0] += 1
        with self.assertRaisesRegex(ValueError, 'game window changed'):
            validate_stock_result(self.result, self.state)

    def test_staging_check_must_have_finished(self):
        self.result['setup_audit']['staging_empty'] = False
        with self.assertRaisesRegex(ValueError, 'inventory-cell check did not finish'):
            validate_stock_result(self.result, self.state)

    def test_interrupted_scan_has_its_own_recovery_message(self):
        self.result['snapshots']['4']['state'] = 'Interrupted'
        with self.assertRaisesRegex(ValueError, 'Results scan did not finish'):
            validate_stock_result(self.result, self.state)

    def test_old_reference_still_blocks_without_claiming_unread_cells(self):
        self.result['snapshots']['3']['reference_id'] = 'old-reference'
        with self.assertRaisesRegex(ValueError, 'Bases scan uses an older empty-stash picture'):
            validate_stock_result(self.result, self.state)

    def test_missing_cells_report_count_and_first_location(self):
        self.result['snapshots']['3']['records'] = self.result['snapshots']['3']['records'][:-2]
        with self.assertRaisesRegex(ValueError, 'Bases: 2 cells were not checked. First: row 12, column 11'):
            validate_stock_result(self.result, self.state)

    def test_duplicate_or_invalid_cells_never_pass(self):
        for coordinate in ((1, 1), (13, 12), (True, 12)):
            with self.subTest(coordinate=coordinate):
                self.result['snapshots']['3']['records'][-1].update(row=coordinate[0], column=coordinate[1])
                with self.assertRaisesRegex(ValueError, 'invalid cell positions'):
                    validate_stock_result(self.result, self.state)

    def test_unread_cells_report_the_actual_role_count_and_location(self):
        for index in (5, 8):
            self.result['snapshots']['4']['records'][index]['status'] = 'Unread'
        with self.assertRaisesRegex(ValueError, 'Results: 2 unread cells. First: row 1, column 6'):
            validate_stock_result(self.result, self.state)


if __name__ == '__main__':
    unittest.main()
