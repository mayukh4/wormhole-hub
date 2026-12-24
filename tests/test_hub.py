import importlib
import json
import sys

import pytest
from werkzeug.security import generate_password_hash

import hub


@pytest.fixture()
def env(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "password_hash": generate_password_hash("test-passcode"),
        "secret_key": "test-secret",
        "features": {"desktop": True, "home_assistant": True, "audio": True},
    }))
    monkeypatch.setenv("WORMHOLE_ROOT", str(root))
    monkeypatch.setenv("WORMHOLE_CONFIG", str(config))
    monkeypatch.setenv("WORMHOLE_STATE", str(tmp_path / "state"))
    import server
    server = importlib.reload(server)
    server.app.config["TESTING"] = True
    return server, server.app.test_client()


def login(client):
    res = client.post("/api/login", json={"passcode": "test-passcode"})
    assert res.status_code == 200


def test_guac_framer_handles_splits_and_embedded_semicolons():
    framer = hub.GuacFramer()
    msg1 = hub.guac_encode("blob", "1", "abc;def,ghi;123")
    msg2 = hub.guac_encode("sync", "99999")
    wire = msg1 + msg2
    # Feed byte-by-byte / awkward splits
    out = []
    out.extend(framer.feed(wire[:5]))
    assert out == []
    out.extend(framer.feed(wire[5:18]))
    assert out == []
    out.extend(framer.feed(wire[18:]))
    assert out == [msg1, msg2]


def test_hub_endpoints_require_auth(env):
    _, client = env
    for path in (
        "/api/system/overview",
        "/api/places",
        "/api/desktop/status",
        "/api/docker/containers",
        "/api/services",
        "/api/processes",
        "/api/ha/state",
        "/api/ha/history",
        "/api/ha/overview",
        "/api/audio",
        "/custom/home.js",
    ):
        assert client.get(path).status_code == 401
    assert client.post("/api/desktop/ensure").status_code == 401
    assert client.post("/api/ha/service/light/turn_on", json={}).status_code == 401
    assert client.post("/api/ha/config", json={"token": "x"}).status_code == 401
    assert client.post("/api/audio/volume", json={"volume": 0.5}).status_code == 401
    assert client.post("/api/docker/containers/test/restart").status_code == 401
    assert client.post("/api/services/user/foo.service/restart").status_code == 401
    assert client.post("/api/processes/99999/signal", json={"signal": "TERM"}).status_code == 401


def test_hub_endpoints_authenticated_and_validation(env):
    _, client = env
    login(client)

    ov = client.get("/api/system/overview")
    assert ov.status_code == 200
    data = ov.get_json()
    assert "hostname" in data and "memory" in data and "desktop" in data

    places = client.get("/api/places")
    assert places.status_code == 200
    assert isinstance(places.get_json()["places"], list)

    procs = client.get("/api/processes?sort=mem")
    assert procs.status_code == 200
    assert len(procs.get_json()["processes"]) > 0

    # Validation guards
    assert client.post("/api/docker/containers/bad;id/restart").status_code == 400
    assert client.post("/api/docker/containers/valid/rm").status_code == 400
    assert client.post("/api/services/system/ssh.service/restart").status_code == 400
    assert client.post("/api/services/user/wormhole.service/stop").status_code == 400
    assert client.post("/api/services/user/bad;unit/restart").status_code == 400
    assert client.post("/api/processes/1/signal", json={"signal": "TERM"}).status_code == 400

    # HA proxy returns unconfigured gracefully when no token in test config
    ha_st = client.get("/api/ha/state")
    assert ha_st.status_code == 200
    assert ha_st.get_json()["configured"] is False
    # HA service allowlist rejects disallowed domains/scripts
    ok, _ = hub.ha_call_service("http://127.0.0.1:8123", "tok", "homeassistant", "restart", {})
    assert not ok
    ok, _ = hub.ha_call_service("http://127.0.0.1:8123", "tok", "script", "arbitrary_evil", {})
    assert not ok


def test_ha_service_allowlist():
    url, tok = "http://127.0.0.1:9", "tok"
    assert not hub.ha_call_service(url, tok, "homeassistant", "restart", {})[0]
    assert not hub.ha_call_service(url, tok, "shell_command", "anything", {})[0]
    assert not hub.ha_call_service(url, tok, "light", "reload", {})[0]
    assert not hub.ha_call_service(url, tok, "script", "bad-name;rm", {})[0]
    # entity_id must belong to the domain that is called
    ok, msg = hub.ha_call_service(url, tok, "switch", "turn_on", {"entity_id": "lock.front_door"})
    assert not ok and "domain" in msg
    ok, msg = hub.ha_call_service(url, tok, "light", "turn_on", {"entity_id": ["light.a", "../x"]})
    assert not ok


def test_ha_overview_groups_by_area(monkeypatch):
    states = [
        {"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk"}},
        {"entity_id": "sensor.temp", "state": "21", "attributes": {"device_class": "temperature"}},
        {"entity_id": "sensor.uptime", "state": "5", "attributes": {}},
        {"entity_id": "switch.hidden", "state": "off", "attributes": {}},
        {"entity_id": "switch.porch", "state": "off", "attributes": {}},
    ]

    def fake(_url, _tok, path, method="GET", body=None, timeout=6):
        if path == "/api/states":
            return True, 200, states
        if "is_hidden_entity" in body["template"]:
            return True, 200, ["switch.hidden"]
        return True, 200, [{"id": "office", "name": "Office", "entities": ["light.desk", "sensor.temp", "sensor.uptime"]}]

    monkeypatch.setattr(hub, "_ha_request", fake)
    ok, data = hub.ha_overview("http://ha", "tok")
    assert ok
    names = [(a["name"], [e["entity_id"] for e in a["entities"]]) for a in data["areas"]]
    assert names == [("Office", ["light.desk", "sensor.temp"]), ("Other", ["switch.porch"])]


def test_features_turn_routes_off(env, tmp_path):
    server, client = env
    login(client)
    cfg = json.loads(server.CONFIG_PATH.read_text())
    cfg["features"] = {"terminal": False, "services": False, "desktop": False, "home_assistant": False, "audio": False}
    server.CONFIG_PATH.write_text(json.dumps(cfg))
    for path in ("/api/services", "/api/docker/containers", "/api/processes", "/api/desktop/status",
                 "/api/ha/state", "/api/ha/overview", "/api/audio"):
        assert client.get(path).status_code == 404, path
    status = client.get("/api/status").get_json()
    assert status["features"]["home_assistant"] is False and status["features"]["terminal"] is False
    assert client.get("/api/system/overview").get_json()["desktop"]["enabled"] is False


def test_status_hides_details_before_login(env):
    _, client = env
    data = client.get("/api/status").get_json()
    assert data["authenticated"] is False and "addresses" not in data and "features" not in data


def test_ha_config_rejects_bad_urls(env):
    _, client = env
    login(client)
    res = client.post("/api/ha/config", json={"token": "x" * 40, "url": "file:///etc/passwd"})
    assert res.status_code == 400


def test_custom_panel_files_are_served_from_custom_dir_only(env, tmp_path):
    server, client = env
    login(client)
    custom = server.CUSTOM_DIR
    custom.mkdir(parents=True, exist_ok=True)
    (custom / "home.js").write_text("customElements.define('wormhole-home-custom', class extends HTMLElement {});")
    (tmp_path / "secret.txt").write_text("no")
    assert client.get("/custom/home.js").status_code == 200
    assert client.get("/api/status").get_json()["custom_home"] is True
    assert client.get("/custom/../secret.txt").status_code == 404
    assert client.get("/custom/%2e%2e/secret.txt").status_code == 404


def test_audio_rejects_bad_input():
    import audio
    assert audio.action("bluetooth", {"action": "connect", "mac": "AA:BB; reboot"})[0] is False
    assert audio.action("player", {"action": "rm -rf"})[0] is False
    assert audio.action("player", {"action": "next", "player": "spotify;id"})[0] is False
    assert audio.action("output", {"sink": "$(reboot)"})[0] is False
    assert audio.action("volume", {"volume": "loud"})[0] is False
    assert audio.action("nope", {})[0] is False
