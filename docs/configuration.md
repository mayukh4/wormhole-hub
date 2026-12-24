# Configuration

Everything is in `~/.config/wormhole/config.json` (mode 600). The installer and `wormhole` write it; you can edit
it by hand, then run `wormhole restart`.

```json
{
  "port": 5001,
  "root": "/home/you",
  "features": {"terminal": true, "services": true, "desktop": true, "home_assistant": false, "audio": false},
  "desktop": {"mode": "auto"},
  "home_assistant": {"url": "http://127.0.0.1:8123", "token": "…", "public_url": "http://192.168.1.50:8123"},
  "password_hash": "…",
  "secret_key": "…"
}
```

| Key | Meaning |
|---|---|
| `port` | Port to listen on. After changing: `wormhole update` (it rewrites the service) |
| `root` | Folder the Files tab can see. `/` for the whole disk |
| `features` | Tabs that are on |
| `desktop` | See [desktop.md](desktop.md#settings) |
| `home_assistant.public_url` | Address the "Open Home Assistant" link uses (default: this machine, port 8123) |
| `tailscale_https` | Optional HTTPS address shown under Addresses |
| `lan_ip`, `tailscale_ip` | Override the addresses Wormhole detects |

Other places:

| Path | What |
|---|---|
| `~/.local/share/wormhole-hub` | The code (a git checkout; `wormhole update` pulls it) |
| `~/.config/wormhole/custom/` | Your [custom Home panel](custom-home.md) |
| `~/.local/state/wormhole/` | Uploads in progress and the trash |
| `~/.config/systemd/user/wormhole.service` | The service |

Environment variables (for development): `WORMHOLE_CONFIG`, `WORMHOLE_ROOT`, `WORMHOLE_STATE`, `WORMHOLE_CUSTOM`,
`WORMHOLE_HA_URL`, `WORMHOLE_HA_TOKEN`.
