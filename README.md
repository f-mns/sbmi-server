<p align="center">
  <img src="sbmi_manager/static/img/sponge.svg" width="120" alt="">
</p>

<h1 align="center">SBMI Server</h1>

<p align="center">
  An unofficial, self-hosted replacement server for the mobile game <b>SpongeBob Moves In</b> (iOS / Android).<br>
  Your own copy of the game can save, sync and run events again after the official servers went offline in 2021.
</p>

<p align="center">
  <a href="../../releases/latest"><img src="https://img.shields.io/github/v/release/f-mns/sbmi-server?label=download" alt="Download"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4?logo=windows" alt="Windows">
  <img src="https://img.shields.io/badge/Linux-x86__64%20%7C%20aarch64-fcc624?logo=linux&logoColor=black" alt="Linux">
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab?logo=python&logoColor=white" alt="Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

<p align="center"><img src="docs/screenshots/overview.png" width="860" alt="Overview page of the web interface"></p>

> [!IMPORTANT]
> **Unofficial fan project.** Not affiliated with, endorsed or sponsored by Nickelodeon, Paramount,
> Viacom or the game's developers. "SpongeBob Moves In" is a trademark of its owner and is only named
> here to describe which game this server works with.
>
> **No game content included.** Neither this repository nor the releases contain game files, graphics,
> sounds or tables. The server copies the few text tables it needs from **your own copy** of the game
> (see [Game data](#-game-data)). Every graphic of the web interface is an original drawing (SVG / CSS).

---

## Contents

- [Features](#-features)
- [Screenshots](#-screenshots)
- [Download & install](#-download--install) ([Windows](#windows) · [Linux](#linux))
- [Connect a phone or tablet](#-connect-a-phone-or-tablet)
- [Game data](#-game-data)
- [Technical documentation](#-technical-documentation)
- [Run & build from source](#-run--build-from-source)
- [FAQ](#-faq)
- [License](#-license)

---

## ✨ Features

### What the server does for the game

| | Feature | Details |
|---|---|---|
| 🔐 | **Login & identity** | Answers the game's backend protocol (handshake with RSA key exchange + RC4-encrypted calls, user lookup/creation, server time). Every device gets a fixed identity, so the game never starts over. |
| 💾 | **Cloud save** | Stores every save upload, serves it back on launch and keeps a full **version history** per account (restore any older save with one click). |
| 📱 | **Multi-device sync** | Devices with the same Game Center account are linked automatically; others can be linked by hand. All devices of an account play the same town. Mixed iOS 5.1 and Android 4.37 devices work side by side. |
| 🎃 | **Seasonal events** | Halloween, Christmas (*Snow Wars*), anniversary and the other quest-line events can be started at any time. The server delivers patched event tables to the game, so they show up in the town. One event runs at a time. |
| 💗 | **Community events** | The collection events (hearts, medals, Christmas points) with personal and shared community goals: everyone on your server contributes to the community score. |
| 📅 | **Daily bonus** | The 7-day login calendar works again. Rewards for every day can be set in the web interface. |
| 🎁 | **Gifts** | Send coins or jelly to an account. They arrive on the next launch and are added to the balance, no "server or device?" prompt. |
| 🖼️ | **Welcome image** | A picture shown to devices when the game starts (uses the game's own banner slot). Comes with an "It works!" image; upload your own any time. |
| ⚙️ | **Game settings per device** | Override values from the game's `global_settings.json` for single devices (e.g. timers, feature switches). |
| 🧹 | **Dead services handled** | Ads, analytics and crash reporting services the game expects at start are answered locally, so the game does not hang or crash on launch. |
| 🐞 | **Error reports** | Crash and exception reports the game sends are collected per device and shown in the web interface. |

### What you get around it

| | Feature | Details |
|---|---|---|
| 🌐 | **Web interface** | `http://localhost:8090`: overview, accounts, devices, statistics, events, rewards, welcome image, server control, setup assistant. Works on phone screens too. |
| 🧭 | **Setup assistant** | Step by step: checks the PC, imports the game data, shows the exact proxy address for iPhone/iPad or Android and waits until the device connects. |
| 📈 | **Statistics** | Level, coins, jelly and XP history per account, activity per day, game events (quests, tasks, chests, purchases). |
| 🔔 | **Notifications** | Bell in the header for new devices, game errors and backups. |
| 🗄️ | **Automatic backups** | Consistent copies of the database on a schedule (interval and number of copies configurable) plus one-click download. |
| 🪟 | **Windows app** | Installer without admin rights, tray icon, start with Windows, firewall rule for the home network only, uninstaller that can keep your saves. |
| 🐧 | **Linux build** | Headless `sbmi-server` for PCs, home servers, NAS and Raspberry Pi 4/5, with a systemd unit. |

---

## 📸 Screenshots

<table>
  <tr>
    <td><img src="docs/screenshots/accounts.png" alt="Accounts"><p align="center">Accounts</p></td>
    <td><img src="docs/screenshots/account.png" alt="Account details"><p align="center">Account: level, coins, jelly, gifts</p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/devices.png" alt="Devices"><p align="center">Devices</p></td>
    <td><img src="docs/screenshots/stats.png" alt="Statistics"><p align="center">Statistics</p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/events.png" alt="Events"><p align="center">Seasonal & community events</p></td>
    <td><img src="docs/screenshots/rewards.png" alt="Rewards"><p align="center">Daily bonus & gifts</p></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/server.png" alt="Server"><p align="center">Server control & backups</p></td>
    <td><img src="docs/screenshots/setup.png" alt="Setup assistant"><p align="center">Setup assistant</p></td>
  </tr>
</table>

<sub>Screenshots use made-up demo data.</sub>

---

## 📦 Download & install

Get the files from the [latest release](../../releases/latest).

| File | For |
|------|-----|
| `SBMI-Server-Setup.exe` | Windows 10 / 11 (64-bit) |
| `sbmi-server-linux-x86_64.tar.gz` | Linux on PCs and most servers / NAS |
| `sbmi-server-linux-aarch64.tar.gz` | Raspberry Pi 4/5 and other 64-bit ARM Linux |

The PC (or server) has to be switched on and in the **same network** as the phone while you play.

### Windows

1. Run `SBMI-Server-Setup.exe`. No admin rights are needed. Windows asks once whether devices in your
   home network may connect: allow it.
   *SmartScreen may warn because the installer is not code-signed: "More info" → "Run anyway".*
2. The setup assistant opens in the browser. Follow it (game data → device → test).
3. Later: tray icon → *Open web interface*. The server starts with Windows (can be switched off in the tray menu).

Installed to `%LOCALAPPDATA%\Programs\SBMI Server`, data in `%LOCALAPPDATA%\SBMI Server`.
Uninstall via *Settings → Apps*; you can choose to keep your saves.

### Linux

```bash
tar -xzf sbmi-server-linux-x86_64.tar.gz
./sbmi-server/sbmi-server
# Web interface: http://localhost:8090   (data in ~/.local/share/sbmi-server)
```

Options:

| Option | Meaning |
|---|---|
| `--data-dir DIR` | where database, imported game data and keys are kept |
| `--web-host 0.0.0.0` | make the web interface reachable from other PCs. **It has no login**, only do this in a network you trust (or use `ssh -L 8090:127.0.0.1:8090 server`). |
| `--web-port N` | port of the web interface (default 8090) |
| `--no-game-server` | only the web interface |

The game server always listens on **TCP 8080**. If you use a firewall, allow 8080 from your home network
(e.g. `sudo ufw allow from 192.168.0.0/16 to any port 8080 proto tcp`).

**Run as a service** (starts at boot), using the unit file included in the archive:

```bash
sudo tar -xzf sbmi-server-linux-x86_64.tar.gz -C /opt
sudo useradd --system --home /var/lib/sbmi-server --create-home sbmi
sudo cp /opt/sbmi-server/sbmi-server.service /etc/systemd/system/
sudo systemctl enable --now sbmi-server
journalctl -u sbmi-server -f
```

---

## 📲 Connect a phone or tablet

The setup assistant shows these steps with your PC's real address. In short:

**iPhone / iPad:** Settings → Wi-Fi → ⓘ next to your network → *Configure Proxy* → *Automatic* → URL
`http://<PC-IP>:8080/proxy.pac`

**Android:** Settings → Wi-Fi → ⚙ next to your network → *Advanced* / ✎ → Proxy *Proxy Auto-Config* → PAC URL
`http://<PC-IP>:8080/proxy.pac` (or *Manual*: host `<PC-IP>`, port `8080`)

Only the game's own traffic goes through the PC; everything else on the device keeps using the internet
directly. No certificate needs to be installed. To play without the server again, set the proxy back to *Off*.

On the first launch the game may ask whether to continue with the save on the **server** or on the
**device**. Choose **device** to keep your current town.

---

## 🧩 Game data

The server needs a handful of text tables from the game: event list, quests, store items, music list and
the game's settings file. In the setup assistant (step *This PC*) either enter the path or upload one of:

| Platform | File | Copied to |
|---|---|---|
| iPhone / iPad | the game's `.ipa` (or the extracted `Payload/….app` folder) | `<data>/gamedata/` |
| Android | `Android/obb/<package>/main.<version>.obb` from your device, or a `.zip` that contains it | `<data>/gamedata_android/` |

Only these files are extracted (a few hundred KB):
`Spreadsheets/export/{Costumes,EventItems,Events,ItemIdentities,Resources,Sound,Tasks,MicroEvents,IAPIdentities}.csv`,
`Quests/q_0…3.json`, `Sound/Music.json`, `global_settings.json` (Android also `PatchyTown/game.json`).

Without game data the server still runs (login, saves, sync, gifts); events, the store and the daily
bonus need the tables. Event features are built on the iOS tables, so Android players get the most out of
it with both files imported.

---

## 🛠 Technical documentation

### Overview

```mermaid
flowchart LR
    subgraph Device["📱 iPhone / iPad / Android"]
        G[SpongeBob Moves In]
    end
    subgraph PC["💻 PC / server running SBMI Server"]
        direction TB
        P["Game server<br/>mitmproxy + server/addon.py<br/>TCP 8080"]
        W["Web interface<br/>Flask · sbmi_manager/webapp.py<br/>TCP 8090"]
        DB[("SQLite<br/>sbmi.sqlite3")]
        GD[["Imported game tables<br/>gamedata/"]]
        T["Tray app (Windows)<br/>or sbmi-server (Linux)"]
        T -- starts / stops --> P
        T -- hosts --> W
        P <--> DB
        W <--> DB
        P --> GD
        W --> GD
    end
    B["🌐 Browser"] -- http://localhost:8090 --> W
    G -- "1 · GET /proxy.pac" --> P
    G -- "2 · game backend + CDN<br/>(via proxy)" --> P
    G -. "everything else<br/>DIRECT" .-> I((Internet))
```

| Component | Code | Job |
|---|---|---|
| **Game server** | `server/addon.py` | A [mitmproxy](https://mitmproxy.org) addon. The phone uses this PC as proxy for the game's hosts only. The addon answers the backend API (`/sgp`), the CDN file manifest, the welcome banner and the dead SDK hosts. |
| **Web interface** | `sbmi_manager/webapp.py` + `templates/` + `static/` | Flask app with JSON APIs behind every button. Binds to `127.0.0.1:8090` by default. |
| **Storage** | `sbmi_manager/storage.py` | SQLite (WAL mode) shared by both processes: devices, accounts, saves, save versions, settings, statistics, error reports, notifications. |
| **Feature modules** | `events.py`, `community.py`, `rewards.py`, `gamesettings.py`, `gamestats.py` | Seasonal events, community events, daily bonus & gifts & IAP, per-device settings, statistics. Used by the addon (game side) and by the web interface (control side). |
| **Process control** | `sbmi_manager/serverctl.py` | Starts/stops the game server as a child process (`mitmdump` in dev, the app's own executable with `--proxy` when frozen). |
| **OS integration** | `sbmi_manager/system.py` | LAN address detection; on Windows also autostart (HKCU Run key) and the firewall rule (`netsh`, limited to the local subnet). |
| **Game data import** | `sbmi_manager/gameimport.py` | Extracts the needed tables from an `.ipa` / `.obb` (both are zip files) or an extracted folder. |
| **Backups** | `sbmi_manager/backup.py` | Background thread, SQLite online backup API, rotation. |
| **Paths** | `sbmi_manager/paths.py` | Program vs. data folders for dev, Windows app and Linux build. |
| **Entry points** | `sbmi_app.py`, `sbmi_server.py`, `run_manager.py` | Windows tray app · headless server (Linux build) · web interface only (dev). |
| **Packaging** | `installer/build.py`, `installer/installer.py`, `.github/workflows/release.yml` | PyInstaller builds, Windows one-file installer, CI release for Windows + Linux x86_64/aarch64. |

### Network path

1. The device fetches `http://<PC>:8080/proxy.pac`. The PAC sends only `*.spongebobmobileapp.com`
   and the game's dead SDK hosts (ads, analytics, crash reporting) to `PROXY <PC>:8080`;
   everything else is `DIRECT`.
2. For devices configured with a *manual* proxy instead, mitmproxy's `ignore_hosts` passes every
   other host through untouched, so other apps keep working.
3. mitmproxy runs with `connection_strategy=lazy`, so HTTPS requests to dead hosts are answered
   locally without ever contacting the (non-existent) upstream server.

### Request routing in `addon.py`

```mermaid
flowchart TD
    R[HTTP request] --> A{path / host}
    A -- "/proxy.pac" --> PAC[PAC script with this PC's LAN IP]
    A -- "welcome banner URLs" --> WB[configured welcome image]
    A -- "dead SDK host" --> SDK[minimal OK reply]
    A -- "backend, not /sgp" --> CDN[CDN manifest + files]
    A -- "backend /sgp" --> SGP[decode action] --> H{action}
    H -- handshake --> HS[RSA key exchange → RC4 session key]
    H -- "login / lookup / tag" --> ID[device identity]
    H -- "retrieveGameSession" --> RS[serve account save]
    H -- "saveGameSession" --> SS[store save + version + stats point]
    H -- "customQuery" --> Q[daily bonus · community events · visits]
    H -- "IAP" --> IAP[gifts as purchases]
    H -- "saveStat" --> ST[statistics]
```

### Backend protocol (`/sgp`)

The game talks to the original "Soaring" backend through form-encoded POSTs with a JSON `data` field
(`{"action": {"name": …, "gameId": …}, "data": {…}}`).

- **Handshake.** The client sends a random `ra`; the server replies with its certificate, a random
  `rb` and a session id. The client RSA-encrypts a secret (`pk`) with the certificate's key; both sides
  derive the session key `HMAC-SHA256(secret, "ra-rb")`. Calls named `…UsingEncryption` then carry their
  payload RC4-encrypted (base64). Each installation creates its own RSA-4096 key and self-signed
  certificate on first start (`<data>/server_key.pem`, `server_cert.pem`). The game does not pin it.
- **Identity.** A device is recognised by its device id (Game Center id where available). On first
  contact it gets a fixed user id, auth token and user tag, so the game's local save folder stays the same.
- **Saves.** `saveGameSession` stores the uploaded town JSON on the device's *account*, appends a save
  version and a statistics point (level, coins, jelly, XP). `retrieveGameSession` returns the account's
  latest save, so every linked device continues the same town.
- **Custom queries.** `retrieveDailyBonusCalendar` (daily bonus), `setEventValue` / `getEventValue` /
  `acquireEventGift` / `resetEventGifts` (community events), `retrieveSessionFromUser` (visits).
- **Purchases.** Gifts from the web interface are delivered as already-paid IAP purchases through
  `retrieveIapPurchases`; the game adds them to the balance itself.

### Events through the CDN manifest

The game asks the backend for a file manifest at launch and prefers downloaded files over the ones in
its app bundle. The server uses this to deliver:

- `MicroEvents.csv` with shifted date windows (the game shows an event when *start ≤ server time ≤ end*),
- quest files with the event's starter quests unlocked,
- event music, community event tables, store entries,
- `global_settings.json` per device: original of that game build + server defaults + the device's overrides.

Android 4.37 receives the original Android versions of the same tables (iOS 5.01 tables crash it).

### Data model

```mermaid
erDiagram
    ACCOUNT ||--o{ DEVICE : "plays on"
    ACCOUNT ||--|| SAVE : "current save"
    ACCOUNT ||--o{ SAVE_VERSION : history
    ACCOUNT ||--o{ GAME_STATS : statistics
    ACCOUNT ||--o{ GIFT : receives
    ACCOUNT ||--o| DAILY_BONUS : streak
    ACCOUNT ||--o{ COMMUNITY_PROGRESS : "event score"
    DEVICE ||--o{ CLIENT_ERROR : reports
    DEVICE {
        text device_id PK
        text account_id FK
        text user_id
        text tag
        text app_build
        text settings_override
    }
    ACCOUNT {
        text account_id PK
        text name
        text gamecenter_id
    }
```

Further tables: `settings` (key/value for all server options), `welcome_images`, `gamecenter_ids`,
`community_event_gifts`, `gift_baseline`, `notifications`.

### Files and folders at runtime

| | Windows app | Linux build | From source |
|---|---|---|---|
| Program | `%LOCALAPPDATA%\Programs\SBMI Server` | where you unpacked it | repository |
| Data | `%LOCALAPPDATA%\SBMI Server` | `~/.local/share/sbmi-server` | `server/` |

The data folder holds `sbmi.sqlite3`, `gamedata/`, `gamedata_android/`, `images/` (welcome images),
`backups/`, `mitmproxy/` (proxy CA), `server_key.pem` / `server_cert.pem` and the logs `server.log`,
`proxy_out.log`. `SBMI_DATA_DIR` (or `--data-dir`) overrides it.

### Repository layout

```
sbmi_app.py            Windows tray app (entry point of "SBMI Server.exe")
sbmi_server.py         headless server (entry point of the Linux build)
run_manager.py         web interface only (development)
server/addon.py        game server (mitmproxy addon)
sbmi_manager/          web interface, storage and feature modules
  templates/ static/   pages, stylesheet, own SVG graphics
installer/             build script, Windows installer, systemd unit
.github/workflows/     CI release build
docs/screenshots/      images for this README
```

---

## 🧪 Run & build from source

Requires Python 3.12+.

```bash
python -m pip install -r requirements.txt
python sbmi_server.py          # game server + web interface (any OS)
python sbmi_app.py             # Windows tray app
python run_manager.py          # web interface only
```

Build the release files for the current OS (`pip install pyinstaller` first):

```bash
python installer/build.py      # Windows: dist/SBMI-Server-Setup.exe · Linux: dist/sbmi-server-linux-<arch>.tar.gz
```

Releases are built by GitHub Actions: pushing a tag `v*` builds Windows, Linux x86_64 and Linux aarch64,
runs a start-up test of the Linux build and attaches everything to the release.

---

## ❓ FAQ

**Does it work over the internet / mobile data?** It is meant for your home network. The device needs to reach
TCP 8080 on the PC.

**Does it need the original game files?** Only the few tables listed under [Game data](#-game-data), from your
own copy. The game itself stays unchanged on your device.

**Will my current town be lost?** No. On the first connection choose *device* when the game asks, and the server
takes over your current save.

**Several people / devices?** Yes. Each Game Center account (or each device without one) gets its own account;
devices can be linked so they share a town.

---

## 📄 License

[MIT](LICENSE) for the code in this repository. It does not cover the game or any of its content.
