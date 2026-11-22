"""OS integration: autostart, firewall rule, network addresses, install locations.

Autostart and the firewall rule exist on Windows only; on Linux they are left to the user
(systemd unit, ufw/firewalld), see README.

Everything is per user (HKCU, %LOCALAPPDATA%), so no admin rights are needed except for the
firewall rule, which asks once via the normal Windows UAC prompt.
"""
from __future__ import annotations

import ctypes
import os
import socket
import subprocess
import sys
from typing import Dict, List

from . import paths

APP_NAME = paths.APP_NAME
EXE_NAME = "SBMI Server.exe"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SBMIServer"
FW_RULE = "SBMI Server"
WEB_PORT = 8090
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def install_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", APP_NAME)


def installed_exe() -> str:
    return os.path.join(install_dir(), EXE_NAME)


def app_exe() -> str:
    """The exe to register (installed copy, or the running frozen exe)."""
    if paths.FROZEN:
        return sys.executable
    return installed_exe()


# ---------------------------------------------------------------- autostart
def autostart_enabled() -> bool:
    if not paths.WINDOWS:
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on: bool, exe: str = "") -> None:
    if not paths.WINDOWS:
        return
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, '"%s" --autostart' % (exe or app_exe()))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# ---------------------------------------------------------------- firewall
def firewall_rule_exists() -> bool:
    if not paths.WINDOWS:
        return True
    try:
        out = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=%s" % FW_RULE],
                             capture_output=True, text=True, timeout=15, creationflags=_NOWIN)
        return out.returncode == 0 and FW_RULE.lower() in out.stdout.lower()
    except Exception:
        return False


def firewall_command(exe: str = "") -> str:
    exe = exe or app_exe()
    return ('netsh advfirewall firewall delete rule name="{n}" >nul 2>&1 & '
            'netsh advfirewall firewall add rule name="{n}" dir=in action=allow program="{e}" '
            'enable=yes profile=any remoteip=localsubnet').format(n=FW_RULE, e=exe)


def request_firewall_rule(exe: str = "") -> bool:
    """Shows the Windows admin prompt (UAC) once and adds an inbound rule that only allows
    devices from the local network. Returns False if the user declined."""
    if not paths.WINDOWS:
        return False
    params = '/c ' + firewall_command(exe)
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", params, None, 0)
    return int(r) > 32


# ---------------------------------------------------------------- network
def default_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))          # no packet is sent, only picks the route
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def _adapter_names() -> Dict[str, str]:
    """IPv4 -> adapter name (best effort: PowerShell on Windows, `ip` on Linux)."""
    if not paths.WINDOWS:
        try:
            out = subprocess.run(["ip", "-o", "-4", "addr", "show"], capture_output=True, text=True,
                                 timeout=10).stdout
            res = {}
            for line in out.splitlines():          # "2: eth0    inet 192.168.1.5/24 ..."
                f = line.split()
                if len(f) > 3 and f[2] == "inet":
                    res[f[3].split("/")[0]] = f[1]
            return res
        except Exception:
            return {}
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { $_.IPAddress + '|' + $_.InterfaceAlias }"],
            capture_output=True, text=True, timeout=15, creationflags=_NOWIN).stdout
        return dict(line.strip().split("|", 1) for line in out.splitlines() if "|" in line)
    except Exception:
        return {}


def ip_candidates() -> List[Dict[str, str]]:
    """Usable LAN addresses of this PC, recommended one first."""
    ips = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except OSError:
        pass
    best = default_ip()
    ips = [best] + [i for i in ips if i != best]
    names = _adapter_names()
    out, seen = [], set()
    for ip in ips:
        if ip in seen or ip.startswith("127.") or ip.startswith("169.254."):
            continue
        seen.add(ip)
        name = names.get(ip, "")
        virtual = any(w in name.lower() for w in ("vethernet", "virtual", "vmware", "hyper-v", "wsl", "vpn",
                                                   "tailscale", "zerotier", "loopback", "docker",
                                                   "br-", "veth", "virbr", "tun"))
        out.append({"ip": ip, "name": name or "Network", "recommended": ip == best and not virtual,
                    "virtual": virtual})
    return out


def is_private_ip(ip: str) -> bool:
    return ip.startswith("192.168.") or ip.startswith("10.") or (
        ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31)
