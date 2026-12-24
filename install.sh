#!/usr/bin/env bash
# Wormhole installer: a web dashboard for your Linux machine.
#
#   curl -fsSL https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/install.sh | bash
#
# Non-interactive (for scripts and AI agents):
#   curl -fsSL https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/install.sh | bash -s -- --yes --desktop --home-assistant
#
# Run with --help for every option. Safe to run again: it keeps your passcode and settings.

set -euo pipefail
USER="${USER:-$(id -un)}"
LOG="$(mktemp -t wormhole-install.XXXXXX.log)"

REPO_URL="${WORMHOLE_REPO:-https://github.com/mayukh4/wormhole-hub.git}"
BRANCH="${WORMHOLE_BRANCH:-main}"
APP_DIR="${WORMHOLE_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/wormhole-hub}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/wormhole"
CONFIG_FILE="$CONFIG_DIR/config.json"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/wormhole"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/wormhole"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
BIN_DIR="$HOME/.local/bin"
GUACD_IMAGE="guacamole/guacd:1.6.0"
HA_IMAGE="ghcr.io/home-assistant/home-assistant:stable"

# ---------- options ----------
ASSUME_YES=0
PORT=""
SHARE=""
WANT_DESKTOP=""        # 1, 0 or "" (= ask / auto)
DESKTOP_BACKEND="auto" # auto | gnome | xrdp | vnc
INSTALL_DE=0           # install XFCE on a machine without a desktop
VNC_TARGET=""
WANT_HA=""
HA_URL=""
WANT_AUDIO=""
WANT_TERMINAL=1
WANT_SERVICES=1
HEADLESS_TWEAKS=""
ONLY=""
RESET_PASSCODE=0

usage() {
  cat <<'EOF'
Wormhole installer

Usage: install.sh [options]

Features (asked interactively when you leave them out):
  --desktop / --no-desktop        Remote desktop in the browser
  --desktop-backend B             auto (default), gnome, xrdp, vnc
  --install-desktop               No desktop on this machine? Install XFCE + xrdp
  --vnc HOST:PORT                 Use a VNC server you already run (implies --desktop-backend vnc)
  --headless-tweaks               No monitor attached: keep the screen unlocked so the desktop stays reachable
  --home-assistant                Install Home Assistant (Docker) and the Home tab
  --home-assistant-url URL        Use a Home Assistant you already run (e.g. http://192.168.1.20:8123)
  --no-home-assistant
  --audio / --no-audio            Experimental: speakers, Bluetooth, now playing
  --no-terminal                   Hide the web terminal
  --no-services                   Hide the systemd / Docker / processes manager

Setup:
  --yes, -y                       Don't ask anything; use flags and sensible defaults
  --port N                        Port to listen on (default 5001)
  --share PATH                    Folder the Files tab can see (default: your home folder; / for the whole disk)
  --reset-passcode                Choose a new passcode (otherwise an existing one is kept)
  --dir PATH                      Where the code lives (default ~/.local/share/wormhole-hub)
  --branch NAME                   Git branch to install (default main)
  --only FEATURE                  Set up one feature on an existing install (desktop, home-assistant, audio)
  -h, --help                      This help

Passcode: set WORMHOLE_PASSCODE to choose it without a prompt. With --yes and no
WORMHOLE_PASSCODE, a random passcode is generated and printed once at the end.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -y|--yes) ASSUME_YES=1 ;;
    --desktop) WANT_DESKTOP=1 ;;
    --no-desktop) WANT_DESKTOP=0 ;;
    --desktop-backend) DESKTOP_BACKEND="${2:?}"; shift ;;
    --install-desktop) INSTALL_DE=1; WANT_DESKTOP=1 ;;
    --vnc) VNC_TARGET="${2:?}"; DESKTOP_BACKEND=vnc; WANT_DESKTOP=1; shift ;;
    --headless-tweaks) HEADLESS_TWEAKS=1 ;;
    --home-assistant) WANT_HA=1 ;;
    --home-assistant-url) HA_URL="${2:?}"; WANT_HA=1; shift ;;
    --no-home-assistant) WANT_HA=0 ;;
    --audio) WANT_AUDIO=1 ;;
    --no-audio) WANT_AUDIO=0 ;;
    --no-terminal) WANT_TERMINAL=0 ;;
    --no-services) WANT_SERVICES=0 ;;
    --port) PORT="${2:?}"; shift ;;
    --share) SHARE="${2:?}"; shift ;;
    --reset-passcode) RESET_PASSCODE=1 ;;
    --dir) APP_DIR="${2:?}"; shift ;;
    --branch) BRANCH="${2:?}"; shift ;;
    --only) ONLY="${2:?}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

# ---------- output ----------
if [[ -t 1 ]]; then B=$'\e[1m'; D=$'\e[2m'; A=$'\e[33m'; G=$'\e[32m'; R=$'\e[31m'; N=$'\e[0m'; else B='' D='' A='' G='' R='' N=''; fi
step() { printf '\n%s==>%s %s%s%s\n' "$A" "$N" "$B" "$*" "$N"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    %s✓%s %s\n' "$G" "$N" "$*"; }
warn() { printf '    %s!%s %s\n' "$A" "$N" "$*" >&2; }
die()  { printf '\n%sError:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

# Questions read from the terminal even when the script itself arrives through a pipe.
TTY=""
if [[ $ASSUME_YES -eq 0 ]] && { : </dev/tty; } 2>/dev/null; then TTY=/dev/tty; fi
ask_yn() { # ask_yn "Question" default(1|0)
  local q="$1" def="$2" hint reply
  if [[ -z "$TTY" ]]; then [[ "$def" == 1 ]]; return; fi
  hint=$([[ "$def" == 1 ]] && echo "Y/n" || echo "y/N")
  read -r -p "    $q [$hint] " reply <"$TTY" || reply=""
  reply="${reply,,}"
  [[ -z "$reply" ]] && { [[ "$def" == 1 ]]; return; }
  [[ "$reply" == y* ]]
}

# ---------- checks ----------
[[ "$(uname -s)" == Linux ]] || die "Wormhole runs on Linux."
if [[ $EUID -eq 0 && "${WORMHOLE_ALLOW_ROOT:-0}" != 1 ]]; then
  die "Run this as the user who will use Wormhole, not as root. It asks for sudo when it needs it."
fi
command -v systemctl >/dev/null || die "Wormhole needs systemd (Ubuntu, Debian, Fedora, Arch, openSUSE, Raspberry Pi OS, ...)."
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
[[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]] || export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
systemctl --user show-environment >/dev/null 2>&1 || die "No systemd user session. Log in as this user directly (ssh or a desktop), not through su/sudo."

SUDO=""
if [[ $EUID -ne 0 ]]; then
  command -v sudo >/dev/null && SUDO="sudo" || warn "sudo not found: packages can't be installed automatically."
fi
need_sudo() {
  [[ -z "$SUDO" ]] && return 0
  if ! sudo -n true 2>/dev/null; then
    [[ -n "$TTY" ]] || { sudo -n true 2>/dev/null || die "sudo needs a password and there is no terminal to type it. Run 'sudo -v' first, then rerun."; }
    info "sudo is needed to install system packages."
    sudo -v <"$TTY"
  fi
}

PM=""
for candidate in apt-get dnf pacman zypper; do
  if command -v "$candidate" >/dev/null; then PM="$candidate"; break; fi
done
APT_UPDATED=0
pkg_install() { # pkg_install name...  (output goes to $LOG, shown only on failure)
  [[ $# -eq 0 ]] && return 0
  need_sudo
  info "${D}installing: $*${N}"
  local rc=0
  case "$PM" in
    apt-get)
      [[ $APT_UPDATED -eq 1 ]] || { $SUDO apt-get update -qq >>"$LOG" 2>&1; APT_UPDATED=1; }
      $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$@" >>"$LOG" 2>&1 || rc=$? ;;
    dnf) $SUDO dnf install -y -q "$@" >>"$LOG" 2>&1 || rc=$? ;;
    pacman) $SUDO pacman -S --needed --noconfirm "$@" >>"$LOG" 2>&1 || rc=$? ;;
    zypper) $SUDO zypper --non-interactive install "$@" >>"$LOG" 2>&1 || rc=$? ;;
    *) warn "Unknown package manager. Install these yourself: $*"; return 1 ;;
  esac
  if [[ $rc -ne 0 ]]; then tail -n 15 "$LOG" | sed 's/^/      /' >&2; warn "Full log: $LOG"; fi
  return $rc
}
have() { command -v "$1" >/dev/null 2>&1; }

detect_desktop() { # prints gnome, other or none
  if have gnome-shell; then echo gnome; return; fi
  for s in startplasma-x11 startxfce4 mate-session cinnamon-session startlxqt lxsession budgie-desktop; do
    have "$s" && { echo other; return; }
  done
  echo none
}
DESKTOP_KIND="$(detect_desktop)"

is_headless() {
  local f st any=0
  for f in /sys/class/drm/card*-*/status; do
    [[ -e "$f" && "$f" != *Writeback* ]] || continue
    any=1; st="$(cat "$f" 2>/dev/null || true)"
    [[ "$st" == connected ]] && return 1
  done
  [[ $any -eq 1 ]]
}

existing_config() { [[ -f "$CONFIG_FILE" ]]; }

# ---------- choose features ----------
prev_feature() { # prev_feature name -> 1, 0 or "" (fresh install)
  case "$(config_get "features.$1")" in True|true) echo 1 ;; False|false) echo 0 ;; *) echo "" ;; esac
}

choose_features() {
  # On a rerun, what you chose last time is the default.
  local was_desktop was_ha was_audio
  was_desktop="$(prev_feature desktop)"; was_ha="$(prev_feature home_assistant)"; was_audio="$(prev_feature audio)"
  if [[ -z "$WANT_DESKTOP" ]]; then
    local def=0; [[ "$DESKTOP_KIND" != none ]] && def=1
    [[ -n "$was_desktop" ]] && def="$was_desktop"
    if [[ -n "$TTY" ]]; then
      case "$DESKTOP_KIND" in
        gnome) info "Found GNOME: Wormhole streams your real screen (GNOME Remote Desktop)." ;;
        other) info "Found a desktop: Wormhole streams it through xrdp (a separate session)." ;;
        none)  info "No desktop found on this machine. Answer yes to install a light one (XFCE)." ;;
      esac
    fi
    if ask_yn "Remote desktop in the browser?" "$def"; then
      WANT_DESKTOP=1; [[ "$DESKTOP_KIND" == none ]] && INSTALL_DE=1
    else
      WANT_DESKTOP=0
    fi
  fi
  if [[ -z "$WANT_HA" ]]; then
    if ask_yn "Home Assistant smart-home panel? (installs Home Assistant in Docker unless you have one)" "${was_ha:-0}"; then
      WANT_HA=1
      if [[ -n "$TTY" && -z "$HA_URL" ]]; then
        read -r -p "    Already run Home Assistant? Its address (blank = install it here): " HA_URL <"$TTY" || HA_URL=""
      fi
    else
      WANT_HA=0
    fi
  fi
  if [[ -z "$WANT_AUDIO" ]]; then
    if ask_yn "Audio controls (experimental: speakers, Bluetooth, now playing)?" "${was_audio:-0}"; then WANT_AUDIO=1; else WANT_AUDIO=0; fi
  fi
  if [[ "$WANT_DESKTOP" == 1 && -z "$HEADLESS_TWEAKS" ]] && is_headless; then
    if ask_yn "No monitor is attached. Keep the screen from locking so the desktop stays reachable?" 1; then HEADLESS_TWEAKS=1; else HEADLESS_TWEAKS=0; fi
  fi
}

# ---------- base install ----------
install_base_packages() {
  local missing=()
  have git || missing+=(git)
  have curl || missing+=(curl)
  have python3 || missing+=(python3)
  have ip || missing+=(iproute2)
  have openssl || missing+=(openssl)
  case "$PM" in
    apt-get) python3 -c 'import venv, ensurepip' 2>/dev/null || missing+=(python3-venv) ;;
    pacman|dnf|zypper) : ;;
  esac
  if [[ ${#missing[@]} -gt 0 ]]; then
    [[ "$PM" == pacman ]] && missing=("${missing[@]/python3/python}")
    [[ "$PM" == dnf ]] && missing=("${missing[@]/iproute2/iproute}")
    pkg_install "${missing[@]}" || die "Could not install ${missing[*]}."
  fi
  python3 - <<'PY' || die "Wormhole needs Python 3.9 or newer."
import sys
sys.exit(0 if sys.version_info >= (3, 9) else 1)
PY
  ok "System packages"
}

fetch_code() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
  if [[ -n "$here" && -f "$here/server.py" && -f "$here/hub.py" ]]; then
    APP_DIR="$here"
    ok "Using this checkout: $APP_DIR"
    return
  fi
  if [[ -d "$APP_DIR/.git" ]]; then
    git -C "$APP_DIR" fetch -q origin "$BRANCH" && git -C "$APP_DIR" checkout -q "$BRANCH" && git -C "$APP_DIR" pull -q --ff-only origin "$BRANCH" \
      || warn "Could not update $APP_DIR (local changes?). Keeping what is there."
    ok "Updated $APP_DIR"
  else
    mkdir -p "$(dirname "$APP_DIR")"
    git clone -q --depth 1 --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
    ok "Downloaded to $APP_DIR"
  fi
}

python_env() {
  [[ -x "$APP_DIR/.venv/bin/python" ]] || python3 -m venv "$APP_DIR/.venv" \
    || die "Could not create a Python virtual environment (Debian/Ubuntu: sudo apt install python3-venv)."
  "$APP_DIR/.venv/bin/python" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
  "$APP_DIR/.venv/bin/python" -m pip install -q -r "$APP_DIR/requirements.txt"
  ok "Python environment"
}

# Merge settings into config.json. Keeps the passcode, secret key and tokens already there.
write_config() { # write_config key=json ...
  mkdir -p "$CONFIG_DIR" "$STATE_DIR/uploads" && chmod 700 "$CONFIG_DIR" "$STATE_DIR" "$STATE_DIR/uploads"
  CONFIG_FILE="$CONFIG_FILE" "$APP_DIR/.venv/bin/python" - "$@" <<'PY'
import json, os, secrets, sys
from pathlib import Path
path = Path(os.environ["CONFIG_FILE"])
cfg = {}
if path.is_file():
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        path.rename(path.with_suffix(".json.broken"))
cfg.setdefault("secret_key", secrets.token_hex(32))
cfg.setdefault("port", 5001)
for arg in sys.argv[1:]:
    key, _, raw = arg.partition("=")
    value = json.loads(raw)
    node = cfg
    *parents, leaf = key.split(".")
    for p in parents:
        node = node.setdefault(p, {})
    node[leaf] = value
tmp = path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
os.chmod(tmp, 0o600)
os.replace(tmp, path)
PY
}

config_get() { # config_get dotted.key
  CONFIG_FILE="$CONFIG_FILE" python3 - "$1" <<'PY' 2>/dev/null || true
import json, os, sys
try:
    node = json.load(open(os.environ["CONFIG_FILE"]))
    for part in sys.argv[1].split("."):
        node = node[part]
    print(node if not isinstance(node, (dict, list)) else json.dumps(node))
except Exception:
    pass
PY
}

GENERATED_PASSCODE=""
set_passcode() {
  if [[ -n "$(config_get password_hash)" && $RESET_PASSCODE -eq 0 && -z "${WORMHOLE_PASSCODE:-}" ]]; then
    ok "Keeping your existing passcode"
    return
  fi
  local pass="${WORMHOLE_PASSCODE:-}" confirm
  if [[ -z "$pass" && -n "$TTY" ]]; then
    while true; do
      read -r -s -p "    Choose a Wormhole passcode (8+ characters): " pass <"$TTY"; printf '\n'
      [[ ${#pass} -ge 8 ]] || { warn "Too short."; continue; }
      read -r -s -p "    Type it again: " confirm <"$TTY"; printf '\n'
      [[ "$pass" == "$confirm" ]] && break
      warn "They don't match."
    done
  elif [[ -z "$pass" ]]; then
    pass="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')"
    GENERATED_PASSCODE="$pass"
  fi
  [[ ${#pass} -ge 8 ]] || die "The passcode must be at least 8 characters."
  local hash
  hash="$(WORMHOLE_PASSCODE="$pass" "$APP_DIR/.venv/bin/python" -c 'import os; from werkzeug.security import generate_password_hash; print(generate_password_hash(os.environ["WORMHOLE_PASSCODE"]))')"
  write_config "password_hash=\"$hash\"" "secret_key=\"$(python3 -c 'import secrets; print(secrets.token_hex(32))')\""
  ok "Passcode set"
}

# ---------- Docker (for the desktop relay and Home Assistant) ----------
DOCKER="docker"
DOCKER_GROUP_ADDED=0
ensure_docker() {
  DOCKER_GROUP_ADDED=1   # means: Docker is in use, check the user manager can reach it
  if ! have docker; then
    info "Installing Docker"
    case "$PM" in
      apt-get) pkg_install docker.io ;;
      dnf) pkg_install moby-engine || pkg_install docker ;;
      pacman) pkg_install docker ;;
      zypper) pkg_install docker ;;
      *) die "Install Docker (https://docs.docker.com/engine/install/) and rerun." ;;
    esac || die "Could not install Docker. Install it (https://docs.docker.com/engine/install/) and rerun."
  fi
  if ! docker info >/dev/null 2>&1; then
    need_sudo
    $SUDO systemctl enable --now docker >/dev/null 2>&1 || true
    # In the group already but this session started before that: it still has to be applied.
    getent group docker | cut -d: -f4 | tr ',' '\n' | grep -qx "$USER" || $SUDO usermod -aG docker "$USER"
    DOCKER="$SUDO docker"
  fi
  $DOCKER info >/dev/null 2>&1 || die "Docker is installed but not running. Check: sudo systemctl status docker"
}

container_running() { [[ "$($DOCKER inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" == true ]]; }

setup_guacd() {
  ensure_docker
  if $DOCKER inspect wormhole-guacd >/dev/null 2>&1; then
    container_running wormhole-guacd || $DOCKER start wormhole-guacd >/dev/null
  else
    info "Starting the desktop stream relay (guacd)"
    $DOCKER pull -q "$GUACD_IMAGE" >/dev/null
    # Host network, but guacd listens on 127.0.0.1 only: nothing outside this machine can reach it.
    $DOCKER run -d --name wormhole-guacd --restart unless-stopped --network host \
      --entrypoint /opt/guacamole/sbin/guacd "$GUACD_IMAGE" -b 127.0.0.1 -l 4822 -L info -f >/dev/null
  fi
  ok "Stream relay (guacd) on 127.0.0.1:4822"
}

# ---------- remote desktop backends ----------
setup_gnome_desktop() {
  have grdctl || pkg_install gnome-remote-desktop || die "Install gnome-remote-desktop and rerun."
  local certs="$HOME/.local/share/gnome-remote-desktop/certificates" status
  status="$(grdctl status --show-credentials 2>/dev/null || true)"
  if ! grep -q "TLS certificate: /" <<<"$status"; then
    mkdir -p "$certs"
    openssl req -new -newkey rsa:2048 -days 3650 -nodes -x509 -subj "/CN=wormhole-$(uname -n)" \
      -keyout "$certs/rdp-tls.key" -out "$certs/rdp-tls.crt" >/dev/null 2>&1
    chmod 600 "$certs/rdp-tls.key"
    grdctl rdp set-tls-key "$certs/rdp-tls.key"
    grdctl rdp set-tls-cert "$certs/rdp-tls.crt"
  fi
  if ! grep -Eq "Username: [^ (]" <<<"$status"; then
    # Random credentials: only Wormhole uses them (it reads them with grdctl), you never type them.
    local rdp_pass
    rdp_pass="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
    grdctl rdp set-credentials "wormhole" "$rdp_pass" \
      || die "GNOME could not store the remote desktop password. Log in to the desktop once (so the keyring unlocks), then rerun."
  fi
  grdctl rdp disable-view-only >/dev/null 2>&1 || true
  grdctl rdp enable
  systemctl --user enable --now gnome-remote-desktop.service >/dev/null 2>&1 \
    || systemctl --user restart gnome-remote-desktop.service
  if is_headless; then
    gsettings set org.gnome.desktop.remote-desktop.rdp screen-share-mode extend 2>/dev/null || true
  fi
  write_config 'desktop={"mode": "gnome"}'
  ok "GNOME Remote Desktop: your real screen, mouse, keyboard, sound and clipboard"
}

xrdp_session_command() {
  local s
  for s in startplasma-x11 startxfce4 mate-session cinnamon-session startlxqt budgie-desktop lxsession; do
    have "$s" && { echo "$s"; return; }
  done
}

setup_xrdp_desktop() {
  if [[ $INSTALL_DE -eq 1 && "$DESKTOP_KIND" == none ]]; then
    info "Installing the XFCE desktop (a few minutes)"
    case "$PM" in
      apt-get) pkg_install xfce4 xfce4-terminal dbus-x11 ;;
      dnf) need_sudo; $SUDO dnf groupinstall -y -q "Xfce Desktop" >>"$LOG" 2>&1 || pkg_install xfce4-session xfwm4 xfdesktop xfce4-terminal ;;
      pacman) pkg_install xfce4 ;;
      zypper) pkg_install -t pattern xfce ;;
      *) die "Install a desktop environment yourself, then rerun." ;;
    esac
  fi
  if ! have xrdp; then
    case "$PM" in
      apt-get) pkg_install xrdp xorgxrdp ;;
      dnf|zypper) pkg_install xrdp xorgxrdp ;;
      pacman) die "On Arch, install xrdp and xorgxrdp from the AUR (e.g. yay -S xrdp xorgxrdp), then rerun." ;;
      *) die "Install xrdp, then rerun." ;;
    esac
  fi
  local session; session="$(xrdp_session_command)"
  [[ -n "$session" ]] || die "No desktop session found for xrdp. Rerun with --install-desktop."
  if [[ ! -f "$HOME/.xsession" ]] || ! grep -q "$session" "$HOME/.xsession"; then
    printf '#!/bin/sh\n# Written by the Wormhole installer: the desktop xrdp starts.\nexec %s\n' "$session" >"$HOME/.xsession"
    chmod +x "$HOME/.xsession"
  fi
  need_sudo
  # Only Wormhole (on this machine) needs to reach xrdp: listen on loopback.
  if [[ -f /etc/xrdp/xrdp.ini ]] && grep -Eq '^port=3389$' /etc/xrdp/xrdp.ini; then
    $SUDO sed -i 's|^port=3389$|port=tcp://127.0.0.1:3389|' /etc/xrdp/xrdp.ini
  fi
  getent group ssl-cert >/dev/null && $SUDO usermod -aG ssl-cert xrdp 2>/dev/null || true
  $SUDO systemctl enable --now xrdp >/dev/null 2>&1 || $SUDO systemctl restart xrdp
  write_config "desktop={\"mode\": \"rdp\", \"host\": \"127.0.0.1\", \"port\": 3389, \"username\": \"$USER\"}"
  ok "xrdp with $session: sign in with your Linux password inside the desktop tab"
  info "Tip: xrdp opens its own session. Log out of the same desktop on a local monitor first, or it may close at once."
}

setup_vnc_desktop() {
  local host="${VNC_TARGET%:*}" port="${VNC_TARGET##*:}"
  [[ -n "$VNC_TARGET" ]] || { host=127.0.0.1; port=5900; }
  [[ "$port" =~ ^[0-9]+$ ]] || die "--vnc wants HOST:PORT, e.g. 127.0.0.1:5900"
  local vnc_pass="${WORMHOLE_VNC_PASSWORD:-}"
  write_config "desktop={\"mode\": \"vnc\", \"host\": \"$host\", \"port\": $port, \"password\": $(python3 -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$vnc_pass")}"
  ok "VNC server at $host:$port (set its password with WORMHOLE_VNC_PASSWORD=... or in config.json)"
}

headless_tweaks() {
  [[ "$HEADLESS_TWEAKS" == 1 ]] || return 0
  if have gsettings; then
    gsettings set org.gnome.desktop.screensaver lock-enabled false 2>/dev/null || true
    gsettings set org.gnome.desktop.session idle-delay 0 2>/dev/null || true
    gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type nothing 2>/dev/null || true
  fi
  ok "Screen lock and sleep off"
  if [[ -f /etc/gdm3/custom.conf || -f /etc/gdm/custom.conf ]]; then
    info "For a machine that reboots with no one at it, turn on automatic login:"
    info "  Settings > System > Users > Automatic Login (GNOME), so the desktop exists after a reboot."
  fi
}

setup_desktop() {
  step "Remote desktop"
  local backend="$DESKTOP_BACKEND"
  if [[ "$backend" == auto ]]; then
    case "$DESKTOP_KIND" in
      gnome) backend=gnome ;;
      *) backend=xrdp ;;
    esac
  fi
  setup_guacd
  case "$backend" in
    gnome) setup_gnome_desktop ;;
    xrdp|rdp) setup_xrdp_desktop ;;
    vnc) setup_vnc_desktop ;;
    *) die "Unknown --desktop-backend $backend (use gnome, xrdp or vnc)" ;;
  esac
  headless_tweaks
  write_config 'features.desktop=true'
}

# ---------- Home Assistant ----------
setup_home_assistant() {
  step "Home Assistant"
  if [[ -n "$HA_URL" ]]; then
    write_config "home_assistant.url=\"${HA_URL%/}\"" 'features.home_assistant=true'
    ok "Using your Home Assistant at $HA_URL"
    return
  fi
  if curl -fsS -m 2 -o /dev/null http://127.0.0.1:8123/manifest.json 2>/dev/null; then
    write_config 'home_assistant.url="http://127.0.0.1:8123"' 'features.home_assistant=true'
    ok "Found Home Assistant already running on this machine"
    return
  fi
  ensure_docker
  if ! $DOCKER inspect homeassistant >/dev/null 2>&1; then
    info "Installing Home Assistant (Docker, about 1.5 GB)"
    mkdir -p "$DATA_DIR/homeassistant"
    $DOCKER pull -q "$HA_IMAGE" >/dev/null
    $DOCKER run -d --name homeassistant --restart unless-stopped --network host --privileged \
      -e TZ="$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)" \
      -v "$DATA_DIR/homeassistant:/config" -v /run/dbus:/run/dbus:ro "$HA_IMAGE" >/dev/null
  else
    container_running homeassistant || $DOCKER start homeassistant >/dev/null
  fi
  write_config 'home_assistant.url="http://127.0.0.1:8123"' 'features.home_assistant=true'
  ok "Home Assistant is starting on port 8123 (first start takes a minute)"
}

# ---------- Audio (experimental) ----------
setup_audio() {
  step "Audio (experimental)"
  local pkgs=()
  have playerctl || pkgs+=(playerctl)
  if ! have bluetoothctl; then
    case "$PM" in pacman) pkgs+=(bluez bluez-utils) ;; *) pkgs+=(bluez) ;; esac
  fi
  if ! have wpctl && ! have pactl; then
    case "$PM" in pacman) pkgs+=(libpulse) ;; *) pkgs+=(pulseaudio-utils) ;; esac
  fi
  if [[ ${#pkgs[@]} -gt 0 ]]; then pkg_install "${pkgs[@]}" || warn "Could not install ${pkgs[*]}. The Audio tab shows what is missing."; fi
  write_config 'features.audio=true'
  ok "Audio tab: any MPRIS player (Spotify, spotifyd, ncspot, mpv, ...), any PipeWire/PulseAudio output, Bluetooth"
}

# ---------- service ----------
graphical_session() { # is this user logged in to a desktop right now?
  local s
  for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk -v u="$USER" '$3 == u {print $1}'); do
    [[ "$(loginctl show-session "$s" -p Type --value 2>/dev/null)" =~ ^(x11|wayland|mir)$ ]] && return 0
  done
  return 1
}

# The systemd user manager only gets new groups when it restarts. Wormhole runs under it,
# so the Services tab can use Docker only after that.
manager_has_docker() {
  local gid pid
  gid="$(getent group docker | cut -d: -f3)"; [[ -n "$gid" ]] || return 0
  [[ "$(id -u)" -eq 0 ]] && return 0
  pid="$(systemctl show "user@$(id -u).service" -p MainPID --value 2>/dev/null)"
  [[ -n "$pid" && "$pid" != 0 && -r "/proc/$pid/status" ]] || return 0
  grep -E '^Groups:' "/proc/$pid/status" | tr -s ' \t' '\n' | grep -qx "$gid"
}

apply_docker_group() {
  [[ $DOCKER_GROUP_ADDED -eq 1 ]] || return 0
  getent group docker | cut -d: -f4 | tr ',' '\n' | grep -qx "$USER" || return 0
  manager_has_docker && return 0
  # Not from a desktop session, and not from Wormhole's own terminal: both live under that manager.
  if graphical_session || grep -q "wormhole.service" /proc/self/cgroup 2>/dev/null; then
    DOCKER_RELOGIN=1
    return 0
  fi
  need_sudo
  $SUDO systemctl restart "user@$(id -u).service" && sleep 1
  for _ in $(seq 1 20); do systemctl --user show-environment >/dev/null 2>&1 && break; sleep 0.3; done
  ok "Docker access applied to the user session"
}
DOCKER_RELOGIN=0

install_service() {
  apply_docker_group
  mkdir -p "$UNIT_DIR"
  local port; port="$(config_get port)"; port="${port:-5001}"
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@PORT@|$port|g" "$APP_DIR/contrib/wormhole.service" >"$UNIT_DIR/wormhole.service"
  systemctl --user daemon-reload
  systemctl --user enable wormhole.service >/dev/null 2>&1
  systemctl --user restart wormhole.service
  # Keep running after you log out and start at boot.
  if [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]]; then
    loginctl enable-linger "$USER" 2>/dev/null || { need_sudo; $SUDO loginctl enable-linger "$USER" 2>/dev/null; } || warn "Could not enable lingering: Wormhole stops when you log out."
  fi
  mkdir -p "$BIN_DIR"
  ln -sf "$APP_DIR/bin/wormhole" "$BIN_DIR/wormhole"
  ok "Service running (systemctl --user status wormhole)"
}

wait_for_server() {
  local port; port="$(config_get port)"; port="${port:-5001}"
  for _ in $(seq 1 30); do
    curl -fs -m 2 -o /dev/null "http://127.0.0.1:$port/api/status" 2>/dev/null && return 0
    sleep 0.5
  done
  warn "Wormhole did not answer yet. See: journalctl --user -u wormhole -n 50"
}

summary() {
  local port lan ts
  port="$(config_get port)"; port="${port:-5001}"
  lan="$(ip -4 route get 192.0.2.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1)"
  ts="$(have tailscale && tailscale ip -4 2>/dev/null | head -1 || true)"
  printf '\n%sWormhole is ready.%s\n\n' "$G$B" "$N"
  printf '  Open   %shttp://%s:%s%s  (this network)\n' "$B" "${lan:-localhost}" "$port" "$N"
  [[ -n "$ts" ]] && printf '         %shttp://%s:%s%s  (anywhere, over Tailscale)\n' "$B" "$ts" "$port" "$N"
  if [[ -n "$GENERATED_PASSCODE" ]]; then
    printf '  Passcode  %s%s%s  (shown once; change it with: wormhole passcode)\n' "$A$B" "$GENERATED_PASSCODE" "$N"
  fi
  if [[ $DOCKER_RELOGIN -eq 1 ]]; then
    printf '\n  %sOne more step:%s log out and back in (or reboot) once, so Wormhole can manage Docker.\n' "$A" "$N"
  fi
  printf '\n  Manage    wormhole status | doctor | logs | update | enable <feature> | disable <feature>\n'
  [[ ":$PATH:" == *":$BIN_DIR:"* ]] || printf '            (%s is not on your PATH yet: open a new shell, or run %s/wormhole)\n' "$BIN_DIR" "$BIN_DIR"
  if [[ "$WANT_HA" == 1 && -z "$HA_URL" ]]; then
    printf '\n  Home Assistant: finish its setup at http://%s:8123, create a long-lived token\n' "${lan:-localhost}"
    printf '  (your profile > Security), then paste it in Wormhole'"'"'s Home tab.\n'
  fi
  if systemctl is-active -q ufw 2>/dev/null || systemctl is-active -q firewalld 2>/dev/null; then
    printf '\n  %sFirewall is on:%s allow the port if other devices cannot connect:\n' "$A" "$N"
    printf '    sudo ufw allow %s/tcp    or    sudo firewall-cmd --permanent --add-port=%s/tcp && sudo firewall-cmd --reload\n' "$port" "$port"
  fi
  if [[ -z "$ts" ]]; then
    printf '\n  %sTip:%s to reach this machine from anywhere, install Tailscale: https://tailscale.com/download\n' "$D" "$N"
  fi
  printf '\n'
}

# ---------- main ----------
main() {
  printf '%sWormhole%s: a web dashboard for this Linux machine (%s)\n' "$B" "$N" "$(uname -n)"

  if [[ -n "$ONLY" ]]; then
    existing_config || die "Wormhole isn't installed yet. Run the installer without --only first."
    APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
    case "$ONLY" in
      desktop) setup_desktop ;;
      home-assistant|home_assistant) WANT_HA=1; setup_home_assistant ;;
      audio) setup_audio ;;
      *) die "--only takes desktop, home-assistant or audio" ;;
    esac
    apply_docker_group
    systemctl --user restart wormhole.service
    ok "Done. Reload Wormhole in your browser."
    [[ $DOCKER_RELOGIN -eq 1 ]] && warn "Log out and back in (or reboot) once, so Wormhole can manage Docker."
    return
  fi

  step "Options"
  choose_features
  info "Desktop: $([[ $WANT_DESKTOP == 1 ]] && echo on || echo off) · Home Assistant: $([[ $WANT_HA == 1 ]] && echo on || echo off) · Audio: $([[ $WANT_AUDIO == 1 ]] && echo on || echo off) · Terminal: $([[ $WANT_TERMINAL == 1 ]] && echo on || echo off)"

  step "Installing"
  install_base_packages
  fetch_code
  python_env
  local share="${SHARE:-$(config_get root)}"; share="${share:-$HOME}"
  [[ -d "$share" ]] || die "--share $share is not a folder."
  local port="${PORT:-$(config_get port)}"; port="${port:-5001}"
  [[ "$port" =~ ^[0-9]+$ ]] || die "--port must be a number."
  write_config "port=$port" "root=\"$(cd "$share" && pwd)\"" \
    "features.terminal=$([[ $WANT_TERMINAL == 1 ]] && echo true || echo false)" \
    "features.services=$([[ $WANT_SERVICES == 1 ]] && echo true || echo false)" \
    "features.desktop=false" \
    "features.home_assistant=$([[ $WANT_HA == 1 ]] && echo true || echo false)" \
    "features.audio=false"
  set_passcode

  [[ "$WANT_DESKTOP" == 1 ]] && setup_desktop
  [[ "$WANT_HA" == 1 ]] && setup_home_assistant
  [[ "$WANT_AUDIO" == 1 ]] && setup_audio

  step "Starting Wormhole"
  install_service
  wait_for_server
  summary
}

main
