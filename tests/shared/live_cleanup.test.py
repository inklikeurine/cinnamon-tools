#!/usr/bin/python3
"""harness/run.py --live: a run that ends early, fails or is interrupted undoes
everything it set up, the way a normal run does. Run via:
    python3 ../cinnamon-tools/harness/run.py shared --tests --suite live_cleanup
(or directly: python3 tests/shared/live_cleanup.test.py). argv[1] = unused.

Each scenario runs a copy of run.py against a FAKE org.Cinnamon service on a
private session bus (dbus-run-session), with a throwaway HOME, a keyfile
gsettings backend in that HOME and a fake applet in a throwaway group folder.
It never reaches the real desktop's bus, files or settings. The fake answers
Eval/ReloadXlet/GetRunningXletUUIDs just enough for the live check to run; the
eval 'SPICES_WRITE' makes it write the applet's settings file, as a real applet's
setValue() would.

Skipped (exit 0) when dbus-run-session or the org.cinnamon schema is missing.
"""
import ast
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
TOOLS = HERE.parents[2]
UUID = "fakeapp@inklikeurine"
VERSION = "0.0.1"


# ---------------------------------------------------------------------------
# inside the private bus: the fake Cinnamon (--fake), and one scenario (--inside)
# ---------------------------------------------------------------------------
def fake_cinnamon(applet_path: str):
    from gi.repository import Gio, GLib
    xml = """<node>
    <interface name='org.Cinnamon'>
     <method name='Eval'><arg type='s' direction='in'/><arg type='b' direction='out'/><arg type='s' direction='out'/></method>
     <method name='ReloadXlet'><arg type='s' direction='in'/><arg type='s' direction='in'/></method>
     <method name='GetRunningXletUUIDs'><arg type='s' direction='in'/><arg type='as' direction='out'/></method>
    </interface>
    <interface name='org.freedesktop.DBus.Properties'>
     <method name='Get'><arg type='s' direction='in'/><arg type='s' direction='in'/><arg type='v' direction='out'/></method>
    </interface></node>"""

    def handler(conn, sender, opath, iface, method, params, inv):
        if method == "Get":
            inv.return_value(GLib.Variant("(v)", [GLib.Variant("s", "6.8.test")]))
        elif method == "Eval":
            script = params.unpack()[0]
            if "unloadExtension" in script:
                out = "true"
            elif "E.loadExtension(" in script:
                pidf = os.environ.get("FAKE_KILL_ON_LOAD")
                if pidf and not Path(pidf + ".done").exists():
                    # A signal lands at the first load request, which is then lost: the
                    # instance was unloaded and the files are already restored by now.
                    Path(pidf + ".done").write_text("x")
                    os.kill(int(Path(pidf).read_text()), signal.SIGTERM)
                else:
                    with open(os.environ["FAKE_LOADS"], "a") as fh:
                        fh.write("load\n")
                out = "true"
            elif "SPICES_WRITE" in script:
                d = Path.home() / ".config" / "cinnamon" / "spices" / UUID
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{UUID}.json").write_text('{"leak": 1}')
                out = "true"
            elif "getExtension(u)" in script:       # run.py's probe
                out = json.dumps({"found": True, "state": 1, "stateName": "Loaded", "error": "", "version": VERSION,
                                  "path": applet_path, "instances": 1, "instanceIds": [5]})
            else:
                out = "true"
            inv.return_value(GLib.Variant("(bs)", [True, out]))
        elif method == "ReloadXlet" and os.environ.get("FAKE_FAIL_RELOAD"):
            inv.return_dbus_error("org.Cinnamon.Error", "refused by the fake")
        elif method == "GetRunningXletUUIDs":
            inv.return_value(GLib.Variant("(as)", [[]]))
        else:
            inv.return_value(None)

    def acquired(conn, name):
        for node in Gio.DBusNodeInfo.new_for_xml(xml).interfaces:
            conn.register_object("/org/Cinnamon", node, handler, None, None)

    Gio.bus_own_name(Gio.BusType.SESSION, "org.Cinnamon", Gio.BusNameOwnerFlags.NONE, acquired, None, None)
    GLib.MainLoop().run()


def scenario(name: str, group: str):
    """Runs inside dbus-run-session; prints one JSON line of observations."""
    from gi.repository import Gio
    home = Path.home()
    cs = Gio.Settings.new("org.cinnamon")
    existing = f"panel1:right:0:{UUID}:7"
    cs.set_boolean("development-tools", True)
    cs.set_strv("panels-enabled", ["1:0:bottom"])
    cs.set_strv("enabled-applets", [existing] if name in ("existing-term", "existing-unload-term") else [])
    Gio.Settings.sync()
    spices = home / ".config" / "cinnamon" / "spices" / UUID
    applets = home / ".local" / "share" / "cinnamon" / "applets"
    elsewhere = Path(group) / "elsewhere"
    if name == "foreign-link":                       # the owner's own link to somewhere else
        elsewhere.mkdir()
        applets.mkdir(parents=True)
        (applets / UUID).symlink_to(elsewhere)
    if name in ("existing-term", "existing-unload-term"):
        spices.mkdir(parents=True)
        (spices / f"{UUID}.json").write_text('{"orig": 1}')
    applet_path = str(Path(group) / "fakeapp" / "files" / UUID)
    pidfile, loads = Path(group) / f"{name}.pid", Path(group) / f"{name}.loads"
    env = {**os.environ, "FAKE_FAIL_RELOAD": "1" if name == "reloadfail" else "", "FAKE_LOADS": str(loads),
           "FAKE_KILL_ON_LOAD": str(pidfile) if name == "existing-unload-term" else ""}
    fake = subprocess.Popen([sys.executable, str(HERE), "--fake", applet_path], env=env, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    cmd = [sys.executable, str(Path(group) / "cinnamon-tools" / "harness" / "run.py"), UUID, "--live", "--wait", "1",
           "--eval", "SPICES_WRITE"]
    if name in ("term", "reloadfail", "normal"):
        cmd.append("--uninstall")
    if name in ("existing-term", "existing-unload-term"):
        cmd.append("--use-existing")
    if name == "foreign-link":
        cmd += ["--no-install", "--uninstall"]
    if name in ("term", "term-keep-link", "existing-term"):
        cmd += ["--eval", "sleep 30"]
    outfile = Path(group) / f"{name}.out"
    with open(outfile, "w") as fh:
        run = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=group)
        pidfile.write_text(str(run.pid))
        if name in ("term", "term-keep-link", "existing-term"):
            deadline = time.time() + 30
            while time.time() < deadline and "eval ok   SPICES_WRITE" not in outfile.read_text():
                time.sleep(0.2)
            time.sleep(1.0)                          # now inside the sleep eval
            run.send_signal(signal.SIGTERM)
        code = run.wait(timeout=90)
    fake.terminate()
    # Read it in a fresh process: the keyfile backend doesn't see another process's write until a main loop runs.
    got = subprocess.run(["gsettings", "get", "org.cinnamon", "enabled-applets"], capture_output=True, text=True).stdout.strip()
    enabled = ast.literal_eval(got[len("@as "):] if got.startswith("@as ") else got)
    result = json.loads((Path(group) / "cinnamon-tools" / "out" / UUID / "result.json").read_text())
    print(json.dumps({
        "exit": code,
        "enabled": enabled,
        "symlink": (applets / UUID).is_symlink(),
        "linkTarget": str((applets / UUID).resolve()) if (applets / UUID).is_symlink() else None,
        "loads": loads.read_text().count("load") if loads.exists() else 0,
        "spicesDir": spices.is_dir(),
        "spicesFiles": {f.name: f.read_text() for f in spices.glob("*.json")} if spices.is_dir() else None,
        "live": result["live"],
        "output": outfile.read_text(),
    }))


if len(sys.argv) > 1 and sys.argv[1] == "--fake":
    fake_cinnamon(sys.argv[2])
    sys.exit(0)
if len(sys.argv) > 1 and sys.argv[1] == "--inside":
    scenario(sys.argv[2], sys.argv[3])
    sys.exit(0)

# ---------------------------------------------------------------------------
# outside: set up the throwaway group folder and check each scenario's outcome
# ---------------------------------------------------------------------------
from gi.repository import Gio  # noqa: E402

if not shutil.which("dbus-run-session") or Gio.SettingsSchemaSource.get_default().lookup("org.cinnamon", True) is None:
    print("  SKIP: needs dbus-run-session and the org.cinnamon schema")
    sys.exit(0)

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


tmp = tempfile.TemporaryDirectory(prefix="live-cleanup-test-")
group = Path(tmp.name) / "group"
for d in ("harness", "tools", "shared"):
    shutil.copytree(TOOLS / d, group / "cinnamon-tools" / d, ignore=shutil.ignore_patterns("__pycache__", "out"))
fa = group / "fakeapp" / "files" / UUID
fa.mkdir(parents=True)
(fa / "metadata.json").write_text(json.dumps({"uuid": UUID, "name": "Fake", "version": VERSION}))
(fa / "applet.js").write_text("// fake\n")


def run_scenario(name):
    home = Path(tmp.name) / f"home-{name}"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
           "XDG_CACHE_HOME": str(home / ".cache"), "GSETTINGS_BACKEND": "keyfile", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    p = subprocess.run(["dbus-run-session", "--", sys.executable, str(HERE), "--inside", name, str(group)],
                       env=env, capture_output=True, text=True, timeout=150)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print(p.stdout, p.stderr)
        raise


existing = f"panel1:right:0:{UUID}:7"

test("normal run: everything undone, and nothing is undone a second time")
o = run_scenario("normal")
eq(o["exit"], 0, "exit 0")
eq((o["enabled"], o["symlink"], o["spicesDir"]), ([], False, False), "panel entry, symlink and settings dir are gone")
ok("cleanupLate" not in o["live"], "no late cleanup after a normal run")

test("interrupted by SIGTERM (--uninstall): the instance, settings dir and symlink are gone, result.json says so")
o = run_scenario("term")
eq(o["exit"], 143, "exit 143")
eq((o["enabled"], o["symlink"], o["spicesDir"]), ([], False, False), "panel entry, symlink and settings dir are gone")
late = o["live"].get("cleanupLate", {"why": None, "did": []})
eq(late["why"], "interrupted", "cleanupLate.why")
ok(any("restored enabled-applets" in a for a in late["did"]), "cleanupLate lists the panel restore")
ok(any("removed symlink" in a for a in late["did"]), "cleanupLate lists the symlink removal")
eq(o["live"]["settingsRestored"], ["removed " + UUID + ".json", "removed the settings directory (did not exist before)"], "settingsRestored is set")
eq(o["live"].get("interrupted"), "SystemExit", "interrupted recorded")

test("interrupted without --uninstall: the symlink stays, as after a normal run; the rest is undone")
o = run_scenario("term-keep-link")
eq(o["exit"], 143, "exit 143")
eq((o["enabled"], o["symlink"], o["spicesDir"]), ([], True, False), "panel entry and settings dir gone, symlink kept")

test("a run that ends early (ReloadXlet refused): the instance it added is taken off the panel again")
o = run_scenario("reloadfail")
eq(o["exit"], 1, "exit 1")
eq((o["enabled"], o["symlink"]), ([], False), "panel entry and symlink are gone")
eq(o["live"].get("cleanupLate", {}).get("why"), "run ended early", "cleanupLate.why")

test("--use-existing, interrupted: the owner's instance and settings file end as they were")
o = run_scenario("existing-term")
eq(o["exit"], 143, "exit 143")
eq(o["enabled"], [existing], "the instance is still on the panel, unchanged")
eq(o["spicesFiles"], {UUID + ".json": '{"orig": 1}'}, "the settings file is back as it was")
late = o["live"].get("cleanupLate", {"did": []})
ok(any("loaded again" in a for a in late["did"]), "unloaded, restored, loaded again")

test("--no-install --uninstall with a link that points elsewhere: the run refuses it and leaves it alone")
o = run_scenario("foreign-link")
eq(o["exit"], 1, "the run fails")
ok("points at" in o["output"], "because the link is not the repo's")
eq((o["symlink"], o["linkTarget"]), (True, str(group / "elsewhere")), "the link is still there and unchanged")

test("--use-existing, a signal while its instance is unloaded and the files are back: the late cleanup loads it again, once")
o = run_scenario("existing-unload-term")
eq(o["exit"], 143, "exit 143")
eq(o["loads"], 1, "the instance was loaded again, once")
eq(o["enabled"], [existing], "still on the panel")
eq(o["spicesFiles"], {UUID + ".json": '{"orig": 1}'}, "the settings file is back as it was")
ok(any("loaded again" in a for a in o["live"].get("cleanupLate", {"did": []})["did"]), "cleanupLate says it loaded again")

print(f"    {failures} failure(s)" if failures else "    all ok")
tmp.cleanup()
sys.exit(1 if failures else 0)
