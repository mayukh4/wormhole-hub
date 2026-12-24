# Wormhole: notes for AI agents

- **Installing Wormhole for a user?** Follow [docs/agents/install.md](docs/agents/install.md).
- **Building a custom Home panel?** Follow [docs/custom-home.md](docs/custom-home.md). Put files in
  `~/.config/wormhole/custom/`, never in the app folder.
- **Changing Wormhole's code?** Read on.

## Layout

| Path | Role |
|---|---|
| `server.py` | Flask app: auth, rate limits, CSP, files/uploads/trash, feature flags, Home Assistant and audio routes, WebSockets, `/custom/` |
| `hub.py` | System telemetry, remote desktop (GNOME RDP / RDP / VNC detection), guacd bridge (`GuacFramer`), PTY terminal, Docker/systemd/process helpers, Home Assistant client |
| `audio.py` | Experimental audio: PipeWire/PulseAudio outputs, bluetoothctl, playerctl |
| `static/index.html`, `app.js`, `hub.css` | The single-page app. Tabs hide themselves when their feature is off |
| `static/home.js` | Built-in Home tab (`<wormhole-home>`) |
| `static/audio.js` | Audio tab (`<wormhole-audio>`) |
| `static/vendor/` | Vendored guacamole-common-js, xterm.js, fonts. No CDNs (CSP is `default-src 'self'`) |
| `install.sh` | One-command installer. Idempotent: keeps the passcode and previous choices |
| `bin/wormhole` | The CLI (`status`, `doctor`, `enable`, `update`, ...) |
| `contrib/wormhole.service` | systemd user unit template (`@APP_DIR@`, `@PORT@`) |
| `examples/custom-home/` | Example custom Home panel |
| `tests/` | pytest |

## Runtime

- Gunicorn, 1 worker, 32 threads, as a systemd **user** service. Keep 1 worker: WebSocket sessions share process state.
- Config: `~/.config/wormhole/config.json` (mode 600). Read it with `load_config()` each time; don't cache
  values that the CLI can change (passcode, features).
- Feature flags: `FEATURE_DEFAULTS` in `server.py`; gate routes with `@require_feature("name")`.
- Desktop: browser ⇄ `/ws/desktop` ⇄ guacd (Docker, 127.0.0.1:4822) ⇄ RDP/VNC. guacd framing must go through
  `GuacFramer` (instructions can contain `;`).
- Werkzeug reports `ws`/`wss` as the scheme on WebSocket routes: normalise to `http`/`https` before comparing origins.

## Rules

1. Every route: `@require_auth`. Every change: `@require_same_origin`. WebSockets: `_check_ws_security()`.
2. Never return or log `config.json`, the state folder, tokens or desktop credentials. `is_protected()` guards
   the Files tab and zips.
3. Commands are argument lists, never `shell=True`. Validate every value from the browser with a pattern first.
4. Home Assistant: only services in `HA_ALLOWED_SERVICES`; the entity must belong to the called domain.
5. No `ProtectSystem`, `PrivateTmp` or `NoNewPrivileges` in the unit: the terminal, Docker, sudo and the user
   D-Bus need a normal session.
6. Design: graphite surfaces, warm ink, one amber accent (`--amber`), Archivo + JetBrains Mono, sentence case,
   works at 390 px. No glows, gradients or glassmorphism.

## Test

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
PYTHONPATH=. .venv/bin/pytest -q tests/
.venv/bin/shellcheck -S warning install.sh bin/wormhole
```

Installer changes: test on a clean machine. A systemd container works: `docker run --privileged --cgroupns=host
-v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run ubuntu-with-systemd`, then run `install.sh` as a normal user with
lingering on.
