"""Game statistics: the saveStat / saveAnonymousStat events the game sends (SBMIAnalytics.cs) and
the history points the server takes from every uploaded save (storage._save_point).

saveStat payload: {"entries": [{"key": "<event>", "value": {meta..., "data": {player..., <objects>}}}]}
player: player_level, gold_balance, jelly_balance; objects: quest/task/character/item/costume/
chest/autoquest/iap with "name", reward with gold_amount/jelly_amount/xp_amount.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from . import storage

LABELS = {
    "save": "Saved the game",
    "anonymous_start": "Started the game",
    "session_begin": "Session started",
    "level_up": "Level up",
    "quest_completed": "Quest completed",
    "autoquest_started": "Character quest started",
    "autoquest_completed": "Character quest completed",
    "character_task_started": "Task started",
    "character_task_completed": "Task completed",
    "character_feed": "Fed a character",
    "chest_pickup": "Treasure chest picked up",
    "daily_reward": "Daily bonus collected",
    "visit_park": "Visited Patchy's Bikini Bottom",
    "costume_unlock": "Costume unlocked",
    "change_costume": "Costume changed",
    "item_placement": "Item placed",
    "jelly_confirmation": "Spent jelly",
    "purchase_complete": "Shop purchase",
}

# events that mean "a play session started" (used for the sessions per day)
SESSION_EVENTS = ("anonymous_start", "session_begin")
# events counted in the highlight tiles
HIGHLIGHTS = (("quest_completed", "Quests"), ("character_task_completed", "Tasks"),
              ("chest_pickup", "Chests"), ("character_feed", "Feedings"), ("level_up", "Level ups"))

_OBJECTS = ("quest", "autoquest", "task", "character", "costume_new", "costume", "item", "chest", "iap")


def label(event: str) -> str:
    return LABELS.get(event) or event.replace("_", " ").capitalize()


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _detail(event: str, data: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in _OBJECTS:
        o = data.get(key)
        if isinstance(o, dict) and o.get("name"):
            parts.append(str(o["name"]))
    if data.get("day_number") is not None:
        parts.append("day %s" % data["day_number"])
    if data.get("action"):
        parts.append(str(data["action"]))
    rw = data.get("reward")
    if isinstance(rw, dict):
        got = []
        for k, unit in (("gold_amount", "coins"), ("jelly_amount", "jelly"), ("xp_amount", "XP")):
            if rw.get(k):
                got.append("+%s %s" % (rw[k], unit))
        if got:
            parts.append(" ".join(got))
    return " · ".join(parts)[:300]


def record(dev: Optional[Dict[str, Any]], data_obj: Dict[str, Any]) -> int:
    """Store every entry of a saveStat/saveAnonymousStat request. Returns how many."""
    if not dev:
        return 0
    n = 0
    for e in (data_obj or {}).get("entries") or []:
        if not isinstance(e, dict) or not e.get("key"):
            continue
        val = e.get("value") if isinstance(e.get("value"), dict) else {}
        data = val.get("data") if isinstance(val.get("data"), dict) else val
        ts = _int(val.get("event_time")) or int(time.time())
        if ts > 10 ** 11:          # milliseconds
            ts //= 1000
        storage.add_stat(dev.get("account_id"), dev.get("device_id"), ts, str(e["key"]),
                         level=_int(data.get("player_level")),
                         coins=_int(data.get("gold_balance", data.get("player_coin_balance"))),
                         jelly=_int(data.get("jelly_balance", data.get("player_jelly_balance"))),
                         detail=_detail(str(e["key"]), data), raw=val)
        n += 1
    return n


def overview(account_id: str, days: int = 14) -> Dict[str, Any]:
    """Everything the statistics page shows for one account."""
    now = int(time.time())
    since = now - days * 86400
    points = list(reversed(storage.list_stats(account_id, events=["save"], limit=2000)))
    latest = points[-1] if points else None
    events = storage.list_stats(account_id, since=since, exclude=["save"], limit=5000)
    counts_all = storage.stat_counts(account_id)
    counts_win = storage.stat_counts(account_id, since)

    # per day (local time): sessions and other game events
    day_keys = [time.strftime("%Y-%m-%d", time.localtime(now - i * 86400)) for i in range(days - 1, -1, -1)]
    per_day = {k: {"day": k, "sessions": 0, "events": 0, "saves": 0} for k in day_keys}
    for r in events:
        k = time.strftime("%Y-%m-%d", time.localtime(r["ts"]))
        if k in per_day:
            per_day[k]["sessions" if r["event"] in SESSION_EVENTS else "events"] += 1
    for p in points:
        k = time.strftime("%Y-%m-%d", time.localtime(p["ts"]))
        if k in per_day:
            per_day[k]["saves"] += 1

    devs = {d["device_id"]: (d.get("display_name") or d["tag"]) for d in storage.list_devices()}
    recent = []
    for r in events[:60]:
        recent.append({**r, "label": label(r["event"]), "who": devs.get(r["device_id"], "—")})

    return {
        "latest": latest,
        "first": points[0] if points else None,
        "series": [{"t": p["ts"], "level": p["level"], "coins": p["coins"], "jelly": p["jelly"], "xp": p["xp"]}
                   for p in points],
        "per_day": [per_day[k] for k in day_keys],
        "highlights": [(lbl, counts_all.get(ev, 0), counts_win.get(ev, 0)) for ev, lbl in HIGHLIGHTS],
        "sessions_win": sum(counts_win.get(ev, 0) for ev in SESSION_EVENTS),
        "counts": sorted(((label(k), v) for k, v in counts_all.items() if k != "save"), key=lambda x: -x[1]),
        "recent": recent,
        "has_events": bool(counts_all.keys() - {"save"}),
        "days": days,
    }
