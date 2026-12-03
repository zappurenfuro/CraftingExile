"""A requested upgrade copies saved evidence without rewriting or completing it."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from craftingexile import profile_copy
from craftingexile.cluster_setup_model import progress
from craftingexile.onboarding import new_inventory
from craftingexile.storage import default_state


class ProfileCopyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / 'old build'; self.source.mkdir()
        self.destination = self.root / 'new build'; self.destination.mkdir()
        (self.destination / 'app.exe').write_bytes(b'package stays untouched')
        self.main = default_state(); self.inventory = new_inventory()
        self.inventory['workflow_config']['advanced_copy'] = False
        progress(self.inventory).update(stage='stock', completed=False, dismissed=False,
                                        draft={'recipe_id': 'saved choice', 'unfinished': 'typed input'})
        self.inventory['empty_reference'] = {'verified': False, 'accepted': True}
        self.inventory['workflow']['history'] = [{'kind': 'saved session', 'attempts': 7}]
        self.main['currencies']['alteration']['positions'] = [[12, 34]]
        self.inventory['craft_config']['currencies']['alteration']['positions'] = [[12, 34]]
        for folder in profile_copy.PROFILE_DIRS: (self.source / folder).mkdir()
        self.write_profile()

    def tearDown(self): self.temporary.cleanup()

    def write_profile(self):
        (self.source / profile_copy.REQUIRED[0]).write_text(json.dumps(self.main, indent=2), encoding='utf-8')
        (self.source / profile_copy.REQUIRED[1]).write_text(json.dumps(self.inventory), encoding='utf-8')

    def bytes_at(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for name in profile_copy.PROFILE_DIRS
                if (root / name).exists() for p in (root / name).rglob('*') if p.is_file()}

    def assert_no_profile(self):
        self.assertTrue(all(not (self.destination / folder).exists() for folder in profile_copy.PROFILE_DIRS))
        self.assertEqual((self.destination / 'app.exe').read_bytes(), b'package stays untouched')
        self.assertFalse(any(p.name.startswith('.profile-copy') for p in self.destination.iterdir()))

    def test_copy_keeps_exact_bytes_partial_setup_history_and_separate_root(self):
        history = self.source / 'workflow-data/history'; history.mkdir()
        (history / 'previous.json').write_text('{"history": [1, 2]}', encoding='utf-8')
        (history / 'calibration.png').write_bytes(b'captured evidence bytes')
        original = self.bytes_at(self.source)
        report_path = self.root / 'copy-report.json'
        result = profile_copy.copy_profile(self.source, self.destination, report_path=report_path, settle_seconds=0)
        self.assertEqual(self.bytes_at(self.destination), original)
        self.assertEqual(self.bytes_at(self.source), original)
        self.assertTrue(result['passed']); self.assertEqual(len(result['files']), 4)
        saved = json.loads((self.destination / profile_copy.REQUIRED[1]).read_text(encoding='utf-8'))
        self.assertEqual(saved['cluster_setup'], self.inventory['cluster_setup'])
        self.assertEqual(saved['workflow']['history'], self.inventory['workflow']['history'])
        self.assertFalse(saved['empty_reference']['verified']); self.assertNotIn('setup_audit', saved)
        self.assertEqual(result['progress']['stage'], 'stock'); self.assertFalse(result['progress']['stock_check_saved'])
        self.assertEqual(json.loads(report_path.read_text()), result)

    def test_missing_or_malformed_profile_files_are_rejected_before_writing(self):
        path = self.source / profile_copy.REQUIRED[1]
        for value in (None, b'{ broken', b'[]', b'{"schema": 3}'):
            self.write_profile()
            if value is None: path.unlink()
            else: path.write_bytes(value)
            with self.assertRaises(profile_copy.ProfileCopyError):
                profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
            self.assert_no_profile()

    def test_mismatched_saved_pairs_are_rejected(self):
        for kind in ('positions', 'copy_mode', 'sync'):
            with self.subTest(kind=kind):
                changed = copy.deepcopy(self.inventory)
                if kind == 'positions': changed['craft_config']['currencies']['alteration']['positions'] = [[99, 100]]
                elif kind == 'copy_mode': changed['workflow_config']['advanced_copy'] = True
                else: changed['currency_positions_sync_version'] = 0
                (self.source / profile_copy.REQUIRED[1]).write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaises(profile_copy.ProfileCopyError):
                    profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
                self.assert_no_profile()

    def test_existing_destination_profile_is_never_overwritten(self):
        folder = self.destination / 'userdata'; folder.mkdir()
        marker = folder / 'state.json'; marker.write_bytes(b'keep this existing profile')
        with self.assertRaisesRegex(profile_copy.ProfileCopyError, 'already contains'):
            profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
        self.assertEqual(marker.read_bytes(), b'keep this existing profile')
        self.assertFalse((self.destination / 'workflow-data').exists())

    def test_source_change_during_snapshot_is_rejected(self):
        path = self.source / profile_copy.REQUIRED[0]
        def changing(_): path.write_bytes(path.read_bytes() + b'\n')
        with patch('craftingexile.profile_copy.time.sleep', side_effect=changing):
            with self.assertRaisesRegex(profile_copy.ProfileCopyError, 'changed between reads'):
                profile_copy.copy_profile(self.source, self.destination)
        self.assert_no_profile()

    def test_failed_second_directory_install_rolls_back_first_only(self):
        original = self.bytes_at(self.source)
        real_install = profile_copy._install_directory
        def failing(staged, target):
            if target.name == 'workflow-data': raise OSError('injected second directory failure')
            real_install(staged, target)
        with patch('craftingexile.profile_copy._install_directory', side_effect=failing):
            with self.assertRaisesRegex(OSError, 'injected'):
                profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
        self.assert_no_profile(); self.assertEqual(self.bytes_at(self.source), original)

    def test_report_conflict_does_not_delete_another_report_or_leave_profile(self):
        report = self.root / 'report.json'
        real_open = Path.open
        def race(path, mode='r', *args, **kwargs):
            if path == report and mode == 'x':
                with real_open(report, 'w', encoding='utf-8') as writer: writer.write('another report')
            return real_open(path, mode, *args, **kwargs)
        with patch.object(Path, 'open', race):
            with self.assertRaises(FileExistsError):
                profile_copy.copy_profile(self.source, self.destination, report_path=report, settle_seconds=0)
        self.assertEqual(report.read_text(), 'another report'); self.assert_no_profile()

    def test_active_run_is_rejected_but_paused_job_is_preserved(self):
        self.inventory['workflow']['status'] = 'running'; self.write_profile()
        with self.assertRaisesRegex(profile_copy.ProfileCopyError, 'Pause'):
            profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
        self.assert_no_profile()
        self.inventory['workflow']['status'] = 'paused'
        self.inventory['workflow']['job'] = {'kind': 'craft', 'saved': True}
        self.inventory['transfer_session'] = {'phase': 'craft_stopped', 'raw': 'saved staged item'}
        self.write_profile()
        result = profile_copy.copy_profile(self.source, self.destination, settle_seconds=0)
        self.assertTrue(result['progress']['unfinished_job'])
        self.assertEqual(self.bytes_at(self.destination), self.bytes_at(self.source))

    def test_nested_destination_and_report_inside_source_are_rejected(self):
        nested = self.source / 'new build'; nested.mkdir()
        with self.assertRaisesRegex(profile_copy.ProfileCopyError, 'separate folders'):
            profile_copy.copy_profile(self.source, nested, settle_seconds=0)
        with self.assertRaisesRegex(profile_copy.ProfileCopyError, 'must not change the source'):
            profile_copy.copy_profile(self.source, self.destination, report_path=self.source / 'report.json', settle_seconds=0)
        self.assert_no_profile()


if __name__ == '__main__': unittest.main()
