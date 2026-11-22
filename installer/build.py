"""Build dist/SBMI-Server-Setup.exe

    python installer/build.py              public build: no game files inside, the user imports
                                           the tables from their own .ipa / .obb (gameimport.py)
    python installer/build.py --private    also bundles the local game data (never publish that)

1. icon, 2. [--private] game data bundle (server/cdn + IAPIdentities.csv), 3. PyInstaller one-folder build of
sbmi_app.py ("SBMI Server.exe"), 4. zip it as payload, 5. PyInstaller one-file installer with the
payload inside. Output: dist/SBMI-Server-Setup.exe
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
DIST = os.path.join(ROOT, "dist")
STAGE = os.path.join(BUILD, "stage")
SEP = ";"          # PyInstaller --add-data separator on Windows


def icon(path):
    from PIL import Image, ImageDraw
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((16, 24, 216, 232), radius=36, fill=(255, 226, 59), outline=(168, 118, 26), width=14)
    for x, y, r in ((64, 72, 16), (144, 112, 20), (80, 176, 16), (168, 184, 12)):
        d.ellipse((x - r, y - r, x + r, y + r), fill=(217, 162, 26))
    d.ellipse((150, 150, 252, 252), fill=(46, 180, 80), outline=(255, 255, 255), width=12)
    im.save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


PRIVATE = "--private" in sys.argv


def stage():
    shutil.rmtree(STAGE, ignore_errors=True)
    srv = os.path.join(STAGE, "server")
    os.makedirs(srv)
    shutil.copy2(os.path.join(ROOT, "server", "addon.py"), srv)
    if not PRIVATE:
        return None, None, srv
    # private build only: the local server identity (public builds create one per installation)
    for f in ("server_cert.pem", "server_key.pem"):
        shutil.copy2(os.path.join(ROOT, "server", f), srv)
    gd = os.path.join(STAGE, "gamedata")
    shutil.copytree(os.path.join(ROOT, "server", "cdn"), gd)
    iap = os.path.join(ROOT, "ipa_extracted", "Payload", "spongebobenterprise.app", "Data", "Raw",
                       "Spreadsheets", "export", "IAPIdentities.csv")
    shutil.copy2(iap, os.path.join(gd, "Spreadsheets", "IAPIdentities.csv"))
    # original iOS settings, sent per device with the overrides from the web interface
    shutil.copy2(os.path.join(os.path.dirname(os.path.dirname(iap)), "..", "global_settings.json"),
                 os.path.join(gd, "global_settings.json"))
    # original Android 4.37 tables (sent to Android clients instead of the iOS 5.01 ones)
    ga = os.path.join(STAGE, "gamedata_android")
    obb = os.path.join(ROOT, "obb_extracted", "assets")
    rels = (["Spreadsheets/export/%s.csv" % n for n in ("Costumes", "EventItems", "Events", "ItemIdentities",
                                                         "Resources", "Sound", "Tasks", "MicroEvents")]
            + ["Quests/q_%d.json" % i for i in range(4)] + ["Sound/Music.json", "PatchyTown/game.json",
                                                                 "global_settings.json"])
    for rel in rels:
        src = os.path.join(obb, *rel.split("/"))
        if os.path.exists(src):
            dst = os.path.join(ga, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    return gd, ga, srv


def pyinstaller(*args):
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
           "--workpath", os.path.join(BUILD, "work"), "--specpath", BUILD, "--distpath", DIST] + list(args)
    print(">", " ".join(cmd[3:]))
    subprocess.run(cmd, check=True, cwd=ROOT)


def main():
    os.makedirs(BUILD, exist_ok=True)
    ico = os.path.join(BUILD, "sbmi.ico")
    icon(ico)
    gd, ga, srv = stage()
    mgr = os.path.join(ROOT, "sbmi_manager")

    # 1) the app (one folder: fast start, the game server runs as a second process of the same exe)
    pyinstaller(
        os.path.join(ROOT, "sbmi_app.py"), "--name", "SBMI Server", "--windowed", "--onedir", "--icon", ico,
        "--add-data", os.path.join(mgr, "templates") + SEP + "sbmi_manager/templates",
        "--add-data", os.path.join(mgr, "static") + SEP + "sbmi_manager/static",
        *(["--add-data", gd + SEP + "gamedata", "--add-data", ga + SEP + "gamedata_android"] if PRIVATE else []),
        "--add-data", srv + SEP + "server",
        "--collect-submodules", "sbmi_manager",
        "--collect-all", "mitmproxy", "--collect-all", "mitmproxy_rs",
        "--hidden-import", "pystray._win32",
        "--hidden-import", "cryptography.hazmat.primitives.asymmetric.padding",
        "--hidden-import", "cryptography.hazmat.primitives.serialization",
        "--hidden-import", "werkzeug.serving",
    )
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
    pyinstaller(
        os.path.join(ROOT, "installer", "installer.py"), "--name", "SBMI-Server-Setup", "--windowed", "--onefile",
        "--icon", ico, "--add-data", payload + SEP + ".",
    )
    out = os.path.join(DIST, "SBMI-Server-Setup.exe")
    print("done:", out, os.path.getsize(out) // (1024 * 1024), "MB")


if __name__ == "__main__":
    main()
