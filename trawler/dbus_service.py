"""A small D-Bus interface for scripting Trawler (org.trawler.Trawler).

Exposes the queue controls on the session bus. It is best-effort: without a
session bus (or when another instance owns the name) nothing is registered.
"""
from PySide6.QtCore import QObject, Slot

try:
    from PySide6.QtDBus import QDBusConnection
except ImportError:  # QtDBus is not built on every platform
    QDBusConnection = None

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
