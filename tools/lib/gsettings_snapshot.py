"""Snapshot and restore dconf (gsettings) schemas around a live check.

A live check can change settings outside the applet's own files: Wallshift's
evals rewrite org.cinnamon.desktop.background (the wallpaper, and on 6.8
picture-uri-list and background-mode) and, on 6.6, the slideshow switch in
org.cinnamon.desktop.background.slideshow, which would leave the owner's
desktop showing a test picture or with its slideshow turned off. run.py snapshots the schemas named in
DEFAULT_SCHEMAS, harness.json "gsettingsSnapshot" and --gsettings-snapshot
before the run and puts them back afterwards.

The key list is read from the installed schema at run time, never hard-coded:
6.6 and 6.8 have different keys (picture-uri-list and background-mode are
6.8's). What is saved is the *user value* as a GVariant, so types come back
exactly, and a key the user had never set (None) is reset to its default
instead of being written as an explicit value. A schema that isn't installed
is skipped; a key that has gone from the schema is reported, not fatal.
"""
from __future__ import annotations

from gi.repository import Gio

# Always snapshotted by a live check: nothing an applet should leave behind.
# The slideshow schema holds the global slideshow switch that 6.6 still uses
# (slideshow-enabled; on 6.8 the per-monitor state is in picture-uri-list, but
# the schema and its keys are still installed, so it is harmless there).
DEFAULT_SCHEMAS = ["org.cinnamon.desktop.background", "org.cinnamon.desktop.background.slideshow"]


def snapshot(schema_ids):
    """{schema_id: {key: user-value GVariant, or None when unset}} for every
    schema in schema_ids that is installed. Installed means found by the
    default schema source (honours GSETTINGS_SCHEMA_DIR)."""
    source = Gio.SettingsSchemaSource.get_default()
    snap = {}
    for sid in dict.fromkeys(schema_ids):          # de-duplicate, keep order
        schema = source.lookup(sid, True)
        if schema is None:
            continue
        settings = Gio.Settings.new_full(schema, None, None)
        snap[sid] = {k: settings.get_user_value(k) for k in schema.list_keys()}
    return snap


def _changed(a, b) -> bool:
    return (a is None) != (b is None) or (a is not None and not a.equal(b))


def _each_key(snap):
    """Yield (schema_id, settings or None, key, saved value) for the snapshot.
    settings is None when the schema is no longer installed."""
    source = Gio.SettingsSchemaSource.get_default()
    for sid, keys in snap.items():
        schema = source.lookup(sid, True)
        settings = Gio.Settings.new_full(schema, None, None) if schema else None
        for key, saved in keys.items():
            yield sid, schema, settings, key, saved


def differs(snap) -> bool:
    """True if any snapshotted key no longer holds the value it was saved with."""
    return any(settings is not None and schema.has_key(key) and _changed(settings.get_user_value(key), saved)
               for _sid, schema, settings, key, saved in _each_key(snap))


def restore(snap):
    """Put every changed key back (set_value, or reset when it was unset).
    Returns (restored, problems): 'schema key' for each key written, and one
    line per key that could not be (gone from the schema, not writable).

    Each schema is written in delay mode and applied once, so a watcher (the
    shell's background code) sees the whole schema change at once, never a
    half-restored one such as background-mode back before picture-uri-list."""
    restored, problems = [], []
    delayed = {}                                  # schema id -> its Gio.Settings in delay mode
    for sid, schema, settings, key, saved in _each_key(snap):
        if settings is None:
            continue
        if not schema.has_key(key):
            problems.append(f"{sid} {key}: not in the installed schema, left alone")
        elif _changed(settings.get_user_value(key), saved):
            if not settings.is_writable(key):
                problems.append(f"{sid} {key}: not writable")
                continue
            if sid not in delayed:
                settings.delay()
                delayed[sid] = settings
            if saved is None:
                settings.reset(key)
                restored.append(f"{sid} {key} (reset)")
            else:
                settings.set_value(key, saved)
                restored.append(f"{sid} {key}")
    for settings in delayed.values():
        settings.apply()
    if restored:
        Gio.Settings.sync()
    return restored, problems
