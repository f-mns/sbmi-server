"""global_settings.json per device.

The game reads global_settings.json at launch, preferring the copy the CDN patcher downloaded
(persistent "Contents" folder) over the one in the app bundle (TFUtils.GetStreamingAssetsFile).
So the server can replace it: every device gets the original file of its game build, with the
server defaults and the device's own overrides (devices.settings_override, JSON) applied to
every platform section ("ios", "googleplay", "amazon").

A downloaded file stays on the device, so the server keeps sending the file to every device
(unchanged original when nothing is overridden) - otherwise removed overrides would stick.
Changes take effect on the second launch: one launch downloads, the next one reads it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Optional, Tuple

from . import paths

# key -> (type, label, help). Keys and defaults from SBSettings.LoadSettings (Android 4.37).
KNOWN: Dict[str, Tuple[str, str, str]] = {
    "offline_mode_visit_friends": ("bool", "Patchy's Bikini Bottom from the game files",
                                   "Loads Patchy's town from the game itself. Needed on Android 4.37, "
                                   "otherwise the visit fails with \"unable to load Patchy Town\"."),
    "disable_visit_friends": ("bool", "Hide Patchy's Bikini Bottom", "Removes the Patchy button."),
    "save_interval": ("int", "Autosave interval (seconds)", "How often the game saves and uploads. -1 = never."),
    "enable_auto_quests": ("bool", "Automatic quests", "Starts follow-up quests automatically."),
    "enable_random_quests": ("bool", "Random quests", "Unfinished feature of the game, may misbehave."),
    "community_event_banner_ping": ("float", "Community event banner refresh (seconds)", ""),
    "reboot_on_connection_change": ("bool", "Restart when the network changes",
                                    "The game reloads when Wi-Fi/mobile data changes."),
    "reboot_on_focus": ("bool", "Restart when reopened", "The game reloads every time it comes back from the background."),
    "network_retry_count": ("int", "Network retries", ""),
    "patching_file_limit": ("int", "Parallel CDN downloads", ""),
    "show_debug": ("bool", "Debug menu", "Shows the developers' debug buttons. For testing only."),
    "debugDisplayControllers": ("bool", "Debug display controllers", "For testing only."),
    "console_logging": ("bool", "Console logging", "Writes a detailed log (shows up in error reports)."),
    "log_settings": ("str", "Log level", "crash, warn, info or verbose."),
    "assert_valid_data": ("bool", "Strict data checks", "Stops on any data error. For testing only."),
    "assert_log_dump": ("bool", "Log dump on assert", ""),
    "shake_log_dump": ("bool", "Log dump on shake", "Shaking the device writes a log dump."),
    "track_statistics": ("bool", "Track statistics", "Sends play statistics to the server."),
    "statistics_tracking_interval": ("float", "Statistics interval (seconds)", ""),
    "use_full_recipe_list": ("bool", "Full recipe list", ""),
    "production_iap": ("bool", "Production in-app purchases", "Leave on."),
    "legacy_game_load": ("bool", "Legacy save loading", "Old loader of the game. For testing only."),
    "current_bundle_version": ("str", "Current store version",
                               "If higher than the installed game, the game asks to update (or forces it)."),
}

# what the game uses when a key is missing from the file (SBSettings.LoadSettings)
GAME_DEFAULTS = {"offline_mode_visit_friends": False, "disable_visit_friends": False, "reboot_on_focus": False,
                 "reboot_on_connection_change": False, "shake_log_dump": False, "assert_log_dump": True,
                 "production_iap": True, "legacy_game_load": False, "show_debug": False,
                 "console_logging": False, "assert_valid_data": False, "track_statistics": False,
                 "enable_random_quests": False, "enable_auto_quests": True, "network_retry_count": 2,
                 "patching_file_limit": 10, "statistics_tracking_interval": 60.0,
                 "debugDisplayControllers": False, "use_full_recipe_list": False}

# the server's own defaults per platform, applied before the device overrides
SERVER_DEFAULTS = {
    "android": {"offline_mode_visit_friends": True, "disable_visit_friends": False},
    "ios": {},
}

# platform -> (path, mtime, parsed): re-read when the file appears or changes (e.g. after an import)
_BASE: Dict[str, Tuple[Optional[str], float, Optional[dict]]] = {}

_COMMENT_RE = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.S)
_TRAILING_COMMA_RE = re.compile(r'("(?:\\.|[^"\\])*")|,(\s*[}\]])')


def platform_of(app_build: Optional[str]) -> str:
    b = (app_build or "").strip().lower()
    return "android" if b.startswith(("android", "googleplay", "google", "amazon")) else "ios"


def section_of(platform: str) -> str:
    return "googleplay" if platform == "android" else "ios"


def _parse(raw: bytes) -> Optional[dict]:
    """The game's JSON reader is lenient: accept a BOM, // and /* */ comments and trailing commas."""
    text = raw.decode("utf-8-sig", errors="replace")
    try:
        d = json.loads(text)
    except ValueError:
        text = _COMMENT_RE.sub(lambda m: m.group(1) or "", text)
        text = _TRAILING_COMMA_RE.sub(lambda m: m.group(1) or m.group(2), text)
        d = json.loads(text)
    return d if isinstance(d, dict) else None


def _base_path(platform: str) -> Optional[str]:
    if platform == "android":
        return paths.android_file("global_settings.json")
    return paths.game_file("global_settings.json")


def base_status(platform: str) -> str:
    """"ok", "missing" (not imported) or "invalid" (there, but not readable)."""
    if base(platform) is not None:
        return "ok"
    return "invalid" if _base_path(platform) else "missing"


def base(platform: str) -> Optional[dict]:
    """Original global_settings.json of the build (parsed, cached until the file changes)."""
    p = _base_path(platform)
    try:
        mtime = os.path.getmtime(p) if p else 0.0
    except OSError:
        p, mtime = None, 0.0
    cached = _BASE.get(platform)
    if not cached or cached[0] != p or cached[1] != mtime:
        data = None
        if p:
            try:
                with open(p, "rb") as fh:
                    data = _parse(fh.read())
            except Exception:
                data = None
        cached = _BASE[platform] = (p, mtime, data)
    return json.loads(json.dumps(cached[2])) if cached[2] else None


def overrides(dev: Optional[dict]) -> Dict[str, Any]:
    try:
        o = json.loads((dev or {}).get("settings_override") or "{}")
        return o if isinstance(o, dict) else {}
    except Exception:
        return {}


def effective(platform: str, dev: Optional[dict] = None) -> Optional[dict]:
    d = base(platform)
    if d is None:
        return None
    changes = dict(SERVER_DEFAULTS.get(platform, {}))
    changes.update(overrides(dev))
    for sect in d.values():
        if isinstance(sect, dict):
            sect.update(changes)
    return d


def defaults(platform: str) -> Dict[str, Any]:
    """Value of every known key without device overrides (game default < file < server default)."""
    orig = (base(platform) or {}).get(section_of(platform)) or {}
    out = {k: GAME_DEFAULTS.get(k) for k in KNOWN}
    out.update({k: v for k, v in orig.items() if k in KNOWN})
    out.update(SERVER_DEFAULTS.get(platform, {}))
    return out


def values(platform: str, dev: Optional[dict] = None) -> Dict[str, Any]:
    d = defaults(platform)
    ov = {k: v for k, v in overrides(dev).items() if k in KNOWN}
    eff = dict(d)
    eff.update(ov)
    return {"default": d, "effective": eff, "overrides": ov,
            "original": (base(platform) or {}).get(section_of(platform)) or {},
            "server": SERVER_DEFAULTS.get(platform, {})}


def clean_overrides(platform: str, posted: Dict[str, Any]) -> Dict[str, Any]:
    """Form values -> overrides: only known keys whose value differs from the default."""
    d = defaults(platform)
    out = {}
    for k, v in (posted or {}).items():
        if k not in KNOWN or v is None or v == "":
            continue
        val = coerce(k, v)
        if val != d.get(k):
            out[k] = val
    return out


def file_for(dev: Optional[dict], platform: Optional[str] = None) -> Optional[Tuple[str, bytes]]:
    """(md5, bytes) of the global_settings.json the device should get."""
    platform = platform or platform_of((dev or {}).get("app_build"))
    d = effective(platform, dev)
    if d is None:
        return None
    data = json.dumps(d, indent=1).encode("utf-8")
    return hashlib.md5(data).hexdigest(), data


def coerce(key: str, value: Any) -> Any:
    """Value from the web form -> JSON type the game expects (raises ValueError)."""
    kind = KNOWN.get(key, ("str",))[0]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    if kind == "int":
        return int(str(value).strip())
    if kind == "float":
        return float(str(value).strip())
    return str(value)
