import importlib
import base64
import json

import pytest
from werkzeug.security import generate_password_hash


@pytest.fixture()
def env(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"password_hash": generate_password_hash("test-passcode"), "secret_key": "test-secret"}))
    monkeypatch.setenv("WORMHOLE_ROOT", str(root))
    monkeypatch.setenv("WORMHOLE_CONFIG", str(config))
    monkeypatch.setenv("WORMHOLE_STATE", str(tmp_path / "state"))
    import server
    importlib.reload(server)
    server.app.config.update(TESTING=True)
    return server.app.test_client(), root, server


def login(client):
    return client.post("/api/login", json={"passcode": "test-passcode"})


def test_authentication_required(env):
    client, _, _ = env
    assert client.get("/api/files").status_code == 401
    assert client.post("/api/login", json={"passcode": "wrong"}).status_code == 401
    assert login(client).status_code == 200
    assert client.get("/api/files").status_code == 200


def test_lists_dotfiles_without_absolute_paths(env):
    client, root, _ = env
    (root / ".secret").write_text("hidden")
    (root / "folder").mkdir()
    login(client)
    data = client.get("/api/files").get_json()
    assert [item["name"] for item in data["files"]] == ["folder", ".secret"]
    assert all(str(root) not in item["path"] for item in data["files"])


def test_blocks_traversal_and_symlink_escape(env, tmp_path):
    client, root, _ = env
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    (root / "escape").symlink_to(outside)
    login(client)
    assert client.get("/api/download?path=../outside.txt").status_code == 400
    names = [item["name"] for item in client.get("/api/files").get_json()["files"]]
    assert "escape" not in names


def test_creates_nested_upload_folders_safely(env):
    client, root, _ = env
    login(client)
    root_response = client.post("/api/folders", json={"path": "/", "name": "conferences", "unique": True})
    assert root_response.status_code == 200
    folder_path = root_response.get_json()["folder"]["path"]
    assert folder_path == "/conferences"
    child_response = client.post("/api/folders", json={"path": folder_path, "name": "2026"})
    assert child_response.status_code == 200
    assert (root / "conferences" / "2026").is_dir()
    assert client.post("/api/folders", json={"path": "/", "name": ".."}).status_code == 400


def test_root_upload_folder_gets_collision_name(env):
    client, root, _ = env
    (root / "conferences").mkdir()
    login(client)
    response = client.post("/api/folders", json={"path": "/", "name": "conferences", "unique": True})
    assert response.status_code == 200
    assert response.get_json()["folder"]["path"] == "/conferences_copy1"


def test_upload_and_collision_name(env):
    client, root, _ = env
    login(client)
    payload = b"hello wormhole"
    for expected in ("hello.txt", "hello_copy1.txt"):
        started = client.post("/api/uploads", json={"path": "/", "filename": "hello.txt", "size": len(payload)})
        upload_id = started.get_json()["upload_id"]
        assert client.put(f"/api/uploads/{upload_id}/0", data=payload).status_code == 200
        assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 200
        assert (root / expected).read_bytes() == payload


def test_browser_compatible_post_chunk_upload(env):
    client, root, _ = env
    login(client)
    payload = b"posted chunk"
    started = client.post("/api/uploads", json={"path": "/", "filename": "posted.txt", "size": len(payload)})
    upload_id = started.get_json()["upload_id"]
    assert client.post(f"/api/uploads/{upload_id}/0", data=payload, content_type="application/octet-stream").status_code == 200
    assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 200
    assert (root / "posted.txt").read_bytes() == payload


def test_base64_chunk_fallback(env):
    client, root, _ = env
    login(client)
    payload = b"encoded browser fallback"
    started = client.post("/api/uploads", json={"path": "/", "filename": "encoded.txt", "size": len(payload)})
    upload_id = started.get_json()["upload_id"]
    response = client.post(
        f"/api/uploads/{upload_id}/0/encoded",
        json={"data": base64.b64encode(payload).decode("ascii")},
    )
    assert response.status_code == 200
    assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 200
    assert (root / "encoded.txt").read_bytes() == payload


def test_incomplete_and_wrong_size_uploads_fail(env):
    client, _, server = env
    login(client)
    started = client.post("/api/uploads", json={"path": "/", "filename": "large.bin", "size": server.CHUNK_SIZE + 1})
    upload_id = started.get_json()["upload_id"]
    client.put(f"/api/uploads/{upload_id}/0", data=b"x")
    assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 409
    started = client.post("/api/uploads", json={"path": "/", "filename": "bad.bin", "size": 10})
    upload_id = started.get_json()["upload_id"]
    client.put(f"/api/uploads/{upload_id}/0", data=b"short")
    assert client.post(f"/api/uploads/{upload_id}/complete").status_code == 409


def test_download_ranges_and_origin_check(env):
    client, root, _ = env
    (root / "range.bin").write_bytes(b"0123456789")
    assert client.post("/api/login", json={"passcode": "test-passcode"}, headers={"Origin": "http://evil.example"}).status_code == 403
    login(client)
    response = client.get("/api/download?path=/range.bin", headers={"Range": "bytes=2-5"})
    assert response.status_code == 206
    assert response.data == b"2345"


def test_accepts_https_origin_from_local_reverse_proxy(env):
    client, _, _ = env
    response = client.post(
        "/api/login",
        json={"passcode": "test-passcode"},
        base_url="http://127.0.0.1:5001",
        headers={
            "Host": "box.example-tailnet.ts.net:8443",
            "Origin": "https://box.example-tailnet.ts.net:8443",
            "X-Forwarded-Proto": "https",
        },
    )
    assert response.status_code == 200


def test_does_not_trust_forwarded_origin_from_lan_client(env):
    client, _, _ = env
    response = client.post(
        "/api/login",
        json={"passcode": "test-passcode"},
        base_url="http://192.168.1.50:5001",
        environ_overrides={"REMOTE_ADDR": "192.168.40.20"},
        headers={
            "Origin": "https://192.168.1.50:5001",
            "X-Forwarded-Proto": "https",
        },
    )
    assert response.status_code == 403


def test_streamed_folder_zip(env):
    client, root, server = env
    if server.zipstream is None:
        pytest.skip("zipstream-ng is not installed")
    folder = root / "docs"
    folder.mkdir()
    (folder / "note.txt").write_text("hello")
    login(client)
    response = client.get("/api/download-folder?path=/docs")
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("application/zip")
    assert len(response.data) > 20
import pytest

def login(client):
    return client.post("/api/login", json={"passcode": "test-passcode"})

def test_preview_and_inline_download(env):
    client, root, _ = env
    (root / "hello.py").write_text("print('hello world')\n")
    (root / "image.png").write_bytes(b"fake-png-bytes")
    login(client)

    # Inline download for safe media
    res = client.get("/api/download?path=/image.png&inline=1")
    assert res.status_code == 200
    assert "attachment" not in res.headers.get("Content-Disposition", "")
    assert res.data == b"fake-png-bytes"

    # Code files default to attachment even if inline is requested (XSS protection)
    code_res = client.get("/api/download?path=/hello.py&inline=1")
    assert "attachment" in code_res.headers.get("Content-Disposition", "")

    # Preview
    res = client.get("/api/preview?path=/hello.py")
    assert res.status_code == 200
    data = res.get_json()
    assert data["name"] == "hello.py"
    assert "hello world" in data["content"]
    assert data["truncated"] is False

    # Blocked traversal
    assert client.get("/api/preview?path=../outside.txt").status_code == 400

def test_rename(env):
    client, root, _ = env
    (root / "doc.txt").write_text("content")
    login(client)

    # Rename file
    res = client.post("/api/files/rename", json={"path": "/doc.txt", "new_name": "renamed.txt"})
    assert res.status_code == 200
    assert not (root / "doc.txt").exists()
    assert (root / "renamed.txt").exists()
    assert (root / "renamed.txt").read_text() == "content"

    # Collision refusal
    (root / "other.txt").write_text("foo")
    res = client.post("/api/files/rename", json={"path": "/renamed.txt", "new_name": "other.txt"})
    assert res.status_code == 409

    # Refuse root rename
    assert client.post("/api/files/rename", json={"path": "/", "new_name": "root2"}).status_code == 400

def test_move(env):
    client, root, _ = env
    (root / "f1.txt").write_text("1")
    (root / "f2.txt").write_text("2")
    folder = root / "dest"
    folder.mkdir()
    login(client)

    res = client.post("/api/files/move", json={"paths": ["/f1.txt", "/f2.txt"], "target_dir": "/dest"})
    assert res.status_code == 200
    data = res.get_json()
    assert data["moved"] == 2
    assert not (root / "f1.txt").exists()
    assert (root / "dest" / "f1.txt").exists()
    assert (root / "dest" / "f2.txt").exists()

def test_download_batch(env):
    client, root, server = env
    if server.zipstream is None:
        pytest.skip("zipstream not installed")
    (root / "a.txt").write_text("aaa")
    (root / "b.txt").write_text("bbb")
    login(client)

    res = client.post("/api/download-batch", json={"paths": ["/a.txt", "/b.txt"]})
    assert res.status_code == 200
    assert res.headers["Content-Type"].startswith("application/zip")
    assert len(res.data) > 30

def test_trash_and_restore(env):
    client, root, _ = env
    (root / "junk.txt").write_text("trash me")
    login(client)

    # Soft delete (moves to trash)
    del_res = client.delete("/api/files?path=/junk.txt")
    assert del_res.status_code == 200
    data = del_res.get_json()
    assert data["trashed"] is True
    trash_id = data["trash_id"]
    assert not (root / "junk.txt").exists()

    # List trash
    trash_res = client.get("/api/trash")
    assert trash_res.status_code == 200
    items = trash_res.get_json()["items"]
    assert any(item["id"] == trash_id for item in items)

    # Restore from trash
    rest_res = client.post("/api/trash/restore", json={"id": trash_id})
    assert rest_res.status_code == 200
    assert (root / "junk.txt").exists()
    assert (root / "junk.txt").read_text() == "trash me"

    # Batch delete
    (root / "b1.txt").write_text("b1")
    (root / "b2.txt").write_text("b2")
    bdel_res = client.post("/api/files/batch-delete", json={"paths": ["/b1.txt", "/b2.txt"], "permanent": True})
    assert bdel_res.status_code == 200
    assert not (root / "b1.txt").exists()
    assert not (root / "b2.txt").exists()


def test_security_hardening(env):
    client, root, srv = env
    login(client)

    # 1. Protection of config and state directory
    secret_dir = root / ".local" / "state" / "wormhole"
    secret_dir.mkdir(parents=True, exist_ok=True)
    (secret_dir / "secret.txt").write_text("classified")
    fake_cfg = root / ".config" / "wormhole" / "config.json"
    fake_cfg.parent.mkdir(parents=True, exist_ok=True)
    fake_cfg.write_text('{"secret": "token"}')

    old_state = srv.STATE_DIR
    old_cfg = srv.CONFIG_PATH
    srv.STATE_DIR = secret_dir
    srv.CONFIG_PATH = fake_cfg
    try:
        # Direct access denied
        res = client.get("/api/preview?path=/.local/state/wormhole/secret.txt")
        assert res.status_code == 400
        assert "Access denied" in res.get_json().get("error", "")

        cfg_res = client.get("/api/preview?path=/.config/wormhole/config.json")
        assert cfg_res.status_code == 400
        assert "Access denied" in cfg_res.get_json().get("error", "")

        # Hiding from file listing
        list_res = client.get("/api/files?path=/.config/wormhole")
        assert list_res.status_code == 200
        files = list_res.get_json()["files"]
        assert not any(f["name"] == "config.json" for f in files)
    finally:
        srv.STATE_DIR = old_state
        srv.CONFIG_PATH = old_cfg

    # Default CSP on normal responses
    norm_res = client.get("/api/status")
    assert "default-src 'self'" in norm_res.headers.get("Content-Security-Policy", "")

    # 2. Inline download headers: sandbox CSP on media, SAMEORIGIN on PDF
    (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    img_res = client.get("/api/download?path=/photo.png&inline=1")
    assert img_res.status_code == 200
    assert "sandbox; default-src 'none'" in img_res.headers.get("Content-Security-Policy", "")

    (root / "doc.pdf").write_bytes(b"%PDF-1.4\n")
    pdf_res = client.get("/api/download?path=/doc.pdf&inline=1")
    assert pdf_res.status_code == 200
    assert pdf_res.headers.get("X-Frame-Options") == "SAMEORIGIN"

    # 3. Reject invalid trash IDs (trailing newline, non-hex)
    assert client.post("/api/trash/restore", json={"id": "0" * 32 + "\n"}).status_code == 400
    assert client.post("/api/trash/restore", json={"id": "xyz"}).status_code == 400
    assert client.post("/api/trash/restore", json={"id": 12345}).status_code == 400


def test_zips_never_include_wormhole_secrets(env, tmp_path, monkeypatch):
    import io
    import zipfile
    client, root, server = env
    # Put the config file inside the shared folder, as it is when the share root is /.
    secret = root / ".config" / "wormhole" / "config.json"
    secret.parent.mkdir(parents=True)
    secret.write_text(server.CONFIG_PATH.read_text())
    monkeypatch.setattr(server, "CONFIG_PATH", secret)
    (root / ".config" / "other.txt").write_text("fine")
    login(client)
    for url in ("/api/download-folder?path=/.config", "/api/download-batch?paths=/.config"):
        names = zipfile.ZipFile(io.BytesIO(client.get(url).data)).namelist()
        assert any(n.endswith("other.txt") for n in names)
        assert not any(n.endswith("config.json") for n in names), url
