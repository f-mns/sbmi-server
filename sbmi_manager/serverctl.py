"""Control the mitmproxy-based SBMI server process (no extra dependencies)."""
from __future__ import annotations

import os
import sys
import re
import socket
import subprocess
import time
from typing import Dict, Any

from . import paths

PORT = 8080
_PROC = None          # proxy process started by this process


def _mitmdump() -> str:
    from shutil import which
    p = which("mitmdump")
    if p:
        return p
    local = os.environ.get("LOCALAPPDATA", "")
    import glob
    for pattern in (os.path.join(local, "Python", "pythoncore-*", "Scripts", "mitmdump.exe"),
                    os.path.join(local, "Programs", "Python", "*", "Scripts", "mitmdump.exe")):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    return "mitmdump"


# Hosts the server handles (game backend + dead SDK services, same list as the PAC file in
# server/addon.py). Everything else is passed through untouched, so a device can also use a
# plain manual Wi-Fi proxy (needed on Android 5.0, whose PAC service often fails after a
# reboot: "PacManager: no proxy service") without breaking other apps' HTTPS.
HANDLED_HOSTS = ("spongebobmobileapp.com", "upsight-api.com", "upsight.com", "deltadna.net", "adjust.com",
                 "omtrdc.net", "2o7.net", "demdex.net", "adobe.com", "applovin.com", "applvn.com",
                 "vungle.com", "adcolony.com", "supersonicads.com", "ironsrc", "moatads.com",
                 "adsafeprotected.com", "helpshift.com", "crashlytics.com", "fabric.io", "facebook.com",
                 "atom-data.io")


def _ignore_regex() -> str:
    alts = "|".join(re.escape(h) for h in HANDLED_HOSTS)
    # numeric addresses / localhost = requests to this PC itself (proxy.pac, /cert): never pass through
    return r"^(?!(\d+\.\d+\.\d+\.\d+|localhost)(:\d+)?$)(?!.*(%s)).*$" % alts


def proxy_args() -> list:
    """mitmdump options shared by the dev launcher and the frozen --proxy mode."""
    return ["--listen-host", "0.0.0.0", "--listen-port", str(PORT), "-s", paths.ADDON,
            "--set", "connection_strategy=lazy",
            "--set", "ignore_hosts=" + _ignore_regex(),
            "--set", "confdir=%s" % os.path.join(paths.DATA_DIR, "mitmproxy")]


def _command() -> list:
    if paths.FROZEN:                       # the app exe itself runs mitmdump (see sbmi_app.py)
        return [sys.executable, "--proxy"] + proxy_args()
    return [_mitmdump()] + proxy_args()


def _port_open(host: str = "127.0.0.1", port: int = PORT) -> bool:
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


def _listener_pids(port: int = PORT) -> list:
    """PIDs of processes listening on the proxy port (only mitmdump / our own exe)."""
    if not paths.WINDOWS:
        try:
            out = subprocess.run(["ss", "-ltnpH", "sport = :%d" % port], capture_output=True, text=True,
                                 timeout=10).stdout
        except Exception:
            return []
        me = os.path.basename(sys.executable).lower()
        return [pid for name, pid in re.findall(r'\("([^"]+)",pid=(\d+)', out)
                if "mitmdump" in name.lower() or name.lower() in (me, me[:15])]
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
                             timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return []
    pids = set(re.findall(r"TCP\s+\S+:%d\s+\S+\s+LISTENING\s+(\d+)" % port, out))
    ok = []
    for pid in pids:
        try:
            t = subprocess.run(["tasklist", "/FI", "PID eq %s" % pid, "/NH", "/FO", "CSV"], capture_output=True,
                               text=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.lower()
        except Exception:
            continue
        if "mitmdump" in t or os.path.basename(sys.executable).lower() in t:
            ok.append(pid)
    return ok


def is_running() -> bool:
    return (_PROC is not None and _PROC.poll() is None) or _port_open()


def _migrate_ca() -> None:
    """Reuse an existing mitmproxy CA (devices that already trust it keep working)."""
    import shutil
    dst = os.path.join(paths.DATA_DIR, "mitmproxy")
    src = os.path.join(os.path.expanduser("~"), ".mitmproxy")
    if os.path.exists(os.path.join(dst, "mitmproxy-ca.pem")) or not os.path.exists(os.path.join(src, "mitmproxy-ca.pem")):
        return
    os.makedirs(dst, exist_ok=True)
    for f in os.listdir(src):
        if f.startswith("mitmproxy-"):
            shutil.copy2(os.path.join(src, f), dst)


def start() -> Dict[str, Any]:
    global _PROC
    try:
        _migrate_ca()
    except Exception:
        pass
    if is_running():
        return {"ok": False, "message": "Server is already running"}
    cmd = _command()
    if not paths.FROZEN and not os.path.exists(cmd[0]):
        return {"ok": False, "message": "mitmdump not found: %s" % cmd[0]}
    out = open(os.path.join(paths.DATA_DIR, "proxy_out.log"), "a", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _PROC = subprocess.Popen(cmd, cwd=paths.DATA_DIR, stdout=out, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=flags)
    ok = False
    for _ in range(40):          # mitmdump needs a few seconds to bind
        time.sleep(0.5)
        if _port_open():
            ok = True
            break
        if _PROC.poll() is not None:
            break
    if ok:
        return {"ok": True, "message": "Server started ✓"}
    if _port_in_use_by_other():
        return {"ok": False, "message": "Port %d is used by another program" % PORT}
    return {"ok": False, "message": "Start failed (see proxy_out.log in %s)" % paths.DATA_DIR}


def _port_in_use_by_other() -> bool:
    return _port_open() and not _listener_pids()


def stop() -> Dict[str, Any]:
    global _PROC
    n = 0
    if _PROC is not None and _PROC.poll() is None:
        _PROC.terminate()
        try:
            _PROC.wait(5)
        except Exception:
            _PROC.kill()
        n += 1
    _PROC = None
    for pid in _listener_pids():
        if paths.WINDOWS:
            subprocess.run(["taskkill", "/PID", pid, "/F", "/T"], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal
            try:
                os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
        n += 1
    time.sleep(0.5)
    return {"ok": not _port_open(), "message": "Server stopped" if n else "Server was not running"}


def recent_log(lines: int = 40) -> str:
    try:
        with open(paths.SERVER_LOG, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:])
    except Exception:
        return ""


def status() -> Dict[str, Any]:
    return {"running": is_running(), "port": PORT, "host": "0.0.0.0"}
