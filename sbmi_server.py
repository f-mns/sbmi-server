#!/usr/bin/env python3
"""SBMI Server — headless mode (the Linux build "sbmi-server"; also works on Windows from source).

  sbmi-server                         game server (port 8080) + web interface (http://127.0.0.1:8090)
  sbmi-server --web-host 0.0.0.0      make the web interface reachable from other PCs (no login!)
  sbmi-server --data-dir /srv/sbmi    keep database, imported game data and keys there
  sbmi-server --no-game-server        only the web interface
  sbmi-server --proxy ...             internal: runs the game server (mitmdump + server/addon.py)
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def run_proxy(args):
    from mitmproxy.tools.main import mitmdump
    sys.argv = ["mitmdump"] + list(args)
    return mitmdump(list(args))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--proxy":
        sys.exit(run_proxy(sys.argv[2:]) or 0)

    ap = argparse.ArgumentParser(prog="sbmi-server", description="Self-hosted SpongeBob Moves In server")
    ap.add_argument("--web-host", default="127.0.0.1", help="address of the web interface (default 127.0.0.1)")
    ap.add_argument("--web-port", type=int, default=8090, help="port of the web interface (default 8090)")
    ap.add_argument("--data-dir", help="data folder (default ~/.local/share/sbmi-server)")
    ap.add_argument("--no-game-server", action="store_true", help="do not start the game server")
    a = ap.parse_args()
    if a.data_dir:
        os.environ["SBMI_DATA_DIR"] = os.path.abspath(a.data_dir)

    from sbmi_manager import paths, serverctl, storage, webapp
    storage.init()
    print("SBMI Server - data folder: %s" % paths.DATA_DIR, flush=True)

    if not a.no_game_server and storage.get_setting("server_autostart", "1") == "1":
        r = serverctl.start()
        print("Game server: %s (port %d)" % (r.get("message"), serverctl.PORT), flush=True)

    httpd = webapp.make_server(a.web_host, a.web_port)
    shown = "localhost" if a.web_host in ("127.0.0.1", "0.0.0.0") else a.web_host
    print("Web interface: http://%s:%d/" % (shown, a.web_port), flush=True)
    if a.web_host not in ("127.0.0.1", "localhost", "::1"):
        print("WARNING: the web interface has no login. Only expose it in a network you trust.", flush=True)

    done = threading.Event()

    def stop(*_):
        if done.is_set():
            return
        done.set()
        print("Stopping...", flush=True)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        httpd.serve_forever()
    finally:
        try:
            serverctl.stop()
        except Exception:
            pass


if __name__ == "__main__":
    main()
