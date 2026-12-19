"""A small D-Bus interface for scripting Trawler (org.trawler.Trawler).

Exposes the queue controls on the session bus. It is best-effort: without a
session bus (or when another instance owns the name) nothing is registered.
"""
from PySide6.QtCore import QObject, Slot

try:
    from PySide6.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage
except ImportError:  # QtDBus is not built on every platform
    QDBusConnection = QDBusInterface = QDBusMessage = None

SERVICE = "org.trawler.Trawler"
PATH = "/Trawler"
# PySide6 does not expose Q_CLASSINFO, so QtDBus derives the interface name
# from the class (e.g. "local.DBusService"). Clients should introspect
# org.freedesktop.DBus.Introspectable on PATH to discover it.


class DBusService(QObject):
    """Exports queue controls and a status string on the session bus."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.connection = None
        self.registered = False

    def register(self):
        if QDBusConnection is None:
            return False
        connection = QDBusConnection.sessionBus()
        if not connection.isConnected():
            return False
        if not connection.registerObject(PATH, self, QDBusConnection.ExportAllSlots):
            return False
        if not connection.registerService(SERVICE):
            connection.unregisterObject(PATH)
            return False
        self.connection = connection
        self.registered = True
        return True

    def unregister(self):
        if self.connection is None:
            return
        self.connection.unregisterService(SERVICE)
        self.connection.unregisterObject(PATH)
        self.connection = None
        self.registered = False

    @Slot()
    def Pause(self):
        self.window.queue_manager.pause_all()

    @Slot()
    def Resume(self):
        self.window.queue_manager.resume_all()

    @Slot(result=str)
    def Status(self):
        manager = self.window.queue_manager
        return (
            f"{len(manager.items)} item(s), "
            f"{'paused' if manager.is_paused() else 'active'}"
        )


class SleepInhibitor(QObject):
    """Keep the desktop from idling or suspending while work is running.

    Uses the freedesktop ScreenSaver inhibitor (honoured by GNOME, KDE, XFCE
    and friends); without a desktop service it quietly does nothing.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cookie = None
        self._interface = None

    def _dbus(self):
        if QDBusConnection is None:
            return None
        if self._interface is None:
            connection = QDBusConnection.sessionBus()
            if not connection.isConnected():
                return None
            self._interface = QDBusInterface(
                "org.freedesktop.ScreenSaver",
                "/org/freedesktop/ScreenSaver",
                "org.freedesktop.ScreenSaver",
                connection,
            )
        return self._interface

    def held(self):
        return self._cookie is not None

    def acquire(self, reason="Downloading files"):
        if self._cookie is not None:
            return
        interface = self._dbus()
        if interface is None:
            return
        reply = interface.call("Inhibit", "Trawler", reason)
        if (
            reply.type() == QDBusMessage.MessageType.ReplyMessage
            and reply.arguments()
        ):
            self._cookie = reply.arguments()[0]

    def release(self):
        if self._cookie is None:
            return
        cookie, self._cookie = self._cookie, None
        if self._interface is not None:
            self._interface.call("UnInhibit", cookie)
