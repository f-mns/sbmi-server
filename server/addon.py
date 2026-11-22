"""
SBMI private server (mitmproxy addon) — v2: devices, accounts, real sync protocol.
See docs/SERVER_V2.md. Proven protocol quirks kept from v1 (docs/FINDINGS.md):
  - RC4 key = HMAC-SHA256(RSA-sk, "ra-rb"), cipher "rc4-256"
  - encrypted requests (action.value) / encrypted responses (root "d") for
    retrieveGameSession + customQuery/customQuery2
  - session custom = save OBJECT; serverTime = {"timestamp": ...}
New in v2:
  - per-connection sessions (own sid + RC4 key per handshake) -> several devices at once
  - device = deviceId, fixed Soaring identity per device, account owns the save,
    automatic linking via Game Center id
  - server timestamp per save: saveGameSession -> "datetime"; retrieveGameSession
    honours identifiers[].datetime ("list2": only send the save if it is newer)
  - welcome message (Soaring banner) only for newly registered devices
"""
import json, time, urllib.parse, os, random, base64, hmac, hashlib, sys, secrets, socket, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import importlib
from sbmi_manager import paths
paths = importlib.reload(paths)
from sbmi_manager import storage
storage = importlib.reload(storage)  # mitmdump hot-reloads only addon.py, not imported modules
storage.init()
from sbmi_manager import events
events = importlib.reload(events)
from sbmi_manager import gamesettings
gamesettings = importlib.reload(gamesettings)
from sbmi_manager import gamestats
gamestats = importlib.reload(gamestats)
from sbmi_manager import community
community = importlib.reload(community)
from sbmi_manager import rewards
rewards = importlib.reload(rewards)
from mitmproxy import http
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives import serialization

_HERE = os.path.dirname(os.path.abspath(__file__))
LOGPATH = paths.SERVER_LOG


def log(msg):
    line = "[%s] %s" % (time.strftime("%H:%M:%S"), msg)
    try:
        with open(LOGPATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# --------------------------------------------------------------------------
# PAC (Proxy Auto-Config) — so only the game's traffic goes through us.
# Set the iPhone's Wi-Fi proxy to "Auto" with URL:
#   http://<this-pc-ip>:8080/proxy.pac
# The PAC file itself is fetched directly (iOS loads it before the proxy is
# active), so serving it on this port works fine.
# --------------------------------------------------------------------------

def _local_ip() -> str:
    """Best-effort LAN IP of this PC (so the PAC works on any machine)."""
    override = (storage.get_setting("pc_ip", "") or os.environ.get("SBMI_PC_IP", "")).strip()
    if override:
        return override
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))       # no packet sent, just picks the route
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _pac() -> str:
    ip = _local_ip()
    port = 8080
    # Game backend + CDN are plain HTTP -> no certificate needed.
    # DeltaDNA is HTTPS and needs the CA; add it only if SBMI_PAC_DELTADNA=1.
    delta = ""
    if os.environ.get("SBMI_PAC_DELTADNA", "0") == "1":
        delta = ('    if (dnsDomainIs(host, ".deltadna.net"))\n'
                 '        return "PROXY %s:%d";\n' % (ip, port))
    # The dead SDK backends (Upsight, Adjust, Helpshift, ...) MUST go through us as
    # well: the addon answers them harmlessly (handle_sdk). Sent DIRECT, the game hits
    # the real, shut-down services at startup and crashed ~13 s after launch.
    sdk = "".join('        shExpMatch(host, "*%s*") ||\n' % h for h in DEAD_SDK_HOSTS
                  )
    return (
        "function FindProxyForURL(url, host) {\n"
        "    if (dnsDomainIs(host, \".spongebobmobileapp.com\") ||\n"
        "%s"
        "        host == \"spongebobmobileapp.com\")\n"
        "        return \"PROXY %s:%d\";\n"
        "%s"
        "    return \"DIRECT\";\n"
        "}\n" % (sdk, ip, port, delta)
    )


def _server_identity():
    """RSA key + self-signed certificate for the game's session handshake. Each installation
    creates its own on first start (DATA_DIR); a copy next to addon.py is used if present."""
    for d in (paths.DATA_DIR, _HERE):
        cp, kp = os.path.join(d, "server_cert.pem"), os.path.join(d, "server_key.pem")
        if os.path.exists(cp) and os.path.exists(kp):
            with open(cp) as f, open(kp, "rb") as g:
                return f.read(), g.read()
    import datetime
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, u"soaring")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime(2013, 1, 1))
            .not_valid_after(datetime.datetime(2099, 1, 1))
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    kb = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption())
    with open(os.path.join(paths.DATA_DIR, "server_key.pem"), "wb") as g:
        g.write(kb)
    with open(os.path.join(paths.DATA_DIR, "server_cert.pem"), "w") as f:
        f.write(pem)
    return pem, kb


SERVER_CERT_PEM, _kb = _server_identity()
SERVER_PRIVKEY = serialization.load_pem_private_key(_kb, password=None)

BACKEND = "spongebobmobileapp.com"
GAME_ID = "5239a9edbecd6a054f000001"
DEVICE_PASSWORD = "sbmiLocal42"
RAW_SAVE_DUMP = False      # debug: raw saveGameSession requests -> raw_save_dump.txt
REQ_DUMP = False           # debug: decrypted request dump -> server/req_dump.jsonl
WELCOME_ENABLED = True

JSON_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Connection": "close",
    "Cache-Control": "no-store, no-cache",
    "Pragma": "no-cache",
}

# --------------------------------------------------------------------------
# per-connection session state
# --------------------------------------------------------------------------
SESSIONS = {}        # sid -> {"sid","ip","ra","rb","key","device_id"}
SID_BY_IP = {}       # client ip -> latest sid
DEVICE_BY_IP = {}    # client ip -> last identified device_id
WELCOME_BY_IP = {}   # client ip -> device_id whose welcome banner is in flight


def _ip(flow):
    try:
        return flow.client_conn.peername[0]
    except Exception:
        return "?"


def session_for(flow, action_obj):
    sid = (action_obj or {}).get("sid")
    if sid and sid in SESSIONS:
        return SESSIONS[sid]
    return SESSIONS.get(SID_BY_IP.get(_ip(flow)))


# --------------------------------------------------------------------------
# crypto
# --------------------------------------------------------------------------
def _rc4(key, data):
    S = list(range(256)); j = 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) & 0xff
        S[i], S[j] = S[j], S[i]
    out = bytearray(); i = j = 0
    for b in data:
        i = (i + 1) & 0xff; j = (j + S[i]) & 0xff
        S[i], S[j] = S[j], S[i]
        out.append(b ^ S[(S[i] + S[j]) & 0xff])
    return bytes(out)


def rsa_decrypt(b64):
    return SERVER_PRIVKEY.decrypt(base64.b64decode(b64), padding.PKCS1v15())


# --------------------------------------------------------------------------
# devices / identity
# --------------------------------------------------------------------------
def _gc_id(v):
    return v if isinstance(v, str) and (v.startswith("U:") or v.startswith("G:")) else None


_IDENT_SEEN = set()


def _app_build(d, devinfo):
    """'ios/5.1.0', 'android/4.37.0' ... (platform from deviceInfo, version from appInfo)."""
    plat = devinfo.get("platform") if isinstance(devinfo, dict) else None
    app = d.get("appInfo") or (d.get("queryParameters") or {}).get("appInfo") or {}
    ver = app.get("version") if isinstance(app, dict) else None
    if not plat:
        return None
    return "%s/%s" % (plat, ver) if ver else plat
# The game's deviceInfo.deviceId/odin1 is MD5(ODIN1(MAC)). iOS returns the same placeholder MAC
# 02:00:00:00:00:00 to every app since iOS 7, and the real id (idfv) is only added when the
# game's version check reads iOS >= 6 -- it reads only the first digit, so iOS 10+ never sends
# it. Result: every current iPhone sends this same value (verified with Frida 2026-11-21).
CONSTANT_DEVICE_IDS = storage.CONSTANT_DEVICE_IDS


def identify(ctx, action_obj, data_obj):
    """Find (and register) the device for this request. Returns device dict or None."""
    d = data_obj or {}
    dev_id = gc = None
    devinfo = d.get("deviceInfo") or (d.get("queryParameters") or {}).get("deviceInfo") or {}
    if isinstance(devinfo, dict):
        dev_id = devinfo.get("deviceId") or devinfo.get("odin1")
    gc = _gc_id((action_obj or {}).get("gamecenterId")) or \
        _gc_id((d.get("queryParameters") or {}).get("playerId"))
    dev = None
    how = "-"
    raw_id = dev_id
    if dev_id and dev_id in CONSTANT_DEVICE_IDS:
        # every iOS >= 10 device sends the same id (see CONSTANT_DEVICE_IDS) -> use the
        # Game Center player instead, without Game Center the device's address in the LAN
        dev_id = ("gc:" + gc) if gc else ("ip:" + ctx["ip"])
    if dev_id:
        dev, created = storage.register_device(dev_id, gc, ctx["ip"])
        how = "deviceId" if dev_id == raw_id else dev_id.split(":", 1)[0]
        if created:
            log("DEVICE neu registriert %s tag=%s gc=%s" % (dev_id, dev["tag"], gc))
    if dev is None and (ctx["session"] or {}).get("device_id"):
        dev = storage.get_device(ctx["session"]["device_id"])      # same handshake = same phone
        how = "session"
    if dev is None and ctx.get("token"):
        dev = storage.get_device_by_token(ctx["token"])
        how = "token"
    if dev is None and DEVICE_BY_IP.get(ctx["ip"]):
        dev = storage.get_device(DEVICE_BY_IP[ctx["ip"]])
        how = "ip"
    key = (ctx["ip"], how, dev["device_id"] if dev else None, dev_id)
    if key not in _IDENT_SEEN:
        _IDENT_SEEN.add(key)
        if isinstance(devinfo, dict) and devinfo:
            log("DEVINFO ip=%s %s" % (ctx["ip"], json.dumps(devinfo, ensure_ascii=False)[:600]))
        log("IDENT ip=%s via=%s deviceId=%s gc=%s token=%s -> %s" % (
            ctx["ip"], how, (dev_id or "-")[:24], gc or "-", (ctx.get("token") or "-")[:8],
            dev["tag"] if dev else "?"))
    if dev:
        if ctx["session"] is not None:
            ctx["session"]["device_id"] = dev["device_id"]
        DEVICE_BY_IP[ctx["ip"]] = dev["device_id"]
        build = _app_build(d, devinfo)
        if build and dev.get("app_build") != build:
            storage.update_device(dev["device_id"], app_build=build)
            dev["app_build"] = build
    return dev


def user_data_for(dev):
    return {"0": dev["tag"], "1": dev["device_id"], "2": DEVICE_PASSWORD,
            "3": "tag", "4": dev["user_id"]}


def identity_fields(dev, sid):
    return {"userId": dev["user_id"], "id": dev["user_id"], "_id": dev["user_id"],
            "authToken": dev["auth_token"], "token": dev["auth_token"], "sid": sid,
            "alias": dev["tag"], "tag": dev["tag"], "fx_name": dev["tag"],
            "loginType": 0, "user_data": user_data_for(dev)}


# --------------------------------------------------------------------------
# welcome message (Soaring banner ad, docs/FINDINGS.md 2026-11-20)
# --------------------------------------------------------------------------
def _welcome():
    if not WELCOME_ENABLED:
        return None
    img = storage.get_active_welcome_image()
    if not img or not img.get("filename"):
        return None
    # banner name == AdID == download file name (<WEB_CDN><AdID>, cached on device)
    name = "welcome_%s" % img["id"]
    return {"name": name, "file": img["filename"], "path": name}


def _welcome_settings(w):
    ev = {"event_name": w["name"], "auto": False,
          "actions": [{"key": "display_banner", "value": w["name"], "display": True,
                       "quantity": 1, "priority": 1, "auto": False}]}
    return {"events": [ev]}   # settings object; never add an "encrypted" key here


def _advert_json():
    w = _welcome()
    ads = []
    if w:
        ads.append({"AdID": w["name"], "AdNumShows": 100, "AdStart": 0, "AdExpires": 0,
                    "AdStartTime": "", "AdEndTime": "", "AdType": "web",
                    "Path": w["path"], "UserData": {}, "AdLocalization": {}})
    return {"data": {"Adverts": ads}, "Adverts": ads}


def maybe_inject_welcome(data_dict, dev, ctx):
    """lookupUser is plaintext and arrives after the handshake -> the adServer call works."""
    if not dev or not dev.get("welcome_pending"):
        return
    w = _welcome()
    if not w:
        return
    data_dict["settings"] = _welcome_settings(w)
    WELCOME_BY_IP[ctx["ip"]] = dev["device_id"]
    log("WELCOME %s -> %s (%s)" % (w["file"], dev["tag"], dev["device_id"]))


# --------------------------------------------------------------------------
# saves
# --------------------------------------------------------------------------
def _session_datetime(d):
    for idt in d.get("identifiers") or []:
        if isinstance(idt, dict) and idt.get("label", "game") == "game":
            try:
                return int(idt.get("datetime"))
            except (TypeError, ValueError):
                return None
    return None


def _jelly(blob):
    cur = storage.currency_of(blob) or {}
    return cur.get("2", 0)


def _visit_session_id(d):
    for idt in d.get("identifiers") or []:
        if isinstance(idt, dict) and (idt.get("gameSessionId") or idt.get("game_session_id")):
            return idt.get("gameSessionId") or idt.get("game_session_id")
    return d.get("gameSessionId")


def retrieve_game_session(dev, d):
    vid = _visit_session_id(d)
    if PATCHY_FROM_SERVER and (vid or (dev and time.time() - VISIT_PENDING.get(dev["device_id"], 0) < 120)):
        if dev:
            VISIT_PENDING.pop(dev["device_id"], None)
        town = _patchy_town(dev) if (vid in (None, PATCHY_SESSION_ID)) else None
        now = int(time.time())
        sessions = []
        if town is not None:
            # same shape as the player's own save below, which the client loads fine
            sessions.append({"label": "game", "identifier": {"label": "game", "gameSessionId": PATCHY_SESSION_ID},
                             "sessionType": d.get("sessionType", "persistent-one-way"),
                             "gameSessionId": PATCHY_SESSION_ID, "custom": town,
                             "doorknob_balance": _jelly(town), "status": "ok", "ts_last_save": now,
                             "event_time": now, "guid": PATCHY_SESSION_ID, "device_seq_num": 0})
        log("VISIT retrieveGameSession %s -> %s" % (dev["tag"] if dev else "?",
            "Patchy's Bikini Bottom (%d Gebäude)" % len(town["farm"].get("buildings") or []) if town else "leer"))
        return {"sessions": sessions, "gameSessionId": vid or PATCHY_SESSION_ID, "ts_last_save": now if town else 0,
                "serverTime": {"timestamp": now}, "status": "ok", "success": True,
                **(identity_fields(dev, "") if dev else {})}
    dt = _session_datetime(d)
    save = storage.get_save(dev["account_id"]) if dev else None
    now = int(time.time())
    if dev:
        storage.update_device(dev["device_id"], last_sync_ts=dt)
    # "list2": only hand out the save if it is newer than the device's sync timestamp.
    # Same device after closing without upload -> ts equal -> nothing -> local game, no dialog.
    # Another device uploaded since -> newer -> save is sent -> conflict dialog / reload.
    offer = bool(save) and (dt is None or dt <= 0 or int(save["ts_last_save"]) > dt)
    if offer and dev and save.get("updated_device"):
        up = storage.get_device(save["updated_device"])
        if up and not storage.builds_compatible(up.get("app_build"), dev.get("app_build")):
            log("SESSION %s: Spielstand stammt von %s (%s), Gerät hat %s -> nicht angeboten" % (
                dev["tag"], up["tag"], up.get("app_build"), dev.get("app_build")))
            offer = False
    ts = int(save["ts_last_save"]) if save else 0
    sessions = []
    if offer:
        blob = save["save"]
        label = "game"
        sessions.append({"label": label, "identifier": {"label": label},
                         "sessionType": d.get("sessionType", "persistent-one-way"),
                         "data": blob, "custom": blob,
                         "doorknob_balance": _jelly(blob), "status": "ok",
                         "ts_last_save": ts, "event_time": int(save["event_time"]),
                         "guid": save["game_guid"], "device_seq_num": 0})
    log("SESSION %s dt=%s server_ts=%s -> %s" % (dev["tag"] if dev else "?", dt, ts,
        "Spielstand gesendet" if offer else "nichts Neueres (lokal)"))
    return {"sessions": sessions, "ts_last_save": ts,
            "serverTime": {"timestamp": now}, "status": "ok", "success": True,
            **(identity_fields(dev, "") if dev else {})}


def _text(raw):
    """Request bytes -> str. The Android 4.37 game writes localized names (e.g. German
    "Brötchen") in Latin-1/cp1252 instead of UTF-8, which made those saves unreadable."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _client_error(dev, blob):
    import gzip
    def dec(v, gz=False):
        try:
            raw = base64.b64decode(v)
            return (gzip.decompress(raw) if gz else raw).decode("utf-8", "replace")
        except Exception:
            return v
    rep = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "device": dev["tag"], "device_id": dev["device_id"],
           "error_tag": blob.get("error_tag"), "device_type": blob.get("device_type"),
           "os_version": blob.get("os_version"), "bundle_version": blob.get("bundle_version"),
           "exception": dec(blob.get("exception", "")), "stack_trace": dec(blob.get("stack_trace", "")),
           "console_log": dec(blob.get("console_log", ""), True)[-20000:],
           "keys": sorted(blob.keys())}
    try:
        storage.add_client_error(dev, rep, blob)
    except Exception as e:
        log("CLIENT-FEHLER konnte nicht gespeichert werden: %s" % e)
    log("CLIENT-FEHLER %s %s (%s, Bundle %s): %s -> NICHT als Spielstand gespeichert" % (
        dev["tag"], rep["error_tag"], rep["device_type"], rep["bundle_version"], (rep["exception"] or "")[:160]))


def save_game_session(dev, d):
    blob = None
    try:
        s0 = (d.get("sessions") or [{}])[0]
        cust = s0.get("custom") if isinstance(s0, dict) else None
        if cust:
            blob = cust[0] if isinstance(cust, list) else cust
        if blob is None and isinstance(d.get("custom"), (dict, list)):
            cust = d["custom"]
            blob = cust[0] if isinstance(cust, list) else cust
    except Exception:
        pass
    if not dev or not isinstance(blob, dict):
        log("UPLOAD ignoriert (device=%s, blob=%s)" % (dev and dev["tag"], type(blob).__name__))
        return {"status": "ok", "success": True, "saved": False}
    if "farm" not in blob:
        # On a loading error the game uploads an error report through the save channel
        # ({"exception", "stack_trace", "error_tag", ...}). Never store that as the save.
        _client_error(dev, blob)
        return {"status": "ok", "success": True, "saved": False}
    ts = storage.store_save(dev["account_id"], blob, by="client", device_id=dev["device_id"])
    storage.update_device(dev["device_id"], last_sync_ts=ts)
    cur = storage.currency_of(blob) or {}
    log("UPLOAD %s -> ts=%s coins=%s jelly=%s playtime=%s" % (
        dev["tag"], ts, cur.get("3"), cur.get("2"), storage.playtime_last(blob)))
    # Game.OnSaveGameData stores "datetime" as the device's sync timestamp
    return {"status": "ok", "success": True, "saved": True, "datetime": ts, "ts_last_save": ts}


# --------------------------------------------------------------------------
# request -> response payload
# --------------------------------------------------------------------------
def handshake(ctx, d):
    ip = ctx["ip"]
    if d.get("pk"):
        s = ctx["session"] or SESSIONS.get(SID_BY_IP.get(ip))
        if s:
            try:
                sk = rsa_decrypt(d["pk"])
                s["key"] = hmac.new(sk, ("%s-%s" % (s["ra"], s["rb"])).encode("ascii"),
                                    hashlib.sha256).digest()
            except Exception as e:
                log("HANDSHAKE FinishKey FAILED: %s" % e)
        return {"encryption": "true", "sid": s["sid"] if s else "", "finish": True, "success": True}
    if d.get("finish"):
        s = ctx["session"]
        return {"encryption": "true", "sid": s["sid"] if s else d.get("sid", ""),
                "finish": True, "success": True}
    prev = SESSIONS.get(SID_BY_IP.get(ip))
    sid = secrets.token_hex(16)
    s = {"sid": sid, "ip": ip, "ra": str(d.get("ra") or ""),
         "rb": str(random.randint(100000000, 2000000000)), "key": None,
         "device_id": (prev or {}).get("device_id") or DEVICE_BY_IP.get(ip), "t": time.time()}
    SESSIONS[sid] = s
    SID_BY_IP[ip] = sid
    for old in [k for k, v in SESSIONS.items() if time.time() - v.get("t", 0) > 3600]:
        SESSIONS.pop(old, None)
    return {"cert": SERVER_CERT_PEM, "digest": "sha256", "cipher": "rc4-256",
            "rb": s["rb"], "sid": sid}


def payload_for(name, ctx, action_obj, d):
    if name == "handshake" or any(k in d for k in ("ra", "pk")):
        return handshake(ctx, d)
    if name == "retrieveGameLinks":
        return {"links": {}, "gameLinks": {}}
    if name in ("serverTime", "retrieveServerTime"):
        now = int(time.time())
        return {"serverTime": now, "timestamp": now, "time": now, "epoch": now}

    dev = identify(ctx, action_obj, d)
    ctx["device"] = dev
    sid = (ctx["session"] or {}).get("sid", "")
    if dev is None:
        log("WARN %s ohne erkanntes Gerät (ip=%s)" % (name, ctx["ip"]))
        return {"status": "ok", "success": True}

    if name == "lookupUser":
        return {"found": True, "exists": True, **identity_fields(dev, sid)}
    if name in ("loginUser", "generateUser", "createUser", "retrieveUserProfile"):
        return {"loggedIn": True, **identity_fields(dev, sid)}
    if name == "retrieveNextAutogeneratedUserTag":
        return {"tag": dev["tag"], "userTag": dev["tag"], "nextTag": dev["tag"],
                "name": dev["tag"], "fx_name": dev["tag"], "user_data": user_data_for(dev),
                "tregister": {"loginType": 0, "password": DEVICE_PASSWORD,
                              "deviceId": dev["device_id"]}}
    if name == "retrieveGameSession":
        return retrieve_game_session(dev, d)
    if name in ("saveGameSession", "saveSession", "updateGameSession", "updateSession",
                "setGameSession"):
        return save_game_session(dev, d)
    if name == "retrieveIapPurchases":
        lst = rewards.purchases(dev["account_id"])
        log("IAP PURCHASES %s -> %d Eintraege %s" % (dev["tag"], len(lst),
            {p["resourceType"]: sum(x["amount"] for x in lst if x["resourceType"] == p["resourceType"]) for p in lst}))
        ctx["canonical"] = True
        return {"purchases": lst}
    if name == "retrieveIapProducts":
        ctx["canonical"] = True
        return {"products": rewards.products(dev["account_id"])}
    if name in ("customQuery", "customQuery2"):
        qs = d.get("queryService")
        handler = QUERY_HANDLERS.get(qs)
        if handler:
            ctx["canonical"] = True          # real data the client must parse -> data.value
            out = handler(dev, d.get("queryParameters") or {}, ctx)
            if out is not None:
                log("QUERY %s %s -> %s" % (qs, dev["tag"], json.dumps(out)[:200]))
                return out
            ctx["canonical"] = False         # handler declined -> legacy reply below
        if qs and qs != "finalizeMigration" and qs not in _QS_SEEN:
            _QS_SEEN.add(qs)
            log("QUERY unbekannt %s params=%s" % (qs, json.dumps(d.get("queryParameters"))[:300]))
        # finalizeMigration et al.: resolve immediately (stable short path, legacy format)
        return {"result": "ok", "status": "ok", "success": True, "migrated": True,
                "found": True, "kffUserId": dev["device_id"], "tag": dev["tag"], "type": 0}
    return {}


# customQuery services with real handlers (registered below / in feature modules)
QUERY_HANDLERS = {}
_QS_SEEN = set()


# ---- community events (HUD medal button), docs/COMMUNITY_EVENTS_SPEC.md
def _int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def q_set_event_value(dev, p, ctx):
    ev = _int(p.get("eventDid"), -1)
    if ev in community.enabled_events() and "value" in p:
        community.store_value(dev["account_id"], ev, _int(p.get("value")))
    return community.state(dev["account_id"], ev)


def q_acquire_event_gift(dev, p, ctx):
    already = community.acquire(dev["account_id"], _int(p.get("eventDid"), -1), _int(p.get("giftDid"), -1),
                                bool(p.get("purchased")), _int(p.get("purchaseCost")))
    return {"alreadyAcquired": bool(already)}


def q_reset_event_gifts(dev, p, ctx):
    community.reset(dev["account_id"], _int(p.get("eventDid"), -1))
    return {}


def q_daily_bonus(dev, p, ctx):
    r = rewards.calendar(dev["account_id"])
    log("DAILY BONUS %s day=%s collected=%s" % (dev.get("tag"), r["currentDay"], r["alreadyCollected"]))
    return r


# ---- Patchy's Bikini Bottom (HUD "patchy" button = visit). The game asks retrieveSessionFromUser
# and then retrieveGameSession(identifiers=[{gameSessionId}]) for the town to visit.
# iOS 5.01: without a gameSessionId it loads its bundled Raw/PatchyTown/game.json (works).
# Android 4.37: that local fallback fails ("unable to load Patchy Town"), so the server sends the
# OBB's PatchyTown/game.json. Fields that every save has but this 2014 file lacks are added,
# otherwise the network load hangs at 13 %.
VISIT_PENDING = {}      # device_id -> time of retrieveSessionFromUser
PATCHY_SESSION_ID = "patchytown"
# Off: every tested way of sending the town (with/without gameSessionId, missing fields added,
# timestamps shifted) hangs the Android 4.37 game at 13 %. Off = Android shows its own
# "unable to load Patchy Town" message and continues; iOS is unaffected (bundled town).
PATCHY_FROM_SERVER = False


def _patchy_town(dev):
    if not PATCHY_FROM_SERVER or not (dev and (dev.get("app_build") or "").startswith("android")):
        return None
    p = paths.android_file("PatchyTown/game.json")
    if not p:
        log("PATCHY game.json fehlt")
        return None
    try:
        town = json.loads(_text(open(p, "rb").read()))
    except Exception as e:
        log("PATCHY game.json Fehler: %s" % e)
        return None
    farm = town.setdefault("farm", {})
    for key, empty in (("costumes", []), ("micro_events", []), ("task_completion_counts", {})):
        if farm.get(key) is None:
            farm[key] = empty
    # The file was saved in July 2014. Loaded over the network the game first simulates all time
    # since playtime.last (rent, production, wanderers) -> 12 years for 243 buildings. Shift all
    # timestamps so that the town looks like it was saved just now.
    shift = int(time.time()) - int((town.get("playtime") or {}).get("last") or time.time())
    if shift > 0:
        _shift_times(town, shift)
    return town


_TIME_KEYS = ("last", "wts_start", "activated_time", "build_finish_time", "rent_ready_time",
              "start_time", "end_time", "finish_time", "ready_time", "time", "timestamp", "created",
              "craft_start_time", "craft_end_time", "spawn_time", "expire_time", "next_time",
              "special_restock", "general_restock", "expiration")


def _shift_times(o, shift, lo=1300000000, hi=1600000000):
    """Add `shift` to every epoch-looking int (2011..2020) under typical time keys."""
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi and (
                    k in _TIME_KEYS or k.endswith("_time") or k.endswith("_at")):
                o[k] = v + shift
            elif isinstance(v, (dict, list)):
                _shift_times(v, shift, lo, hi)
    elif isinstance(o, list):
        for v in o:
            if isinstance(v, (dict, list)):
                _shift_times(v, shift, lo, hi)


def q_session_from_user(dev, p, ctx):
    if _patchy_town(dev) is None:
        return None             # iOS: legacy reply, the game uses its bundled town
    VISIT_PENDING[dev["device_id"]] = time.time()
    log("VISIT %s -> Patchy's Bikini Bottom vom Server" % dev["tag"])
    # success:false makes the Android game load the town through the normal session request
    # (tested); with a gameSessionId it takes another path that hangs at 13 %.
    return {"success": False}


QUERY_HANDLERS["retrieveSessionFromUser"] = q_session_from_user
QUERY_HANDLERS["retrieveDailyBonusCalendar"] = q_daily_bonus
QUERY_HANDLERS.update({"setEventValue": q_set_event_value, "getEventValue": q_set_event_value,
                       "acquireEventGift": q_acquire_event_gift, "resetEventGifts": q_reset_event_gifts})


ENCRYPTED_RESPONSES = ("retrieveGameSession", "customQuery", "customQuery2", "saveGameSession",
                       "retrieveIapPurchases", "retrieveIapProducts")
CANONICAL_ENCRYPTED = ("saveGameSession", "retrieveGameSession")   # data.value format (see build())


def build(name, ctx, action_obj, data_obj):
    fields = payload_for(name, ctx, action_obj, data_obj or {})
    act = {"name": name, "gameId": GAME_ID}
    if name == "handshake" or any(k in (data_obj or {}) for k in ("ra", "pk")):
        return {"action": act, "data": dict(fields)}
    if name == "lookupUser":
        lookup = {k: fields.get(k) for k in ("found", "user_data", "fx_name", "userId",
                                              "authToken", "tag") if k in fields}
        maybe_inject_welcome(lookup, ctx.get("device"), ctx)
        return {"action": act, "data": lookup}
    now = int(time.time())
    ts = {"serverTime": now, "timestamp": now, "time": now,
          "serverTimeMillis": now * 1000, "epoch": now}
    fields = {**ts, **fields}
    key = (ctx["session"] or {}).get("key")
    if name in ENCRYPTED_RESPONSES:
        if key:
            if name in CANONICAL_ENCRYPTED or ctx.get("canonical"):
                # SoaringModule.DecryptCall@0x107CE8C reads root.data.value (base64 RC4);
                # Web_Callback_Handler then takes decrypted["data"] as moduleData.data.
                body = dict(fields)
                body["serverTime"] = {"timestamp": now}   # ExtractTimestamp casts to dict
                plain = json.dumps({"data": body}, separators=(",", ":")).encode("utf-8")
                return {"action": act, "data": {"value": base64.b64encode(_rc4(key, plain)).decode("ascii")},
                        "sid": ctx["session"]["sid"]}
            plain = json.dumps(fields, separators=(",", ":")).encode("utf-8")
            return {"action": act, "d": base64.b64encode(_rc4(key, plain)).decode("ascii"),
                    "sid": ctx["session"]["sid"]}
        log("ERROR: %s ohne Session-Key (ip=%s)" % (name, ctx["ip"]))
    env = {"action": act, "data": dict(fields), **ts}
    env.update(fields)
    return env


# --------------------------------------------------------------------------
# non-game hosts / CDN
# --------------------------------------------------------------------------
DEAD_SDK_HOSTS = (
    "upsight-api.com", "upsight.com", "deltadna.net", "adjust.com",
    "omtrdc.net", "2o7.net", "demdex.net", "adobe.com", "applovin.com",
    "applvn.com", "vungle.com", "adcolony.com", "supersonicads.com",
    "ironsrc", "moatads.com", "adsafeprotected.com", "helpshift.com",
    "crashlytics.com", "fabric.io", "facebook.com", "atom-data.io",
)


def handle_sdk(host, flow):
    body = "{}"
    if "upsight" in host:
        body = json.dumps({"config": {}, "content": {}, "sdk": {"enabled": False}})
    flow.response = http.Response.make(200, body.encode("utf-8"), JSON_HEADERS)


def handle_welcome_http(flow, clean_path):
    """advert.json + banner image on the Soaring ad server (WEB_CDN). True if handled."""
    ip = _ip(flow)
    if clean_path.endswith("advert.json"):
        body = json.dumps(_advert_json())
        flow.response = http.Response.make(200, body.encode("utf-8"), JSON_HEADERS)
        # banner chain is running on this device (image may come from the device cache,
        # so the image download is not a reliable "shown" signal) -> mark as done
        did = WELCOME_BY_IP.pop(ip, None)
        if did:
            storage.update_device(did, welcome_pending=0)
        log("WELCOME advert.json für Gerät %s -> erledigt" % did)
        return True
    w = _welcome()
    if w and clean_path.endswith("/" + w["path"]):
        fp = os.path.join(storage.IMAGE_DIR, w["file"])
        try:
            data = open(fp, "rb").read()
            ctype = "image/jpeg" if fp.lower().endswith((".jpg", ".jpeg")) else "image/png"
            flow.response = http.Response.make(200, data, {"Content-Type": ctype,
                                                           "Connection": "close"})
            log("WELCOME Bild %s (%d B) ausgeliefert" % (w["file"], len(data)))
        except Exception as e:
            log("WELCOME Bild-Fehler %s" % e)
            flow.response = http.Response.make(404, b"", {})
        return True
    return False


def cdn_files():
    """Files the CDN manifest offers to the client: {name: (md5, bytes)}."""
    files = {}
    try:
        for e in events.cdn_entries():
            files[e["name"]] = (e["md5"], e["data"])
    except Exception as ex:
        log("CDN events err %s" % ex)
    return files


IOS_MANIFEST = 45          # iOS 5.01.00 asks for manifest_version45.json -> patched 5.01 tables
_ANDROID_CACHE = {}


def android_files(names):
    """Original Android 4.37 files for the names we patch on iOS: sent to Android clients so
    they replace any iOS tables they cached earlier (those crashed the game at 4 %)."""
    out = {}
    for name in names:
        if name not in _ANDROID_CACHE:
            p = paths.android_file(name)
            if p:
                data = open(p, "rb").read()
                _ANDROID_CACHE[name] = (hashlib.md5(data).hexdigest(), data)
            else:
                _ANDROID_CACHE[name] = None
        if _ANDROID_CACHE[name]:
            out[name] = _ANDROID_CACHE[name]
    return out


GS_BY_MD5 = {}      # md5 -> bytes of every global_settings.json variant offered (for the download)


def _cdn_device(flow):
    """CDN requests carry no device id: identify the device by its address."""
    ip = _ip(flow)
    try:
        if ip in DEVICE_BY_IP:
            dev = storage.get_device(DEVICE_BY_IP[ip])
            if dev:
                return dev
        return storage.get_device_by_ip(ip)
    except Exception:
        return None


def settings_file(dev, platform):
    """global_settings.json for this device and build (sbmi_manager/gamesettings.py): the original
    of the build + server defaults (Android: offline_mode_visit_friends for Patchy) + the
    device's overrides from the web interface. {} if the original file is missing."""
    try:
        f = gamesettings.file_for(dev, platform)
    except Exception as e:
        log("global_settings Fehler: %s" % e)
        return {}
    if not f:
        return {}
    GS_BY_MD5[f[0]] = f[1]
    return {"global_settings.json": f}


def _manifest_version(clean):
    m = re.search(r"manifest_version(\d+)", clean)
    return int(m.group(1)) if m else IOS_MANIFEST


def handle_cdn(flow, clean):
    files = cdn_files()
    andr = android_files(list(files))
    dev = _cdn_device(flow)
    files.update(settings_file(dev, "ios"))
    andr.update(settings_file(dev, "android"))
    for md5, data in GS_BY_MD5.items():
        if md5 in clean:
            return _send_cdn(flow, "global_settings.json", md5, data, clean)
    # downloads: by md5 first (unique per variant), then by name (iOS variant)
    for fset in (files, andr):
        for name, (md5, data) in fset.items():
            if md5 in clean:
                return _send_cdn(flow, name, md5, data, clean)
    for name, (md5, data) in files.items():
        if clean.endswith("/" + name) or clean.endswith("/" + name.split("/")[-1]):
            return _send_cdn(flow, name, md5, data, clean)
    if "manifest" in clean:
        ver = _manifest_version(clean)
        if ver == IOS_MANIFEST:
            offer, kind = files, "iOS 5.01 (gepatcht)"
        elif ver == paths.ANDROID_MANIFEST:
            offer, kind = andr, "Android 4.37 (Original)"
        else:
            offer, kind = {}, "unbekannte Version, nichts"
        # The version must only change when the content changes: a new version on every
        # check (it used to be time.time()) made the game "patch" and reload every ~5 minutes.
        contents = sorted(({"d": md5, "n": name} for name, (md5, _d) in offer.items()), key=lambda c: c["n"])
        digest = hashlib.md5("|".join(c["n"] + ":" + c["d"] for c in contents).encode("utf-8")).hexdigest()
        man = {"source": "http://assets.spongebobmobileapp.com" + clean,
               "version": 1000000 + int(digest[:7], 16) % 900000000,
               "contents": contents,
               "commit": digest + digest[:8]}
        flow.response = http.Response.make(200, json.dumps(man).encode("utf-8"), JSON_HEADERS)
        log("CDN Manifest %s [%s] %s -> %d Dateien%s" % (
            clean, kind, (dev or {}).get("tag", "Gerät unbekannt"), len(contents),
            (", Einstellungen: " + ", ".join(sorted(gamesettings.overrides(dev)))) if gamesettings.overrides(dev) else ""))
        return
    log("CDN unbekannt %s" % clean)
    flow.response = http.Response.make(
        200, json.dumps({"files": [], "manifest": [], "version": 45, "assets": []}).encode("utf-8"),
        JSON_HEADERS)


def _send_cdn(flow, name, md5, data, clean):
    ctype = "application/json" if name.endswith(".json") else "text/plain; charset=utf-8"
    flow.response = http.Response.make(200, data, {"Content-Type": ctype, "Connection": "close"})
    log("CDN Datei %s (%s, %d B) via %s" % (name, md5[:8], len(data), clean))


# --------------------------------------------------------------------------
# mitmproxy hook
# --------------------------------------------------------------------------
QUIET = ("saveStat", "saveAnonymousStat")


_CONNECT_SEEN = set()


def http_connect(flow: http.HTTPFlow):
    """HTTPS tunnels (the dead SDK services). They are intercepted with the mitmproxy CA and
    answered by handle_sdk; refusing them (tested) or a TLS error crashes the game ~6 s after
    launch, so every device has to install and trust the CA (setup assistant, /cert)."""
    host = flow.request.host
    if host not in _CONNECT_SEEN:
        _CONNECT_SEEN.add(host)
        log("CONNECT %s" % host)


def tls_failed_client(data):
    """The device rejected our certificate -> CA not installed/trusted (shown in the setup)."""
    try:
        ip = data.context.client.peername[0]
        sni = data.conn.sni or "?"
    except Exception:
        ip, sni = "?", "?"
    log("TLS-FAIL %s von %s (Zertifikat auf dem Gerät nicht vertraut)" % (sni, ip))
    try:
        storage.set_setting("tls_fail_last", json.dumps({"ip": ip, "host": sni, "ts": int(time.time())}))
    except Exception:
        pass


def _ca_pem():
    p = os.path.join(paths.DATA_DIR, "mitmproxy", "mitmproxy-ca-cert.pem")
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def request(flow: http.HTTPFlow):
    host = flow.request.host
    path = flow.request.path
    clean = path.split("?")[0]
    # PAC config: deliver the auto-proxy script. Must be handled before any
    # host filtering (the PAC is fetched from this very port).
    if clean == "/proxy.pac":
        flow.response = http.Response.make(
            200, _pac().encode("utf-8"),
            {"Content-Type": "application/x-ns-proxy-autoconfig",
             "Cache-Control": "no-store"})
        log("PAC delivered (proxy IP %s)" % _local_ip())
        return
    if clean in ("/cert", "/cert.pem", "/sbmi-server.pem") and BACKEND not in host:
        pem = _ca_pem()
        if pem:
            flow.response = http.Response.make(200, pem, {
                "Content-Type": "application/x-x509-ca-cert",
                "Content-Disposition": 'attachment; filename="SBMI-Server.pem"', "Cache-Control": "no-store"})
            log("CERT delivered to %s" % _ip(flow))
        else:
            flow.response = http.Response.make(404, b"certificate not created yet", {})
        return
    if handle_welcome_http(flow, clean):
        return
    if BACKEND not in host:
        if any(h in host for h in DEAD_SDK_HOSTS):
            handle_sdk(host, flow)
        return
    if "/sgp" not in path:
        handle_cdn(flow, clean)
        return

    raw = flow.request.get_text(strict=False) or ""
    if RAW_SAVE_DUMP and "saveGameSession" in raw[:4000]:
        try:
            with open(os.path.join(paths.DATA_DIR, "raw_save_dump.txt"), "a", encoding="utf-8") as f:
                f.write("%s %s %s len=%d%s%s%s%s" % (time.strftime("%H:%M:%S"), _ip(flow),
                        dict(flow.request.headers), len(raw), chr(10), raw[:3000], chr(10), chr(10)))
        except Exception:
            pass
    name = "?"; parsed = None
    try:
        dj = urllib.parse.parse_qs(raw, keep_blank_values=True).get("data", [None])[0]
        if dj:
            parsed = json.loads(dj)
            name = parsed.get("action", {}).get("name", "?")
    except Exception as e:
        log("PARSE-ERR %s" % e)
    wire_name = name
    if name.endswith("UsingEncryption"):
        name = name[:-len("UsingEncryption")]

    action_obj = (parsed or {}).get("action", {}) or {}
    ctx = {"ip": _ip(flow), "session": session_for(flow, action_obj), "token": None, "device": None}
    data_obj = (parsed or {}).get("data", {}) or {}
    if action_obj.get("value"):
        key = (ctx["session"] or {}).get("key")
        if key:
            try:
                inner = json.loads(_text(_rc4(key, base64.b64decode(action_obj["value"]))))
                if isinstance(inner, dict):
                    data_obj = inner.get("data", inner) or {}
                    ctx["token"] = (inner.get("action") or {}).get("authToken")
            except Exception as e:
                log("REQ-DECRYPT-ERR %s %s" % (name, e))
        else:
            log("REQ %s verschlüsselt, aber keine Session (ip=%s)" % (name, ctx["ip"]))
    ctx["token"] = ctx["token"] or action_obj.get("authToken")

    if REQ_DUMP and name not in QUIET:
        try:
            with open(os.path.join(paths.DATA_DIR, "req_dump.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%H:%M:%S"), "ip": ctx["ip"], "name": wire_name,
                                    "action": {k: v for k, v in action_obj.items() if k != "value"},
                                    "data": data_obj}, ensure_ascii=False)[:4000] + chr(10))
        except Exception:
            pass

    try:
        out_obj = build(name, ctx, action_obj, data_obj)
    except Exception as e:
        import traceback
        log("ERROR build %s: %s\n%s" % (name, e, traceback.format_exc()))
        out_obj = {"action": {"name": name, "gameId": GAME_ID}, "data": {"status": "ok"}}
    if isinstance(out_obj.get("action"), dict):
        out_obj["action"]["name"] = wire_name
    if name in QUIET:          # game statistics -> statistics page
        try:
            gamestats.record(ctx.get("device"), data_obj)
        except Exception as e:
            log("STAT Fehler: %s" % e)
    out = json.dumps(out_obj)
    flow.response = http.Response.make(200, out.encode("utf-8"), JSON_HEADERS)
    if name not in QUIET:
        dev = ctx.get("device")
        log("%s %s%s -> %d B" % (name, (dev or {}).get("tag", "-"),
                                 " [ENC]" if "d" in out_obj else "", len(out)))


log("==== addon v2 geladen: %s ====" % storage.stats())
