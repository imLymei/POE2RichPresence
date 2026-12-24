<div align="center">

# POE2 Rich Presence 🎮

Discord Rich Presence for Path of Exile 2. Character, class, ascendancy and
area, scraped from the game's `Client.txt` log — no memory reading, no API
tokens, no game hooks.

![Python](https://img.shields.io/badge/-Python-000?&logo=Python)
![Linux](https://img.shields.io/badge/-Linux-000?&logo=Linux)
![Discord](https://img.shields.io/badge/-Discord-000?&logo=Discord)
![Nix](https://img.shields.io/badge/-Nix-000?&logo=NixOS)

</div>

## Status: alpha

The character detection is a set of heuristics over the client log (level-up
lines in English, Portuguese and Spanish; deaths and AFK in English only), and
the tray speaks the StatusNotifierItem wire protocol by hand because the usual
library misbehaves on some setups. The log line formats, the menu ids and the
config file layout can all change in any commit. If you use it, pin a
revision.

## What it shows

- **Character** — name, level, base class and ascendancy, as `Name · Lv 42 ·
  Deadeye`. Auto-detected: the pinned name wins, else whoever the current
  session named last (level-up or own death), else whoever levels up most in
  the log. Party members' level-ups are logged too, so pin the character if
  you play in a party.
- **State** — act / map / hideout / town with the area level, a death count
  and an AFK flag.
- **Elapsed timer** — only while you are in a battle area (acts and maps);
  hideouts, towns and menus show no timer.
- **Icons** — class and ascendancy art from the poe2db.tw CDN, plus a small
  badge (this application's icon; Discord's application endpoint now requires
  auth, so set `SMALL_IMAGE` to a URL if the badge is missing).
- **Hibernate** — when the game process disappears the presence is cleared
  and the RPC socket closed, so your profile stays clean; polling slows to
  60 s and everything resumes when the process reappears.

## How it works

- It tails `Client.txt` from where it left off (the first pass reads the whole
  history, which is how class and level are known before the first level-up)
  and matches one line per event: area generation, scene names, level-ups,
  deaths, AFK. `***** LOG FILE OPENING *****` starts a new session.
- Every loop iteration asks `psutil` whether the game process is alive (it is
  a Windows exe under Proton, so it shows up as `PathOfExile*.exe` with the
  `Path of Exile 2` folder in its cmdline). Process absence — not a log line —
  is what flips the presence to hibernation, so a killed game clears too.
- The Discord side is a minimal IPC client written against the unix socket
  (Windows: named pipes), so there is no RPC dependency to install.
- The tray is a raw StatusNotifierItem plus `com.canonical.dbusmenu` server
  over Gio: own the item name, export the properties and a menu tree,
  register with the session watcher. Menu changes are announced with the
  spec-correct `ItemsPropertiesUpdated` / `LayoutUpdated` signals, so hosts
  update the menu in place and the icon never blinks.
- Settings live in a config file the running loop re-reads every iteration,
  which is how the tray can change the tracked character or the log path live.

## Usage

Headless presence, anywhere with [uv](https://docs.astral.sh/uv/) (Linux,
Windows, macOS):

```bash
uv run poe2richpresence
```

With the tray icon (Linux; the nix package or dev shell carries the GUI
bindings, since PyGObject cannot live in a uv venv):

```bash
nix run github:imLymei/POE2RichPresence -- --tray
# or from the checkout:
nix develop -c python -m poe2richpresence --tray
```

Windows and macOS get the headless loop only; there is no StatusNotifierItem
host there.

## Requirements

- the Discord desktop app running (the IPC socket or pipe has to exist)
- Path of Exile 2 with its log; Steam roots are auto-detected, including
  extra libraries from `libraryfolders.vdf`
- for the tray: a Linux session with a StatusNotifierItem host (waybar's
  `tray` module, KDE, GNOME with an appindicator extension, …) and a Python
  carrying `pygobject3` + `pillow`

## Configuration

The `SETTINGS` block at the top of `src/poe2richpresence/__init__.py` holds
the defaults:

| setting | meaning |
| --- | --- |
| `CLIENT_ID` | Discord application ID (numbers only) |
| `CHARACTER` | exact in-game name to track, `None` = auto-detect |
| `LOG_PATH` | path to `Client.txt`, `""` = auto-detect |
| `LARGE_IMAGE` | icon override: asset key or https URL |
| `SMALL_IMAGE` | badge override; `''` disables, `None` = app icon |
| `USE_POE2DB_ICONS` | auto class/ascendancy icons from poe2db.tw |

Everything else lives in `~/.config/poe2richpresence/config.json`, re-read by
the running presence on every loop iteration, so the tray (or your own editor)
can change it live. Deleting a key returns that setting to auto-detection:

```json
{
  "character": "Feinfort",
  "log_path": "/home/you/.local/share/Steam/steamapps/common/Path of Exile 2/logs/Client.txt",
  "characters": ["Feinfort", "AltBuild"]
}
```

`characters` is only a menu convenience: manual entries next to the ones
scraped from the log.

## Tray UI

`--tray` adds a tray icon with:

- the current presence line, greyed out
- **Track character** — `Auto (follow the log)`, every character seen in the
  log, manually added names, and `Add character...` (text dialog: GTK where
  PyGObject exists, tkinter otherwise)
- **Log file** — the detected candidates, `Auto-detect`, or `Custom...`
- **Quit** — clears the presence on the way out

The `✓` prefix marks the active choice; picking an entry updates the menu in
place and writes the config file.

## Nix

The flake exposes, for Linux and macOS on `x86_64` and `aarch64`:

- `packages.default`: the `poe2richpresence` CLI, wrapped with its Python and
  (on Linux) the GI typelibs the tray needs
- `nixosModules.default` and `homeManagerModules.default`: the autostart
  service below
- `devShells.default`: `uv` plus a Python carrying the tray's bindings

### Autostart

NixOS:

```nix
inputs.poe2richpresence.url = "github:imLymei/POE2RichPresence";
# imports: inputs.poe2richpresence.nixosModules.default

services.poe2richpresence.enable = true;
services.poe2richpresence.user = "you";  # linger: also start at boot, pre-login
```

home-manager (or plain NixOS with `systemd.user.services`):

```nix
imports = [ inputs.poe2richpresence.homeManagerModules.default ];

services.poe2richpresence.enable = true;
```

The module runs `poe2richpresence --tray` in your user systemd instance with
`Restart = on-failure`, and puts the CLI on your PATH for manual or headless
use (`services.poe2richpresence.tray = false` runs the headless loop as a
service instead).

## Development

`nix develop` in the checkout gives you `uv` and the tray Python; `ruff` and
the `[tool.ruff.lint]` rules in `pyproject.toml` cover the linting, and
`stubs/gi` keeps type checkers quiet about the PyGObject imports.
