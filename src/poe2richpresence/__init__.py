"""Discord Rich Presence for Path of Exile 2. Only reads the game's Client.txt log."""

import json
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.request
from pathlib import Path

import psutil

# ========== SETTINGS: edit these ==========
CLIENT_ID = "1585696293039382570"  # Discord application ID (numbers only)
# Exact in-game name to track, or None to auto-detect: the character with the
# most level-ups in the log wins. Party members' level-ups are logged too, so
# set this to pin one character exactly.
CHARACTER = None
LOG_PATH = ""  # path to Client.txt; empty = auto-detect under your Steam library
LARGE_IMAGE = None  # icon override: a Discord-portal asset key or an https URL
SMALL_IMAGE = None  # badge override: URL or asset key, '' disables; None = app icon
USE_POE2DB_ICONS = True  # auto class/ascendancy icons from the poe2db.tw CDN
# ==========================================

# Matching right after "[... Client N]" stops chat messages from faking events.
PREFIX = r"\[(?:INFO|DEBUG) Client \d+\] "
AREA = re.compile(PREFIX + r'Generating level (\d+) area "([^"]+)"')
SCENE = re.compile(r"\[SCENE\] Set Source \[(.*)\]\s*$")
ACT_NAME = re.compile(r"(Act|Ato|Acto) \d+")
# English, Portuguese and Spanish clients
LEVEL = re.compile(
    PREFIX
    + r": ([^\s:]+) \(([^)]+)\) (?:is now level|chegou no nível|es ahora nivel) (\d+)"
)
# Deaths and AFK: English client only
DEATH = re.compile(PREFIX + r": ([^\s:]+) has been slain")
AFK = re.compile(PREFIX + r": AFK mode is now (ON|OFF)")

# Base class -> (ascendancies, icon). Source: https://poe2db.tw/us/Ascendancy_class,
# game version 1.0.1. Marauder and Templar are not playable yet, hence no ascendancies.
ICON_CDN = "https://cdn.poe2db.tw/image/Art/2DArt/UIImages/Common/"
CLASSES = {
    "Ranger": (["Deadeye", "Pathfinder"], "IconDexFour.webp"),
    "Huntress": (["Amazon", "Spirit Walker", "Ritualist"], "IconDexFourb.webp"),
    "Shadow": (["Assassin", "Infiltrator"], "IconDexIntFour.webp"),
    "Monk": (
        ["Martial Artist", "Invoker", "Acolyte of Chayula"],
        "IconDexIntFourb.webp",
    ),
    "Witch": (
        ["Infernalist", "Blood Mage", "Lich", "Abyssal Lich"],
        "IconIntFour.webp",
    ),
    "Sorceress": (
        ["Stormweaver", "Chronomancer", "Disciple of Varashta"],
        "IconIntFourb.webp",
    ),
    "Warrior": (["Titan", "Warbringer", "Smith of Kitava"], "IconStrFourb.webp"),
    "Duelist": (["Master at Arms", "Knight"], "IconStrDexFour.webp"),
    "Mercenary": (
        ["Tactician", "Witchhunter", "Gemling Legionnaire"],
        "IconStrDexFourb.webp",
    ),
    "Druid": (["Oracle", "Shaman"], "IconStrIntFourb.webp"),
    "Marauder": ([], "IconUnknownCharacter.webp"),
    "Templar": ([], "IconUnknownCharacter.webp"),
}
ASCENDANCY_ICON = {
    "Deadeye": "IconDexFour_Ranger1.webp",
    "Pathfinder": "IconDexFour_Ranger3.webp",
    "Amazon": "IconDexFourb_Huntress1.webp",
    "Spirit Walker": "IconDexFourb_Huntress2.webp",
    "Ritualist": "IconDexFourb_Huntress3.webp",
    "Assassin": "IconDexIntFour_Shadow1.webp",
    "Infiltrator": "IconDexIntFour_Shadow2.webp",
    "Martial Artist": "IconDexIntFourb_Monk1.webp",
    "Invoker": "IconDexIntFourb_Monk2.webp",
    "Acolyte of Chayula": "IconDexIntFourb_Monk3.webp",
    "Infernalist": "IconIntFour_Witch1.webp",
    "Blood Mage": "IconIntFour_Witch2.webp",
    "Lich": "IconIntFour_Witch3.webp",
    "Abyssal Lich": "IconIntFour_Witch3b.webp",
    "Stormweaver": "IconIntFourb_Sorceress1.webp",
    "Chronomancer": "IconIntFourb_Sorceress2.webp",
    "Disciple of Varashta": "IconIntFourb_Sorceress3.webp",
    "Titan": "IconStrFourb_Warrior1.webp",
    "Warbringer": "IconStrFourb_Warrior2.webp",
    "Smith of Kitava": "IconStrFourb_Warrior3.webp",
    "Master at Arms": "IconStrDexFour_Duelist1.webp",
    "Knight": "IconStrDexFour_Duelist2.webp",
    "Tactician": "IconStrDexFourb_Mercenary1.webp",
    "Witchhunter": "IconStrDexFourb_Mercenary2.webp",
    "Gemling Legionnaire": "IconStrDexFourb_Mercenary3.webp",
    "Oracle": "IconStrIntFourb_Druid1.webp",
    "Shaman": "IconStrIntFourb_Druid2.webp",
}
ASCENDANCY_CLASS = {
    ascendancy: cls
    for cls, (ascendancies, _) in CLASSES.items()
    for ascendancy in ascendancies
}


class State:
    def __init__(self):
        # name -> [level-up count, base class, ascendancy, level], from level-up lines.
        # Every character in the log lands here; party members too.
        self.levelups = {}
        self.last_level_name = None  # who leveled up most recently (tie-breaker)
        self.session_leader = None  # who the current session named most recently
        self.deaths = 0
        self.offline = False  # set by presence_loop() while the game process is gone
        self.new_session()

    def new_session(self):
        self.area_id = None
        self.area_name = None
        self.area_level = None
        self.afk = False
        self.deaths = 0
        self.session_leader = None
        self.timer_since = None  # elapsed timer runs only in battle areas

    def feed(self, line):
        if "***** LOG FILE OPENING *****" in line or "Closing game gracefully" in line:
            self.new_session()
        elif match := AREA.search(line):
            self.area_level, self.area_id = int(match[1]), match[2]
            self.area_name = pretty(self.area_id)
            area_id = self.area_id
            combat = area_id.startswith("Map") or (
                re.match(r"G\d+_", area_id) and not area_id.endswith("_town")
            )
            self.timer_since = int(time.time()) if combat else None
        elif match := SCENE.search(line):
            name = match[1]
            if name not in ("", "(null)", "(unknown)") and not ACT_NAME.fullmatch(name):
                self.area_name = name
        elif match := LEVEL.search(line):
            entry = self.levelups.setdefault(match[1], [0, None, None, None])
            entry[0] += 1
            # The line shows the base class, then the ascendancy once chosen.
            base_class = ASCENDANCY_CLASS.get(match[2])
            if base_class:
                entry[1], entry[2], entry[3] = base_class, match[2], int(match[3])
            else:
                entry[1], entry[2], entry[3] = match[2], None, int(match[3])
            self.last_level_name = match[1]
            self.session_leader = match[1]
        elif match := DEATH.search(line):
            leader = self._leader()
            if (
                leader is None or match[1].lower() == leader.lower()
            ):  # ignore party members
                self.deaths += 1
                self.session_leader = match[1]
                self.levelups.setdefault(match[1], [0, None, None, None])
        elif match := AFK.search(line):
            self.afk = match[1] == "ON"

    def _leader(self):
        """The tracked character: the pinned one, else whoever the current
        session named last, else the whole-log level-up frequency leader."""
        if CHARACTER:
            return CHARACTER
        if self.session_leader:
            return self.session_leader
        if not self.levelups:
            return None
        return max(
            self.levelups,
            key=lambda name: (self.levelups[name][0], name == self.last_level_name),
        )

    def tracked(self):
        """(name, base class, ascendancy, level) of the tracked character."""
        name = self._leader()
        entry = self.levelups.get(name) if name else None
        if entry:
            return name, entry[1], entry[2], entry[3]
        return name, None, None, None

    def presence(self):
        name, character_class, ascendancy, level = self.tracked()
        class_names = [part for part in (character_class, ascendancy) if part]
        details = name or "Adventurer"
        if level:
            details += f" · Lv {level}"
        if class_names:
            details += " · " + " ".join(class_names)

        if self.offline or not self.area_id:
            where = "In menus"
        else:
            area_id = self.area_id
            area_display = self.area_name or pretty(area_id)
            if area_id.startswith("Hideout"):
                where = "Hideout · " + re.sub(
                    r" Hideout$", "", area_display, flags=re.I
                )
            elif area_id.endswith("_town"):
                where = "Town · " + area_display
            elif area_id.startswith("Map"):
                where = f"Mapping · {area_display} (Lv {self.area_level})"
            elif match := re.match(r"G(\d+)_", area_id):
                where = f"Act {match[1]} · {area_display} (Lv {self.area_level})"
            else:
                where = f"{area_display} (Lv {self.area_level})"
        if not self.offline:
            if self.deaths:
                where += f" · {self.deaths} deaths"
            if self.afk:
                where = "AFK · " + where

        info = {"details": details[:128], "state": where[:128]}
        if self.timer_since and not self.offline:
            info["start"] = self.timer_since  # battle areas only, game open
        image = icon_for(character_class, ascendancy)
        if image:
            info["large_image"] = image
            info["large_text"] = (" ".join(class_names) or "Path of Exile 2")[:128]
            badge = SMALL_IMAGE if SMALL_IMAGE is not None else APP_ICON
            if badge:
                info["small_image"] = badge
                info["small_text"] = "Path of Exile 2"
        return info


def pretty(area_id):
    """HideoutRemidusMonastery_ -> Remidus Monastery, until the game logs the real name."""
    name = re.sub(r"^(Map|Hideout)_?", "", area_id).replace("_", " ")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).strip()


def icon_for(character_class, ascendancy):
    if LARGE_IMAGE:
        return LARGE_IMAGE
    if not USE_POE2DB_ICONS:
        return None
    if ascendancy and ascendancy in ASCENDANCY_ICON:
        return ICON_CDN + ASCENDANCY_ICON[ascendancy]
    if character_class in CLASSES:
        return ICON_CDN + CLASSES[character_class][1]
    return None


APP_ICON = None  # this application's icon URL, fetched once at startup; None = no badge


def app_icon_url():
    """This application's own icon via Discord's API; None on any failure (no badge)."""
    try:
        request = urllib.request.Request(
            f"https://discord.com/api/v10/applications/{CLIENT_ID}",
            headers={"User-Agent": "poe2richpresence"},
        )
        with urllib.request.urlopen(request, timeout=10) as reply:
            icon = json.loads(reply.read()).get("icon")
        if icon:
            return f"https://cdn.discordapp.com/app-icons/{CLIENT_ID}/{icon}.png"
    except Exception:
        pass
    return None


STEAM_ROOTS = (
    "~/.local/share/Steam",
    "~/.steam/steam",
    "~/.steam/root",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
    "~/.var/app/com.valvesoftware.Steam/data/Steam",
)

CONFIG_PATH = (
    Path.home() / ".config/poe2richpresence/config.json"
)  # written by the tray UI


def load_config():
    """User overrides written by the tray UI; missing or broken file = none."""
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {}


def steam_roots():
    """Steam installation directories: the common ones plus every library
    declared in libraryfolders.vdf."""
    if sys.platform == "win32":
        roots = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Steam",
            Path(r"C:\Steam"),
            Path(r"C:\SteamLibrary"),
        ]
    else:
        roots = [Path(root).expanduser() for root in STEAM_ROOTS]
    for root in list(roots):
        vdf = root / "steamapps/libraryfolders.vdf"
        if not vdf.is_file():
            continue
        for match in re.finditer(
            r'"path"\s+"((?:[^"\\]|\\.)*)"', vdf.read_text(errors="replace")
        ):
            roots.append(Path(match[1].replace("\\\\", "/").replace("\\", "/")))
    return roots


def find_log():
    # Client.txt holds every session, LatestClient.txt only the current one:
    # the history lets us recover class and level before the first level-up.
    if LOG_PATH:
        return Path(LOG_PATH).expanduser()
    configured = load_config().get("log_path")
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return candidate
    for root in steam_roots():
        candidate = root / "steamapps/common/Path of Exile 2/logs/Client.txt"
        if candidate.is_file():
            return candidate
    return (
        Path.home()
        / ".local/share/Steam/steamapps/common/Path of Exile 2/logs/Client.txt"
    )


class _WinPipe:
    """Windows named pipe behind the socket API the IPC client uses."""

    def __init__(self, name):
        self.file = open(name, "r+b", buffering=0)

    def settimeout(self, seconds):
        pass  # named pipes block; the handshake is quick

    def sendall(self, data):
        self.file.write(data)

    def recv(self, size):
        data = self.file.read(size)
        if not data:
            raise ConnectionError("Discord closed the pipe")
        return data

    def close(self):
        self.file.close()


class Discord:
    """Minimal Discord IPC client (unix sockets, Windows named pipes)."""

    def __init__(self):
        def connect(path):
            if sys.platform == "win32":
                return _WinPipe(path)
            sock = socket.socket(socket.AF_UNIX)
            try:
                sock.settimeout(10)
                sock.connect(str(path))
            except OSError:
                sock.close()
                raise
            return sock

        if sys.platform == "win32":
            found = [rf"\\.\pipe\discord-ipc-{index}" for index in range(10)]
            missing = "no discord-ipc pipe. Is the Discord app open?"
        else:
            runtime_dir = Path(
                os.environ.get("XDG_RUNTIME_DIR")
                or (f"/run/user/{os.getuid()}" if hasattr(os, "getuid") else "/tmp")
            )
            patterns = [
                "discord-ipc-*",
                "app/*/discord-ipc-*",
                "snap.*/discord-ipc-*",
                ".flatpak/*/xdg-run/discord-ipc-*",
            ]
            found = [
                path
                for pattern in patterns
                for path in sorted(runtime_dir.glob(pattern))
            ]
            found += sorted(Path("/tmp").glob("discord-ipc-*"))
            missing = f"no discord-ipc socket in {runtime_dir} or /tmp. Is the Discord app open?"
        errors = []
        for path in found:
            try:
                self.sock = connect(path)
                reply = self.request(0, {"v": 1, "client_id": CLIENT_ID})
                if reply.get("evt") != "READY":
                    raise ConnectionError(f"Discord refused: {reply}")
                print("Connected to Discord at", path)
                return
            except OSError as error:
                errors.append(f"{path}: {error}")
        raise ConnectionError("; ".join(errors) if errors else missing)

    def request(self, opcode, payload):
        body = json.dumps(payload).encode()
        self.sock.sendall(struct.pack("<II", opcode, len(body)) + body)
        while True:
            opcode, size = struct.unpack("<II", self.read(8))
            data = json.loads(self.read(size))
            if opcode != 3:  # 3 = ping
                return data
            body = json.dumps(data).encode()
            self.sock.sendall(struct.pack("<II", 4, len(body)))

    def read(self, size):
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("Discord closed the connection")
            data += chunk
        return data

    def clear(self):
        """Hide the presence: a null activity, then close the socket."""
        try:
            self.request(
                1,
                {
                    "cmd": "SET_ACTIVITY",
                    "nonce": str(time.time()),
                    "args": {"pid": os.getpid(), "activity": None},
                },
            )
        finally:
            self.sock.close()

    def update(self, info):
        activity = {"details": info["details"], "state": info["state"]}
        if info.get("start"):
            activity["timestamps"] = {"start": info["start"]}
        if info.get("large_image"):
            activity["assets"] = {
                "large_image": info["large_image"],
                "large_text": info.get("large_text", ""),
            }
            if info.get("small_image"):
                activity["assets"]["small_image"] = info["small_image"]
                activity["assets"]["small_text"] = info.get("small_text", "")
        reply = self.request(
            1,
            {
                "cmd": "SET_ACTIVITY",
                "nonce": str(time.time()),
                "args": {"pid": os.getpid(), "activity": activity},
            },
        )
        if reply.get("evt") == "ERROR":
            raise ConnectionError(f"Discord rejected the status: {reply['data']}")


GAME_PROC = re.compile(r"pathofexile|path of exile 2", re.IGNORECASE)

STATE = None  # the running loop's State, readable by the tray menu


def game_running():
    """True while the game's process is alive. Under Proton it shows up as
    PathOfExile*.exe with the 'Path of Exile 2' folder in its cmdline."""
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            if GAME_PROC.search(process.info["name"] or "") or GAME_PROC.search(
                " ".join(process.info["cmdline"] or [])
            ):
                return True
        except psutil.NoSuchProcess, psutil.AccessDenied:
            continue
    return False


def save_config(**updates):
    """Merge user overrides into the config file; None deletes a key."""
    existing = load_config()
    for key, value in updates.items():
        if value is None:
            existing.pop(key, None)
        else:
            existing[key] = value
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(existing, indent=2) + "\n")


def bootstrap():
    """Shared startup for the headless loop and the tray. Returns the log path."""
    if not CLIENT_ID.isdigit():
        raise SystemExit("Set CLIENT_ID to the Application ID (numbers only).")
    path = find_log()
    if not path.is_file():
        print("WARNING: log not found, showing 'In menus' only. Fix LOG_PATH:", path)

    global APP_ICON
    if SMALL_IMAGE is None:
        APP_ICON = app_icon_url()
        if APP_ICON is None:
            print(
                "Badge disabled: application icon endpoint unreachable or "
                "unauthenticated. Set SMALL_IMAGE to override.",
                flush=True,
            )
    return path


def presence_loop(path):
    global CHARACTER, STATE
    state = STATE = State()
    position, client, shown = 0, None, None
    print("Running. Press Ctrl+C to stop.", flush=True)
    while True:
        # Read only what is new (the first pass reads the whole history)
        if path.is_file():
            if path.stat().st_size < position:
                position = 0  # the game rotated or truncated the log
            with path.open("rb") as handle:
                handle.seek(position)
                for raw in handle:
                    if not raw.endswith(b"\n"):
                        break  # half-written line, retry later
                    position += len(raw)
                    state.feed(raw.decode("utf-8", errors="replace").rstrip())

        settings = load_config()  # tray UI edits this file live
        if (
            isinstance(settings.get("character"), str)
            and settings["character"] != CHARACTER
        ):
            CHARACTER = settings["character"]
        if not LOG_PATH and settings.get("log_path"):
            wanted = Path(settings["log_path"]).expanduser()
            if wanted != path:
                path = wanted if wanted.is_file() else find_log()
                state, position = State(), 0  # rebuild from the new log

        offline = not game_running()
        if state.offline != offline:
            state.offline = offline
            shown = None  # re-announce on the transition
            if offline:
                # Hibernate: hide from the profile and poll slowly until the game returns.
                state.timer_since = None
                if client:
                    try:
                        client.clear()
                    except OSError:
                        pass
                    client = None
                print("Game closed - hibernating, RPC disconnected.", flush=True)

        if offline:
            time.sleep(60)  # hibernation poll; the game usually starts sooner
            continue

        try:
            client = client or Discord()
            info = state.presence()
            client.update(info)  # resent each time, survives restarts
            if info != shown:
                shown = info
                print("Showing:", info["details"], "|", info["state"], flush=True)
        except OSError as error:
            print("Discord problem, retrying:", error, flush=True)
            client, shown = None, None
        time.sleep(15)


def _gtk_ask(current, title):
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    dialog = Gtk.Dialog(title=title)
    dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
    dialog.add_button("Use", Gtk.ResponseType.OK)
    entry = Gtk.Entry()
    entry.set_text(current)
    dialog.get_content_area().add(entry)
    dialog.show_all()
    response = dialog.run()
    text = entry.get_text().strip() if response == Gtk.ResponseType.OK else ""
    dialog.destroy()
    return text or None


def _tk_ask(current, title):
    import tkinter as tk
    from tkinter import simpledialog

    root = tk.Tk()
    root.withdraw()
    text = simpledialog.askstring(title, title + ":", initialvalue=current)
    root.destroy()
    return (text or "").strip() or None


def ask_entry(current, title):
    """Text-entry dialog: GTK where PyGObject exists, tkinter in plain pythons;
    None if neither is available."""
    for dialog in (_gtk_ask, _tk_ask):
        try:
            return dialog(current, title)
        except Exception:
            continue
    print("No dialog toolkit; set log_path in", CONFIG_PATH, flush=True)
    return None


def run_tray(path):
    """System tray UI: a raw StatusNotifierItem D-Bus item and dbusmenu tree.
    Needs gi/PIL; the headless loop works without them."""
    from .snitray import SnTray

    try:
        from PIL import Image, ImageDraw
    except ImportError as error:
        raise SystemExit(
            "tray mode needs system packages (python3, pygobject3, pillow, gtk3): "
            + str(error)
        )

    threading.Thread(target=presence_loop, args=(path,), daemon=True).start()

    image = None
    bundled = Path(__file__).with_name("poe2.png")
    if bundled.is_file():
        try:
            image = Image.open(bundled).convert("RGBA")
            image.thumbnail((64, 64))
        except Exception:
            image = None
    if image is None:
        image = Image.new("RGBA", (64, 64), (24, 20, 16, 255))
        ImageDraw.Draw(image).ellipse(
            (10, 10, 54, 54), outline=(201, 141, 63, 255), width=6
        )

    # SNI wants ARGB32 in memory; tobytes() gives RGBA, so rotate channels.
    pixels = image.tobytes()
    raw = bytearray(len(pixels))
    raw[0::4] = pixels[3::4]  # A
    raw[1::4] = pixels[0::4]  # R
    raw[2::4] = pixels[1::4]  # G
    raw[3::4] = pixels[2::4]  # B
    pixmap = (image.width, image.height, bytes(raw))

    tray = None

    def set_character(name):
        global CHARACTER
        CHARACTER = name
        save_config(character=name)
        if tray:
            tray.refresh()

    def set_log_path(value):
        save_config(log_path=value)
        if tray:
            tray.refresh()

    def add_character():
        name = ask_entry("", "Add character")
        if not name:
            return
        manual = [
            name
            for name in (load_config().get("characters") or [])
            if isinstance(name, str)
        ]
        if name not in manual:
            manual.append(name)
            save_config(characters=manual)
        if tray:
            tray.refresh()

    def ask_path_and_save():
        set_log_path(ask_entry(str(path), "Custom Client.txt path"))

    def quit_tray():
        try:
            Discord().clear()  # hide from the profile on exit
        except OSError:
            pass
        if tray:
            tray.stop()

    def build_model():
        info = STATE.presence() if STATE else {"details": "starting...", "state": ""}
        manual = [
            name
            for name in (load_config().get("characters") or [])
            if isinstance(name, str)
        ]
        scraped = sorted(STATE.levelups) if STATE else []
        names = list(dict.fromkeys([*manual, *scraped]))
        characters = [
            {
                "id": 11,
                "label": (
                    "✓ Auto (follow the log)"
                    if CHARACTER is None
                    else "Auto (follow the log)"
                ),
                "toggle": "radio",
                "checked": CHARACTER is None,
                "action": lambda: set_character(None),
            }
        ]
        characters += [
            {
                "id": 100 + index,
                "label": "✓ " + name if name == CHARACTER else name,
                "toggle": "radio",
                "checked": name == CHARACTER,
                "action": lambda name=name: set_character(name),
            }
            for index, name in enumerate(names[:20])
        ]
        characters.append(
            {"id": 99, "label": "Add character...", "action": add_character}
        )
        candidates = dict.fromkeys(
            [
                path,
                *(
                    root / "steamapps/common/Path of Exile 2/logs/Client.txt"
                    for root in steam_roots()
                ),
            ]
        )
        files = [candidate for candidate in candidates if candidate.is_file()]
        auto_log = load_config().get("log_path") is None
        logs = [
            {
                "id": 21,
                "label": "✓ Auto-detect" if auto_log else "Auto-detect",
                "toggle": "radio",
                "checked": auto_log,
                "action": lambda: set_log_path(None),
            }
        ]
        logs += [
            {
                "id": 22 + index,
                "label": "✓ " + str(candidate) if candidate == path else str(candidate),
                "toggle": "radio",
                "checked": candidate == path,
                "action": lambda candidate=candidate: set_log_path(str(candidate)),
            }
            for index, candidate in enumerate(files)
        ]
        logs.append({"id": 29, "label": "Custom...", "action": ask_path_and_save})
        return [
            {
                "id": 1,
                "label": f"{info['details']} | {info['state']}",
                "enabled": False,
            },
            {"id": 10, "label": "Track character", "children": characters},
            {"id": 20, "label": "Log file", "children": logs},
            {"id": 30, "label": "Quit", "action": quit_tray},
        ]

    tray = SnTray("Path of Exile 2 presence", pixmap, build_model)
    tray.run()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    path = bootstrap()
    if "--tray" in argv:
        run_tray(path)
    else:
        presence_loop(path)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
