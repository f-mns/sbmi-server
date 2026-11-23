"""Persistent storage for the SBMI private server (schema v2).

Model (see docs/SERVER_V2.md):
  device   = one physical install, identified by the client's deviceId. Owns a fixed
             Soaring identity (user_id, auth_token, tag -> local folder Player<tag>/)
             plus an editable display name for the GUI.
  account  = owns the save. Devices with the same Game Center id share one account
             automatically; devices can also be linked manually.
  save     = one per account, with a server timestamp ts_last_save (monotonic). The
             client stores it as its local sync timestamp (saveGameSession -> datetime)
             and reports it back in retrieveGameSession (identifiers[].datetime).

SQLite is the single source of truth for the mitmproxy addon and the manager GUI.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
from . import paths as _paths
DB_PATH = _paths.DB_PATH
IMAGE_DIR = _paths.IMAGE_DIR

SCHEMA_VERSION = 2
MAX_VERSIONS_PER_ACCOUNT = 60

_LOCAL = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS accounts (
    account_id     TEXT PRIMARY KEY,
    name           TEXT,
    gamecenter_id  TEXT UNIQUE,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    device_id        TEXT PRIMARY KEY,
    account_id       TEXT NOT NULL REFERENCES accounts(account_id),
    user_id          TEXT NOT NULL UNIQUE,
    auth_token       TEXT NOT NULL UNIQUE,
    tag              TEXT NOT NULL UNIQUE,
    display_name     TEXT,
    gamecenter_id    TEXT,
    last_ip          TEXT,
    last_sync_ts     INTEGER,
    welcome_pending  INTEGER NOT NULL DEFAULT 0,
    created_at       INTEGER NOT NULL,
    last_seen        INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS saves (
    account_id      TEXT PRIMARY KEY REFERENCES accounts(account_id),
    save_json       TEXT NOT NULL,
    ts_last_save    INTEGER NOT NULL,
    game_guid       TEXT NOT NULL,
    event_time      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    updated_by      TEXT NOT NULL,
    updated_device  TEXT
);
CREATE TABLE IF NOT EXISTS save_versions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    TEXT NOT NULL,
    version       INTEGER NOT NULL,
    note          TEXT,
    save_json     TEXT NOT NULL,
    ts_last_save  INTEGER NOT NULL,
    created_at    INTEGER NOT NULL,
    created_by    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS welcome_images (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    filename    TEXT NOT NULL,
    active      INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS gamecenter_ids (
    gc_id       TEXT PRIMARY KEY,
    account_id  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devices_account ON devices(account_id);
CREATE INDEX IF NOT EXISTS idx_versions_account ON save_versions(account_id, version DESC);
"""

V1_TABLES = ("users", "device_aliases", "link_groups", "push_images")


# --------------------------------------------------------------------------
# connection
# --------------------------------------------------------------------------

def _conn() -> sqlite3.Connection:
    conn = getattr(_LOCAL, "conn", None)
    if conn is None:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _LOCAL.conn = conn
        _ensure_schema(conn)
    return conn


@contextmanager
def transaction():
    conn = _conn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _now() -> int:
    return int(time.time())


def _hex(nbytes: int) -> str:
    return secrets.token_hex(nbytes)


def _tables(conn: sqlite3.Connection) -> set:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _ensure_schema(conn: sqlite3.Connection) -> None:
    tables = _tables(conn)
    version = None
    if "settings" in tables:
        r = conn.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()
        version = r[0] if r else None
    legacy = None
    if version == str(SCHEMA_VERSION):
        # already v2: only remove stray v1 tables (e.g. recreated by an old process)
        for t in V1_TABLES:
            if t in tables:
                conn.execute("DROP TABLE IF EXISTS %s" % t)
        conn.commit()
    elif "users" in tables:
        legacy = _read_v1(conn)
        for t in V1_TABLES + ("saves", "save_versions"):
            conn.execute("DROP TABLE IF EXISTS %s" % t)
        conn.commit()
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('schema_version',?)",
                 (str(SCHEMA_VERSION),))
    conn.commit()
    if legacy:
        _import_v1(conn, legacy)
    # Game Center id aliases (a player can show up as "U:…" and "G:…")
    conn.execute("INSERT OR IGNORE INTO gamecenter_ids(gc_id,account_id) "
                 "SELECT gamecenter_id, account_id FROM accounts WHERE gamecenter_id IS NOT NULL")
    conn.commit()


# --------------------------------------------------------------------------
# one-time migration v1 -> v2 (keeps the real iPhone + its save, drops the rest)
# --------------------------------------------------------------------------

V1_KEEP_DEVICE = "513b89a735d5cce24ecacc6e0382bd16"


def _read_v1(conn: sqlite3.Connection) -> Dict[str, Any]:
    out: Dict[str, Any] = {"device": None, "save": None, "images": []}
    try:
        al = conn.execute("SELECT gcid FROM device_aliases WHERE alias=?",
                          (V1_KEEP_DEVICE,)).fetchone()
        if al:
            u = conn.execute("SELECT * FROM users WHERE gcid=?", (al[0],)).fetchone()
            if u:
                gc = conn.execute("SELECT alias FROM device_aliases WHERE gcid=? AND alias LIKE 'U:%'",
                                  (al[0],)).fetchone()
                out["device"] = {"user_id": u["user_id"], "auth_token": u["auth_token"],
                                 "tag": u["tag"], "gamecenter_id": gc[0] if gc else None}
                s = conn.execute("SELECT * FROM saves WHERE user_id=?", (u["user_id"],)).fetchone()
                if s:
                    out["save"] = dict(s)
    except Exception:
        pass
    try:
        out["images"] = [dict(r) for r in conn.execute("SELECT * FROM push_images ORDER BY id")]
    except Exception:
        pass
    return out


def _import_v1(conn: sqlite3.Connection, legacy: Dict[str, Any]) -> None:
    now = _now()
    d = legacy.get("device")
    if d:
        acc = _hex(8)
        conn.execute("INSERT INTO accounts(account_id,name,gamecenter_id,created_at,updated_at) "
                     "VALUES(?,?,?,?,?)", (acc, None, d["gamecenter_id"], now, now))
        conn.execute("INSERT INTO devices(device_id,account_id,user_id,auth_token,tag,display_name,"
                     "gamecenter_id,welcome_pending,created_at,last_seen) VALUES(?,?,?,?,?,?,?,0,?,?)",
                     (V1_KEEP_DEVICE, acc, d["user_id"], d["auth_token"], d["tag"], "iPhone",
                      d["gamecenter_id"], now, now))
        s = legacy.get("save")
        if s:
            conn.execute("INSERT INTO saves(account_id,save_json,ts_last_save,game_guid,event_time,"
                         "updated_at,updated_by,updated_device) VALUES(?,?,?,?,?,?,?,?)",
                         (acc, s["save_json"], int(s["ts_last_save"]), s.get("game_guid") or _guid(),
                          int(s.get("event_time") or now), now, "migration", V1_KEEP_DEVICE))
            conn.execute("INSERT INTO save_versions(account_id,version,note,save_json,ts_last_save,"
                         "created_at,created_by) VALUES(?,?,?,?,?,?,?)",
                         (acc, 1, "Migrated from old database", s["save_json"],
                          int(s["ts_last_save"]), now, "migration"))
    for img in legacy.get("images") or []:
        conn.execute("INSERT INTO welcome_images(name,filename,active,created_at) VALUES(?,?,?,?)",
                     (img["name"], img["filename"], int(img.get("active") or 0),
                      int(img.get("created_at") or now)))
    conn.commit()


# --------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    row = _conn().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with transaction() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# --------------------------------------------------------------------------
# accounts
# --------------------------------------------------------------------------

def _guid() -> str:
    return str(secrets.randbelow(9 * 10 ** 18) + 10 ** 18)


def _new_account(c: sqlite3.Connection, gamecenter_id: Optional[str] = None,
                 name: Optional[str] = None) -> str:
    acc = _hex(8)
    now = _now()
    c.execute("INSERT INTO accounts(account_id,name,gamecenter_id,created_at,updated_at) "
              "VALUES(?,?,?,?,?)", (acc, name, gamecenter_id, now, now))
    return acc


def get_account(account_id: str) -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT * FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    return dict(r) if r else None


def list_accounts() -> List[Dict[str, Any]]:
    out = []
    for r in _conn().execute("SELECT * FROM accounts ORDER BY updated_at DESC"):
        a = dict(r)
        a["devices"] = list_devices(account_id=a["account_id"])
        s = get_save(a["account_id"])
        a["has_save"] = bool(s)
        a["save_ts"] = s["ts_last_save"] if s else None
        a["save_updated_at"] = s["updated_at"] if s else None
        a["currency"] = currency_of(s["save"]) if s else None
        out.append(a)
    return out


def rename_account(account_id: str, name: str) -> None:
    with transaction() as c:
        c.execute("UPDATE accounts SET name=?, updated_at=? WHERE account_id=?",
                  (name or None, _now(), account_id))


def account_label(a: Optional[Dict[str, Any]]) -> str:
    if not a:
        return "?"
    if a.get("name"):
        return a["name"]
    devs = a.get("devices") or list_devices(account_id=a["account_id"])
    if devs:
        # named after the account's first device: Player0123 -> Account0123
        tag = min(devs, key=lambda d: (d.get("created_at") or 0, d["tag"]))["tag"]
        return "Account" + tag[len("Player"):] if tag.startswith("Player") else "Account " + tag
    return "Account " + a["account_id"][:6]


def _drop_account_if_empty(c: sqlite3.Connection, account_id: str) -> None:
    n = c.execute("SELECT COUNT(*) FROM devices WHERE account_id=?", (account_id,)).fetchone()[0]
    if n:
        return
    has_save = c.execute("SELECT 1 FROM saves WHERE account_id=?", (account_id,)).fetchone()
    if has_save:
        return  # keep orphaned saves visible in the GUI
    c.execute("DELETE FROM save_versions WHERE account_id=?", (account_id,))
    c.execute("DELETE FROM accounts WHERE account_id=?", (account_id,))


def delete_account(account_id: str) -> None:
    """Delete an account that has no devices (orphaned save)."""
    with transaction() as c:
        n = c.execute("SELECT COUNT(*) FROM devices WHERE account_id=?", (account_id,)).fetchone()[0]
        if n:
            raise ValueError("Account still has devices")
        c.execute("DELETE FROM saves WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM save_versions WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM gamecenter_ids WHERE account_id=?", (account_id,))
        c.execute("DELETE FROM accounts WHERE account_id=?", (account_id,))


# --------------------------------------------------------------------------
# devices
# --------------------------------------------------------------------------

def _unique_tag(c: sqlite3.Connection) -> str:
    while True:
        tag = "Player%04d" % secrets.randbelow(10000)
        if not c.execute("SELECT 1 FROM devices WHERE tag=?", (tag,)).fetchone():
            return tag


def get_device(device_id: str) -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT * FROM devices WHERE device_id=?", (device_id,)).fetchone()
    return dict(r) if r else None


def get_device_by_ip(ip: str) -> Optional[Dict[str, Any]]:
    """Most recently seen device with this address (CDN requests carry no device id)."""
    r = _conn().execute("SELECT * FROM devices WHERE last_ip=? ORDER BY last_seen DESC LIMIT 1",
                        (ip,)).fetchone()
    return dict(r) if r else None


def get_device_by_token(token: str) -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT * FROM devices WHERE auth_token=?", (token,)).fetchone()
    return dict(r) if r else None


def list_devices(account_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if account_id:
        rows = _conn().execute("SELECT * FROM devices WHERE account_id=? ORDER BY created_at",
                               (account_id,))
    else:
        rows = _conn().execute("SELECT * FROM devices ORDER BY last_seen DESC")
    return [dict(r) for r in rows]


def register_device(device_id: str, gamecenter_id: Optional[str] = None,
                    ip: Optional[str] = None) -> Tuple[Dict[str, Any], bool]:
    """Find or create the device. Returns (device, created). A Game Center id links
    the device into that Game Center's account automatically."""
    created = False
    with transaction() as c:
        r = c.execute("SELECT * FROM devices WHERE device_id=?", (device_id,)).fetchone()
        now = _now()
        if not r:
            acc = None
            if gamecenter_id:
                acc = _gc_account(c, gamecenter_id)
                if not acc:
                    acc = _new_account(c, gamecenter_id)
                    _add_gc_alias(c, gamecenter_id, acc)
            else:
                acc = _new_account(c)
            c.execute("INSERT INTO devices(device_id,account_id,user_id,auth_token,tag,display_name,"
                      "gamecenter_id,last_ip,welcome_pending,created_at,last_seen) "
                      "VALUES(?,?,?,?,?,?,?,?,1,?,?)",
                      (device_id, acc, _hex(12), _hex(16), _unique_tag(c), None,
                       gamecenter_id, ip, now, now))
            created = True
            _notify(c, "device", "New device connected", "A new device joined the server.", "/devices")
        else:
            c.execute("UPDATE devices SET last_seen=?, last_ip=COALESCE(?,last_ip) WHERE device_id=?",
                      (now, ip, device_id))
    if not created and gamecenter_id:
        attach_gamecenter(device_id, gamecenter_id)
    return get_device(device_id), created


def _gc_account(c: sqlite3.Connection, gamecenter_id: str) -> Optional[str]:
    r = c.execute("SELECT account_id FROM gamecenter_ids WHERE gc_id=?", (gamecenter_id,)).fetchone()
    if r and c.execute("SELECT 1 FROM accounts WHERE account_id=?", (r[0],)).fetchone():
        return r[0]
    r = c.execute("SELECT account_id FROM accounts WHERE gamecenter_id=?", (gamecenter_id,)).fetchone()
    return r[0] if r else None


def _add_gc_alias(c: sqlite3.Connection, gamecenter_id: str, account_id: str) -> None:
    c.execute("INSERT OR REPLACE INTO gamecenter_ids(gc_id,account_id) VALUES(?,?)",
              (gamecenter_id, account_id))
    c.execute("UPDATE accounts SET gamecenter_id=COALESCE(gamecenter_id,?), updated_at=? "
              "WHERE account_id=?", (gamecenter_id, _now(), account_id))


def gamecenter_ids(account_id: str) -> List[str]:
    return [r[0] for r in _conn().execute(
        "SELECT gc_id FROM gamecenter_ids WHERE account_id=? ORDER BY gc_id", (account_id,))]


def attach_gamecenter(device_id: str, gamecenter_id: str) -> Optional[str]:
    """Link the device to the account of this Game Center id.
    - id unknown  -> it is an alias of the device's current account (same player can
      appear as "U:..." and "G:..."); the device is NOT moved
    - id belongs to another account -> device joins that account (real cross-device link)
    Returns a short description of what happened, or None if nothing changed."""
    with transaction() as c:
        d = c.execute("SELECT * FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if not d:
            return None
        if d["gamecenter_id"] != gamecenter_id:
            c.execute("UPDATE devices SET gamecenter_id=? WHERE device_id=?", (gamecenter_id, device_id))
        cur_acc = d["account_id"]
        gc_acc = _gc_account(c, gamecenter_id)
        if gc_acc == cur_acc:
            return None
        if gc_acc is None:
            _add_gc_alias(c, gamecenter_id, cur_acc)
            return "Game Center ID added to account"
        _move_device(c, device_id, cur_acc, gc_acc, reason="Game Center link")
        return "Device moved to Game Center account"


def _move_device(c: sqlite3.Connection, device_id: str, src: str, dst: str, reason: str) -> None:
    """Move a device to another account. If the source account keeps no devices, it is
    merged into the target: its save is taken over if the target has none (otherwise
    kept as a version - the conflict dialog on the device decides what is played), its
    whole version history and Game Center aliases move along. Nothing is deleted."""
    c.execute("UPDATE devices SET account_id=? WHERE device_id=?", (dst, device_id))
    c.execute("UPDATE accounts SET updated_at=? WHERE account_id IN (?,?)", (_now(), src, dst))
    left = c.execute("SELECT COUNT(*) FROM devices WHERE account_id=?", (src,)).fetchone()[0]
    if left:
        return
    tag = c.execute("SELECT tag FROM devices WHERE device_id=?", (device_id,)).fetchone()[0]
    # history first (renumbered after the target's versions)
    off = c.execute("SELECT COALESCE(MAX(version),0) FROM save_versions WHERE account_id=?",
                    (dst,)).fetchone()[0]
    c.execute("UPDATE save_versions SET account_id=?, version=version+? WHERE account_id=?",
              (dst, off, src))
    src_save = c.execute("SELECT * FROM saves WHERE account_id=?", (src,)).fetchone()
    if src_save:
        dst_save = c.execute("SELECT 1 FROM saves WHERE account_id=?", (dst,)).fetchone()
        if not dst_save:
            c.execute("INSERT INTO saves(account_id,save_json,ts_last_save,game_guid,event_time,"
                      "updated_at,updated_by,updated_device) VALUES(?,?,?,?,?,?,?,?)",
                      (dst, src_save["save_json"], src_save["ts_last_save"], src_save["game_guid"],
                       src_save["event_time"], _now(), "merge", device_id))
            _snapshot(c, dst, src_save["save_json"], src_save["ts_last_save"],
                      "Taken over from %s (%s)" % (tag, reason), "merge")
        else:
            _snapshot(c, dst, src_save["save_json"], src_save["ts_last_save"],
                      "Save of %s before %s" % (tag, reason), "merge")
        c.execute("DELETE FROM saves WHERE account_id=?", (src,))
    c.execute("UPDATE gamecenter_ids SET account_id=? WHERE account_id=?", (dst, src))
    _drop_account_if_empty(c, src)


def link_device(device_id: str, account_id: str) -> None:
    with transaction() as c:
        d = c.execute("SELECT account_id FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if not d or d[0] == account_id:
            return
        if not c.execute("SELECT 1 FROM accounts WHERE account_id=?", (account_id,)).fetchone():
            raise ValueError("Account not found")
        _move_device(c, device_id, d[0], account_id, reason="manual link")


def unlink_device(device_id: str) -> None:
    """Give the device its own new (empty) account. Its local game stays on the device
    and is uploaded on the next save."""
    with transaction() as c:
        d = c.execute("SELECT account_id FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if not d:
            return
        n = c.execute("SELECT COUNT(*) FROM devices WHERE account_id=?", (d[0],)).fetchone()[0]
        if n <= 1:
            return
        acc = _new_account(c)
        c.execute("UPDATE devices SET account_id=?, gamecenter_id=NULL WHERE device_id=?",
                  (acc, device_id))


def update_device(device_id: str, **fields) -> None:
    allowed = {k: v for k, v in fields.items() if k in ("display_name", "welcome_pending",
                                                         "last_sync_ts", "last_ip", "app_build",
                                                         "settings_override")}
    if not allowed:
        return
    cols = ", ".join("%s=?" % k for k in allowed)
    with transaction() as c:
        c.execute("UPDATE devices SET %s WHERE device_id=?" % cols, (*allowed.values(), device_id))


def delete_device(device_id: str) -> None:
    with transaction() as c:
        d = c.execute("SELECT account_id FROM devices WHERE device_id=?", (device_id,)).fetchone()
        if not d:
            return
        c.execute("DELETE FROM devices WHERE device_id=?", (device_id,))
        _drop_account_if_empty(c, d[0])


# --------------------------------------------------------------------------
# saves
# --------------------------------------------------------------------------

def currency_of(blob: Any) -> Optional[Dict[str, int]]:
    try:
        rows = ((blob or {}).get("farm") or {}).get("resources") or []
        out = {}
        for r in rows:
            if isinstance(r, dict) and r.get("did") in (2, 3, 4):     # jelly, coins, level
                out[str(r["did"])] = (r.get("amount_earned", 0) + r.get("amount_purchased", 0)
                                      - r.get("amount_spent", 0))
        return out or None
    except Exception:
        return None


def playtime_last(blob: Any) -> Optional[int]:
    try:
        return int(((blob or {}).get("playtime") or {}).get("last"))
    except Exception:
        return None


def get_save(account_id: str) -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT * FROM saves WHERE account_id=?", (account_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["save"] = json.loads(d.pop("save_json"))
    return d


def _next_ts(c: sqlite3.Connection, account_id: str) -> int:
    r = c.execute("SELECT ts_last_save FROM saves WHERE account_id=?", (account_id,)).fetchone()
    now = _now()
    return max(now, (int(r[0]) + 1) if r else now)


def _snapshot(c: sqlite3.Connection, account_id: str, save_json: str, ts: int,
              note: str, by: str) -> int:
    row = c.execute("SELECT COALESCE(MAX(version),0) FROM save_versions WHERE account_id=?",
                    (account_id,)).fetchone()
    v = int(row[0]) + 1
    c.execute("INSERT INTO save_versions(account_id,version,note,save_json,ts_last_save,"
              "created_at,created_by) VALUES(?,?,?,?,?,?,?)",
              (account_id, v, note, save_json, ts, _now(), by))
    # prune old automatic client snapshots
    c.execute("DELETE FROM save_versions WHERE account_id=? AND created_by='client' AND id NOT IN "
              "(SELECT id FROM save_versions WHERE account_id=? ORDER BY version DESC LIMIT ?)",
              (account_id, account_id, MAX_VERSIONS_PER_ACCOUNT))
    return v


def store_save(account_id: str, blob: Dict[str, Any], *, by: str, device_id: Optional[str] = None,
               note: str = "") -> int:
    """Store a new save and return its new server timestamp (ts_last_save)."""
    raw = json.dumps(blob, ensure_ascii=False, separators=(",", ":"))
    with transaction() as c:
        ts = _next_ts(c, account_id)
        old = c.execute("SELECT game_guid,event_time,save_json FROM saves WHERE account_id=?",
                        (account_id,)).fetchone()
        now = _now()
        if old:
            c.execute("UPDATE saves SET save_json=?, ts_last_save=?, updated_at=?, updated_by=?, "
                      "updated_device=? WHERE account_id=?", (raw, ts, now, by, device_id, account_id))
        else:
            c.execute("INSERT INTO saves(account_id,save_json,ts_last_save,game_guid,event_time,"
                      "updated_at,updated_by,updated_device) VALUES(?,?,?,?,?,?,?,?)",
                      (account_id, raw, ts, _guid(), now, now, by, device_id))
        if not old or old["save_json"] != raw or by != "client":
            _snapshot(c, account_id, raw, ts, note or ("Upload" if by == "client" else "Edited"), by)
        if by == "client":
            _save_point(c, account_id, device_id, blob, now)
        c.execute("UPDATE accounts SET updated_at=? WHERE account_id=?", (now, account_id))
    return ts


def list_versions(account_id: str, limit: int = 40) -> List[Dict[str, Any]]:
    rows = _conn().execute("SELECT id,version,note,ts_last_save,created_at,created_by,save_json "
                           "FROM save_versions WHERE account_id=? ORDER BY version DESC LIMIT ?",
                           (account_id, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        blob = json.loads(d.pop("save_json"))
        d["currency"] = currency_of(blob)
        d["playtime_last"] = playtime_last(blob)
        out.append(d)
    return out


def restore_version(account_id: str, version: int) -> Optional[int]:
    r = _conn().execute("SELECT save_json FROM save_versions WHERE account_id=? AND version=?",
                        (account_id, version)).fetchone()
    if not r:
        return None
    return store_save(account_id, json.loads(r[0]), by="manager",
                      note="Restored from version %d" % version)


# --------------------------------------------------------------------------
# welcome message images
# --------------------------------------------------------------------------

def add_welcome_image(name: str, filename: str, active: bool = True) -> int:
    with transaction() as c:
        if active:
            c.execute("UPDATE welcome_images SET active=0")
        cur = c.execute("INSERT INTO welcome_images(name,filename,active,created_at) VALUES(?,?,?,?)",
                        (name, filename, 1 if active else 0, _now()))
        return int(cur.lastrowid)


def list_welcome_images() -> List[Dict[str, Any]]:
    return [dict(r) for r in _conn().execute(
        "SELECT * FROM welcome_images ORDER BY created_at DESC")]


def get_active_welcome_image() -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT * FROM welcome_images WHERE active=1 "
                        "ORDER BY created_at DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def set_welcome_image_active(image_id: Optional[int]) -> None:
    with transaction() as c:
        c.execute("UPDATE welcome_images SET active=0")
        if image_id:
            c.execute("UPDATE welcome_images SET active=1 WHERE id=?", (image_id,))


def delete_welcome_image(image_id: int) -> None:
    with transaction() as c:
        r = c.execute("SELECT filename FROM welcome_images WHERE id=?", (image_id,)).fetchone()
        c.execute("DELETE FROM welcome_images WHERE id=?", (image_id,))
    if r:
        still = _conn().execute("SELECT 1 FROM welcome_images WHERE filename=?", (r[0],)).fetchone()
        if not still:
            try:
                os.remove(os.path.join(IMAGE_DIR, r[0]))
            except OSError:
                pass


# --------------------------------------------------------------------------
# misc
# --------------------------------------------------------------------------

def stats() -> Dict[str, int]:
    c = _conn()
    return {
        "devices": c.execute("SELECT COUNT(*) FROM devices").fetchone()[0],
        "accounts": c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
        "saves": c.execute("SELECT COUNT(*) FROM saves").fetchone()[0],
        "versions": c.execute("SELECT COUNT(*) FROM save_versions").fetchone()[0],
    }


# ---------------------------------------------------------------- game error reports
def add_client_error(device: Dict[str, Any], rep: Dict[str, Any], raw: Dict[str, Any]) -> int:
    """Error report the game uploaded instead of a save (never stored as the save)."""
    with transaction() as c:
        cur = c.execute("INSERT INTO client_errors(device_id,account_id,created_at,error_tag,exception,stack_trace,"
                        "console_log,device_type,os_version,bundle_version,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (device["device_id"], device.get("account_id"), _now(), rep.get("error_tag"),
                         rep.get("exception"), rep.get("stack_trace"), rep.get("console_log"),
                         rep.get("device_type"), rep.get("os_version"), rep.get("bundle_version"),
                         json.dumps(raw, ensure_ascii=False)))
        eid = int(cur.lastrowid)
    add_notification("error", "Game error on %s" % (device.get("display_name") or device.get("tag") or "a device"),
                     (rep.get("exception") or rep.get("error_tag") or "")[:200],
                     "/device/%s/errors" % device["device_id"])
    return eid


def list_client_errors(device_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    q = ("SELECT id,device_id,account_id,created_at,error_tag,exception,stack_trace,console_log,device_type,"
         "os_version,bundle_version,length(raw_json) AS size FROM client_errors")
    args: tuple = ()
    if device_id:
        q += " WHERE device_id=?"
        args = (device_id,)
    return [dict(r) for r in _conn().execute(q + " ORDER BY id DESC LIMIT %d" % int(limit), args)]


def client_error_counts() -> Dict[str, Dict[str, Any]]:
    return {r[0]: {"count": r[1], "last": r[2]} for r in _conn().execute(
        "SELECT device_id, COUNT(*), MAX(created_at) FROM client_errors GROUP BY device_id")}


def get_client_error_raw(error_id: int) -> Optional[str]:
    r = _conn().execute("SELECT raw_json FROM client_errors WHERE id=?", (int(error_id),)).fetchone()
    return r[0] if r else None


def delete_client_errors(device_id: Optional[str] = None, error_id: Optional[int] = None) -> int:
    with transaction() as c:
        if error_id is not None:
            return c.execute("DELETE FROM client_errors WHERE id=?", (int(error_id),)).rowcount
        return c.execute("DELETE FROM client_errors WHERE device_id=?", (device_id,)).rowcount


# deviceInfo.deviceId that every iOS >= 10 device sends (details: server/addon.py)
CONSTANT_DEVICE_IDS = {"513b89a735d5cce24ecacc6e0382bd16"}


def migrate_constant_device_ids() -> List[str]:
    """Re-key devices that were registered under the shared constant id: the device keeps its
    tag, token and account but is now keyed by its Game Center player ("gc:<id>") or, without
    Game Center, its LAN address ("ip:<addr>"). Game Center ids that other phones sent under the
    same constant and that were linked to this account as aliases are unlinked again."""
    done = []
    with transaction() as c:
        for d in c.execute("SELECT * FROM devices WHERE device_id IN (%s)"
                           % ",".join("?" * len(CONSTANT_DEVICE_IDS)), tuple(CONSTANT_DEVICE_IDS)).fetchall():
            gc = d["gamecenter_id"]
            new_id = ("gc:" + gc) if gc else ("ip:" + (d["last_ip"] or "unknown"))
            if c.execute("SELECT 1 FROM devices WHERE device_id=?", (new_id,)).fetchone():
                new_id += ":" + _hex(3)
            c.execute("UPDATE devices SET device_id=? WHERE device_id=?", (new_id, d["device_id"]))
            c.execute("UPDATE saves SET updated_device=? WHERE updated_device=?", (new_id, d["device_id"]))
            keep = {r[0] for r in c.execute("SELECT gamecenter_id FROM devices WHERE account_id=? "
                                            "AND gamecenter_id IS NOT NULL", (d["account_id"],))}
            for (alias,) in c.execute("SELECT gc_id FROM gamecenter_ids WHERE account_id=?",
                                      (d["account_id"],)).fetchall():
                if alias not in keep:
                    c.execute("DELETE FROM gamecenter_ids WHERE gc_id=?", (alias,))
            c.execute("UPDATE accounts SET gamecenter_id=?, updated_at=? WHERE account_id=?",
                      (gc, _now(), d["account_id"]))
            done.append("%s -> %s" % (d["device_id"], new_id))
    return done


CLIENT_ERRORS_SCHEMA = """
CREATE TABLE IF NOT EXISTS client_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT NOT NULL, account_id TEXT,
    created_at INTEGER NOT NULL, error_tag TEXT, exception TEXT, stack_trace TEXT,
    console_log TEXT, device_type TEXT, os_version TEXT, bundle_version TEXT, raw_json TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_client_errors_device ON client_errors(device_id, id DESC);
CREATE TABLE IF NOT EXISTS game_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, device_id TEXT, ts INTEGER NOT NULL,
    event TEXT NOT NULL, level INTEGER, coins INTEGER, jelly INTEGER, xp INTEGER, detail TEXT, raw TEXT);
CREATE INDEX IF NOT EXISTS idx_game_stats_account ON game_stats(account_id, ts);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL, kind TEXT NOT NULL,
    title TEXT NOT NULL, body TEXT, link TEXT, seen INTEGER NOT NULL DEFAULT 0);
"""


def _ensure_columns() -> None:
    """Columns/tables added after v2 (idempotent)."""
    with transaction() as c:
        c.executescript(CLIENT_ERRORS_SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(devices)")}
        if "app_build" not in cols:
            c.execute("ALTER TABLE devices ADD COLUMN app_build TEXT")
        if "settings_override" not in cols:
            c.execute("ALTER TABLE devices ADD COLUMN settings_override TEXT")


def builds_compatible(a: Optional[str], b: Optional[str]) -> bool:
    """Saves can only be shared between the same game build (iOS 5.01 saves hang
    Android 4.37 at 19 %). Unknown builds are treated as compatible."""
    return not a or not b or a == b


DEFAULT_WELCOME = os.path.join(_paths.APP_DIR, "sbmi_manager", "static", "img", "welcome-default.png")


def seed_default_welcome() -> None:
    """Fresh installs start with the bundled "It works!" image as active welcome image.
    Done once (setting welcome_default_seeded), so deleting it in the web interface sticks."""
    if get_setting("welcome_default_seeded", "") or not os.path.exists(DEFAULT_WELCOME):
        return
    if not _conn().execute("SELECT 1 FROM welcome_images LIMIT 1").fetchone():
        import shutil
        os.makedirs(IMAGE_DIR, exist_ok=True)
        shutil.copy2(DEFAULT_WELCOME, os.path.join(IMAGE_DIR, "welcome-default.png"))
        add_welcome_image("It works!", "welcome-default.png", active=True)
    set_setting("welcome_default_seeded", "1")


def init() -> Dict[str, int]:
    _conn()
    try:
        _ensure_columns()
    except Exception:
        pass
    try:
        seed_default_welcome()
    except Exception:
        pass
    try:
        migrate_constant_device_ids()
    except Exception:
        pass
    try:
        backfill_save_points()
    except Exception:
        pass
    return stats()


# --------------------------------------------------------------------------
# game statistics (saveStat events of the game + one point per uploaded save)
# --------------------------------------------------------------------------

def resources_of(blob: Any) -> Dict[str, int]:
    """level (did 4), xp (5), coins (3), jelly (2) of a save."""
    out: Dict[str, int] = {}
    names = {4: "level", 5: "xp", 3: "coins", 2: "jelly"}
    try:
        for r in ((blob or {}).get("farm") or {}).get("resources") or []:
            if isinstance(r, dict) and r.get("did") in names:
                out[names[r["did"]]] = int(r.get("amount_earned", 0) + r.get("amount_purchased", 0)
                                           - r.get("amount_spent", 0))
    except Exception:
        pass
    return out


def _save_point(c: sqlite3.Connection, account_id: str, device_id: Optional[str], blob: Any, ts: int) -> None:
    r = resources_of(blob)
    if not r:
        return
    farm = (blob or {}).get("farm") or {}
    detail = "%d buildings, %d characters" % (len(farm.get("buildings") or []), len(farm.get("units") or []))
    c.execute("INSERT INTO game_stats(account_id,device_id,ts,event,level,coins,jelly,xp,detail) "
              "VALUES(?,?,?,?,?,?,?,?,?)", (account_id, device_id, ts, "save", r.get("level"),
                                             r.get("coins"), r.get("jelly"), r.get("xp"), detail))


def backfill_save_points() -> int:
    """One time: turn the kept save versions into history points."""
    if get_setting("stats_backfilled"):
        return 0
    n = 0
    with transaction() as c:
        rows = c.execute("SELECT account_id, save_json, created_at FROM save_versions WHERE created_by='client' "
                         "ORDER BY created_at").fetchall()
        for r in rows:
            try:
                _save_point(c, r[0], None, json.loads(r[1]), int(r[2]))
                n += 1
            except Exception:
                pass
    set_setting("stats_backfilled", "1")
    return n


def add_stat(account_id: Optional[str], device_id: Optional[str], ts: int, event: str,
             level=None, coins=None, jelly=None, xp=None, detail: str = "", raw: Any = None) -> None:
    with transaction() as c:
        c.execute("INSERT INTO game_stats(account_id,device_id,ts,event,level,coins,jelly,xp,detail,raw) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (account_id, device_id, int(ts), event, level, coins, jelly, xp, detail,
                   json.dumps(raw, ensure_ascii=False)[:8000] if raw is not None else None))


def list_stats(account_id: str, since: int = 0, events: Optional[List[str]] = None,
               exclude: Optional[List[str]] = None, limit: int = 5000) -> List[Dict[str, Any]]:
    q = ("SELECT id,account_id,device_id,ts,event,level,coins,jelly,xp,detail FROM game_stats "
         "WHERE account_id=? AND ts>=?")
    args: list = [account_id, int(since)]
    if events:
        q += " AND event IN (%s)" % ",".join("?" * len(events))
        args += events
    if exclude:
        q += " AND event NOT IN (%s)" % ",".join("?" * len(exclude))
        args += exclude
    q += " ORDER BY ts DESC, id DESC LIMIT %d" % int(limit)
    return [dict(r) for r in _conn().execute(q, args)]


def stat_counts(account_id: str, since: int = 0) -> Dict[str, int]:
    return {r[0]: r[1] for r in _conn().execute(
        "SELECT event, COUNT(*) FROM game_stats WHERE account_id=? AND ts>=? GROUP BY event",
        (account_id, int(since)))}


def stats_accounts() -> Dict[str, int]:
    """account_id -> time of the latest statistics row."""
    return {r[0]: r[1] for r in _conn().execute(
        "SELECT account_id, MAX(ts) FROM game_stats WHERE account_id IS NOT NULL GROUP BY account_id")}


# --------------------------------------------------------------------------
# notifications (bell in the web interface)
# --------------------------------------------------------------------------

def _notify(c: sqlite3.Connection, kind: str, title: str, body: str = "", link: str = "") -> None:
    c.execute("INSERT INTO notifications(created_at,kind,title,body,link) VALUES(?,?,?,?,?)",
              (_now(), kind, title, body, link))
    c.execute("DELETE FROM notifications WHERE id NOT IN "
              "(SELECT id FROM notifications ORDER BY id DESC LIMIT 200)")


def add_notification(kind: str, title: str, body: str = "", link: str = "") -> None:
    """kind: error | warn | device | backup | info"""
    with transaction() as c:
        _notify(c, kind, title, body, link)


def list_notifications(limit: int = 30) -> List[Dict[str, Any]]:
    return [dict(r) for r in _conn().execute(
        "SELECT * FROM notifications ORDER BY id DESC LIMIT %d" % int(limit))]


def unseen_notifications() -> Dict[str, int]:
    out = {"total": 0, "error": 0}
    for kind, n in _conn().execute("SELECT kind, COUNT(*) FROM notifications WHERE seen=0 GROUP BY kind"):
        out["total"] += n
        if kind in ("error", "warn"):
            out["error"] += n
    return out


def mark_notifications_seen() -> None:
    with transaction() as c:
        c.execute("UPDATE notifications SET seen=1 WHERE seen=0")
