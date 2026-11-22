# SBMI Server

An unofficial, self-hosted replacement server for the mobile game **SpongeBob Moves In** (iOS / Android),
whose official online services were shut down in 2021. Run it on a Windows PC in your home network and
your own copy of the game can save, sync between devices and use events, daily bonus and gifts again.

> **Unofficial fan project.** Not affiliated with, endorsed or sponsored by Nickelodeon, Paramount,
> Viacom or the game's developers. "SpongeBob Moves In" is a trademark of its respective owner and is
> only used here to describe which game this server works with.
>
> **No game content included.** This repository and the releases contain no game files, graphics,
> sounds or tables. The server reads the few tables it needs from **your own copy** of the game
> (see *Game data* below). All graphics of the web interface are original drawings (SVG/CSS).

## Features

- Replacement for the game's backend (login, save game upload/download, multi-device sync)
- Web interface on `http://localhost:8090`: accounts, devices, statistics, events, rewards,
  welcome image, backups, per-device game settings
- Seasonal and community events, daily bonus, gifts of coins and jelly
- Automatic database backups
- Windows tray app with setup assistant

## Install (Windows)

1. Download `SBMI-Server-Setup.exe` from the [Releases](../../releases) page and run it.
   No admin rights needed; Windows asks once whether devices in your home network may connect.
2. The setup assistant opens in your browser. It walks you through:
   - importing the game data from your own copy of the game,
   - setting the Wi-Fi proxy on your phone/tablet (`http://<PC-IP>:8080/proxy.pac`),
   - testing the connection.

The PC has to be on and in the same network while you play.

## Game data

The server needs a handful of text tables from the game (events, quests, store items, settings).
In the setup assistant (step *This PC*) choose one of:

| Platform     | File                                                                      |
|--------------|---------------------------------------------------------------------------|
| iPhone/iPad  | the game's `.ipa` (or the extracted `Payload/….app` folder)                |
| Android      | `Android/obb/<package>/main.<version>.obb` copied from your device         |

Only the needed tables are copied into `%LOCALAPPDATA%\SBMI Server\gamedata`. Event features use the
iOS tables, so Android players get the most out of it with both files imported.

## Run from source

```powershell
python -m pip install -r requirements.txt
python run_manager.py            # web interface on http://127.0.0.1:8090
python sbmi_app.py               # tray app (web interface + game server)
```

Build the installer (needs PyInstaller):

```powershell
python installer/build.py        # -> dist/SBMI-Server-Setup.exe
```

## How it works

The phone uses a proxy auto-config file served by this PC. Only the game's backend hosts are sent
to the PC; everything else on the phone goes directly to the internet. A [mitmproxy](https://mitmproxy.org)
addon (`server/addon.py`) answers the game's requests; the Flask web interface (`sbmi_manager/`)
manages the SQLite database with accounts, saves and settings. Each installation creates its own
server key on first start.

## License

[MIT](LICENSE) for the code in this repository. This license does not cover the game or any of its
content.
