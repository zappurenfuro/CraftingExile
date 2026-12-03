"""Native setup completion messages without interrupting the game window.

The result stays visible in setup as well: Windows may suppress notifications
according to the user's notification settings. Offscreen checks use no native
tray or taskbar effects; an injected tray makes delivery testable.
"""
from __future__ import annotations

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from .storage import asset_path


class SetupNotifications:
    def __init__(self, owner, *, tray=None):
        self.owner = owner
        self._closed = False
        app = QApplication.instance()
        self._offscreen = app is None or app.platformName().lower() in ('offscreen', 'minimal')
        self.tray = tray
        if self.tray is None and not self._offscreen:
            if QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages():
                self.tray = QSystemTrayIcon(owner)
        if self.tray is not None:
            self.tray.setIcon(QIcon(str(asset_path('app.ico'))))
            self.tray.setToolTip('Crafting Exile')
            self.tray.messageClicked.connect(self._message_clicked)
            self.tray.show()

    def notify(self, title, message, failed=False):
        if self._closed:
            return
        if self.tray is not None:
            icon = (QSystemTrayIcon.MessageIcon.Warning if failed else
                    QSystemTrayIcon.MessageIcon.Information)
            self.tray.showMessage(str(title), str(message), icon, 7000)
        elif not self._offscreen:
            # Flash the taskbar entry, without bringing the app over the game.
            QApplication.alert(self.owner, 3000)

    def _message_clicked(self):
        if self._closed:
            return
        guide = getattr(self.owner, 'guide', None)
        if (getattr(self.owner, 'running', False) or
                getattr(self.owner, 'workflow_busy', False) or
                getattr(guide, 'busy', False)):
            return
        self.owner.open_guide()
        self.owner.showNormal()
        self.owner.raise_()
        self.owner.activateWindow()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.tray is not None:
            self.tray.hide()
