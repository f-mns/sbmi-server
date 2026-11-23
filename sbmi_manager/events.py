"""Seasonal / limited-time events (MicroEvents) controlled by the server.

Mechanism (docs/SEASONAL_EVENTS_ANALYSIS.md, Frida-verified): the client reads
Spreadsheets/export/MicroEvents.csv and MicroEventData.IsActive@0x1186E44 checks
start <= adjusted server time <= end. ResourceUtils.GetFilePath prefers a file
downloaded via the CDN manifest over the bundled one, so the server serves a patched
copy of the CSV with shifted date windows.

Overrides are stored in settings key "micro_events":
  {"18": {"mode": "on", "end": "2027-01-25"}, "17": {"mode": "off"}}
mode: "on" (window = yesterday .. end), "off" (window in the past), absent = original.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from . import paths, storage

CDN_NAME = "Spreadsheets/export/MicroEvents.csv"
SETTING = "micro_events"

# friendly English labels for the events players care about
LABELS = {
    5: "Patrick's Barnacleboy Costume (2014)",
    6: "Squidward's Feast (2014)",
    7: "Holidays 2014 (Part 1)", 8: "Holidays 2014 (Part 2)", 9: "Holidays 2014 (Part 3)",
    10: "Plankton's Return", 11: "Plankton's Return 2", 12: "Jellyfish Fields",
    13: "Pearl's School Party", 14: "Summer Slump", 15: "Boating School Chaos",
    16: "Mr. Krabs' Navy Days",
    17: "Halloween – Invasion of the Bottomite Snatchers",
    18: "Winter – Snow Wars (Christmas)",
    19: "SpongeBob Anniversary",
}
SEASONAL = (17, 18, 19)
HIDDEN = (1, 2, 3, 4)   # internal test rows


def _us(d: date) -> str:
    return "%d/%d/%d" % (d.month, d.day, d.year)   # format of the original file (parses on device)


def _parse_us(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s.strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def orig_csv() -> str:
    """Original MicroEvents.csv; looked up on every call, so a game data import takes effect
    without a restart. "" while no game data is imported."""
    return (paths.game_root_file("MicroEvents.orig.csv")
            or paths.game_file("Spreadsheets", "export", "MicroEvents.csv") or "")


def _read_rows() -> List[List[str]]:
    p = orig_csv()
    if not p:
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


# ---------------------------------------------------------------- the ONE active event
# Only one event may run at a time (several at once mixed quest lines, dialogs, music and
# community state and caused errors). settings "active_event":
#   {"kind": "micro"|"community", "did": N, "start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}
ACTIVE_SETTING = "active_event"
PERMANENT = (10, 11, 12)          # run until 2099 in the original table (base game content)
SELECTABLE_MICRO = (17, 18, 19, 5, 6, 13, 14, 15, 16)
NO_QUESTS = (7, 8, 9)             # 2014 holidays: no quests, enabling has no effect


def get_active() -> Optional[Dict[str, Any]]:
    try:
        a = json.loads(storage.get_setting(ACTIVE_SETTING, "") or "null")
    except Exception:
        return None
    if not isinstance(a, dict) or a.get("kind") not in ("micro", "community"):
        return None
    try:
        if date.fromisoformat(a["end"]) < date.today():
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return a


def start_event(kind: str, did: int, end: Optional[str] = None) -> Dict[str, Any]:
    """Start one event; whatever ran before is stopped (its window closes on next launch)."""
    if kind not in ("micro", "community"):
        raise ValueError("unknown event kind")
    did = int(did)
    if kind == "micro" and did not in SELECTABLE_MICRO:
        raise ValueError("this event cannot be started")
    if kind == "community":
        from . import community
        if did not in community.event_defs():
            raise ValueError("unknown community event")
    today = date.today()
    try:
        e = date.fromisoformat(end) if end else today + timedelta(days=60)
    except ValueError:
        raise ValueError("invalid end date")
    if e <= today:
        raise ValueError("end date must be in the future")
    a = {"kind": kind, "did": did, "start": (today - timedelta(days=1)).isoformat(), "end": e.isoformat()}
    storage.set_setting(ACTIVE_SETTING, json.dumps(a))
    storage.set_setting(SETTING, "{}")          # drop legacy per-event overrides
    if kind == "micro":
        reopen_closed_in_saves(did)
    return a


def stop_event() -> None:
    storage.set_setting(ACTIVE_SETTING, "null")
    storage.set_setting(SETTING, "{}")


def get_overrides() -> Dict[str, Dict[str, Any]]:
    """MicroEvent window overrides derived from the single active event."""
    a = get_active()
    if a and a["kind"] == "micro":
        return {str(a["did"]): {"mode": "on", "end": a["end"]}}
    return {}


def reopen_closed_in_saves(did: int) -> List[str]:
    """A started closed-type MicroEvent that was ended (switched off) is stored in the save
    as {"did":X,"closed":true}. Re-opening it while a quest of it is still active makes the
    game crash right after loading (also offline). Repair every account save
    (closed -> false) and store it as a new server save; devices then get the
    'server or device?' dialog and must pick the server save."""
    import time as _t
    fixed = []
    for acc in storage.list_accounts():
        sv = storage.get_save(acc["account_id"])
        if not sv:
            continue
        blob = sv["save"]
        me = (blob.get("farm") or {}).get("micro_events") or []
        hit = [e for e in me if isinstance(e, dict) and int(e.get("did", -1)) == int(did) and e.get("closed")]
        if not hit:
            continue
        for e in hit:
            e["closed"] = False
        prev = storage.playtime_last(blob) or 0
        blob.setdefault("playtime", {})["last"] = max(int(_t.time()), prev + 1)
        storage.store_save(acc["account_id"], blob, by="manager",
                           note="Event %d reopened (closed -> false)" % did)
        fixed.append(acc["account_id"])
    return fixed


def _window(did: int, start: str, end: str, ov: Dict[str, Dict[str, Any]]):
    o = ov.get(str(did))
    if not o:
        return start, end
    if o.get("mode") == "off":
        return "1/1/2000", "1/2/2000"
    today = date.today()
    try:
        e = date.fromisoformat(o.get("end") or "")
    except ValueError:
        e = today + timedelta(days=60)
    if e <= today:
        e = today + timedelta(days=1)
    return _us(today - timedelta(days=1)), _us(e)


def build_csv() -> bytes:
    rows = _read_rows()
    ov = get_overrides()
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    for i, r in enumerate(rows):
        if i >= 2 and len(r) >= 5 and r[1].strip().isdigit():
            did = int(r[1])
            r = list(r)
            r[3], r[4] = _window(did, r[3], r[4], ov)
        w.writerow(r)
    return out.getvalue().encode("utf-8")


QUEST_FILES = ("q_0.json", "q_1.json", "q_2.json", "q_3.json")
TUTORIAL_DONE = {"id": 1, "type": "complete_quest", "quest_id": 0}


def _quest_src(fname: str) -> Optional[str]:
    return paths.game_file("Quests", fname)


def _refs(c: Any, out: List[Any]) -> List[Any]:
    if isinstance(c, dict):
        if c.get("type") == "complete_quest":
            out.append(c.get("quest_id"))
        for v in c.values():
            _refs(v, out)
    elif isinstance(c, list):
        for v in c:
            _refs(v, out)
    return out


def _load_quests() -> Dict[str, list]:
    out = {}
    for fn in QUEST_FILES:
        p = _quest_src(fn)
        if p:
            with open(p, encoding="utf-8") as f:
                out[fn] = json.load(f)
    return out


def starter_quests(quests: Optional[Dict[str, list]] = None) -> Dict[int, List[int]]:
    """event DID -> starter quest DIDs (event quests not started by another quest of
    the same event). Their start conditions need late-game progress."""
    quests = quests or _load_quests()
    by: Dict[int, Dict[int, dict]] = {}
    for items in quests.values():
        for q in items:
            if isinstance(q, dict) and "micro_event_id" in q and "did" in q:
                by.setdefault(int(q["micro_event_id"]), {})[int(q["did"])] = q
    out = {}
    for ev, qs in by.items():
        ids = set(qs)
        out[ev] = [d for d, q in qs.items()
                   if not (set(_refs((q.get("start") or {}).get("conditions"), [])) & ids)]
    return out


MUSIC_SETTING = "event_music"   # "auto" (follow events) | "default" | "christmas" | "halloween"
MUSIC_TRACKS = {"default": "Music/MUSIC_InGame_MultiMix",
                "christmas": "Music/MUSIC_InGame_Christmas",
                "halloween": "Music/MUSIC_InGame_Halloween"}
MUSIC_LABELS = {"auto": "Automatic (matches the event)", "default": "Normal music",
                "christmas": "Christmas music", "halloween": "Halloween music"}


def _src(*parts: str) -> Optional[str]:
    """Original game file (see paths.game_file)."""
    return paths.game_file(*parts)


def get_music_mode() -> str:
    m = storage.get_setting(MUSIC_SETTING, "auto") or "auto"
    return m if m in MUSIC_LABELS else "auto"


def set_music_mode(mode: str) -> None:
    storage.set_setting(MUSIC_SETTING, mode if mode in MUSIC_LABELS else "auto")


def effective_music() -> str:
    mode = get_music_mode()
    if mode != "auto":
        return mode
    a = get_active()
    active = {a["did"]} if a and a["kind"] == "micro" else set()
    if 18 in active:
        return "christmas"
    if 17 in active:
        return "halloween"
    return "default"


MUSIC_PATCH_ENABLED = False   # hangs at 100% loading (re-tested 2026-11-21, byte-minimal patch too)


def _music_files() -> List[Dict[str, Any]]:
    """Always offer the ORIGINAL music files (byte-identical), so devices that cached a
    patched copy get it replaced. Patching only when MUSIC_PATCH_ENABLED."""
    out = []
    if not MUSIC_PATCH_ENABLED:
        for name, parts in (("Sound/Music.json", ("Sound", "Music.json")),
                            ("Spreadsheets/export/Sound.csv", ("Spreadsheets", "export", "Sound.csv"))):
            p = _src(*parts)
            if p:
                data = open(p, "rb").read()
                out.append({"name": name, "md5": hashlib.md5(data).hexdigest(), "data": data})
        return out
    # minimal byte-level edits: only the InGame track name changes, everything else stays
    # byte-identical (the earlier json.dumps/csv.writer rewrite reformatted both files)
    track = MUSIC_TRACKS[effective_music()]
    default = MUSIC_TRACKS["default"]
    mj = _src("Sound", "Music.json")
    if mj:
        data = open(mj, "rb").read()
        if track != default:
            data = data.replace(('"%s"' % default).encode(), ('"%s"' % track).encode(), 1)
        out.append({"name": "Sound/Music.json", "md5": hashlib.md5(data).hexdigest(), "data": data})

    def snd(f, c):
        if f[c["s:Type"]] == "music" and f[c["s:Name"]] == "InGame" and f[c["s:File"]] != track:
            f[c["s:File"]] = track
            return True
        return False
    data = _patch_csv("Sound.csv", snd)
    if data is not None:
        out.append({"name": "Spreadsheets/export/Sound.csv", "md5": hashlib.md5(data).hexdigest(), "data": data})
    return out


# ------------------------------------------------------------------ table patches
def _patch_csv(name: str, edit) -> Optional[bytes]:
    """Line-level CSV patch: edit(fields, col) mutates fields of data rows and returns True
    if changed. Unchanged lines stay byte-identical (incl. CRLF/LF). Returns None if missing."""
    p = _src("Spreadsheets", "export", name)
    if not p:
        return None
    raw = open(p, "rb").read()
    LF, CR = b"\x0a", b"\x0d"
    lines = raw.split(LF)
    header = lines[0].decode("utf-8").rstrip(chr(13)).split(",")
    col = {n: i for i, n in enumerate(header)}
    for i in range(2, len(lines)):
        ln = lines[i]
        if not ln.strip():
            continue
        cr = ln.endswith(CR)
        txt = ln[:-1].decode("utf-8") if cr else ln.decode("utf-8")
        if '"' in txt:
            continue                      # never touch quoted rows
        f = txt.split(",")
        if edit(f, col):
            lines[i] = ",".join(f).encode("utf-8") + (CR if cr else b"")
    return LF.join(lines)


# seasonal store items made buyable while the event is switched on (spec §E)
SEASON_STORE = {
    17: {"decorations": [9036, 9037, 9038, 9039, 9040, 9041, 20602, 22001], "costumes": [25, 26]},
    18: {"decorations": [9042, 9043, 9044, 9047], "costumes": [10, 11, 12, 13]},
    19: {"decorations": [40000, 40001, 40002, 40003, 40004, 40005, 40006, 40007]},
}
# extras for the Valentine community events (currency 57 = hearts)
VALENTINE_STORE = {"decorations": [20624], "costumes": [14, 18, 19, 20]}


def _community_entries() -> List[Dict[str, Any]]:
    from . import community
    on = community.enabled_events()
    defs = community.event_defs()
    currencies = {defs[d]["currency"] for d in on if d in defs}
    out = []

    def ev_edit(f, c):
        did = int(f[c["i:did"]])
        if did in on:
            cfg = on[did]
            f[c["i:Enabled"]] = "1"
            f[c["i:Prerequisite Quest"]] = "-1"
            f[c["i:Hide UI"]] = "0"
            f[c["s:Start Date"]] = _us(date.fromisoformat(cfg["start"]))
            f[c["s:End Date"]] = _us(date.fromisoformat(cfg["end"]))
            return True
        return False

    def task_edit(f, c):   # heart jobs are locked behind quest 3100 (missing in this build)
        try:
            if int(f[c["i:Reward Special DID"]]) in currencies and f[c["i:Quest Unlock DID"]] not in ("-1", ""):
                f[c["i:Quest Unlock DID"]] = "-1"
                return True
        except (ValueError, KeyError):
            pass
        return False

    def res_edit(f, c):
        key = next((k for k in c if "Trigger" in k), None)
        if key and f[c["i:DID"]].isdigit() and int(f[c["i:DID"]]) in currencies and f[c[key]] != "-1":
            f[c[key]] = "-1"
            return True
        return False

    def cos_edit(f, c):
        if 57 in currencies and f[c["i:DID"]].isdigit() and int(f[c["i:DID"]]) in (18, 19, 20):
            changed = False
            for k in c:
                if k.startswith("i:Unlock Criteria Quest") and f[c[k]] == "3110":
                    f[c[k]] = "-1"
                    changed = True
            return changed
        return False

    for name, fn in (("Events.csv", ev_edit), ("Tasks.csv", task_edit),
                     ("Resources.csv", res_edit), ("Costumes.csv", cos_edit)):
        data = _patch_csv(name, fn)
        if data is not None:
            out.append({"name": "Spreadsheets/export/" + name, "md5": hashlib.md5(data).hexdigest(), "data": data})
    return out, currencies


STORE_PATCH_ENABLED = True    # seasonal shop items while their event runs


def _store_entry(currencies) -> Optional[Dict[str, Any]]:
    forced = {int(k) for k, v in get_overrides().items() if v.get("mode") == "on"}
    if not STORE_PATCH_ENABLED:
        forced, currencies = set(), set()
    show: Dict[tuple, Optional[int]] = {}
    for ev in forced:
        for cat, dids in SEASON_STORE.get(ev, {}).items():
            for d in dids:
                show[(cat, d)] = ev
    if 57 in currencies:
        for cat, dids in VALENTINE_STORE.items():
            for d in dids:
                show[(cat, d)] = None

    def edit(f, c):
        try:
            key = (f[c["s:Category Name"]], int(f[c["i:Item DID"]]))
        except (ValueError, KeyError):
            return False
        if key not in show:
            return False
        f[c["i:Show in Store"]] = "1"
        if show[key] is not None:
            f[c["i:Micro Event DID"]] = str(show[key])
        return True

    data = _patch_csv("ItemIdentities.csv", edit)
    if data is None:
        return None
    return {"name": "Spreadsheets/export/ItemIdentities.csv", "md5": hashlib.md5(data).hexdigest(), "data": data}


def cdn_entries() -> List[Dict[str, Any]]:
    """Files offered via the CDN manifest. Always the full set (original content when
    nothing is overridden), so switching off also replaces copies cached on devices."""
    out = []
    if orig_csv():
        data = build_csv()
        out.append({"name": CDN_NAME, "md5": hashlib.md5(data).hexdigest(), "data": data})
    forced = {int(k) for k, v in get_overrides().items() if v.get("mode") == "on"}
    quests = _load_quests()
    starters = starter_quests(quests)
    patch_ids = {d for ev in forced for d in starters.get(ev, [])}
    for fn, items in quests.items():
        changed = False
        for q in items:
            if isinstance(q, dict) and q.get("did") in patch_ids:
                q.setdefault("start", {})["conditions"] = dict(TUTORIAL_DONE)
                changed = True
        if changed:
            data = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        else:
            with open(_quest_src(fn), "rb") as f:
                data = f.read()
        out.append({"name": "Quests/" + fn, "md5": hashlib.md5(data).hexdigest(), "data": data})
    out.extend(_music_files())
    comm, currencies = _community_entries()
    out.extend(comm)
    st = _store_entry(currencies)
    if st:
        out.append(st)
    return out


def list_events() -> List[Dict[str, Any]]:
    ov = get_overrides()
    today = date.today()
    out = []
    for i, r in enumerate(_read_rows()):
        if i < 2 or len(r) < 5 or not r[1].strip().isdigit():
            continue
        did = int(r[1])
        if did in HIDDEN:
            continue
        s0, e0 = _parse_us(r[3]), _parse_us(r[4])
        ws, we = _window(did, r[3], r[4], ov)
        s1, e1 = _parse_us(ws), _parse_us(we)
        o = ov.get(str(did)) or {}
        out.append({
            "did": did, "name": r[2], "label": LABELS.get(did, r[2]),
            "seasonal": did in SEASONAL,
            "orig_start": s0, "orig_end": e0,
            "start": s1, "end": e1,
            "mode": o.get("mode") or "default",
            "active": bool(s1 and e1 and s1 <= today <= e1),
            "closed_type": r[5].strip() == "1" if len(r) > 5 else False,
        })
    out.sort(key=lambda e: (not e["seasonal"], -e["did"]))
    return out
