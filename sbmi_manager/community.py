"""Community events (HUD medal button): Valentine hearts etc. — server side.

Spec: docs/COMMUNITY_EVENTS_SPEC.md. The client sends customQuery
  setEventValue  {eventDid, value}            value = its current balance of the event currency
  acquireEventGift {eventDid, giftDid, purchased, purchaseCost}
and expects the full event state back. The server decides which gifts exist, their
thresholds and unlocked/acquired flags; the client grants rewards itself.
communityValue = bonus + multiplier * SUM(max_value of all accounts)  ("everybody's score
is added together").
Per-event config lives in settings key "community_events":
  {"5": {"enabled": true, "start": "2026-11-20", "end": "2027-01-20", "bonus": 0, "multiplier": 1.0}}
"""
from __future__ import annotations

import csv
import json
import os
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from . import paths, storage

SETTING = "community_events"

SCHEMA = """
CREATE TABLE IF NOT EXISTS community_event_progress (
    account_id TEXT NOT NULL, event_did INTEGER NOT NULL, value INTEGER NOT NULL DEFAULT 0,
    max_value INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL,
    PRIMARY KEY(account_id, event_did));
CREATE TABLE IF NOT EXISTS community_event_gifts (
    account_id TEXT NOT NULL, event_did INTEGER NOT NULL, gift_did INTEGER NOT NULL,
    acquired_at INTEGER NOT NULL, purchased INTEGER NOT NULL DEFAULT 0, cost INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(account_id, event_did, gift_did));
"""

LABELS = {0: "Valentine's Day 2014", 1: "Bikini Bottom Games 2014", 2: "Bikini Bottom Games (Day 5)",
          3: "Christmas 2014", 4: "Valentine's Day 2015", 5: "Valentine's Day (2019 rerun)"}
CURRENCY = {53: "Hearts (2014)", 54: "Medals", 56: "Christmas points", 57: "Hearts"}


def _conn():
    c = storage._conn()
    c.executescript(SCHEMA)
    return c


def _src(name: str) -> Optional[str]:
    return paths.game_file("Spreadsheets", "export", name)


def _rows(name: str) -> List[List[str]]:
    p = _src(name)
    if not p:
        return []
    with open(p, encoding="utf-8", newline="") as f:
        return list(csv.reader(f))


def event_defs() -> Dict[int, Dict[str, Any]]:
    rows = _rows("Events.csv")
    if not rows:
        return {}
    h = {n: i for i, n in enumerate(rows[0])}
    out = {}
    for r in rows[2:]:
        if len(r) < len(rows[0]) or not r[h["i:did"]].strip().isdigit():
            continue
        did = int(r[h["i:did"]])
        out[did] = {"did": did, "name": r[h["s:name"]], "label": LABELS.get(did, r[h["s:name"]]),
                    "currency": int(r[h["i:Currency Type"]]), "start": r[h["s:Start Date"]],
                    "end": r[h["s:End Date"]], "cap": int(r[h["i:Lifetime Contribution Cap"]] or 0)}
    return out


def gifts(event_did: int) -> Dict[str, List[Dict[str, Any]]]:
    rows = _rows("EventItems.csv")
    out: Dict[str, List[Dict[str, Any]]] = {"individual": [], "community": []}
    if not rows:
        return out
    h = {n: i for i, n in enumerate(rows[0])}
    for r in rows[2:]:
        if len(r) < 7 or not r[h["i:Event DID"]].strip().lstrip("-").isdigit():
            continue
        if int(r[h["i:Event DID"]]) != int(event_did):
            continue
        kind = r[h["s:Type"]].strip().lower()
        if kind not in out:
            continue
        out[kind].append({"did": int(r[h["i:DID"]]), "need": int(r[h["i:Threshold"]]),
                          "name": r[h["s:Item Name"]], "type": r[h["s:Reward Type"]]})
    for k in out:
        out[k].sort(key=lambda g: g["need"])
    return out


# ---------------------------------------------------------------- config

def get_config() -> Dict[str, Dict[str, Any]]:
    try:
        return json.loads(storage.get_setting(SETTING, "{}") or "{}")
    except Exception:
        return {}


def set_tuning(event_did: int, bonus: Optional[int] = None, multiplier: Optional[float] = None) -> None:
    cfg = get_config()
    e = cfg.get(str(event_did), {})
    if bonus is not None:
        e["bonus"] = max(0, int(bonus))
    if multiplier is not None:
        e["multiplier"] = max(0.0, float(multiplier))
    cfg[str(event_did)] = e
    storage.set_setting(SETTING, json.dumps(cfg))


def enabled_events() -> Dict[int, Dict[str, Any]]:
    """The active community event (at most one, see events.get_active)."""
    from . import events
    a = events.get_active()
    if not a or a["kind"] != "community":
        return {}
    cfg = dict(get_config().get(str(a["did"]), {}))
    cfg.update({"enabled": True, "start": a["start"], "end": a["end"]})
    return {int(a["did"]): cfg}


# ---------------------------------------------------------------- state

def store_value(account_id: str, event_did: int, value: int) -> None:
    cap = (event_defs().get(event_did) or {}).get("cap") or 10 ** 7
    v = max(0, min(int(value), cap))
    c = _conn()
    c.execute("INSERT INTO community_event_progress(account_id,event_did,value,max_value,updated_at) "
              "VALUES(?,?,?,?,?) ON CONFLICT(account_id,event_did) DO UPDATE SET value=excluded.value, "
              "max_value=MAX(max_value, excluded.value), updated_at=excluded.updated_at",
              (account_id, event_did, v, v, int(time.time())))
    c.commit()


def my_value(account_id: str, event_did: int) -> int:
    r = _conn().execute("SELECT max_value FROM community_event_progress WHERE account_id=? AND event_did=?",
                        (account_id, event_did)).fetchone()
    return int(r[0]) if r else 0


def community_total(event_did: int) -> int:
    cfg = get_config().get(str(event_did), {})
    s = _conn().execute("SELECT COALESCE(SUM(max_value),0) FROM community_event_progress WHERE event_did=?",
                        (event_did,)).fetchone()[0]
    return int(int(cfg.get("bonus") or 0) + float(cfg.get("multiplier") or 1.0) * int(s))


def acquired(account_id: str, event_did: int) -> set:
    return {r[0] for r in _conn().execute(
        "SELECT gift_did FROM community_event_gifts WHERE account_id=? AND event_did=?", (account_id, event_did))}


def state(account_id: str, event_did: int) -> Dict[str, Any]:
    g = gifts(event_did)
    mine, total, got = my_value(account_id, event_did), community_total(event_did), acquired(account_id, event_did)

    def cards(lst, ref):
        return [{"giftDid": int(x["did"]), "valueNeeded": int(x["need"]),
                 "unlocked": bool(ref >= x["need"]), "acquired": bool(x["did"] in got)} for x in lst]
    # numbers must be JSON ints, flags JSON bools; both arrays always present
    return {"eventDid": int(event_did), "value": int(mine), "communityValue": int(total),
            "individualGifts": cards(g["individual"], mine), "communityGifts": cards(g["community"], total)}


def acquire(account_id: str, event_did: int, gift_did: int, purchased: bool, cost: int) -> bool:
    """Returns alreadyAcquired."""
    g = gifts(event_did)
    allg = {x["did"]: (k, x["need"]) for k in g for x in g[k]}
    if gift_did not in allg or gift_did in acquired(account_id, event_did):
        return True
    kind, need = allg[gift_did]
    ref = my_value(account_id, event_did) if kind == "individual" else community_total(event_did)
    if not purchased and ref < need:
        return True                     # refuse early claims
    c = _conn()
    c.execute("INSERT OR IGNORE INTO community_event_gifts(account_id,event_did,gift_did,acquired_at,purchased,cost) "
              "VALUES(?,?,?,?,?,?)", (account_id, event_did, gift_did, int(time.time()), int(bool(purchased)), int(cost)))
    c.commit()
    if purchased and kind == "individual":
        store_value(account_id, event_did, max(my_value(account_id, event_did), need))
    return False


def reset(account_id: Optional[str], event_did: int) -> None:
    c = _conn()
    if account_id:
        c.execute("DELETE FROM community_event_gifts WHERE account_id=? AND event_did=?", (account_id, event_did))
        c.execute("DELETE FROM community_event_progress WHERE account_id=? AND event_did=?", (account_id, event_did))
    else:
        c.execute("DELETE FROM community_event_gifts WHERE event_did=?", (event_did,))
        c.execute("DELETE FROM community_event_progress WHERE event_did=?", (event_did,))
    c.commit()


def progress_rows(event_did: int) -> List[Dict[str, Any]]:
    out = []
    for r in _conn().execute("SELECT account_id,value,max_value,updated_at FROM community_event_progress "
                             "WHERE event_did=? ORDER BY max_value DESC", (event_did,)):
        acc = storage.get_account(r[0])
        out.append({"account_id": r[0], "label": storage.account_label(acc) if acc else r[0][:6],
                    "value": r[1], "max_value": r[2], "updated_at": r[3],
                    "acquired": len(acquired(r[0], event_did))})
    return out


def overview() -> List[Dict[str, Any]]:
    cfg = get_config()
    out = []
    for did, d in sorted(event_defs().items()):
        g = gifts(did)
        if not (g["individual"] or g["community"]):
            continue
        c = cfg.get(str(did), {})
        out.append({**d, "gifts": g, "enabled": did in enabled_events(), "cfg": c,
                    "currency_label": CURRENCY.get(d["currency"], "Resource %d" % d["currency"]),
                    "total": community_total(did), "progress": progress_rows(did)})
    return out
