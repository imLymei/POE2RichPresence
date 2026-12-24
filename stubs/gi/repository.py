"""Type stubs for ``gi.repository``: every GI namespace (GLib, Gio, Gtk, ...)
resolves to ``Any`` at type-check time."""

from typing import Any


def __getattr__(name: str) -> Any:
    return Any
