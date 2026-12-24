<div align="center">

# Wormhole

**Control your Linux machine from any browser.**<br>
Remote desktop, web terminal, file transfer, systemd and Docker, and a Home Assistant dashboard, in one self-hosted app.<br>
One command to install. No client app on your phone or laptop.

[![CI](https://github.com/mayukh4/wormhole-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/mayukh4/wormhole-hub/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-e8a13a.svg)](LICENSE)
![Linux](https://img.shields.io/badge/Linux-x86__64%20%7C%20arm64-17181b)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-17181b)

![Wormhole showing a full Linux desktop inside a browser tab](docs/images/desktop.jpg)

</div>

## Install

On the Linux machine you want to control:

```bash
curl -fsSL https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/install.sh | bash
```

It asks which parts you want, sets them up, and prints the address to open, e.g. `http://192.168.1.50:5001`.
Open that address from your phone or laptop and enter your passcode.

Without questions (good for scripts):

```bash
curl -fsSL https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/install.sh | bash -s -- --yes --desktop --home-assistant
```

### Or let your AI agent install it

Paste this into Claude Code, Codex, Gemini CLI, Cursor or any agent that has a shell on the machine:

```text
Install Wormhole on this Linux machine. Follow
https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/docs/agents/install.md
and ask me which optional features I want first.
```

The agent checks your system, asks 3 questions, installs, runs `wormhole doctor`, and fixes what it reports.

## What you get

| Tab | What it does |
|---|---|
| **Desktop** | Your Linux desktop in the browser tab: mouse, keyboard, sound, clipboard, full screen |
| **Terminal** | A real shell (bash, zsh, ...) with resize, colours and copy and paste |
| **Files** | Browse, drag in whole folders (files up to 10 GB, sent in chunks), download as zip, preview, rename, trash |
| **Services** | systemd services, Docker containers and processes: start, stop, restart, logs |
| **Overview** | Live CPU, GPU, memory, network, temperatures and disks |
| **Home** *(optional)* | Your Home Assistant lights, switches, scenes and sensors, by room |
| **Audio** *(optional, experimental)* | Speakers, Bluetooth pairing, play/pause for Spotify, mpv and other players |

Turn any of them on or off at install time, or later with `wormhole enable|disable <feature>`.

### Remote desktop in the browser

Wormhole picks the right way to show your desktop:

| Your machine | What Wormhole uses | You see |
|---|---|---|
| GNOME (Ubuntu, Fedora, Debian GNOME) | GNOME Remote Desktop | Your real screen, the same session as the monitor |
| KDE Plasma, XFCE, MATE, Cinnamon, LXQt | xrdp | A desktop session of its own (sign in with your Linux password) |
| No desktop (Ubuntu Server, Raspberry Pi OS Lite) | XFCE + xrdp, installed with `--install-desktop` | A light desktop |
| A VNC server you already run | `--vnc HOST:PORT` | That screen |

Works without a monitor attached. Video goes through [Apache Guacamole](https://guacamole.apache.org/)'s
`guacd`, which runs in Docker and listens on 127.0.0.1 only. More in [docs/desktop.md](docs/desktop.md).

### Overview

![Live CPU, memory, GPU, network and disk charts](docs/images/overview.png)

### Terminal and files

![Web terminal](docs/images/terminal.png)
![File manager with folder upload](docs/images/files.png)

### Services

![systemd services with start, stop, restart and logs](docs/images/services.png)

### Home Assistant dashboard

Choose Home Assistant at install. Wormhole installs it in Docker, or connects to the one you already run. Paste a
token once and every device shows up by room. The token stays on the machine and never reaches the browser.

<p>
<img src="docs/images/home.png" alt="Home Assistant lights, switches and sensors grouped by room" width="74%">
<img src="docs/images/phone.png" alt="Home tab on a phone" width="24%">
</p>

**Want your own room?** Ask your AI agent to build a custom panel: a floor plan, a 3D model of your room, your
own scenes. It goes in `~/.config/wormhole/custom/` and updates never touch it. Guide: [docs/custom-home.md](docs/custom-home.md).

![A custom 3D bedroom panel: lights shown in their live colours, with temperature, weather and the PC's CPU on callouts](docs/images/custom-room-3d.jpg)
<sub>The author's bedroom, built by an AI agent as a custom panel. Every light in the picture follows the real lamp's colour and brightness.</sub>

## Reach it from anywhere

Install [Tailscale](https://tailscale.com/download) on the machine and on your phone. Then open
`http://<tailscale-ip>:5001` from anywhere, with no port forwarding. For HTTPS:

```bash
sudo tailscale serve --bg --https=8443 http://127.0.0.1:5001
```

Don't forward port 5001 on your router.

## Manage

```text
wormhole status              Running? Addresses, features
wormhole doctor              Checks everything, says how to fix what's broken
wormhole enable desktop      Also: home-assistant, audio, terminal, services
wormhole disable terminal
wormhole passcode            New passcode (signs everyone out)
wormhole logs -f
wormhole update
wormhole uninstall           Keeps your files and config
```

## Works on

Linux with systemd, x86_64 or arm64, Python 3.9+.

| Distribution | Tested |
|---|---|
| Ubuntu 24.04 | Installer, XFCE desktop over xrdp, every tab |
| Ubuntu 26.04 (GNOME) | GNOME desktop (your real screen), every tab |
| Debian 12, Fedora 41, Arch | Install, `wormhole doctor`, login |
| Raspberry Pi OS 64-bit, Linux Mint, Pop!\_OS, openSUSE | Should work (same package managers), not tested yet |

Arch: install xrdp from the AUR (`yay -S xrdp xorgxrdp`) for non-GNOME desktops.

## Security

- One passcode, stored as a salted hash. Logins are rate limited. Sessions use strict same-site cookies.
- Browser requests that change something must come from Wormhole's own origin. Strict Content Security Policy;
  every script and font is served locally (no CDNs).
- The desktop relay (guacd) listens on 127.0.0.1 only. Desktop and Home Assistant credentials stay on the server.
- The Terminal is a full shell as your user, so treat the passcode like your SSH password. Use Tailscale or your
  home network, never the open internet. Run `wormhole disable terminal` if you don't need it.

Report a vulnerability: see [SECURITY.md](SECURITY.md).

## FAQ

**How is this different from Cockpit, Webmin or CasaOS?**
Wormhole adds a remote desktop that works in the browser, folder uploads, and a Home Assistant panel. It's built
for one person's machine (a mini PC, a home server, a Raspberry Pi, a desktop), not a fleet of servers.

**Do I need Docker?**
Only for the remote desktop relay and the Home Assistant install. The installer adds Docker if you pick either.

**Does the desktop work on Wayland?**
On GNOME, yes (GNOME Remote Desktop is built for Wayland). Other desktops use xrdp, which starts its own X11 session.

**The desktop says "screen locked" or "no session" after a reboot.**
GNOME shares the session that is logged in. On a machine with no monitor, turn on automatic login and turn off the
screen lock. The installer offers this (`--headless-tweaks`); `wormhole doctor` tells you if it's needed.

**Where are my settings?**
`~/.config/wormhole/config.json` (passcode hash, tokens, features; see [docs/configuration.md](docs/configuration.md)).
The code lives in `~/.local/share/wormhole-hub`.

**Uninstall?**
`wormhole uninstall`.

## Docs

[Desktop](docs/desktop.md) · [Home Assistant](docs/home-assistant.md) · [Custom Home panel](docs/custom-home.md) ·
[Audio](docs/audio.md) · [Configuration](docs/configuration.md) · [For AI agents](docs/agents/install.md) ·
[Contributing](CONTRIBUTING.md)

## License

[MIT](LICENSE). Bundles Apache Guacamole's JavaScript client (Apache-2.0), xterm.js (MIT), and the Archivo and
JetBrains Mono fonts (OFL). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
