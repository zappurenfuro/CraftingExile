"""Clipboard-only adapter. Mouse clicks and currency operations are blocked."""
from .windows import WindowsBackend, BackendError


def copy_mode(state):
    """Per-profile opt-in; older profiles keep their Ctrl+C behavior."""
    return (state.get('workflow_config') or {}).get('advanced_copy') is True


class ReadOnlyReader(WindowsBackend):
    def __init__(self, stop_event, *, advanced_copy=False):
        super().__init__({"stop_hotkey": "F8", "advanced_copy": advanced_copy is True,
                          "move_delay": 0.12, "clipboard_delay": 0.10,
                          "clipboard_timeout": 0.8, "random_click_position": False},
                         {}, (0, 0), stop_event=stop_event)

    def read(self, point):
        return self._copy(point, advanced=self.settings.get('advanced_copy') is True)

    def copy_keys(self):
        return (0x11, 0x12, ord('C')) if self.settings.get('advanced_copy') is True else (0x11, ord('C'))

    def _send(self, entry):
        if entry.type != 1 or entry.ki.wVk not in self.copy_keys():
            raise BackendError("Inventory mapping only allows the configured item-copy shortcut")
        return super()._send(entry)

    def _key(self, code, down):
        if code not in self.copy_keys():
            raise BackendError("Inventory mapping only allows the configured item-copy shortcut")
        return super()._key(code, down)

    def _mouse(self, *args, **kwargs):
        raise BackendError("Mouse clicks are disabled in the inventory mapper")

    def _click(self, *args, **kwargs):
        raise BackendError("Mouse clicks are disabled in the inventory mapper")

    def apply_currency(self, *args, **kwargs):
        raise BackendError("Currency use is disabled in the inventory mapper")

    def close(self):
        self._release_keys(tuple(self._held_keys))

    def release_all(self):
        self.close()

    def cancel_selection(self):
        self.close()
