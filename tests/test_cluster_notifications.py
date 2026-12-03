"""Notification delivery is injected; tests never show a Windows message."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from craftingexile.cluster_notifications import SetupNotifications


class Signal:
    def __init__(self): self.callbacks = []
    def connect(self, callback): self.callbacks.append(callback)
    def emit(self):
        for callback in self.callbacks: callback()


class FakeTray:
    def __init__(self):
        self.messageClicked = Signal()
        self.messages = []
        self.visible = False
        self.hide_count = 0

    def setIcon(self, value): self.icon = value
    def setToolTip(self, value): self.tooltip = value
    def show(self): self.visible = True
    def hide(self): self.visible = False; self.hide_count += 1
    def showMessage(self, *arguments): self.messages.append(arguments)


class NotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = Mock()
        self.owner.running = False
        self.owner.workflow_busy = False
        self.owner.guide = SimpleNamespace(busy=False)
        self.tray = FakeTray()
        self.notifications = SetupNotifications(self.owner, tray=self.tray)

    def tearDown(self): self.notifications.close()

    def assert_no_activation(self):
        for name in ('open_guide', 'showNormal', 'raise_', 'activateWindow'):
            getattr(self.owner, name).assert_not_called()

    def test_delivery_uses_app_icon_and_never_activates_window(self):
        self.assertTrue(self.tray.visible)
        self.assertFalse(self.tray.icon.isNull())
        self.assertEqual(self.tray.tooltip, 'Crafting Exile')
        self.notifications.notify('Picture ready', 'Return to setup to choose a location.')
        self.assertEqual(self.tray.messages, [('Picture ready', 'Return to setup to choose a location.',
                                              QSystemTrayIcon.MessageIcon.Information, 7000)])
        self.assert_no_activation()

    def test_failed_check_has_warning_icon_and_keeps_error_text(self):
        self.notifications.notify('Check stopped', 'The game moved. Try again.', failed=True)
        self.assertEqual(self.tray.messages[0], ('Check stopped', 'The game moved. Try again.',
                                               QSystemTrayIcon.MessageIcon.Warning, 7000))
        self.assert_no_activation()

    def test_notification_click_restores_setup_when_idle(self):
        self.notifications.notify('Picture ready', 'Choose a location.')
        self.tray.messageClicked.emit()
        for name in ('open_guide', 'showNormal', 'raise_', 'activateWindow'):
            getattr(self.owner, name).assert_called_once_with()

    def test_click_during_a_new_operation_does_not_steal_game_focus(self):
        for busy in ('running', 'workflow_busy', 'guide'):
            with self.subTest(busy=busy):
                if busy == 'guide': self.owner.guide.busy = True
                else: setattr(self.owner, busy, True)
                self.tray.messageClicked.emit()
                self.assert_no_activation()
                self.owner.running = self.owner.workflow_busy = self.owner.guide.busy = False

    def test_close_hides_once_and_ignores_late_delivery_and_clicks(self):
        self.notifications.close(); self.notifications.close()
        self.assertFalse(self.tray.visible); self.assertEqual(self.tray.hide_count, 1)
        self.notifications.notify('Late result', 'Already closed.')
        self.tray.messageClicked.emit()
        self.assertFalse(self.tray.messages)
        self.assert_no_activation()

    def test_offscreen_mode_never_creates_tray_or_alerts_desktop(self):
        with patch('craftingexile.cluster_notifications.QSystemTrayIcon') as native, \
                patch('craftingexile.cluster_notifications.QApplication.alert') as alert:
            notifications = SetupNotifications(self.owner)
            notifications.notify('Fixture finished', 'This stays offscreen.')
            notifications.close()
            native.assert_not_called()
            native.isSystemTrayAvailable.assert_not_called()
            alert.assert_not_called()

    def test_missing_native_notifications_falls_back_to_taskbar_alert(self):
        app = Mock(); app.platformName.return_value = 'windows'
        with patch('craftingexile.cluster_notifications.QApplication.instance', return_value=app), \
                patch('craftingexile.cluster_notifications.QSystemTrayIcon.isSystemTrayAvailable', return_value=False), \
                patch('craftingexile.cluster_notifications.QApplication.alert') as alert:
            notifications = SetupNotifications(self.owner)
            notifications.notify('Check finished', 'Read the result in setup.')
            alert.assert_called_once_with(self.owner, 3000)
            self.assert_no_activation()
            notifications.close()


if __name__ == '__main__': unittest.main()
