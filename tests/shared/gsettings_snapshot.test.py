#!/usr/bin/python3
"""cinnamon-tools/tools/lib/gsettings_snapshot.py: snapshot and restore of
gsettings schemas around a live check. Run via:
    python3 ../cinnamon-tools/harness/run.py shared --tests --suite gsettings_snapshot
(or directly: python3 tests/shared/gsettings_snapshot.test.py).
argv[1] = the staged dir (unused).

Never touches the real desktop's settings: a throwaway schema is compiled into
a temp directory (GSETTINGS_SCHEMA_DIR) and the in-memory backend is used
(GSETTINGS_BACKEND=memory), both set before Gio is imported."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory(prefix="gsettings-snapshot-test-")
os.environ["GSETTINGS_BACKEND"] = "memory"
os.environ["GSETTINGS_SCHEMA_DIR"] = TMP.name
(Path(TMP.name) / "org.example.snaptest.gschema.xml").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<schemalist>
  <enum id="org.example.snaptest.mode"><value nick="centered" value="0"/><value nick="mirror" value="1"/></enum>
  <schema id="org.example.snaptest" path="/org/example/snaptest/">
    <key name="picture-uri" type="s"><default>''</default></key>
    <key name="picture-uri-list" type="as"><default>[]</default></key>
    <key name="picture-opacity" type="i"><default>100</default></key>
    <key name="shading" type="d"><default>0.5</default></key>
    <key name="enabled" type="b"><default>false</default></key>
    <key name="pairs" type="a(ss)"><default>[]</default></key>
    <key name="mode" enum="org.example.snaptest.mode"><default>'centered'</default></key>
  </schema>
</schemalist>
""")
subprocess.run(["glib-compile-schemas", TMP.name], check=True)

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2] / "tools"))
from gi.repository import Gio, GLib  # noqa: E402
from lib import gsettings_snapshot as gs  # noqa: E402

SID = "org.example.snaptest"
S = Gio.Settings.new(SID)

failures = 0


def eq(a, b, msg):
    global failures
    if a != b:
        failures += 1
        print(f"    FAIL {msg}\n      expected {b!r}\n      actual   {a!r}")


def ok(cond, msg):
    eq(bool(cond), True, msg)


def test(name):
    print("  " + name)


def user(key):
    v = S.get_user_value(key)
    return None if v is None else v.unpack()


test("the key list comes from the installed schema")
snap = gs.snapshot([SID])
eq(sorted(snap[SID]), ["enabled", "mode", "pairs", "picture-opacity", "picture-uri", "picture-uri-list", "shading"],
   "every key of the schema, none hard-coded")
ok(all(v is None for v in snap[SID].values()), "an untouched schema has no user values")
eq(gs.snapshot(["org.example.not-installed", SID]).keys(), {SID}, "a schema that is not installed is skipped")
eq(gs.snapshot([SID, SID]).keys(), {SID}, "a repeated schema id is taken once")
ok("org.cinnamon.desktop.background" in gs.DEFAULT_SCHEMAS, "the wallpaper schema is always on")
ok("org.cinnamon.desktop.background.slideshow" in gs.DEFAULT_SCHEMAS, "the slideshow schema is always on")

test("nothing changed: nothing differs, nothing is written")
ok(not gs.differs(snap), "differs() is false")
eq(gs.restore(snap), ([], []), "restore() writes nothing")

test("set values come back with their exact types")
S.set_string("picture-uri", "file:///a.jpg")
S.set_value("picture-uri-list", GLib.Variant("as", ["file:///a.jpg", "file:///b.jpg"]))
S.set_int("picture-opacity", 80)
S.set_double("shading", 0.25)
S.set_boolean("enabled", True)
S.set_value("pairs", GLib.Variant("a(ss)", [("x", "y")]))
S.set_enum("mode", 1)
before = gs.snapshot([SID])
ok(not gs.differs(before), "a snapshot of the current state matches it")
S.set_string("picture-uri", "file:///TEST.jpg")
S.set_value("picture-uri-list", GLib.Variant("as", []))
S.set_int("picture-opacity", 5)
S.set_double("shading", 0.0)
S.set_boolean("enabled", False)
S.set_value("pairs", GLib.Variant("a(ss)", []))
S.set_enum("mode", 0)
ok(gs.differs(before), "differs() sees the changes")
restored, problems = gs.restore(before)
eq(problems, [], "no problems")
eq(sorted(restored), sorted(f"{SID} {k}" for k in before[SID]), "every changed key was written back")
eq(S.get_string("picture-uri"), "file:///a.jpg", "string")
eq(S.get_value("picture-uri-list").get_type_string(), "as", "list type kept")
eq(list(S.get_value("picture-uri-list").unpack()), ["file:///a.jpg", "file:///b.jpg"], "string list")
eq(S.get_int("picture-opacity"), 80, "int")
eq(S.get_double("shading"), 0.25, "double")
eq(S.get_boolean("enabled"), True, "bool")
eq(S.get_value("pairs").unpack(), [("x", "y")], "array of pairs")
eq(S.get_enum("mode"), 1, "enum")
ok(not gs.differs(before), "differs() is false again")

test("a key that was never set is reset to its default, not written as a value")
S.reset("picture-uri-list")
S.reset("shading")
unset = gs.snapshot([SID])
eq(unset[SID]["shading"], None, "snapshot records 'unset' as None")
S.set_double("shading", 0.9)
S.set_value("picture-uri-list", GLib.Variant("as", ["x"]))
restored, problems = gs.restore(unset)
eq(sorted(restored), [f"{SID} picture-uri-list (reset)", f"{SID} shading (reset)"], "the two changed keys were reset")
eq((user("shading"), user("picture-uri-list")), (None, None), "no user value is left behind")
eq(S.get_double("shading"), 0.5, "the schema default shows through")

test("a value equal to its default but explicitly set is kept as set")
S.set_double("shading", 0.5)
explicit = gs.snapshot([SID])
S.set_double("shading", 0.1)
gs.restore(explicit)
eq(user("shading"), 0.5, "restored as an explicit user value")

test("each schema is written in delay mode and applied once, so a watcher never sees half of it")
calls = []


class Recorder:
    """Stands in for a Gio.Settings and notes the write calls made on it."""
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if name in ("delay", "apply", "set_value", "reset"):
            def wrapped(*a):
                calls.append(name + (":" + a[0] if a and name in ("set_value", "reset") else ""))
                if name == "apply":
                    calls.append("unapplied:" + str(self._real.get_has_unapplied()))
                return attr(*a)
            return wrapped
        return attr


S.set_string("picture-uri", "file:///keep.jpg")
S.set_value("picture-uri-list", GLib.Variant("as", ["file:///keep.jpg"]))
S.reset("shading")
S.set_int("picture-opacity", 70)
want = gs.snapshot([SID])
S.set_string("picture-uri", "file:///moved.jpg")
S.set_value("picture-uri-list", GLib.Variant("as", []))
S.set_double("shading", 0.8)                      # a reset target
S.set_int("picture-opacity", 70)                  # unchanged: must not be written
real_new_full = Gio.Settings.new_full
Gio.Settings.new_full = staticmethod(lambda sch, b, p: Recorder(real_new_full(sch, b, p)))
try:
    restored, problems = gs.restore(want)
finally:
    Gio.Settings.new_full = real_new_full
eq(calls[0], "delay", "delay mode first")
eq(sorted(c for c in calls if c.startswith(("set_value", "reset"))),
   ["reset:shading", "set_value:picture-uri", "set_value:picture-uri-list"], "only the changed keys are written, reset under delay too")
eq(calls[-2:], ["apply", "unapplied:True"], "one apply, after every write, with the changes still pending until then")
eq(calls.count("apply"), 1, "applied once for the schema")
eq(problems, [], "no problems")
eq((S.get_string("picture-uri"), list(S.get_value("picture-uri-list").unpack()), user("shading"), S.get_int("picture-opacity")),
   ("file:///keep.jpg", ["file:///keep.jpg"], None, 70), "values are right after the apply")

test("a key that is no longer in the schema is reported, not fatal")
stale = {SID: {**gs.snapshot([SID])[SID], "picture-uri-list-from-another-version": GLib.Variant("as", ["z"])}}
S.set_string("picture-uri", "file:///changed.jpg")
restored, problems = gs.restore(stale)
eq(len(problems), 1, "one problem")
ok("picture-uri-list-from-another-version" in problems[0] and "not in the installed schema" in problems[0], "names the key")
eq(S.get_string("picture-uri"), "file:///keep.jpg", "the real keys are still put back")
ok(not gs.differs(stale), "differs() ignores the missing key")

test("a snapshot taken for a schema that has since gone is left alone")
gone = {"org.example.not-installed": {"k": GLib.Variant("s", "v")}}
eq(gs.restore(gone), ([], []), "nothing to do, nothing raised")
ok(not gs.differs(gone), "differs() is false")

print(f"    {failures} failure(s)" if failures else "    all ok")
TMP.cleanup()
sys.exit(1 if failures else 0)
