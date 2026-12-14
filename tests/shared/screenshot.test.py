#!/usr/bin/python3
"""cinnamon-tools/tools/lib/screenshot.py: the live check's area screenshot on
Cinnamon 6.6 (org.Cinnamon.ScreenshotArea) and on 6.8, which moved it to
org.cinnamon.Screenshot with its arguments in another order. A fake bus
stands in for Cinnamon, so nothing reaches a running desktop. Run via:
    python3 ../cinnamon-tools/harness/run.py shared --tests --suite screenshot"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "tools"))
from gi.repository import Gio, GLib  # noqa: E402
from lib.screenshot import AreaScreenshot  # noqa: E402

failures = 0
passes = 0


def eq(a, b, msg):
    global failures, passes
    if a == b:
        passes += 1
    else:
        failures += 1
        print(f"    FAIL {msg}\n      expected {b!r}\n      actual   {a!r}")


def test(name):
    print("  " + name)


def dbus_error(code, text):
    return GLib.Error.new_literal(Gio.dbus_error_quark(), text, code)


class FakeBus:
    """Answers like Cinnamon 6.6 (`has_old`) and/or 6.8 (`has_new`), and
    records each call as (bus name, object, interface, method, signature,
    arguments)."""

    def __init__(self, has_old, has_new, other_error=None):
        self.has_old, self.has_new, self.other_error = has_old, has_new, other_error
        self.calls = []

    def call_sync(self, name, obj, iface, method, params, reply_type, flags, timeout, cancellable):
        self.calls.append((name, obj, iface, method, params.get_type_string(), params.unpack()))
        if self.other_error:
            raise self.other_error
        if name == "org.Cinnamon":
            if not self.has_old:
                raise dbus_error(Gio.DBusError.UNKNOWN_METHOD,
                                 "No such method “ScreenshotArea”")
            return None
        if not self.has_new:
            raise dbus_error(Gio.DBusError.SERVICE_UNKNOWN,
                             "The name org.cinnamon.Screenshot was not provided")
        return GLib.Variant("(bs)", (True, params.unpack()[5]))


test("Cinnamon 6.6: org.Cinnamon.ScreenshotArea, 6.6's argument order")
bus = FakeBus(has_old=True, has_new=False)
shot = AreaScreenshot(bus)
eq(shot.take(10, 20, 300, 40, "/tmp/applet.png"), "6.6", "the 6.6 call was used")
eq(bus.calls, [("org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ScreenshotArea", "(biiiibs)",
                (False, 10, 20, 300, 40, False, "/tmp/applet.png"))],
   "one call: no cursor, x, y, width, height, no flash, file")

test("Cinnamon 6.8: the old method is gone, so org.cinnamon.Screenshot, 6.8's argument order")
bus = FakeBus(has_old=False, has_new=True)
shot = AreaScreenshot(bus)
eq(shot.take(10, 20, 300, 40, "/tmp/applet.png"), "6.8", "the 6.8 call was used")
eq(bus.calls[-1], ("org.cinnamon.Screenshot", "/org/cinnamon/Screenshot", "org.cinnamon.Screenshot",
                   "ScreenshotArea", "(iiiibsb)", (10, 20, 300, 40, False, "/tmp/applet.png", False)),
   "x, y, width, height, no cursor, file, not to the clipboard")

test("6.8: the second screenshot goes straight to the call that worked")
shot.take(0, 0, 1920, 30, "/tmp/panel.png")
eq([c[0] for c in bus.calls], ["org.Cinnamon", "org.cinnamon.Screenshot", "org.cinnamon.Screenshot"],
   "org.Cinnamon is asked only once")

test("any other error is not taken for 6.8: it reaches the caller unchanged")
timeout = dbus_error(Gio.DBusError.NO_REPLY, "Timeout was reached")
bus = FakeBus(has_old=True, has_new=True, other_error=timeout)
shot = AreaScreenshot(bus)
try:
    shot.take(1, 2, 3, 4, "/tmp/x.png")
    eq("returned", "raised", "a timeout is raised")
except GLib.Error as err:
    eq(err.message, "Timeout was reached", "the timeout is raised as it came")
eq(len(bus.calls), 1, "and nothing else was tried")
eq(shot.version, None, "nor remembered")

test("neither call exists: 6.8's error is the one raised")
bus = FakeBus(has_old=False, has_new=False)
try:
    AreaScreenshot(bus).take(1, 2, 3, 4, "/tmp/x.png")
    eq("returned", "raised", "an error is raised")
except GLib.Error as err:
    eq("org.cinnamon.Screenshot" in err.message, True, f"it names the 6.8 service: {err.message}")

print(("PASSED" if not failures else "FAILED") + f": {passes} assertions ok, {failures} failed")
sys.exit(1 if failures else 0)
