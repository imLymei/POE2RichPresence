# POE2 Rich Presence

Discord Rich Presence for Path of Exile 2 on Linux. Reads only the game's
`Client.txt` log — no memory reading, no API tokens.

## What it shows

- **Character** — name, level, base class and ascendancy, auto-detected from the
  log: the pinned `CHARACTER`, else whoever the current session named last
  (level-up / own death), else the most frequent character in the log.
- **State** — act / map / hideout / town, area level, death count, AFK flag.
- **Elapsed timer** — only while you are in a battle area (acts and maps);
  hideouts, towns and menus show no timer.
- **Icons** — class/ascendancy art from the poe2db.tw CDN, plus a small badge
  (this application's icon; Discord's application endpoint now requires auth,
  so set `SMALL_IMAGE` to a URL if the badge is missing).
- **Hibernate** — when the game process disappears the presence is cleared and
  the RPC socket closed (your profile stays clean), polling slows to 60 s;
  everything resumes when the process reappears.

## Run

Anywhere with [uv](https://docs.astral.sh/uv/) (Linux, Windows, macOS):

```sh
uv run poe2richpresence
```

On NixOS, `nix develop` from the flake also provides a python carrying the
tray's GUI bindings (PyGObject cannot live in a uv venv there).

Edit the `SETTINGS` block at the top of `src/poe2richpresence/__init__.py`
(`CLIENT_ID`, `CHARACTER`, `LOG_PATH`, image overrides).

## Config file

`~/.config/poe2richpresence/config.json`, re-read by the running presence on
every loop iteration, so external tools (the tray) can change settings live:

```json
{ "character": "Feinfort", "log_path": "/path/to/Client.txt" }
```

Deleting a key returns that setting to auto-detection.

## Tray UI

`--tray` adds a tray icon with: current status, **Track character** (Auto or
any character seen in the log), **Log file** (detected candidates,
Auto-detect, or Custom… via a dialog) and **Quit** (clears the presence on
exit).

- **Linux:** `nix develop` (flake) then `python -m poe2richpresence --tray` —
  the shell python carries pygobject3/pystray/pillow plus the GTK and
  Ayatana libraries the icon needs.
- **Windows/macOS:** `uv run --extra tray poe2richpresence --tray`
  (pystray + pillow, plus pyobjc on macOS).

On Linux the icon appears through a StatusNotifierItem host (your waybar
config enables a `tray` module; otherwise try `snixembed` + `trayer`).

## Log discovery

`LOG_PATH` (code setting) wins, then `log_path` from the config file, then
`steamapps/common/Path of Exile 2/logs/Client.txt` under the usual Steam roots
(`~/.local/share/Steam`, `~/.steam/steam`, Flatpak) plus every library declared
in `steamapps/libraryfolders.vdf`. If nothing is found the presence shows
"In menus" only and warns on startup.