"""Read process integrity and request a user-approved Windows relaunch.

Importing this module never requests elevation. It does not change UAC, token
privileges, compatibility settings, or the game process.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as W
import os
from pathlib import Path
import subprocess
import sys


HIGH_INTEGRITY = 0x3000


class PrivilegeError(RuntimeError):
    pass


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [('sid', ctypes.c_void_p), ('attributes', W.DWORD)]


class _WindowsAPI:
    def __init__(self):
        if os.name != 'nt':
            raise PrivilegeError('Administrator access is available on Windows only.')
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.security = ctypes.WinDLL('advapi32', use_last_error=True)
        self.shell = ctypes.WinDLL('shell32', use_last_error=True)
        for library, name, args, result in (
            (self.user, 'GetWindowThreadProcessId', [W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
            (self.kernel, 'OpenProcess', [W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            (self.kernel, 'CloseHandle', [W.HANDLE], W.BOOL),
            (self.security, 'OpenProcessToken', [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)], W.BOOL),
            (self.security, 'GetTokenInformation', [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)], W.BOOL),
            (self.security, 'IsValidSid', [ctypes.c_void_p], W.BOOL),
            (self.security, 'GetSidSubAuthorityCount', [ctypes.c_void_p], ctypes.POINTER(W.BYTE)),
            (self.security, 'GetSidSubAuthority', [ctypes.c_void_p, W.DWORD], ctypes.POINTER(W.DWORD)),
            (self.shell, 'ShellExecuteW', [W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, ctypes.c_int], W.HINSTANCE),
        ):
            function = getattr(library, name)
            function.argtypes, function.restype = args, result

    def window_pid(self, hwnd):
        pid = W.DWORD()
        if not self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
            raise PrivilegeError('PoE closed before its access level could be checked. Open it and try again.')
        return pid.value

    def process_integrity(self, pid):
        # QUERY_LIMITED_INFORMATION and TOKEN_QUERY request observation only.
        process = self.kernel.OpenProcess(0x1000, False, pid)
        if not process:
            raise PrivilegeError('Windows could not read the process access level. Close and reopen PoE, then try again.')
        token = W.HANDLE()
        try:
            if not self.security.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
                raise PrivilegeError('Windows could not read the process access token. Close and reopen PoE, then try again.')
            size = W.DWORD()
            self.security.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
            if size.value < ctypes.sizeof(_SidAndAttributes):
                raise PrivilegeError('Windows returned no process integrity information.')
            buffer = ctypes.create_string_buffer(size.value)
            if not self.security.GetTokenInformation(token, 25, buffer, size, ctypes.byref(size)):
                raise PrivilegeError('Windows could not read the process integrity level.')
            sid = ctypes.cast(buffer, ctypes.POINTER(_SidAndAttributes)).contents.sid
            if not sid or not self.security.IsValidSid(sid):
                raise PrivilegeError('Windows returned an invalid process integrity label.')
            count = self.security.GetSidSubAuthorityCount(sid)
            if not count or not count.contents.value:
                raise PrivilegeError('Windows returned an empty process integrity label.')
            rid = self.security.GetSidSubAuthority(sid, count.contents.value - 1)
            if not rid:
                raise PrivilegeError('Windows returned no process integrity level.')
            return int(rid.contents.value)
        finally:
            if token.value:
                self.kernel.CloseHandle(token)
            self.kernel.CloseHandle(process)

    def runas(self, executable, parameters, directory):
        ctypes.set_last_error(0)
        result = self.shell.ShellExecuteW(None, 'runas', executable, parameters, directory, 1)
        error = ctypes.get_last_error()
        if not result or int(result) <= 32:
            if error == 1223:
                raise PrivilegeError('Administrator access was cancelled. Your setup is saved; try again when ready.')
            raise PrivilegeError('Windows could not restart Crafting Exile as administrator. Your setup is saved. '
                                 'Right-click its executable and choose Run as administrator.')


def process_integrity(pid, api=None):
    """Return the process integrity RID without changing the process."""
    return (api or _WindowsAPI()).process_integrity(pid)


def needs_elevation(hwnd, api=None):
    """Whether UAC elevation is needed to send input to this game window."""
    api = api or _WindowsAPI()
    target = api.process_integrity(api.window_pid(hwnd))
    current = api.process_integrity(os.getpid())
    if target <= current:
        return False
    if current >= HIGH_INTEGRITY:
        # Another UAC relaunch cannot raise an administrator process to SYSTEM.
        raise PrivilegeError('PoE has a higher access level than administrator. Restart PoE normally, then try again.')
    return True


def request_elevation(profile_root, *, argv=None, executable=None, frozen=None,
                      entrypoint=None, api=None):
    """Request the ordinary Windows UAC prompt and preserve the active profile.

    The caller must save state first and close itself only after this succeeds.
    ``argv`` contains arguments only, excluding the executable/script name.
    """
    executable = str(Path(executable or sys.executable).resolve())
    frozen = bool(getattr(sys, 'frozen', False)) if frozen is None else frozen
    root = str(Path(profile_root).resolve())
    original = list(sys.argv[1:] if argv is None else argv)
    arguments = []
    index = 0
    while index < len(original):
        value = original[index]
        if value == '--profile-root':
            index += 2
            continue
        if value.startswith('--profile-root='):
            index += 1
            continue
        arguments.append(value)
        index += 1
    arguments += ['--profile-root', root]
    if not frozen:
        script = Path(entrypoint or Path(__file__).resolve().parents[1] / 'onboarding_dev.py').resolve()
        arguments.insert(0, str(script))
    # Windows command-line quoting preserves spaces, quotes and backslashes;
    # no cmd.exe or PowerShell interprets these arguments.
    parameters = subprocess.list2cmdline(arguments)
    (api or _WindowsAPI()).runas(executable, parameters, str(Path(executable).parent))
