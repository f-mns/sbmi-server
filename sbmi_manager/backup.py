"""Automatic database backups (settings on the Server page).

Settings (storage.settings): backup_interval_h (0 = off, default 24), backup_keep (default 14),
backup_dir (default <data dir>/backups), backup_last (unix time), backup_last_error.
A background thread checks once a minute; the copy uses SQLite's online backup API, so it is
consistent while the game server keeps writing.
"""
from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from . import paths, storage

DEFAULT_INTERVAL_H = 24
DEFAULT_KEEP = 14
INTERVALS = [(0, "Off"), (1, "Every hour"), (6, "Every 6 hours"), (12, "Every 12 hours"),
             (24, "Every day"), (72, "Every 3 days"), (168, "Every week")]
_NAME = re.compile(r"^sbmi-backup-(\d{8}-\d{6})\.sqlite3$")
_lock = threading.Lock()
_started = False


def settings() -> Dict[str, Any]:
    def _int(key, default):
        try:
            return int(storage.get_setting(key, str(default)))
        except (TypeError, ValueError):
            return default
    return {"interval_h": _int("backup_interval_h", DEFAULT_INTERVAL_H),
            "keep": max(1, _int("backup_keep", DEFAULT_KEEP)),
            "dir": storage.get_setting("backup_dir") or default_dir(),
            "last": _int("backup_last", 0),
            "last_error": storage.get_setting("backup_last_error") or ""}


def default_dir() -> str:
    return os.path.join(paths.DATA_DIR, "backups")


def save_settings(interval_h: int, keep: int, folder: str) -> None:
    folder = (folder or "").strip()
    if folder:
        os.makedirs(folder, exist_ok=True)          # raises if the path is not usable
        if not os.access(folder, os.W_OK):
            raise OSError("Folder is not writable")
    storage.set_setting("backup_interval_h", str(int(interval_h)))
    storage.set_setting("backup_keep", str(max(1, int(keep))))
    storage.set_setting("backup_dir", "" if not folder or os.path.normcase(os.path.abspath(folder)) ==
                        os.path.normcase(default_dir()) else folder)


def list_backups(folder: Optional[str] = None) -> List[Dict[str, Any]]:
    folder = folder or settings()["dir"]
    out = []
    try:
        for f in os.listdir(folder):
            if _NAME.match(f):
                p = os.path.join(folder, f)
                out.append({"name": f, "size": os.path.getsize(p), "mtime": int(os.path.getmtime(p))})
    except OSError:
        pass
    return sorted(out, key=lambda b: b["name"], reverse=True)


def run_backup(manual: bool = False) -> Dict[str, Any]:
    """Copy the database now. Returns {"ok", "name"|"error"}."""
    with _lock:
        cfg = settings()
        try:
            os.makedirs(cfg["dir"], exist_ok=True)
            name = "sbmi-backup-%s.sqlite3" % time.strftime("%Y%m%d-%H%M%S")
            dst_path = os.path.join(cfg["dir"], name)
            tmp = dst_path + ".part"
            src = sqlite3.connect(storage.DB_PATH)
            dst = sqlite3.connect(tmp)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
            os.replace(tmp, dst_path)
            for old in list_backups(cfg["dir"])[cfg["keep"]:]:
                try:
                    os.remove(os.path.join(cfg["dir"], old["name"]))
                except OSError:
                    pass
            storage.set_setting("backup_last", str(int(time.time())))
            storage.set_setting("backup_last_error", "")
            if manual:
                storage.add_notification("backup", "Backup created", name, "/server#backup")
            return {"ok": True, "name": name}
        except Exception as e:
            storage.set_setting("backup_last", str(int(time.time())))   # retry after the next interval
            storage.set_setting("backup_last_error", str(e))
            storage.add_notification("warn", "Backup failed", str(e)[:200], "/server#backup")
            return {"ok": False, "error": str(e)}


def due() -> bool:
    cfg = settings()
    return cfg["interval_h"] > 0 and time.time() - cfg["last"] >= cfg["interval_h"] * 3600


def _loop() -> None:
    time.sleep(30)
    while True:
        try:
            if due():
                run_backup()
        except Exception:
            pass
        time.sleep(60)


def start() -> None:
    """Start the scheduler once per process (web interface)."""
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, name="sbmi-backup", daemon=True).start()


def backup_path(name: str) -> Optional[str]:
    if not _NAME.match(name or ""):
        return None
    p = os.path.join(settings()["dir"], name)
    return p if os.path.exists(p) else None
