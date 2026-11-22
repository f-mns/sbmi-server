"""SBMI Server — Windows tray app (what the installer installs as "SBMI Server.exe").

  SBMI Server.exe               tray icon + web interface (http://127.0.0.1:8090), starts the game server
  SBMI Server.exe --autostart   same, started by Windows at login (does not open the browser)
  SBMI Server.exe --proxy ...   internal: runs the game server (mitmdump + server/addon.py)
  SBMI Server.exe --uninstall   removes the app (asks whether to keep the saved games)
"""
from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser

if getattr(sys, "frozen", False) and sys.stdout is None:      # windowed exe: no console streams
    sys.stdout = open(os.devnull, "w")
    sys.stderr = open(os.devnull, "w")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

WEB_URL = "http://127.0.0.1:8090/"


# ---------------------------------------------------------------- helpers
def _msg(text: str, title: str = "SBMI Server", flags: int = 0x40) -> int:
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x10000)   # MB_SETFOREGROUND


def _port_busy(port: int) -> bool:
    import socket
    s = socket.socket()
    s.settimeout(0.3)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def _icon_image(running: bool):
    """Sponge-coloured square with a green (running) or red (stopped) status dot."""
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((4, 6, 54, 58), radius=9, fill=(255, 226, 59), outline=(168, 118, 26), width=4)
    for x, y, r in ((16, 18, 4), (36, 28, 5), (20, 44, 4), (42, 46, 3)):
        d.ellipse((x - r, y - r, x + r, y + r), fill=(217, 162, 26))
    c = (46, 180, 80) if running else (210, 60, 50)
    d.ellipse((38, 38, 63, 63), fill=c, outline=(255, 255, 255), width=3)
    return im


# ---------------------------------------------------------------- modes
def run_proxy(args):
    """Game server process (started by serverctl with --proxy)."""
    from mitmproxy.tools.main import mitmdump
    sys.argv = ["mitmdump"] + list(args)
    return mitmdump(list(args))


def uninstall():
    from sbmi_manager import paths, serverctl, system
    if _msg("Remove SBMI Server from this PC?", flags=0x24) != 6:        # Yes/No, question
        return
    keep = _msg("Keep your saved games and settings?\n\nYes = keep them (you can reinstall later)\n"
                "No = delete everything", flags=0x24) == 6
    try:
        serverctl.stop()
    except Exception:
        pass
    import winreg
    system.set_autostart(False)
    for key in (system.UNINSTALL_KEY,):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass
    menu = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs", "SBMI Server.lnk")
    desk = os.path.join(os.path.expanduser("~"), "Desktop", "SBMI Server.lnk")
    for lnk in (menu, desk):
        try:
            os.remove(lnk)
        except OSError:
            pass
    import subprocess
    subprocess.run(["netsh", "advfirewall", "firewall", "delete", "rule", "name=%s" % system.FW_RULE],
                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    targets = ['"%s"' % system.install_dir()]
    if not keep:
        targets.append('"%s"' % paths.DATA_DIR)
    # the running exe can't delete itself: let cmd do it a moment after we exit
    cmd = "ping 127.0.0.1 -n 3 >nul & " + " & ".join("rmdir /s /q %s" % t for t in targets)
    subprocess.Popen(["cmd.exe", "/c", cmd], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                     cwd=os.environ.get("TEMP", "C:\\"))
    _msg("SBMI Server was removed." + ("\nYour saved games are kept." if keep else ""))


def run_tray(autostart: bool):
    if _port_busy(8090):                     # already running -> just show the web interface
        webbrowser.open(WEB_URL)
        return
    import pystray
    from sbmi_manager import serverctl, storage, system, webapp

    storage.init()
    httpd = webapp.make_server("127.0.0.1", 8090)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    if storage.get_setting("server_autostart", "1") == "1" and not serverctl.is_running():
        threading.Thread(target=serverctl.start, daemon=True).start()
    if not autostart or not webapp.setup_done():
        threading.Timer(1.0, lambda: webbrowser.open(WEB_URL)).start()

    state = {"running": None}

    def open_web(icon=None, item=None):
        webbrowser.open(WEB_URL)

    def open_setup(icon=None, item=None):
        webbrowser.open(WEB_URL + "setup")

    def do_start(icon, item):
        threading.Thread(target=lambda: (serverctl.start(), refresh(icon)), daemon=True).start()

    def do_stop(icon, item):
        threading.Thread(target=lambda: (serverctl.stop(), refresh(icon)), daemon=True).start()

    def do_restart(icon, item):
        threading.Thread(target=lambda: (serverctl.stop(), serverctl.start(), refresh(icon)), daemon=True).start()

    def toggle_autostart(icon, item):
        system.set_autostart(not system.autostart_enabled())

    def do_quit(icon, item):
        icon.title = "SBMI Server · stopping…"
        try:
            serverctl.stop()
        finally:
            httpd.shutdown()
            icon.stop()

    def refresh(icon):
        running = serverctl.is_running()
        if running != state["running"]:
            state["running"] = running
            icon.icon = _icon_image(running)
            icon.title = "SBMI Server · " + ("running" if running else "stopped")
            icon.update_menu()

    menu = pystray.Menu(
        pystray.MenuItem("Open web interface", open_web, default=True),
        pystray.MenuItem("Setup assistant", open_setup),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(lambda i: "● Server running" if state["running"] else "○ Server stopped", None, enabled=False),
        pystray.MenuItem("Start server", do_start, enabled=lambda i: not state["running"]),
        pystray.MenuItem("Stop server", do_stop, enabled=lambda i: bool(state["running"])),
        pystray.MenuItem("Restart server", do_restart, enabled=lambda i: bool(state["running"])),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Start with Windows", toggle_autostart, checked=lambda i: system.autostart_enabled()),
        pystray.MenuItem("Quit (stops server and web interface)", do_quit),
    )
    icon = pystray.Icon("SBMI Server", _icon_image(False), "SBMI Server · starting…", menu)

    def watcher(ic):
        ic.visible = True
        while True:
            try:
                refresh(ic)
            except Exception:
                pass
            time.sleep(2)

    icon.run(setup=lambda ic: threading.Thread(target=watcher, args=(ic,), daemon=True).start())


def main():
    args = sys.argv[1:]
    if args and args[0] == "--proxy":
        sys.exit(run_proxy(args[1:]) or 0)
    if args and args[0] == "--uninstall":
        uninstall()
        return
    run_tray(autostart="--autostart" in args)


if __name__ == "__main__":
    main()
