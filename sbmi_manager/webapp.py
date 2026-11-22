"""Flask GUI for the SBMI private server (schema v2: devices, accounts, saves)."""
from __future__ import annotations

import copy
import json
import os
import re
import socket
import sqlite3
import tempfile
import time
import webbrowser
from typing import Any, Dict

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file, url_for

from . import backup, community, events, gameimport, gamesettings, gamestats, paths, rewards, serverctl, storage, system

_HERE = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__, template_folder=os.path.join(_HERE, "templates"),
            static_folder=os.path.join(_HERE, "static"))
app.config["SECRET_KEY"] = "sbmi-local-manager"
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024


# --------------------------------------------------------------------------
# template helpers
# --------------------------------------------------------------------------

@app.template_filter("fromjson_count")
def _fromjson_count(v: Any) -> int:
    try:
        return len(json.loads(v or "{}"))
    except Exception:
        return 0


@app.template_filter("dt")
def _fmt_dt(ts: Any) -> str:
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return "—"
    if ts <= 0:
        return "—"
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))


@app.template_filter("ago")
def _fmt_ago(ts: Any) -> str:
    try:
        d = int(time.time()) - int(ts)
    except (TypeError, ValueError):
        return "—"
    if d < 90:
        return "just now"
    if d < 3600:
        return "%d min ago" % (d // 60)
    if d < 86400:
        return "%d h ago" % (d // 3600)
    return "%d d ago" % (d // 86400)


@app.template_filter("ago_future")
def _fmt_ago_future(ts: Any) -> str:
    try:
        d = int(ts) - int(time.time())
    except (TypeError, ValueError):
        return "—"
    if d < 90:
        return "in a moment"
    if d < 3600:
        return "in %d min" % (d // 60)
    if d < 86400:
        return "in %d h" % (d // 3600)
    return "in %d d" % (d // 86400)


@app.template_filter("note_en")
def note_en(note):
    """Older version notes were stored in German."""
    return re.sub(r"Wiederhergestellt aus Version (\d+)", r"Restored from version \g<1>", note or "")


@app.template_filter("short")
def _short(s: Any, n: int = 10) -> str:
    s = str(s or "")
    return s if len(s) <= n + 1 else s[:n] + "…"


def _device_view(d: Dict[str, Any]) -> Dict[str, Any]:
    d = dict(d)
    d["label"] = d.get("display_name") or d["tag"]
    save = storage.get_save(d["account_id"])
    ts = save["ts_last_save"] if save else None
    if not save:
        d["sync"] = ("none", "no server save")
    elif d.get("last_sync_ts") and int(d["last_sync_ts"]) >= int(ts):
        d["sync"] = ("ok", "up to date")
    else:
        d["sync"] = ("warn", "older than server")
    return d


def _lan_ip() -> str:
    """Address of this PC that devices use (chosen in the setup, else the default route)."""
    return (storage.get_setting("pc_ip", "") or "").strip() or system.default_ip()


_FEED_RULES = [
    (re.compile(r"UPLOAD (\S+) -> .*?coins=(\d+) jelly=(\d+)"), "💾", "{who} saved the game ({1} coins, {2} jelly)"),
    (re.compile(r"DAILY BONUS (\S+) day=(\d+) collected=False"), "📅", "{who} collected the daily bonus (day {1})"),
    (re.compile(r"SESSION (\S+) .*-> Spielstand gesendet"), "☁️", "{who} was offered the server save"),
    (re.compile(r"lookupUser (\S+) ->"), "🚀", "{who} started the game"),
    (re.compile(r"CLIENT-FEHLER (\S+) (\S+)"), "⚠️", "{who} reported a game error ({1})"),
]


def _activity(limit: int = 14):
    """Human-readable recent events from the server log (newest first)."""
    labels = {d["tag"]: (d.get("display_name") or d["tag"]) for d in storage.list_devices()}
    out, last = [], {}
    for line in serverctl.recent_log(600).splitlines():
        m0 = re.match(r"\[(\d\d:\d\d):\d\d\] (.*)", line)
        if not m0:
            continue
        when, text = m0.groups()
        for rx, icon, tpl in _FEED_RULES:
            m = rx.search(text)
            if not m:
                continue
            tag = next((g for g in m.groups() if g), "?")
            key = (icon, tag)
            if icon == "🚀" and last.get(key) == when:
                break                      # several lookups per launch -> one entry
            last[key] = when
            g = [x for x in m.groups()]
            out.append({"when": when, "icon": icon,
                        "text": tpl.format(*g, who=labels.get(tag, tag))})
            break
    return list(reversed(out))[:limit]


@app.context_processor
def inject_globals():
    return {"stats": storage.stats(), "server": serverctl.status(),
            "account_label": storage.account_label, "lan_ip": _lan_ip()}


# --------------------------------------------------------------------------
# pages
# --------------------------------------------------------------------------

def setup_done() -> bool:
    return storage.get_setting("setup_done", "") == "1"


@app.route("/")
def index():
    return redirect(url_for("dashboard") if setup_done() else url_for("setup_page"))


def _accounts_view():
    """Accounts enriched with last seen, sync warning and daily bonus streak."""
    devices = [_device_view(d) for d in storage.list_devices()]
    accounts = storage.list_accounts()
    streak = {r["account_id"]: r for r in rewards.overview()}
    for a in accounts:
        mine = [d for d in devices if d["account_id"] == a["account_id"]]
        a["bonus"] = streak.get(a["account_id"])
        seen = [d["last_seen"] for d in mine if d.get("last_seen")]
        a["last_seen"] = max(seen) if seen else None
        a["sync_warn"] = any(d["sync"][0] == "warn" for d in mine)
    return devices, accounts, streak


@app.route("/overview")
def dashboard():
    if not setup_done() and request.args.get("skip") != "1":
        return redirect(url_for("setup_page"))
    devices, accounts, streak = _accounts_view()
    cur, _ = _event_cards()
    bonus = rewards.get_config()
    waiting = [g for g in rewards.list_gifts(limit=200) if not g["delivered_at"]]
    return render_template("dashboard.html", accounts=accounts, devices=devices, current=cur,
                           bonus=bonus, bonus_today=sum(1 for r in streak.values() if r["today"]),
                           gifts_waiting=len(waiting), welcome=storage.get_active_welcome_image(),
                           activity=_activity())


@app.route("/devices")
def devices_page():
    devices = [_device_view(d) for d in storage.list_devices()]
    return render_template("devices.html", devices=devices, accounts=storage.list_accounts(),
                           errors=storage.client_error_counts())


@app.route("/device/<device_id>/errors")
def device_errors_page(device_id: str):
    dev = storage.get_device(device_id)
    if not dev:
        abort(404)
    return render_template("device_errors.html", dev=_device_view(dev),
                           reports=storage.list_client_errors(device_id, limit=100))


@app.get("/device/<device_id>/settings")
def device_settings_page(device_id: str):
    dev = storage.get_device(device_id)
    if not dev:
        abort(404)
    plat = gamesettings.platform_of(dev.get("app_build"))
    return render_template("device_settings.html", dev=_device_view(dev), platform=plat,
                           known=gamesettings.KNOWN, vals=gamesettings.values(plat, dev),
                           has_file=gamesettings.base(plat) is not None)


@app.post("/api/device/<device_id>/settings")
def api_device_settings(device_id: str):
    dev = storage.get_device(device_id)
    if not dev:
        return _err("Device not found", 404)
    plat = gamesettings.platform_of(dev.get("app_build"))
    try:
        ov = gamesettings.clean_overrides(plat, _body().get("values") or {})
    except ValueError as e:
        return _err("Invalid value: %s" % e)
    storage.update_device(device_id, settings_override=json.dumps(ov) if ov else None)
    return _ok(message=("Saved ✓ %d change%s. Restart the game twice to apply." % (len(ov), "" if len(ov) == 1 else "s"))
               if ov else "Back to defaults ✓ Restart the game twice to apply.")


@app.get("/api/client_error/<int:error_id>/raw")
def api_client_error_raw(error_id: int):
    raw = storage.get_client_error_raw(error_id)
    if raw is None:
        abort(404)
    fd, tmp = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(raw)
    return send_file(tmp, as_attachment=True, mimetype="application/json",
                     download_name="game-error-%d.json" % error_id)


@app.post("/api/client_error/<int:error_id>/delete")
def api_client_error_delete(error_id: int):
    storage.delete_client_errors(error_id=error_id)
    return _ok(message="Report deleted")


@app.post("/api/device/<device_id>/errors/clear")
def api_device_errors_clear(device_id: str):
    n = storage.delete_client_errors(device_id=device_id)
    return _ok(message="%d report(s) deleted" % n)


@app.route("/accounts")
def accounts_page():
    _, accounts, _ = _accounts_view()
    return render_template("accounts.html", accounts=accounts)


@app.route("/account/<account_id>")
def account_page(account_id: str):
    acc = storage.get_account(account_id)
    if not acc:
        abort(404)
    acc["devices"] = [_device_view(d) for d in storage.list_devices(account_id=account_id)]
    save = storage.get_save(account_id)
    bonus = next((r for r in rewards.overview() if r["account_id"] == account_id), None)
    return render_template("account.html", acc=acc, save=save, bonus=bonus,
                           gifts=rewards.list_gifts(account_id, limit=10),
                           gift_resources=rewards.GIFT_RESOURCES, packages=rewards.PACKAGES,
                           currency=storage.currency_of(save["save"]) if save else None,
                           playtime=storage.playtime_last(save["save"]) if save else None,
                           versions=storage.list_versions(account_id),
                           all_devices=storage.list_devices(),
                           save_json=json.dumps(save["save"], ensure_ascii=False, indent=1) if save else "")


@app.route("/welcome")
def welcome_page():
    return render_template("welcome.html", images=storage.list_welcome_images(),
                           active=storage.get_active_welcome_image(),
                           pending=[d for d in storage.list_devices() if d["welcome_pending"]])


@app.route("/welcome/image/<int:image_id>")
def welcome_preview(image_id: int):
    for img in storage.list_welcome_images():
        if img["id"] == image_id:
            path = os.path.join(storage.IMAGE_DIR, img["filename"])
            if os.path.exists(path):
                return send_file(path)
    abort(404)


EVENT_INFO = {
    ("micro", 17): ("🎃", "Halloween quest line with Bikini Bottom “snatchers”, Halloween decorations and costumes."),
    ("micro", 18): ("❄️", "Winter quest line “Snow Wars” (snowball fights, Christmas tasks), winter decorations and costumes."),
    ("micro", 19): ("🎂", "SpongeBob anniversary quest line with anniversary decorations."),
    ("micro", 5): ("🦸", "2014 mini event: Patrick's Barnacleboy costume quests."),
    ("micro", 6): ("🍽️", "2014 mini event: Squidward's feast quests."),
    ("micro", 13): ("🎒", "2014 event: Pearl's school party."),
    ("micro", 14): ("☀️", "2014 event: summer slump."),
    ("micro", 15): ("⛵", "2014 event: boating school chaos."),
    ("micro", 16): ("⚓", "2014 event: Mr. Krabs' navy days."),
    ("community", 0): ("💘", "Collect hearts – personal gifts plus community gifts unlocked by all players together."),
    ("community", 1): ("🏅", "Bikini Bottom Games: collect medals for personal and community gifts."),
    ("community", 3): ("🎄", "Christmas 2014: collect Christmas points for personal and community gifts."),
    ("community", 5): ("💝", "Valentine's Day: collect hearts in jobs; personal and community gifts (Ferris wheel …)."),
}
BUGGY_EVENTS = {("community", 1)}   # Bikini Bottom Games: known issues
EVENT_GROUPS = [
    ("Seasonal events", "Quest lines with dialogs, tasks and themed shop items.", "micro", (17, 18, 19)),
    ("Community collection events", "Collect hearts, medals or Christmas points via the HUD event button. Points of all players on this server are added up.",
     "community", (5, 0, 1, 3)),
    ("Classic 2014 events", "Smaller quest series from 2014.", "micro", (5, 6, 13, 14, 15, 16)),
]


def _event_cards():
    micro = {e["did"]: e for e in events.list_events()}
    comm = {c["did"]: c for c in community.overview()}
    active = events.get_active()
    groups = []
    for title, desc, kind, dids in EVENT_GROUPS:
        cards = []
        for did in dids:
            src = micro.get(did) if kind == "micro" else comm.get(did)
            if not src:
                continue
            icon, text = EVENT_INFO.get((kind, did), ("🎉", ""))
            cards.append({"kind": kind, "did": did, "label": src["label"], "icon": icon, "text": text,
                          "buggy": (kind, did) in BUGGY_EVENTS,
                          "running": bool(active and active["kind"] == kind and active["did"] == did),
                          "orig": (src["orig_start"].strftime("%Y") if kind == "micro" and src.get("orig_start")
                                   else str(src.get("start", ""))[-4:])})
        groups.append({"title": title, "desc": desc, "cards": cards})
    cur = None
    if active:
        src = micro.get(active["did"]) if active["kind"] == "micro" else comm.get(active["did"])
        icon, text = EVENT_INFO.get((active["kind"], active["did"]), ("🎉", ""))
        cur = {**active, "label": (src or {}).get("label", "#%d" % active["did"]), "icon": icon, "text": text,
               "community": comm.get(active["did"]) if active["kind"] == "community" else None,
               "days_left": (time.mktime(time.strptime(active["end"], "%Y-%m-%d")) - time.time()) // 86400 + 1}
    return cur, groups


@app.route("/events")
def events_page():
    cur, groups = _event_cards()
    permanent = [e for e in events.list_events() if e["did"] in events.PERMANENT]
    return render_template("events.html", current=cur, groups=groups, permanent=permanent,
                           today=time.strftime("%Y-%m-%d"))


@app.post("/api/events/start")
def api_events_start():
    b = _body()
    try:
        events.start_event(str(b.get("kind")), int(b.get("did")), b.get("end") or None)
    except (TypeError, ValueError) as e:
        return _err(str(e))
    return _ok()


@app.post("/api/events/stop")
def api_events_stop():
    events.stop_event()
    return _ok()


@app.post("/api/community/<int:did>/tuning")
def api_community_tuning(did: int):
    b = _body()
    try:
        community.set_tuning(did, bonus=int(b.get("bonus") or 0), multiplier=float(b.get("multiplier") or 1))
    except (TypeError, ValueError):
        return _err("Invalid numbers")
    return _ok()


@app.post("/api/community/<int:did>/reset")
def api_community_reset(did: int):
    community.reset(_body().get("account_id") or None, did)
    return _ok()


@app.route("/rewards")
def rewards_page():
    accounts = storage.list_accounts()
    return render_template("rewards.html", bonus=rewards.get_config(), streaks=rewards.overview(),
                           resources=rewards.RESOURCES, gift_resources=rewards.GIFT_RESOURCES,
                           packages=rewards.PACKAGES, gifts=rewards.list_gifts(), accounts=accounts,
                           label=storage.account_label)


@app.post("/api/rewards/daily")
def api_rewards_daily():
    b = _body()
    try:
        rewards.set_config(bool(b.get("enabled")), list(b.get("days") or []))
    except (TypeError, ValueError) as e:
        return _err(str(e))
    return _ok()


@app.post("/api/rewards/daily/reset/<account_id>")
def api_rewards_daily_reset(account_id: str):
    rewards.reset(account_id)
    return _ok()


@app.post("/api/rewards/gift")
def api_rewards_gift():
    b = _body()
    try:
        gid = rewards.send_gift(str(b.get("account_id") or ""), int(b.get("did")), int(b.get("amount")),
                                str(b.get("note") or ""))
    except (TypeError, ValueError) as e:
        return _err(str(e))
    return _ok(id=gid)


@app.post("/api/rewards/gift/<int:gift_id>/cancel")
def api_rewards_gift_cancel(gift_id: int):
    if not rewards.cancel_gift(gift_id):
        return _err("Gift was already delivered and cannot be cancelled")
    return _ok()


# --------------------------------------------------------------------------
# first-run setup assistant
# --------------------------------------------------------------------------
@app.route("/setup")
def setup_page():
    return render_template("setup.html", ips=system.ip_candidates(), pc_ip=_lan_ip(),
                           port=serverctl.PORT, frozen=paths.FROZEN, windows=paths.WINDOWS, first=not setup_done(),
                           data_dir=paths.DATA_DIR)


def _setup_status(since: int = 0) -> Dict[str, Any]:
    ip = _lan_ip()
    recent = [{"label": d.get("display_name") or d["tag"], "last_seen": d["last_seen"]}
              for d in storage.list_devices() if since and int(d.get("last_seen") or 0) >= since]
    return {"running": serverctl.is_running(), "firewall": system.firewall_rule_exists(),
            "autostart": system.autostart_enabled(), "pc_ip": ip, "private": system.is_private_ip(ip),
            "pac_url": "http://%s:%d/proxy.pac" % (ip, serverctl.PORT), "devices": recent,
            "gamedata": gameimport.status(),
            "now": int(time.time())}


@app.get("/api/setup/status")
def api_setup_status():
    return jsonify(_setup_status(int(request.args.get("since") or 0)))


@app.post("/api/setup/pc_ip")
def api_setup_pc_ip():
    ip = str(_body().get("ip") or "").strip()
    if ip and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
        return _err("That is not a valid address")
    storage.set_setting("pc_ip", ip)
    return _ok(message="Address saved ✓")


@app.post("/api/setup/firewall")
def api_setup_firewall():
    if not paths.FROZEN:
        return _err("Only available in the installed app")
    if not system.request_firewall_rule():
        return _err("Windows did not allow the change")
    return _ok(message="Confirm the Windows prompt on this PC")


@app.post("/api/setup/autostart")
def api_setup_autostart():
    if not paths.FROZEN:
        return _err("Only available in the installed app")
    system.set_autostart(bool(_body().get("on")))
    return _ok(message="Saved ✓")


@app.post("/api/setup/server")
def api_setup_server():
    r = serverctl.start() if not serverctl.is_running() else {"ok": True, "message": "Server is running ✓"}
    return jsonify(r)


def _after_game_import(r: Dict[str, Any]) -> Dict[str, Any]:
    if r.get("ok"):
        events.ORIG_CSV = (paths.game_root_file("MicroEvents.orig.csv")
                           or paths.game_file("Spreadsheets", "export", "MicroEvents.csv") or "")
        if serverctl.is_running():          # the game server reads the tables at start
            serverctl.stop()
            serverctl.start()
    r["gamedata"] = gameimport.status()
    return r


@app.post("/api/setup/gamedata")
def api_setup_gamedata():
    """Import the game tables from the user's own .ipa / .obb (path on this PC or upload)."""
    if (request.content_type or "").startswith("multipart/"):
        request.max_content_length = 6 * 1024 * 1024 * 1024     # before the body is parsed
        f = request.files.get("file")
        if not f or not f.filename:
            return _err("No file chosen")
        return jsonify(_after_game_import(gameimport.import_upload(f)))
    return jsonify(_after_game_import(gameimport.import_path(str(_body().get("path") or ""))))


@app.post("/api/setup/done")
def api_setup_done():
    storage.set_setting("setup_done", "1")
    return _ok(message="Setup finished ✓")


@app.route("/server")
def server_page():
    ip = _lan_ip()
    st = serverctl.status()
    bk = backup.settings()
    return render_template("server.html", status=st, log=serverctl.recent_log(300), lan_ip=ip,
                           pac_url="http://%s:%d/proxy.pac" % (ip, st["port"]),
                           backup=bk, backups=backup.list_backups(), backup_intervals=backup.INTERVALS,
                           backup_default_dir=backup.default_dir(), data_dir=paths.DATA_DIR,
                           backup_next=max(bk["last"] + bk["interval_h"] * 3600, int(time.time())))


@app.post("/api/backup/settings")
def api_backup_settings():
    b = _body()
    try:
        backup.save_settings(int(b.get("interval_h") or 0), int(b.get("keep") or backup.DEFAULT_KEEP),
                             str(b.get("dir") or ""))
    except (ValueError, OSError) as e:
        return _err("Could not use these settings: %s" % e)
    return _ok(message="Backup settings saved ✓")


@app.post("/api/backup/run")
def api_backup_run():
    r = backup.run_backup(manual=True)
    return _ok(message="Backup created ✓ " + r["name"]) if r["ok"] else _err("Backup failed: " + r["error"])


@app.get("/api/backup/file/<name>")
def api_backup_file(name: str):
    p = backup.backup_path(name)
    if not p:
        abort(404)
    return send_file(p, as_attachment=True, download_name=name)


# ---- notifications (bell) ----

@app.get("/api/notifications")
def api_notifications():
    return jsonify({"unseen": storage.unseen_notifications(),
                    "items": [dict(n, ago=_fmt_ago(n["created_at"])) for n in storage.list_notifications(30)]})


@app.post("/api/notifications/seen")
def api_notifications_seen():
    storage.mark_notifications_seen()
    return _ok()


# ---- statistics ----

@app.get("/stats")
def stats_page():
    accounts = storage.list_accounts()
    active = storage.stats_accounts()
    accounts.sort(key=lambda a: -(active.get(a["account_id"]) or 0))
    acc_id = request.args.get("account") or (accounts[0]["account_id"] if accounts else None)
    acc = storage.get_account(acc_id) if acc_id else None
    try:
        days = max(7, min(90, int(request.args.get("days") or 14)))
    except ValueError:
        days = 14
    data = gamestats.overview(acc_id, days) if acc else None
    return render_template("stats.html", accounts=accounts, acc=acc, data=data, days=days,
                           devices=storage.list_devices(acc_id) if acc else [])


@app.get("/api/backup")
def api_backup():
    """Consistent copy of the SQLite database (sqlite backup API, safe while running)."""
    fd, tmp = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    src = sqlite3.connect(storage.DB_PATH)
    dst = sqlite3.connect(tmp)
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    return send_file(tmp, as_attachment=True,
                     download_name="sbmi-backup-%s.sqlite3" % time.strftime("%Y%m%d-%H%M"))


@app.get("/api/account/<account_id>/export")
def api_account_export(account_id: str):
    s = storage.get_save(account_id)
    if not s:
        abort(404)
    acc = storage.get_account(account_id)
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", storage.account_label(acc))[:40] or account_id[:8]
    data = json.dumps(s["save"], ensure_ascii=False, indent=1).encode("utf-8")
    fd, tmp = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return send_file(tmp, as_attachment=True, mimetype="application/json",
                     download_name="save-%s-%s.json" % (name, time.strftime("%Y%m%d-%H%M")))


# --------------------------------------------------------------------------
# API: devices
# --------------------------------------------------------------------------

def _ok(**kw):
    return jsonify({"ok": True, **kw})


def _err(msg: str, code: int = 400):
    return jsonify({"ok": False, "error": msg}), code


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


@app.post("/api/device/<device_id>/name")
def api_device_name(device_id: str):
    storage.update_device(device_id, display_name=(str(_body().get("name") or "").strip() or None))
    return _ok()


@app.post("/api/device/<device_id>/welcome")
def api_device_welcome(device_id: str):
    storage.update_device(device_id, welcome_pending=1)
    return _ok()


@app.post("/api/device/<device_id>/unlink")
def api_device_unlink(device_id: str):
    storage.unlink_device(device_id)
    return _ok()


def _build_label(b) -> str:
    if not b:
        return "unknown version"
    plat, _, ver = b.partition("/")
    app = {"ios": "iOS app", "android": "Android app"}.get(plat, plat + " app")
    return ("Version %s (%s)" % (ver, app)) if ver else app


app.jinja_env.filters["build"] = _build_label


@app.post("/api/device/<device_id>/move")
def api_device_move(device_id: str):
    b = _body()
    target = str(b.get("account_id") or "")
    me = storage.get_device(device_id) or {}
    clash = [o for o in storage.list_devices(account_id=target)
             if not storage.builds_compatible(me.get("app_build"), o.get("app_build"))]
    if clash and not b.get("force"):
        o = clash[0]
        same_os = (me.get("app_build") or "").split("/")[0] == (o.get("app_build") or "").split("/")[0]
        return jsonify({"ok": False, "needs_confirm": True, "confirm_label": "Link anyway",
                        "warning": (
            "⚠ Different game versions!\n\n%s has game %s, but %s in that account has game %s.%s\n\n"
            "Mixing them causes problems: the older version can freeze while loading (e.g. at 19%%) "
            "when it gets the newer town, and both devices overwrite each other's save. The server "
            "will not hand a town to a different version, so each device keeps its own town.\n\n"
            "Only continue if you know what you are doing." % (
                me.get("display_name") or me.get("tag"), _build_label(me.get("app_build")),
                o.get("display_name") or o["tag"], _build_label(o.get("app_build")),
                "" if same_os else " (Android and iOS)"))})
    try:
        storage.link_device(device_id, target)
    except ValueError as e:
        return _err(str(e))
    return _ok()


@app.post("/api/device/<device_id>/delete")
def api_device_delete(device_id: str):
    storage.delete_device(device_id)
    return _ok()


# --------------------------------------------------------------------------
# API: accounts / saves
# --------------------------------------------------------------------------

def _store_manager_save(account_id: str, blob: Dict[str, Any], note: str) -> int:
    """Manager edits bump playtime.last, otherwise CreateGame sees 'identical' games and
    keeps the device's local copy. Devices then get the conflict dialog and can pick it."""
    old = storage.get_save(account_id)
    prev = storage.playtime_last(old["save"]) if old else None
    blob.setdefault("playtime", {})
    blob["playtime"]["last"] = max(int(time.time()), (prev or 0) + 1)
    return storage.store_save(account_id, blob, by="manager", note=note)


@app.post("/api/account/<account_id>/name")
def api_account_name(account_id: str):
    storage.rename_account(account_id, str(_body().get("name") or "").strip())
    return _ok()


@app.post("/api/account/<account_id>/currency")
def api_account_currency(account_id: str):
    s = storage.get_save(account_id)
    if not s:
        return _err("No save available")
    blob = copy.deepcopy(s["save"])
    want = {3: _body().get("3"), 2: _body().get("2")}
    changed = []
    for r in (blob.get("farm") or {}).get("resources") or []:
        did = r.get("did") if isinstance(r, dict) else None
        if did in want and want[did] is not None:
            target = int(want[did])
            r["amount_earned"] = target + r.get("amount_spent", 0) - r.get("amount_purchased", 0)
            changed.append(did)
    if not changed:
        return _err("Currency entries not found")
    ts = _store_manager_save(account_id, blob, "Currency changed (coins %s, jelly %s)"
                             % (want[3], want[2]))
    return _ok(ts=ts, currency=storage.currency_of(blob))


@app.post("/api/account/<account_id>/save")
def api_account_save(account_id: str):
    raw = _body().get("save")
    try:
        blob = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(blob, dict):
            raise ValueError
    except Exception:
        return _err("Invalid JSON")
    ts = _store_manager_save(account_id, blob, str(_body().get("note") or "Edited manually"))
    return _ok(ts=ts)


@app.post("/api/account/<account_id>/restore/<int:version>")
def api_account_restore(account_id: str, version: int):
    vs = [v for v in storage.list_versions(account_id, 1000) if v["version"] == version]
    if not vs:
        return _err("Version not found", 404)
    row = storage._conn().execute("SELECT save_json FROM save_versions WHERE account_id=? AND version=?",
                                  (account_id, version)).fetchone()
    ts = _store_manager_save(account_id, json.loads(row[0]), "Restored from version %d" % version)
    return _ok(ts=ts)


@app.post("/api/account/<account_id>/delete")
def api_account_delete(account_id: str):
    try:
        storage.delete_account(account_id)
    except ValueError as e:
        return _err(str(e))
    return _ok()


# --------------------------------------------------------------------------
# API: welcome message
# --------------------------------------------------------------------------

@app.post("/api/welcome/upload")
def api_welcome_upload():
    f = request.files.get("image")
    if not f or not f.filename:
        return _err("No file")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        return _err("PNG or JPG only")
    os.makedirs(storage.IMAGE_DIR, exist_ok=True)
    fname = "welcome_%d%s" % (int(time.time() * 1000), ext)
    f.save(os.path.join(storage.IMAGE_DIR, fname))
    name = (request.form.get("name") or os.path.splitext(f.filename)[0]).strip()
    iid = storage.add_welcome_image(name, fname, active=request.form.get("active") == "1")
    return redirect(url_for("welcome_page", neu=iid))


@app.post("/api/welcome/activate/<int:image_id>")
def api_welcome_activate(image_id: int):
    storage.set_welcome_image_active(image_id)
    return _ok()


@app.post("/api/welcome/deactivate")
def api_welcome_deactivate():
    storage.set_welcome_image_active(None)
    return _ok()


@app.post("/api/welcome/delete/<int:image_id>")
def api_welcome_delete(image_id: int):
    storage.delete_welcome_image(image_id)
    return _ok()


# --------------------------------------------------------------------------
# API: server
# --------------------------------------------------------------------------

@app.post("/api/server/start")
def api_server_start():
    return jsonify(serverctl.start())


@app.post("/api/server/stop")
def api_server_stop():
    return jsonify(serverctl.stop())


@app.post("/api/server/restart")
def api_server_restart():
    serverctl.stop()
    r = serverctl.start()
    if r.get("ok"):
        r["message"] = "Server restarted ✓"
    return jsonify(r)


@app.get("/api/server/status")
def api_server_status():
    return jsonify(serverctl.status())


@app.get("/api/server/log")
def api_server_log():
    return jsonify({"log": serverctl.recent_log(300)})


def make_server(host: str = "127.0.0.1", port: int = 8090):
    """Threaded WSGI server that the tray app can shut down cleanly."""
    from werkzeug.serving import make_server as _mk
    storage.init()
    backup.start()
    return _mk(host, port, app, threaded=True)


def run(host: str = "127.0.0.1", port: int = 8090, open_browser: bool = True):
    storage.init()
    backup.start()
    if open_browser:
        try:
            webbrowser.open("http://%s:%d/" % (host, port))
        except Exception:
            pass
    app.run(host=host, port=port, debug=False, use_reloader=False)
