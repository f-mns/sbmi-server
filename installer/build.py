"""Build the release files. Contains no game files: users import the tables from their own copy.

    python installer/build.py

Windows -> dist/SBMI-Server-Setup.exe
    PyInstaller one-folder build of sbmi_app.py ("SBMI Server.exe", tray app), zipped as payload
    into a one-file installer (installer/installer.py).
Linux   -> dist/sbmi-server-linux-<arch>.tar.gz
    PyInstaller one-folder build of sbmi_server.py ("sbmi-server", headless) + systemd unit.
"""
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")
STAGE = os.path.join(BUILD, "stage")
WINDOWS = os.name == "nt"
SEP = ";" if WINDOWS else ":"          # PyInstaller --add-data separator


def icon(path):
    """A plain yellow sponge (same drawing as sbmi_manager/static/img/sponge.svg)."""
    from PIL import Image, ImageDraw
    s = 4                                      # draw at 4x, scale down for smooth edges
    im = Image.new("RGBA", (256 * s, 256 * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    rim, w = (138, 93, 8), 10 * s
    P = lambda pts: [(x * s, y * s) for x, y in pts]
    d.polygon(P([(24, 88), (56, 56), (232, 56), (200, 88)]), fill=(255, 240, 126), outline=rim, width=w)
    d.polygon(P([(200, 88), (232, 56), (232, 184), (200, 216)]), fill=(214, 163, 19), outline=rim, width=w)
    d.rectangle(P([(24, 88), (200, 216)]), fill=(255, 220, 42), outline=rim, width=w)
    for x, y, rx, ry in ((56, 116, 14, 12), (108, 110, 9, 8), (160, 122, 14, 12), (80, 160, 10, 9),
                         (132, 164, 7, 6), (176, 176, 10, 8), (48, 194, 8, 7), (108, 196, 12, 10)):
        d.ellipse(P([(x - rx, y - ry), (x + rx, y + ry)]), fill=(200, 152, 13))
    im = im.resize((256, 256), Image.LANCZOS)
    im.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def stage():
    shutil.rmtree(STAGE, ignore_errors=True)
    srv = os.path.join(STAGE, "server")
    os.makedirs(srv)
    shutil.copy2(os.path.join(ROOT, "server", "addon.py"), srv)
    return srv


def pyinstaller(*args):
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--workpath", os.path.join(BUILD, "work"), "--specpath", BUILD, "--distpath", DIST] + list(args)
    print(">", " ".join(cmd[3:]))
    subprocess.run(cmd, check=True, cwd=ROOT)


def common_args(srv):
    mgr = os.path.join(ROOT, "sbmi_manager")
    return [
        "--add-data", os.path.join(mgr, "templates") + SEP + "sbmi_manager/templates",
        "--add-data", os.path.join(mgr, "static") + SEP + "sbmi_manager/static",
        "--add-data", srv + SEP + "server",
        "--collect-submodules", "sbmi_manager",
        "--collect-all", "mitmproxy", "--collect-all", "mitmproxy_rs",
        "--hidden-import", "cryptography.hazmat.primitives.asymmetric.padding",
        "--hidden-import", "cryptography.hazmat.primitives.serialization",
        "--hidden-import", "werkzeug.serving",
    ]


def build_windows(srv):
    ico = os.path.join(BUILD, "sbmi.ico")
    icon(ico)
    # 1) the app (one folder: fast start, the game server runs as a second process of the same exe)
    pyinstaller(os.path.join(ROOT, "sbmi_app.py"), "--name", "SBMI Server", "--windowed", "--onedir",
                "--icon", ico, "--hidden-import", "pystray._win32", *common_args(srv))
    app_dir = os.path.join(DIST, "SBMI Server")
    # 2) payload
    payload = os.path.join(BUILD, "payload.zip")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for dp, _, files in os.walk(app_dir):
            for f in files:
                full = os.path.join(dp, f)
                z.write(full, os.path.relpath(full, app_dir))
    print("payload", os.path.getsize(payload) // (1024 * 1024), "MB")
    # 3) installer (one file)
    pyinstaller(os.path.join(ROOT, "installer", "installer.py"), "--name", "SBMI-Server-Setup", "--windowed",
                "--onefile", "--icon", ico, "--add-data", payload + SEP + ".")
    return os.path.join(DIST, "SBMI-Server-Setup.exe")


def build_linux(srv):
    pyinstaller(os.path.join(ROOT, "sbmi_server.py"), "--name", "sbmi-server", "--console", "--onedir",
                *common_args(srv))
    app_dir = os.path.join(DIST, "sbmi-server")
    for f in ("README.md", "LICENSE"):
        shutil.copy2(os.path.join(ROOT, f), app_dir)
    shutil.copy2(os.path.join(ROOT, "installer", "sbmi-server.service"), app_dir)
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
    out = os.path.join(DIST, "sbmi-server-linux-%s.tar.gz" % arch)
    with tarfile.open(out, "w:gz") as t:
        t.add(app_dir, arcname="sbmi-server")
    return out


def main():
    os.makedirs(BUILD, exist_ok=True)
    srv = stage()
    out = build_windows(srv) if WINDOWS else build_linux(srv)
    print("done:", out, os.path.getsize(out) // (1024 * 1024), "MB")


if __name__ == "__main__":
    main()
