"""Privilege checks never launch an elevated process in tests."""
import ctypes
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch

from craftingexile.windows_privileges import (
    PrivilegeError, _SidAndAttributes, _WindowsAPI, needs_elevation,
    process_integrity, request_elevation,
)


class PrivilegeTests(unittest.TestCase):
    def api(self, current=0x2000, game=0x2000):
        api = Mock()
        api.window_pid.return_value = 123
        api.process_integrity.side_effect = lambda pid: current if pid == os.getpid() else game
        return api

    def test_matching_or_lower_integrity_does_not_request_elevation(self):
        for current, game in ((0x2000, 0x2000), (0x3000, 0x2000), (0x3000, 0x3000)):
            api = self.api(current, game)
            self.assertFalse(needs_elevation(42, api))
            api.runas.assert_not_called()

    def test_elevated_game_requires_elevation_from_standard_app(self):
        self.assertTrue(needs_elevation(42, self.api(0x2000, 0x3000)))

    def test_already_admin_does_not_enter_relaunch_loop_for_system_game(self):
        with self.assertRaisesRegex(PrivilegeError, 'Restart PoE normally'):
            needs_elevation(42, self.api(0x3000, 0x4000))

    def test_failed_access_check_is_not_treated_as_matching(self):
        api = self.api(); api.process_integrity.side_effect = PrivilegeError('denied')
        with self.assertRaisesRegex(PrivilegeError, 'denied'):
            needs_elevation(42, api)
        api.runas.assert_not_called()

    def test_process_observation_delegates_to_read_only_api(self):
        api = self.api(); api.process_integrity.side_effect = None; api.process_integrity.return_value = 0x2000
        self.assertEqual(process_integrity(123, api), 0x2000)
        api.process_integrity.assert_called_once_with(123)

    def test_packaged_relaunch_preserves_args_and_replaces_old_profile(self):
        api = self.api(); exe = Path('C:/App Folder/Crafting Exile.exe').resolve()
        root = Path('C:/My Setup/Profile').resolve()
        request_elevation(root, argv=['--profile-root', 'old', '--example', 'value with "quotes"', '--profile-root=older'],
                          executable=exe, frozen=True, api=api)
        expected = subprocess.list2cmdline(['--example', 'value with "quotes"', '--profile-root', str(root)])
        api.runas.assert_called_once_with(str(exe), expected, str(exe.parent))

    def test_source_relaunch_uses_python_and_exact_entrypoint(self):
        api = self.api(); exe = Path('C:/Python Test/python.exe').resolve()
        script = Path('C:/Source Folder/onboarding_dev.py').resolve()
        root = Path('C:/Saved Profile').resolve()
        request_elevation(root, argv=[], executable=exe, frozen=False, entrypoint=script, api=api)
        expected = subprocess.list2cmdline([str(script), '--profile-root', str(root)])
        api.runas.assert_called_once_with(str(exe), expected, str(exe.parent))

    def native_api(self):
        api = _WindowsAPI.__new__(_WindowsAPI)
        api.kernel, api.security, api.shell = Mock(), Mock(), Mock()
        api.kernel.OpenProcess.return_value = 100
        def open_token(process, access, target):
            ctypes.cast(target, ctypes.POINTER(W.HANDLE)).contents.value = 200
            return True
        api.security.OpenProcessToken.side_effect = open_token
        return api

    def test_token_read_closes_handles_and_reads_last_sid_authority(self):
        api = self.native_api()
        def information(token, kind, buffer, size, required):
            ctypes.cast(required, ctypes.POINTER(W.DWORD)).contents.value = 64
            if buffer is not None:
                ctypes.cast(buffer, ctypes.POINTER(_SidAndAttributes)).contents.sid = 500
            return buffer is not None
        api.security.GetTokenInformation.side_effect = information
        count, rid = W.BYTE(1), W.DWORD(0x3000)
        api.security.GetSidSubAuthorityCount.return_value = ctypes.pointer(count)
        api.security.GetSidSubAuthority.return_value = ctypes.pointer(rid)
        self.assertEqual(api.process_integrity(123), 0x3000)
        api.kernel.OpenProcess.assert_called_once_with(0x1000, False, 123)
        api.security.GetSidSubAuthority.assert_called_once_with(500, 0)
        self.assertEqual([getattr(c.args[0], 'value', c.args[0]) for c in api.kernel.CloseHandle.call_args_list], [200, 100])

    def test_failed_token_read_still_closes_process_and_token(self):
        api = self.native_api(); api.security.GetTokenInformation.return_value = False
        with self.assertRaises(PrivilegeError): api.process_integrity(123)
        self.assertEqual(api.kernel.CloseHandle.call_count, 2)

    def test_cancelled_uac_returns_clear_error_without_retry(self):
        api = self.native_api(); api.shell.ShellExecuteW.return_value = 5
        with patch('ctypes.set_last_error'), patch('ctypes.get_last_error', return_value=1223):
            with self.assertRaisesRegex(PrivilegeError, 'cancelled'):
                api.runas('app.exe', '--profile-root saved', '.')
        api.shell.ShellExecuteW.assert_called_once()

    def test_failed_shell_launch_is_not_reported_as_success(self):
        api = self.native_api(); api.shell.ShellExecuteW.return_value = 2
        with patch('ctypes.set_last_error'), patch('ctypes.get_last_error', return_value=2):
            with self.assertRaisesRegex(PrivilegeError, 'could not restart'):
                api.runas('app.exe', '', '.')

    def test_successful_shell_launch_uses_only_runas(self):
        api = self.native_api(); api.shell.ShellExecuteW.return_value = 33
        with patch('ctypes.set_last_error'), patch('ctypes.get_last_error', return_value=0):
            api.runas('app.exe', '--profile-root saved', '.')
        api.shell.ShellExecuteW.assert_called_once_with(None, 'runas', 'app.exe', '--profile-root saved', '.', 1)


if __name__ == '__main__': unittest.main()
