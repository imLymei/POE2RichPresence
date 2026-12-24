"""Type stubs for PyGObject's ``gi`` package.

PyGObject needs system libraries (libgirepository, GLib) and cannot live in a
uv venv; the tray runs on the nix dev shell's python (see flake.nix). These
stubs exist only so type checkers resolve ``import gi``; they are never
imported at runtime.
"""


def require_version(namespace: str, version: str) -> None:
    """No-op stand-in for ``gi.require_version``."""
