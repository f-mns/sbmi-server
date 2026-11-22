#!/usr/bin/env python3
"""Start the SBMI manager GUI.

Usage:  python run_manager.py [--port 8090] [--no-browser]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="SBMI Server & Save Manager")
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    from sbmi_manager import storage, webapp
    counts = storage.init()
    print("Datenbank bereit:", counts, storage.stats())
    print("GUI: http://%s:%d/" % (args.host, args.port))
    webapp.run(host=args.host, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
