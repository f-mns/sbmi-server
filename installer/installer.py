"""SBMI Server setup — a single exe that installs the app for the current user.

The built app (PyInstaller one-folder build of sbmi_app.py) is embedded as payload.zip.
Installs to %LOCALAPPDATA%\\Programs\\SBMI Server without admin rights, creates Start menu and
desktop shortcuts, starts with Windows, registers an entry under "Installed apps" and asks
Windows once (UAC) to let devices from the home network reach the server.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time
import winreg
import zipfile

APP = "SBMI Server"
EXE = "SBMI Server.exe"
VERSION = "1.0.0"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SBMIServer"
FW_RULE = "SBMI Server"


def msg(text, flags=0x40):
    return ctypes.windll.user32.MessageBoxW(None, text, APP + " Setup", flags | 0x10000)


def install_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", APP)


def payload():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "payload.zip")


def stop_running(target):
    """Close a running SBMI Server (tray + game server) so its files can be replaced."""
    exe = os.path.join(target, EXE)
    ps = ("Get-Process | Where-Object { $_.Path -eq '%s' } | Stop-Process -Force" % exe.replace("'", "''"))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, creationflags=NOWIN)
    time.sleep(1.0)


def shortcut(lnk, target, args=""):
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{l}');$s.TargetPath='{t}';"
          "$s.Arguments='{a}';$s.WorkingDirectory='{w}';$s.IconLocation='{t},0';$s.Save()").format(
        l=lnk.replace("'", "''"), t=target.replace("'", "''"), a=args, w=os.path.dirname(target).replace("'", "''"))
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, creationflags=NOWIN)


def register(target):
    exe = os.path.join(target, EXE)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, '"%s" --autostart' % exe)
    size_kb = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(target) for f in fs) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
        for name, val in (("DisplayName", APP), ("DisplayVersion", VERSION), ("Publisher", "SBMI private server"),
                          ("DisplayIcon", exe), ("InstallLocation", target),
                          ("UninstallString", '"%s" --uninstall' % exe)):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, size_kb)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def firewall(target):
    """One UAC prompt: allow devices from the local network to reach the server."""
    exe = os.path.join(target, EXE)
    cmd = ('/c netsh advfirewall firewall delete rule name="{n}" >nul 2>&1 & '
           'netsh advfirewall firewall add rule name="{n}" dir=in action=allow program="{e}" '
           'enable=yes profile=any remoteip=localsubnet').format(n=FW_RULE, e=exe)
    return int(ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", cmd, None, 0)) > 32


def main():
    target = install_dir()
    update = os.path.exists(os.path.join(target, EXE))
    text = ("Update SBMI Server to version %s?\n\nYour saved games and settings stay as they are." % VERSION
            if update else
            "Install SBMI Server?\n\n"
            "• turns this PC into a server for SpongeBob Moves In\n"
            "• starts automatically with Windows (icon next to the clock)\n"
            "• a setup assistant opens in your browser afterwards\n\n"
            "Windows will ask once for permission so your phone can reach this PC.")
    if msg(text, 0x24) != 6:
        return
    if update:
        stop_running(target)
    tmp = target + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with zipfile.ZipFile(payload()) as z:
            z.extractall(tmp)
        if os.path.exists(target):
            old = target + ".old"
            shutil.rmtree(old, ignore_errors=True)
            os.replace(target, old)
            shutil.rmtree(old, ignore_errors=True)
        os.replace(tmp, target)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        msg("Installation failed:\n%s\n\nClose SBMI Server (tray icon → Quit) and try again." % e, 0x10)
        return
    exe = os.path.join(target, EXE)
    menu = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs", APP + ".lnk")
    shortcut(menu, exe)
    shortcut(os.path.join(os.path.expanduser("~"), "Desktop", APP + ".lnk"), exe)
    register(target)
    if not update:
        firewall(target)
    subprocess.Popen([exe], cwd=target, creationflags=0x00000008)      # DETACHED_PROCESS
    msg(("SBMI Server was updated." if update else "SBMI Server is installed.") +
        "\n\nLook for the yellow sponge icon next to the clock. Double-click it to open the web interface.")


if __name__ == "__main__":
    main()
