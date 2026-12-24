# Contributing

Bug reports, fixes and new features are welcome. For a big change, open an issue first.

## Run it from a checkout

```bash
git clone https://github.com/mayukh4/wormhole-hub && cd wormhole-hub
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
mkdir -p /tmp/wh && .venv/bin/python -c "import json; from werkzeug.security import generate_password_hash as h; json.dump({'password_hash': h('dev-passcode'), 'secret_key': 'dev', 'features': {'desktop': True, 'home_assistant': True, 'audio': True}}, open('/tmp/wh/config.json', 'w'))"
WORMHOLE_CONFIG=/tmp/wh/config.json WORMHOLE_STATE=/tmp/wh/state .venv/bin/gunicorn --threads 16 --bind 127.0.0.1:5099 server:app
```

Open http://127.0.0.1:5099 (passcode `dev-passcode`). Frontend files in `static/` reload without a restart.

## Before a pull request

```bash
PYTHONPATH=. .venv/bin/pytest -q tests/
.venv/bin/shellcheck -S warning install.sh bin/wormhole
```

- Keep every new route behind `require_auth`, and changes behind `require_same_origin`.
- No CDN links: put libraries in `static/vendor/`.
- Match the look in `static/hub.css`: graphite surfaces, warm ink, one amber accent.
- Test the installer on a clean machine or VM when you change it.

Architecture notes are in [AGENTS.md](AGENTS.md).
