"""Daily bonus calendar (login reward) — server side.

The client sends customQuery `retrieveDailyBonusCalendar` once per launch (Session.GameStarting)
and shows Prefabs/GUI/Screens/DailyBonusDialog when the reply says alreadyCollected=false.
The client grants the reward itself; there is no "collect" call back to the server, so the
server books the claim when it hands out alreadyCollected=false.

Reply: {"days": [{"day": 1..7, "did": <resource did>, "value": n}, ...],
        "currentDay": <day of the streak>, "alreadyCollected": bool}
Resource DIDs (Resources.csv): 3 = coins, 2 = jelly.

Settings key "daily_bonus": {"enabled": true, "days": [{"did": 3, "value": 500}, ... 7 entries]}
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from . import storage

SETTING = "daily_bonus"
RESOURCES = {3: "Coins", 2: "Jelly"}
DEFAULT_DAYS = [{"did": 3, "value": 500}, {"did": 3, "value": 1000}, {"did": 2, "value": 2},
                {"did": 3, "value": 2000}, {"did": 2, "value": 4}, {"did": 3, "value": 4000},
                {"did": 2, "value": 10}]

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_bonus (
    account_id TEXT PRIMARY KEY, last_day TEXT NOT NULL, streak INTEGER NOT NULL,
    total_claims INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL);
"""


def _conn():
    c = storage._conn()
    c.executescript(SCHEMA)
    return c


# ---------------------------------------------------------------- config
def get_config() -> Dict[str, Any]:
    try:
        cfg = json.loads(storage.get_setting(SETTING, "") or "{}")
    except Exception:
        cfg = {}
    days = cfg.get("days") or []
    if len(days) != 7:
        days = DEFAULT_DAYS
    return {"enabled": bool(cfg.get("enabled", True)),
            "days": [{"did": int(d.get("did", 3)), "value": max(1, int(d.get("value", 1)))} for d in days]}


def set_config(enabled: bool, days: List[Dict[str, Any]]) -> None:
    if len(days) != 7:
        raise ValueError("exactly 7 days required")
    clean = []
    for d in days:
        did = int(d.get("did", 3))
        if did not in RESOURCES:
            raise ValueError("unknown reward type %s" % did)
        clean.append({"did": did, "value": max(1, min(int(d.get("value", 1)), 10 ** 7))})
    storage.set_setting(SETTING, json.dumps({"enabled": bool(enabled), "days": clean}))


# ---------------------------------------------------------------- state
def _row(account_id: str) -> Optional[Dict[str, Any]]:
    r = _conn().execute("SELECT last_day, streak, total_claims, updated_at FROM daily_bonus WHERE account_id=?",
                        (account_id,)).fetchone()
    return {"last_day": r[0], "streak": int(r[1]), "total": int(r[2]), "updated_at": int(r[3])} if r else None


def calendar(account_id: str, today: Optional[date] = None) -> Dict[str, Any]:
    """Reply for retrieveDailyBonusCalendar; books today's claim on the first call of a day."""
    cfg = get_config()
    today = today or date.today()
    days = [{"day": i + 1, "did": d["did"], "value": d["value"]} for i, d in enumerate(cfg["days"])]
    row = _row(account_id)
    if not cfg["enabled"]:
        return {"days": days, "currentDay": (row or {}).get("streak", 1) or 1, "alreadyCollected": True}
    if row and row["last_day"] == today.isoformat():
        return {"days": days, "currentDay": row["streak"], "alreadyCollected": True}
    yesterday = (today - timedelta(days=1)).isoformat()
    streak = row["streak"] + 1 if row and row["last_day"] == yesterday else 1
    if streak > 7:
        streak = 1                      # calendar starts over after day 7
    c = _conn()
    c.execute("INSERT INTO daily_bonus(account_id,last_day,streak,total_claims,updated_at) VALUES(?,?,?,1,?) "
              "ON CONFLICT(account_id) DO UPDATE SET last_day=excluded.last_day, streak=excluded.streak, "
              "total_claims=total_claims+1, updated_at=excluded.updated_at",
              (account_id, today.isoformat(), streak, int(time.time())))
    c.commit()
    return {"days": days, "currentDay": streak, "alreadyCollected": False}


def reset(account_id: str) -> None:
    """Allow the bonus again today (keeps nothing; next launch is day 1)."""
    c = _conn()
    c.execute("DELETE FROM daily_bonus WHERE account_id=?", (account_id,))
    c.commit()


def overview() -> List[Dict[str, Any]]:
    out = []
    today = date.today().isoformat()
    for r in _conn().execute("SELECT account_id, last_day, streak, total_claims FROM daily_bonus "
                             "ORDER BY last_day DESC"):
        acc = storage.get_account(r[0])
        out.append({"account_id": r[0], "label": storage.account_label(acc) if acc else r[0][:6],
                    "last_day": r[1], "streak": int(r[2]), "total": int(r[3]), "today": r[1] == today})
    return out


# ================================================================ gifts
# Delivery channel: retrieveIapPurchases (sent on every launch). The client sums all reported
# purchases per resourceType and calls ResourceManager.SetPurchasedResources(sum), i.e. it SETS
# Resource.amountPurchased (balance = earned + purchased - spent). So the server always reports
# the full cumulative list; re-sending never grants twice. A per-account baseline keeps
# whatever amount_purchased the save already had before the first gift.
GIFT_RESOURCES = {3: "Coins", 2: "Jelly"}
PACKAGES = [  # quick presets in the web UI
    {"name": "Pocket of jelly", "did": 2, "value": 10}, {"name": "Bucket of jelly", "did": 2, "value": 50},
    {"name": "Barrel of jelly", "did": 2, "value": 150}, {"name": "Bag of coins", "did": 3, "value": 5000},
    {"name": "Chest of coins", "did": 3, "value": 25000}, {"name": "Vault of coins", "did": 3, "value": 100000},
]

GIFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS gifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL, did INTEGER NOT NULL,
    amount INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL,
    delivered_at INTEGER);
CREATE TABLE IF NOT EXISTS gift_baseline (
    account_id TEXT NOT NULL, did INTEGER NOT NULL, amount INTEGER NOT NULL,
    PRIMARY KEY(account_id, did));
"""


def _gconn():
    c = storage._conn()
    c.executescript(GIFT_SCHEMA)
    return c


def _save_purchased(account_id: str) -> Dict[int, int]:
    s = storage.get_save(account_id)
    out: Dict[int, int] = {}
    try:
        for r in ((s or {}).get("save", {}).get("farm") or {}).get("resources") or []:
            if isinstance(r, dict) and r.get("did") in GIFT_RESOURCES:
                out[int(r["did"])] = int(r.get("amount_purchased") or 0)
    except Exception:
        pass
    return out


def send_gift(account_id: str, did: int, amount: int, note: str = "") -> int:
    did, amount = int(did), int(amount)
    if did not in GIFT_RESOURCES:
        raise ValueError("unknown resource %s" % did)
    if not 1 <= amount <= 10 ** 6:
        raise ValueError("amount must be 1 .. 1000000")
    if not storage.get_account(account_id):
        raise ValueError("unknown account")
    c = _gconn()
    have = {r[0] for r in c.execute("SELECT did FROM gift_baseline WHERE account_id=?", (account_id,))}
    if did not in have:
        c.execute("INSERT INTO gift_baseline(account_id,did,amount) VALUES(?,?,?)",
                  (account_id, did, _save_purchased(account_id).get(did, 0)))
    cur = c.execute("INSERT INTO gifts(account_id,did,amount,note,created_at) VALUES(?,?,?,?,?)",
                    (account_id, did, amount, note[:80], int(time.time())))
    c.commit()
    return int(cur.lastrowid)


def purchases(account_id: str) -> List[Dict[str, Any]]:
    """Cumulative purchase list for retrieveIapPurchases; marks new gifts as delivered."""
    c = _gconn()
    out = []
    for did, amount in c.execute("SELECT did, amount FROM gift_baseline WHERE account_id=? AND amount>0",
                                 (account_id,)):
        out.append({"did": int(did), "amount": int(amount), "id": "base%d" % did, "ts": 0})
    for gid, did, amount, created in c.execute(
            "SELECT id, did, amount, created_at FROM gifts WHERE account_id=? ORDER BY id", (account_id,)):
        out.append({"did": int(did), "amount": int(amount), "id": "gift%d" % gid, "ts": int(created)})
    c.execute("UPDATE gifts SET delivered_at=? WHERE account_id=? AND delivered_at IS NULL",
              (int(time.time()), account_id))
    c.commit()
    # types as SoaringPurchase.ctor reads them: productId/datetime/updateDatetime/resourceType
    # strings (resourceType is int.Parse'd), amount int, gift/valid bool
    return [{"productId": GIFT_PRODUCT[p["did"]], "resourceType": str(p["did"]), "amount": int(p["amount"]),
             "gift": True, "valid": True, "datetime": str(p["ts"]), "updateDatetime": str(p["ts"])} for p in out]


def list_gifts(account_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    q = "SELECT id, account_id, did, amount, note, created_at, delivered_at FROM gifts"
    args: tuple = ()
    if account_id:
        q += " WHERE account_id=?"
        args = (account_id,)
    out = []
    for r in _gconn().execute(q + " ORDER BY id DESC LIMIT %d" % int(limit), args):
        acc = storage.get_account(r[1])
        out.append({"id": r[0], "account_id": r[1], "label": storage.account_label(acc) if acc else r[1][:6],
                    "did": r[2], "resource": GIFT_RESOURCES.get(r[2], str(r[2])), "amount": r[3],
                    "note": r[4], "created_at": r[5], "delivered_at": r[6]})
    return out


def cancel_gift(gift_id: int) -> bool:
    """Only undelivered gifts can be cancelled (delivered ones are part of the save's total)."""
    c = _gconn()
    n = c.execute("DELETE FROM gifts WHERE id=? AND delivered_at IS NULL", (int(gift_id),)).rowcount
    c.commit()
    return n > 0


# The in-game RMT store lists exactly the products the server reports (cached in
# Documents/Soaring/Products.dat). Report the game's own base offers from IAPIdentities.csv
# (7 jelly bundles + 4 coin bags, the ".discnt" variants are sale versions) so the store looks
# as before. Gifts reuse one of these productIds: the client takes amount/resourceType from
# the purchase entry itself and only needs the productId to resolve a Purchasable.
GIFT_PRODUCT = {2: "com.mtvn.SBMI.jellybundle1", 3: "com.mtvn.SBMI.bag1"}


def _iap_rows() -> List[Dict[str, Any]]:
    import csv
    import os
    from . import paths
    p = paths.game_file("Spreadsheets", "export", "IAPIdentities.csv")
    out = []
    if not p:
        return out
    try:
        with open(p, encoding="utf-8", errors="replace", newline="") as f:
            rows = list(csv.reader(f))
    except OSError:
        return out
    h = {n: i for i, n in enumerate(rows[0])}
    for r in rows[2:]:
        if len(r) < len(h) or r[h["s:Category Name"]] != "rmt":
            continue
        code = r[h["s:IAP Code"]].strip().strip("�")
        if not code.startswith("com.mtvn.SBMI.") or ".discnt" in code:
            continue
        gold, jelly = int(r[h["i:Gold Amount"]] or -1), int(r[h["i:Jelly Amount"]] or -1)
        did, amount = (2, jelly) if jelly > 0 else (3, gold)
        out.append({"productId": code, "alias": r[h["s:Name"]], "priceTier": "1", "screenshotName": "",
                    "displayName": r[h["s:Name"]], "description": r[h["s:Description"]],
                    "amount": amount, "usdPrice": 0, "resourceType": str(did)})
    return out


def products(account_id: str) -> List[Dict[str, Any]]:
    """retrieveIapProducts: the game's base offers (see GIFT_PRODUCT)."""
    return _iap_rows()
