# Install Wormhole: instructions for AI agents

You are an AI coding agent (Claude Code, Codex, Gemini CLI, Cursor, Aider, OpenCode, ...) with a shell on the
user's Linux machine. Follow these steps in order. Keep messages to the user short.

## 1. Check the machine

Run these and read the output:

```bash
uname -sm; . /etc/os-release && echo "$PRETTY_NAME"
command -v systemctl apt-get dnf pacman zypper gnome-shell startplasma-x11 startxfce4 docker tailscale 2>/dev/null
whoami; sudo -n true 2>/dev/null && echo "sudo: no password needed" || echo "sudo: needs a password"
systemctl --user is-active wormhole 2>/dev/null
```

- Not Linux, or no `systemctl`: stop. Tell the user Wormhole needs Linux with systemd.
- Running as root: stop. Ask for a normal user account (Wormhole runs as that user).
- `wormhole` is already active: this is an update. Run `wormhole update` and `wormhole doctor`, report, and stop.

## 2. Ask the user (one message, all at once)

Ask these, with the default in brackets. Don't ask anything else.

1. **Remote desktop in the browser?** [yes if `gnome-shell`, `startplasma-x11` or `startxfce4` exists, else no].
   If there is no desktop: "Install a light desktop (XFCE)? About 500 MB."
2. **Home Assistant panel?** [no]. If yes: "Do you already run Home Assistant? If so, what is its address?"
   (Leave blank to install it here in Docker.)
3. **Audio controls (experimental)?** [no]
4. **Passcode**: "Choose a passcode (8+ characters), or I can generate one." Never print a passcode the user typed.

If the user says "just do it" or "defaults", use the defaults.

## 3. Install

Build the command from the answers. Pass the passcode through the environment, never on the command line:

```bash
curl -fsSL https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/install.sh -o /tmp/wormhole-install.sh
WORMHOLE_PASSCODE='<their passcode, or leave this variable out to generate one>' \
  bash /tmp/wormhole-install.sh --yes <flags>
```

| Answer | Flag |
|---|---|
| Desktop yes | `--desktop` |
| Desktop yes, machine has no desktop | `--desktop --install-desktop` |
| Desktop no | `--no-desktop` |
| Home Assistant, install it here | `--home-assistant` |
| Home Assistant, already running | `--home-assistant-url http://ADDRESS:8123` |
| Home Assistant no | `--no-home-assistant` |
| Audio yes / no | `--audio` / `--no-audio` |
| No monitor attached and desktop yes | `--headless-tweaks` |

sudo: if it needs a password and your shell can't type one, ask the user to run `sudo -v` in their terminal
(or give you the password through your secure input) and retry. Don't store sudo passwords.

The installer takes 1 to 5 minutes (longer with `--install-desktop`). It prints the address and, if it generated
one, the passcode.

## 4. Check it works

```bash
~/.local/bin/wormhole doctor
```

Fix every line marked ✗ with the fix it prints, then run `doctor` again. Common cases:

| Problem | Fix |
|---|---|
| "Stream relay (guacd) is down" | `docker start wormhole-guacd`, or `wormhole enable desktop` |
| GNOME "RDP is disabled" or no credentials | Log in to the desktop once (unlocks the keyring), then `wormhole enable desktop` |
| "The screen is locked" | `gsettings set org.gnome.desktop.screensaver lock-enabled false`, and unlock it once |
| "Nobody is logged in to the desktop" (GNOME) | Turn on automatic login: Settings > System > Users |
| Services tab: "can't use Docker yet" | Log out and back in, or reboot, once |
| xrdp on Arch | `yay -S xrdp xorgxrdp` (AUR), then `wormhole enable desktop` |
| Other devices can't connect | Firewall: `sudo ufw allow 5001/tcp` or `sudo firewall-cmd --permanent --add-port=5001/tcp && sudo firewall-cmd --reload` |

## 5. Report to the user

Tell them, in a few lines:

- The address(es) from `wormhole url` (and the generated passcode, if there was one: tell them to save it).
- Which features are on.
- If Home Assistant was installed: open `http://ADDRESS:8123`, create the account, then profile > Security >
  Long-lived access tokens > Create, and paste it into Wormhole's Home tab.
- To reach it away from home: install Tailscale (https://tailscale.com/download) on this machine and their phone.
  Never suggest opening the port on the router.

## Optional: build a custom Home panel

If the user wants their own room view (a floor plan, a 3D room, their own moods), follow
[custom-home.md](../custom-home.md).

## Rules

- Don't edit files inside `~/.local/share/wormhole-hub` (they are replaced on update). User changes go in
  `~/.config/wormhole/` (`config.json`, `custom/`).
- Never print or log `~/.config/wormhole/config.json`: it holds the passcode hash and tokens.
- Don't open the port on the router or bind Wormhole to the internet.
