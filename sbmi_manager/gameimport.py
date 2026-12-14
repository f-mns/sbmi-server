"""Import the game tables the server needs from the user's own copy of the game.

The program ships without any game files. The user points it at
  * the iOS app (.ipa, or the extracted .app / Payload folder) -> DATA_DIR/gamedata
  * the Android data file (main.*.obb, or its extracted folder) -> DATA_DIR/gamedata_android
and only the few text tables listed below are copied out of it.
"""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from . import paths

_SHEETS = ("Costumes", "EventItems", "Events", "ItemIdentities", "Resources", "Sound", "Tasks", "MicroEvents")
# relative to the game's data root (iOS: <app>/Data/Raw, Android: assets)
IOS_FILES = (["Spreadsheets/export/%s.csv" % n for n in _SHEETS + ("IAPIdentities",)]
             + ["Quests/q_%d.json" % i for i in range(4)] + ["Sound/Music.json", "global_settings.json"])
ANDROID_FILES = (["Spreadsheets/export/%s.csv" % n for n in _SHEETS]
                 + ["Quests/q_%d.json" % i for i in range(4)]
                 + ["Sound/Music.json", "PatchyTown/game.json", "global_settings.json"])
# a file that must be there for the copy to count as "found"
_KEY = "Spreadsheets/export/Events.csv"

# lower-case name -> canonical name: archives made on other systems can differ in letter case
_IOS_LOWER = {f.lower(): f for f in IOS_FILES}
_ANDROID_LOWER = {f.lower(): f for f in ANDROID_FILES}

_IOS_RE = re.compile(r"^(?:.*/)?[^/]+\.app/Data/Raw/(.+)$", re.I)
_ANDROID_RE = re.compile(r"^(?:.*/)?assets/(.+)$", re.I)


def status() -> Dict[str, Any]:
    def one(target: str, files: List[str]) -> Dict[str, Any]:
        have = [f for f in files if _find(target, f)]
        return {"ok": bool(_find(target, _KEY)), "count": len(have), "total": len(files)}
    return {"ios": one("ios", IOS_FILES), "android": one("android", ANDROID_FILES)}


def _find(target: str, rel: str) -> Optional[str]:
    if target == "ios":
        parts = rel.split("/")
        return paths.game_file(*parts)
    return paths.android_file(rel)


def _match(name: str) -> Optional[Tuple[str, str]]:
    """('ios'|'android', rel) for an archive/folder entry we want, else None."""
    name = name.replace("\\", "/")
    m = _IOS_RE.match(name)
    if m and m.group(1).lower() in _IOS_LOWER:
        return "ios", _IOS_LOWER[m.group(1).lower()]
    m = _ANDROID_RE.match(name)
    if m and m.group(1).lower() in _ANDROID_LOWER:
        return "android", _ANDROID_LOWER[m.group(1).lower()]
    return None


def _write(target: str, rel: str, data: bytes, staged: Dict[str, Dict[str, bytes]]) -> None:
    staged.setdefault(target, {})[rel] = data


def import_path(src: str, _depth: int = 0) -> Dict[str, Any]:
    """Copy the tables out of an .ipa / .obb / .apk / .zip or an extracted folder.
    A .zip that only wraps an .obb / .ipa (e.g. OBB.zip from the Internet Archive) works too."""
    src = (src or "").strip().strip('"')
    if not src or not os.path.exists(src):
        return {"ok": False, "message": "File or folder not found"}
    staged: Dict[str, Dict[str, bytes]] = {}
    if os.path.isdir(src):
        for dp, _, files in os.walk(src):
            for f in files:
                full = os.path.join(dp, f)
                hit = _match(os.path.relpath(full, os.path.dirname(src)))
                if hit:
                    with open(full, "rb") as fh:
                        _write(hit[0], hit[1], fh.read(), staged)
    else:
        if not zipfile.is_zipfile(src):
            return {"ok": False, "message": "This is not an .ipa, .obb or .zip file"}
        with zipfile.ZipFile(src) as z:
            inner = []
            for info in z.infolist():
                hit = _match(info.filename)
                if hit and info.file_size < 50 * 1024 * 1024:
                    _write(hit[0], hit[1], z.read(info), staged)
                elif _depth == 0 and info.filename.lower().endswith((".obb", ".ipa")):
                    inner.append(info)
            if not staged and inner:
                return _import_inner(z, inner)
    found = [t for t, files in staged.items() if _KEY in files]
    if not found:
        return {"ok": False, "message": "No game tables found in it. Choose the SpongeBob Moves In .ipa (iPhone) "
                                        "or the main.….obb file (Android)."}
    for target in found:
        dest = os.path.join(paths.DATA_DIR, "gamedata" if target == "ios" else "gamedata_android")
        tmp = dest + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        for rel, data in staged[target].items():
            p = os.path.join(tmp, *rel.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as fh:
                fh.write(data)
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
    names = " and ".join({"ios": "iPhone/iPad", "android": "Android"}[t] for t in found)
    return {"ok": True, "message": "Game data for %s imported ✓" % names, "imported": found}


def _import_inner(z: zipfile.ZipFile, infos) -> Dict[str, Any]:
    """Unpack the wrapped .obb / .ipa files to a temp file each and import them."""
    results = []
    for info in infos:
        fd, tmp = tempfile.mkstemp(suffix=".zip", dir=paths.DATA_DIR)
        os.close(fd)
        try:
            with z.open(info) as src, open(tmp, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
            results.append(import_path(tmp, _depth=1))
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    ok = [r for r in results if r.get("ok")]
    if not ok:
        return results[0] if results else {"ok": False, "message": "No game tables found in it"}
    imported = sorted({t for r in ok for t in r.get("imported", [])})
    names = " and ".join({"ios": "iPhone/iPad", "android": "Android"}[t] for t in imported)
    return {"ok": True, "message": "Game data for %s imported ✓" % names, "imported": imported}


def import_upload(fileobj) -> Dict[str, Any]:
    """Same as import_path for a file uploaded through the browser."""
    fd, tmp = tempfile.mkstemp(suffix=".zip", dir=paths.DATA_DIR)
    os.close(fd)
    try:
        fileobj.save(tmp)
        return import_path(tmp)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
