"""Cinnamon's area screenshot over D-Bus, for the live check's optional PNGs.

Cinnamon 6.6 has it on org.Cinnamon itself:

    org.Cinnamon  /org/Cinnamon  org.Cinnamon.ScreenshotArea
        (b include_cursor, i x, i y, i width, i height, b flash, s filename)

Cinnamon 6.8 removed that, on X11 and Wayland alike, and moved it to a
service of its own with the arguments in another order:

    org.cinnamon.Screenshot  /org/cinnamon/Screenshot  org.cinnamon.Screenshot.ScreenshotArea
        (i x, i y, i width, i height, b include_cursor, s filename, b copy_to_clipboard)
        -> (b success, s filename_used)

AreaScreenshot tries 6.6's first and falls back to 6.8's only when Cinnamon
answers that the method doesn't exist; any other error is the caller's. It
remembers which one worked, so later calls go straight to it. Both are
asynchronous inside Cinnamon: poll for the file afterwards.
"""
from __future__ import annotations

from gi.repository import Gio, GLib

CINNAMON_6_6 = ("org.Cinnamon", "/org/Cinnamon", "org.Cinnamon")
CINNAMON_6_8 = ("org.cinnamon.Screenshot", "/org/cinnamon/Screenshot", "org.cinnamon.Screenshot")


def _args_6_6(x: int, y: int, w: int, h: int, path: str) -> GLib.Variant:
    return GLib.Variant("(biiiibs)", [False, x, y, w, h, False, path])


def _args_6_8(x: int, y: int, w: int, h: int, path: str) -> GLib.Variant:
    return GLib.Variant("(iiiibsb)", [x, y, w, h, False, path, False])


def _is_missing(err: GLib.Error) -> bool:
    """True when the bus says the method (or its interface) isn't there:
    what 6.8 answers for org.Cinnamon.ScreenshotArea."""
    return (err.matches(Gio.dbus_error_quark(), Gio.DBusError.UNKNOWN_METHOD)
            or err.matches(Gio.dbus_error_quark(), Gio.DBusError.UNKNOWN_INTERFACE))


class AreaScreenshot:
    """One per live run. `bus` is a Gio.DBusConnection (or anything with the
    same call_sync)."""

    def __init__(self, bus):
        self.bus = bus
        self.version: str | None = None   # "6.6" or "6.8" once a call has worked

    def _call(self, version: str, x: int, y: int, w: int, h: int, path: str, timeout_ms: int):
        name, obj, iface = CINNAMON_6_6 if version == "6.6" else CINNAMON_6_8
        args = (_args_6_6 if version == "6.6" else _args_6_8)(x, y, w, h, path)
        return self.bus.call_sync(name, obj, iface, "ScreenshotArea", args, None,
                                  Gio.DBusCallFlags.NONE, timeout_ms, None)

    def take(self, x: int, y: int, w: int, h: int, path: str, timeout_ms: int = 15000) -> str:
        """Asks Cinnamon to write the area to `path`. Returns the Cinnamon
        version whose call was used ("6.6" or "6.8"); raises GLib.Error."""
        if self.version:
            self._call(self.version, x, y, w, h, path, timeout_ms)
            return self.version
        try:
            self._call("6.6", x, y, w, h, path, timeout_ms)
            self.version = "6.6"
        except GLib.Error as err:
            if not _is_missing(err):
                raise
            self._call("6.8", x, y, w, h, path, timeout_ms)
            self.version = "6.8"
        return self.version
