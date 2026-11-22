"""Where things live — the same code runs from the repo (dev) and as the installed app.

  APP_DIR   read-only program files: repo root (dev) or the PyInstaller bundle dir (frozen)
  DATA_DIR  writable user data: repo/server (dev), %LOCALAPPDATA%\\SBMI Server (Windows app)
            or ~/.local/share/sbmi-server (Linux build)
            override with the environment variable SBMI_DATA_DIR
  game data original game tables the server patches/serves: imported by the user into
            DATA_DIR/gamedata(_android) (see gameimport.py); in dev also server/cdn + extracted IPA
"""
from __future__ import annotations

import os
import sys
from typing import Optional

FROZEN = bool(getattr(sys, "frozen", False))
WINDOWS = os.name == "nt"
APP_NAME = "SBMI Server"

if FROZEN:
    APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _default_data_dir() -> str:
    if FROZEN and WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, APP_NAME)
    if FROZEN:                                   # Linux: $XDG_DATA_HOME/sbmi-server
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        return os.path.join(base, "sbmi-server")
    return os.path.join(APP_DIR, "server")


DATA_DIR = os.environ.get("SBMI_DATA_DIR") or _default_data_dir()
os.makedirs(DATA_DIR, exist_ok=True)

SERVER_RES = os.path.join(APP_DIR, "server")          # addon.py, certificates, global_settings.json
ADDON = os.path.join(SERVER_RES, "addon.py")
IMAGE_DIR = os.path.join(DATA_DIR, "images")
DB_PATH = os.path.join(DATA_DIR, "sbmi.sqlite3")
SERVER_LOG = os.path.join(DATA_DIR, "server.log")

_IPA_RAW = os.path.join(APP_DIR, "ipa_extracted", "Payload", "spongebobenterprise.app", "Data", "Raw")
_GAME_DIRS = [os.path.join(DATA_DIR, "gamedata"),           # imported from the user's .ipa (gameimport.py)
              os.path.join(APP_DIR, "gamedata"),            # frozen bundle (private builds only)
              os.path.join(APP_DIR, "server", "cdn")]       # dev copy


def game_file(*parts: str) -> Optional[str]:
    """Original game file, e.g. game_file("Spreadsheets", "export", "Events.csv").
    Looks in the flat copies (<dir>/<first>/<last>) first, then the extracted IPA."""
    cands = []
    for d in _GAME_DIRS:
        cands.append(os.path.join(d, parts[0], parts[-1]))
        cands.append(os.path.join(d, *parts))
    cands.append(os.path.join(_IPA_RAW, *parts))
    for p in cands:
        if os.path.exists(p):
            return p
    return None


def game_root_file(name: str) -> Optional[str]:
    """Flat files at the top of the game data dir (e.g. MicroEvents.orig.csv)."""
    for d in _GAME_DIRS:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


# Original data of the Android build 4.37.00 (OBB main.21198), which asks for
# manifest_version33.json. The iOS 5.01 tables crash it (e.g. party_horn.png not in its atlas).
ANDROID_MANIFEST = 33
_ANDROID_DIRS = [os.path.join(DATA_DIR, "gamedata_android"),              # imported from the user's .obb
                 os.path.join(APP_DIR, "gamedata_android"),               # frozen bundle (private builds only)
                 os.path.join(APP_DIR, "obb_extracted", "assets")]        # dev


def android_file(rel: str) -> Optional[str]:
    for d in _ANDROID_DIRS:
        p = os.path.join(d, *rel.split("/"))
        if os.path.exists(p):
            return p
    return None
