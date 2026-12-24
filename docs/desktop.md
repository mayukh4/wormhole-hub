# Remote desktop

The Desktop tab streams a Linux desktop into the browser: mouse, keyboard, sound, clipboard, full screen, and
resizing to the window. Nothing to install on the device you watch from.

```
Browser ──WebSocket──▶ Wormhole ──▶ guacd (Docker, 127.0.0.1:4822) ──RDP/VNC──▶ your desktop
```

## Set up

The installer does all of this with `--desktop`, or later with `wormhole enable desktop`.

| Desktop | Backend | Notes |
|---|---|---|
| GNOME | GNOME Remote Desktop (RDP) | Shares the logged-in session: what the monitor shows. Random RDP credentials that only Wormhole uses |
| KDE Plasma, XFCE, MATE, Cinnamon, LXQt, Budgie | xrdp | A separate session. Sign in with your Linux user and password. xrdp listens on 127.0.0.1 only |
| None | `--install-desktop`: XFCE + xrdp | About 500 MB |
| Your own VNC server (x11vnc, wayvnc, TigerVNC) | `--vnc 127.0.0.1:5900` | Password: `WORMHOLE_VNC_PASSWORD=... wormhole enable desktop --vnc HOST:PORT` |

Choose a backend yourself with `--desktop-backend gnome|xrdp|vnc`.

## No monitor attached (headless)

- **GNOME** shares a session only when someone is logged in and the screen is unlocked. Turn on automatic login
  (Settings > System > Users) and let the installer turn off the screen lock (`--headless-tweaks`). Wormhole makes
  GNOME create a virtual monitor that matches your browser window.
- **xrdp** needs no monitor and no login: it starts a session when you connect.

## Tips

- **Send keys** sends shortcuts your browser would catch (Super, Alt+Tab, Ctrl+Alt+T).
- **Clipboard** passes text both ways.
- **Fit to window** follows the tab size. Pick a fixed resolution if your connection is slow.
- xrdp and a local login of the *same* desktop for the same user don't mix: log out locally first.

## Settings

```json
"desktop": {"mode": "rdp", "host": "127.0.0.1", "port": 3389, "username": "you", "password": ""}
```

`mode`: `auto`, `gnome`, `rdp` or `vnc`. Leave `password` empty to type it in the session's own sign-in screen.
If you store it, the file is readable only by you (mode 600).

## Troubleshooting

Run `wormhole doctor`. It checks guacd, the desktop server, the screen lock and the login session, and prints the
fix for each.

| Symptom | Fix |
|---|---|
| "Stream relay is not running" | `docker start wormhole-guacd` |
| GNOME: black screen or "no credentials" | Log in on the machine once (this unlocks the keyring), then `wormhole enable desktop` |
| xrdp session closes at once | Log out of the same desktop on the local monitor |
| Arch | `yay -S xrdp xorgxrdp`, then `wormhole enable desktop` |
