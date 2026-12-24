import base64
import binascii
import glob
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections import defaultdict, deque
from functools import wraps
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, Response, jsonify, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash

import audio
import hub

try:
    from simple_websocket import ConnectionClosed, Server as WSServer
except ImportError:
    ConnectionClosed = Exception
    WSServer = None

try:
    import zipstream
except ImportError:
    zipstream = None

VERSION = "0.1.0"
APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("WORMHOLE_CONFIG", Path.home() / ".config/wormhole/config.json")).expanduser()
CONFIG_DIR = CONFIG_PATH.parent
CUSTOM_DIR = Path(os.environ.get("WORMHOLE_CUSTOM", CONFIG_DIR / "custom")).expanduser()
STATE_DIR = Path(os.environ.get("WORMHOLE_STATE", Path.home() / ".local/state/wormhole")).expanduser()
UPLOAD_DIR = STATE_DIR / "uploads"
TRASH_DIR = STATE_DIR / "trash"
MAX_UPLOAD = 10 * 1024 * 1024 * 1024
CHUNK_SIZE = 4 * 1024 * 1024
UPLOAD_TTL = 86400
LOGIN_WINDOW = 600
LOGIN_LIMIT = 8
SAFE_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")

INLINE_MIME_ALLOWLIST = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "image/bmp",
    "image/x-icon",
    "video/mp4",
    "video/webm",
    "video/quicktime",
    "video/x-matroska",
    "audio/mpeg",
    "audio/wav",
    "audio/flac",
    "audio/aac",
    "audio/ogg",
    "audio/mp4",
    "application/pdf",
}


def load_config():
    if not CONFIG_PATH.is_file():
        return {}
    try:
        value = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


CONFIG = load_config()
# Folder the Files tab can see. Default: your home folder. "/" shares the whole disk.
HOME_DIR = Path(os.environ.get("WORMHOLE_ROOT") or CONFIG.get("root") or Path.home()).expanduser().resolve()

# Optional parts. The installer writes these; `wormhole enable|disable <feature>` changes them.
FEATURE_DEFAULTS = {
    "terminal": True,
    "services": True,
    "desktop": False,
    "home_assistant": False,
    "audio": False,
}


def features(cfg=None):
    cfg = load_config() if cfg is None else cfg
    chosen = cfg.get("features") if isinstance(cfg.get("features"), dict) else {}
    return {name: bool(chosen.get(name, default)) for name, default in FEATURE_DEFAULTS.items()}


def save_config(cfg):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)


app = Flask(__name__, static_folder=str(APP_DIR / "static"), static_url_path="/static")
app.secret_key = os.environ.get("WORMHOLE_SECRET_KEY") or CONFIG.get("secret_key") or secrets.token_hex(32)
app.config.update(
    MAX_CONTENT_LENGTH=CHUNK_SIZE + CHUNK_SIZE // 3 + 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=False,
    PERMANENT_SESSION_LIFETIME=7 * 86400,
)
_login_attempts = defaultdict(deque)
_attempts_lock = threading.Lock()
_cpu_prev = {"idle": 0, "total": 0}
_cpu_lock = threading.Lock()


def api_error(message, status=400):
    return jsonify({"error": message}), status


def authenticated():
    return bool(session.get("authenticated"))


def require_auth(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not authenticated():
            return api_error("Authentication required", 401)
        return view(*args, **kwargs)
    return wrapped


def first_forwarded_value(value):
    return (value or "").split(",", 1)[0].strip()


def external_request_origin():
    scheme, host = request.scheme, request.host
    try:
        proxy_is_local = ipaddress.ip_address(request.remote_addr or "").is_loopback
    except ValueError:
        proxy_is_local = False
    if proxy_is_local:
        scheme = first_forwarded_value(request.headers.get("X-Forwarded-Proto")) or scheme
        host = first_forwarded_value(request.headers.get("X-Forwarded-Host")) or host
    scheme = scheme.lower()
    if scheme == "ws":
        scheme = "http"
    elif scheme == "wss":
        scheme = "https"
    return f"{scheme}://{host.lower()}"


def normalize_origin(value):
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.path not in ("", "/"):
        return None
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def require_feature(name):
    def decorate(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not features().get(name):
                return api_error(f"The {name.replace('_', ' ')} feature is turned off. Turn it on with: wormhole enable {name.replace('_', '-')}", 404)
            return view(*args, **kwargs)
        return wrapped
    return decorate


def require_same_origin(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        origin = request.headers.get("Origin")
        expected = external_request_origin()
        normalized = normalize_origin(origin) if origin else None
        if origin and (not normalized or not hmac.compare_digest(normalized, expected)):
            return api_error("Invalid request origin", 403)
        return view(*args, **kwargs)
    return wrapped


def clean_relative_path(raw):
    raw = (raw or "").replace("\\", "/").strip()
    if raw in ("", "/", "."):
        return Path()
    parts = [part for part in raw.lstrip("/").split("/") if part not in ("", ".")]
    if any(part == ".." or "\x00" in part for part in parts):
        raise ValueError("Invalid path")
    return Path(*parts)


def is_protected(path):
    """Wormhole's own secrets: config.json (passcode hash, tokens) and the state folder."""
    try:
        resolved = Path(path).resolve()
    except OSError:
        return True
    cfg = CONFIG_PATH.resolve()
    st = STATE_DIR.resolve()
    return resolved == cfg or resolved == st or resolved.is_relative_to(st) or resolved.name == cfg.name + ".tmp"


def resolve_existing(raw, kind=None):
    candidate = (HOME_DIR / clean_relative_path(raw)).resolve(strict=True)
    try:
        candidate.relative_to(HOME_DIR)
    except ValueError as exc:
        raise ValueError("Path is outside the shared folder") from exc
    if is_protected(candidate):
        raise ValueError("Access denied to service state and configuration")
    if kind == "file" and not candidate.is_file():
        raise FileNotFoundError
    if kind == "dir" and not candidate.is_dir():
        raise FileNotFoundError
    return candidate


def normalize_filename(name):
    if not isinstance(name, str):
        raise ValueError("Filename is required")
    name = name.strip()
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ValueError("Invalid filename")
    return name


def unique_destination(directory, filename):
    filename = normalize_filename(filename)
    stem, suffix = Path(filename).stem, Path(filename).suffix
    candidate, index = directory / filename, 1
    while candidate.exists():
        candidate = directory / f"{stem}_copy{index}{suffix}"
        index += 1
    return candidate


def relative_string(path):
    relative = path.relative_to(HOME_DIR)
    return "/" if relative == Path() else "/" + relative.as_posix()


def entry_info(path):
    stat = path.stat()
    return {"name": path.name or HOME_DIR.name, "path": relative_string(path), "is_dir": path.is_dir(), "size": None if path.is_dir() else stat.st_size, "modified": stat.st_mtime}


def login_blocked(ip):
    with _attempts_lock:
        attempts, now = _login_attempts[ip], time.time()
        while attempts and attempts[0] < now - LOGIN_WINDOW:
            attempts.popleft()
        return len(attempts) >= LOGIN_LIMIT


def record_failed_login(ip):
    with _attempts_lock:
        _login_attempts[ip].append(time.time())


def cleanup_stale_uploads():
    if not UPLOAD_DIR.exists():
        return
    cutoff = time.time() - UPLOAD_TTL
    for item in UPLOAD_DIR.iterdir():
        try:
            if item.is_dir() and item.stat().st_mtime < cutoff:
                shutil.rmtree(item)
        except OSError:
            pass


def upload_workspace(upload_id):
    if not SAFE_UPLOAD_ID.fullmatch(upload_id or ""):
        raise ValueError("Invalid upload ID")
    workspace = UPLOAD_DIR / upload_id
    if not workspace.is_dir():
        raise FileNotFoundError
    return workspace


def read_upload_meta(workspace):
    return json.loads((workspace / "meta.json").read_text(encoding="utf-8"))


def content_disposition(filename):
    ascii_name = filename.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def _lan_ip():
    """The address other machines on the network reach this one at (no packet is sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            ip = probe.getsockname()[0]
            return None if ip.startswith("127.") or ipaddress.ip_address(ip) in _TAILSCALE_NET else ip
    except OSError:
        return None


def network_addresses():
    addresses = {"localhost": "127.0.0.1"}
    for ip in hub.interface_ipv4s():
        try:
            parsed = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if parsed in _TAILSCALE_NET:
            addresses.setdefault("tailscale", ip)
        elif parsed.is_private and not parsed.is_loopback:
            addresses.setdefault("lan", ip)
    lan = _lan_ip()
    if lan:
        addresses["lan"] = lan
    cfg = load_config()
    if cfg.get("tailscale_ip"):
        addresses["tailscale"] = cfg["tailscale_ip"]
    if cfg.get("lan_ip"):
        addresses["lan"] = cfg["lan_ip"]
    return addresses


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    if "X-Frame-Options" not in response.headers:
        response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; frame-src 'self'; worker-src 'self' blob:; connect-src 'self' ws: wss:")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


def home_path():
    try:
        home = Path.home().resolve(strict=True)
        home.relative_to(HOME_DIR)
        return relative_string(home)
    except (OSError, ValueError):
        return "/"


@app.get("/api/status")
def status():
    origin = external_request_origin()
    cfg = load_config()
    body = {
        "authenticated": authenticated(),
        "configured": bool(cfg.get("password_hash")),
        "hostname": socket.gethostname(),
        "version": VERSION,
        "origin": origin,
        "secure": origin.startswith("https://"),
    }
    if authenticated():
        body.update({
            "root_name": HOME_DIR.name or "Disk",
            "home": home_path(),
            "addresses": network_addresses(),
            "port": int(cfg.get("port", 5001)),
            "zip_available": zipstream is not None,
            "tailscale_https": cfg.get("tailscale_https"),
            "features": features(cfg),
            "custom_home": (CUSTOM_DIR / "home.js").is_file(),
        })
    return jsonify(body)


def _cpu_sample():
    with open("/proc/stat", encoding="ascii") as handle:
        fields = handle.readline().split()
    values = [int(x) for x in fields[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return idle, sum(values)


def cpu_percent():
    try:
        idle, total = _cpu_sample()
    except (OSError, ValueError, IndexError):
        return None
    with _cpu_lock:
        previous = dict(_cpu_prev)
        _cpu_prev["idle"], _cpu_prev["total"] = idle, total
    delta_total = total - previous["total"]
    delta_idle = idle - previous["idle"]
    if previous["total"] == 0 or delta_total <= 0:
        return None
    return round((1 - delta_idle / delta_total) * 100, 1)


def memory_info():
    try:
        info = {}
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, _, value = line.partition(":")
                info[key.strip()] = int(value.split()[0]) * 1024
        total, available = info.get("MemTotal"), info.get("MemAvailable")
        if not total or available is None:
            return None
        used = total - available
        return {"used": used, "total": total, "percent": round(used / total * 100, 1)}
    except (OSError, ValueError):
        return None


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def nvidia_gpu_info():
    fields = "name,utilization.gpu,memory.used,memory.total,power.draw,power.limit,temperature.gpu"
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    gpus = []
    for line in result.stdout.strip().splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) < 7:
            continue
        mem_used, mem_total = _to_float(cols[2]), _to_float(cols[3])
        gpus.append({
            "name": cols[0],
            "util": _to_float(cols[1]),
            "mem_used": int(mem_used * 1024 * 1024) if mem_used is not None else None,
            "mem_total": int(mem_total * 1024 * 1024) if mem_total is not None else None,
            "power": _to_float(cols[4]),
            "power_limit": _to_float(cols[5]),
            "temp": _to_float(cols[6]),
        })
    return gpus


def _read_text(path):
    try:
        with open(path, encoding="ascii") as handle:
            return handle.read().strip()
    except OSError:
        return None


def _read_int(path):
    try:
        return int(_read_text(path))
    except (TypeError, ValueError):
        return None


def amd_gpu_info():
    gpus = []
    for device in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
        if _read_text(os.path.join(device, "vendor")) != "0x1002":
            continue
        util = _read_int(os.path.join(device, "gpu_busy_percent"))
        power = power_limit = temp = None
        for hwmon in glob.glob(os.path.join(device, "hwmon", "hwmon*")):
            micro = _read_int(os.path.join(hwmon, "power1_average"))
            if micro is None:
                micro = _read_int(os.path.join(hwmon, "power1_input"))
            cap = _read_int(os.path.join(hwmon, "power1_cap"))
            milli = _read_int(os.path.join(hwmon, "temp1_input"))
            if micro is not None:
                power = round(micro / 1_000_000, 1)
            if cap is not None:
                power_limit = round(cap / 1_000_000, 1)
            if milli is not None:
                temp = round(milli / 1000)
            if power is not None or temp is not None:
                break
        gpus.append({
            "name": hub.gpu_marketing_name(),
            "util": float(util) if util is not None else None,
            "mem_used": _read_int(os.path.join(device, "mem_info_vram_used")),
            "mem_total": _read_int(os.path.join(device, "mem_info_vram_total")),
            "power": power,
            "power_limit": power_limit,
            "temp": temp,
        })
    return gpus


def gpu_info():
    return nvidia_gpu_info() or amd_gpu_info()


def disk_info():
    try:
        usage = shutil.disk_usage(HOME_DIR)
        if not usage.total:
            return None
        return {"used": usage.used, "total": usage.total, "percent": round(usage.used / usage.total * 100, 1)}
    except (OSError, ValueError):
        return None


@app.get("/api/stats")
@require_auth
def stats():
    return jsonify({"cpu": cpu_percent(), "cores": os.cpu_count(), "memory": memory_info(), "disk": disk_info(), "gpus": gpu_info(), "temps": hub.system_temperatures()})


@app.post("/api/login")
@require_same_origin
def login():
    password_hash = load_config().get("password_hash")
    if not password_hash:
        return api_error("Wormhole has no passcode yet. Run: wormhole passcode", 503)
    ip = request.remote_addr or "unknown"
    if login_blocked(ip):
        return api_error("Too many attempts. Try again in 10 minutes.", 429)
    passcode = (request.get_json(silent=True) or {}).get("passcode", "")
    if not isinstance(passcode, str) or not check_password_hash(password_hash, passcode):
        record_failed_login(ip)
        time.sleep(0.25)
        return api_error("Invalid passcode", 401)
    with _attempts_lock:
        _login_attempts.pop(ip, None)
    session.clear()
    session["authenticated"] = True
    session.permanent = True
    return jsonify({"status": "ok"})


@app.post("/api/logout")
@require_same_origin
def logout():
    session.clear()
    return jsonify({"status": "ok"})


@app.get("/api/files")
@require_auth
def list_files():
    try:
        directory = resolve_existing(request.args.get("path", "/"), "dir")
        entries = []
        cfg = CONFIG_PATH.resolve()
        st = STATE_DIR.resolve()
        for child in directory.iterdir():
            try:
                resolved = child.resolve(strict=True)
                resolved.relative_to(HOME_DIR)
                if resolved == cfg or resolved == st or resolved.is_relative_to(st):
                    continue
                entries.append(entry_info(resolved))
            except (OSError, ValueError):
                continue
        entries.sort(key=lambda item: (not item["is_dir"], item["name"].casefold()))
        return jsonify({"path": relative_string(directory), "files": entries})
    except FileNotFoundError:
        return api_error("Folder not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Unable to open folder", 400)


@app.post("/api/folders")
@require_auth
@require_same_origin
def create_folder():
    payload = request.get_json(silent=True) or {}
    try:
        parent = resolve_existing(payload.get("path", "/"), "dir")
        name = normalize_filename(payload.get("name"))
        destination = parent / name
        if payload.get("unique"):
            destination = unique_destination(parent, name)
        if destination.exists():
            resolved = destination.resolve(strict=True)
            resolved.relative_to(HOME_DIR)
            if not resolved.is_dir():
                return api_error("A file already uses that name", 409)
            destination = resolved
        else:
            destination.mkdir(mode=0o700)
        return jsonify({"status": "ok", "folder": entry_info(destination)})
    except FileNotFoundError:
        return api_error("Parent folder not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Could not create folder", 400)



def move_to_trash(target: Path) -> str:
    TRASH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    trash_id = uuid.uuid4().hex
    trash_item_dir = TRASH_DIR / trash_id
    trash_item_dir.mkdir(parents=True, mode=0o700)
    meta = {
        "id": trash_id,
        "name": target.name,
        "original_path": relative_string(target),
        "is_dir": target.is_dir(),
        "size": None if target.is_dir() else target.stat().st_size,
        "trashed_at": time.time(),
    }
    (trash_item_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    shutil.move(str(target), str(trash_item_dir / target.name))
    return trash_id

@app.delete("/api/files")
@require_auth
@require_same_origin
def delete_entry():
    try:
        target = resolve_existing(request.args.get("path", ""))
    except FileNotFoundError:
        return api_error("File not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid path", 400)
    if target == HOME_DIR:
        return api_error("Cannot delete the shared root", 400)

    permanent = request.args.get("permanent") in ("1", "true")
    if permanent:
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            return api_error(f"Could not delete: {exc}", 500)
        return jsonify({"status": "ok", "permanent": True})

    try:
        trash_id = move_to_trash(target)
        return jsonify({"status": "ok", "trashed": True, "trash_id": trash_id})
    except OSError as exc:
        return api_error(f"Could not move to trash: {exc}", 500)


@app.get("/api/download")
@require_auth
def download():
    try:
        path = resolve_existing(request.args.get("path", ""), "file")
    except FileNotFoundError:
        return api_error("File not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid path", 400)
    mimetype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    inline = (request.args.get("inline") in ("1", "true")) and (mimetype in INLINE_MIME_ALLOWLIST)
    resp = send_file(path, mimetype=mimetype, as_attachment=not inline, download_name=path.name, conditional=True, etag=True)
    if inline:
        if mimetype == "application/pdf":
            resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        else:
            resp.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return resp


@app.get("/api/download-folder")
@require_auth
def download_folder():
    if zipstream is None:
        return api_error("Folder downloads require zipstream-ng", 503)
    try:
        directory = resolve_existing(request.args.get("path", "/"), "dir")
    except FileNotFoundError:
        return api_error("Folder not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid path", 400)
    archive = zipstream.ZipStream(compress_type=zipstream.ZIP_DEFLATED)
    root_name = directory.name or HOME_DIR.name
    for current, dirs, files in os.walk(directory, followlinks=False):
        current_path = Path(current)
        valid_dirs = []
        for name in dirs:
            candidate = current_path / name
            try:
                candidate.resolve().relative_to(HOME_DIR)
                if not candidate.is_symlink() and not is_protected(candidate):
                    valid_dirs.append(name)
            except (OSError, ValueError):
                pass
        dirs[:] = valid_dirs
        relative_dir = current_path.relative_to(directory)
        if not files and not dirs:
            archive.add(b"", (Path(root_name) / relative_dir).as_posix().rstrip("/") + "/")
        for name in files:
            source = current_path / name
            try:
                resolved = source.resolve(strict=True)
                resolved.relative_to(HOME_DIR)
            except (OSError, ValueError):
                continue
            if is_protected(resolved):
                continue
            archive.add_path(resolved, (Path(root_name) / relative_dir / name).as_posix(), recurse=False)
    return Response(archive, mimetype="application/zip", headers={"Content-Disposition": content_disposition(f"{root_name}.zip")})



@app.get("/api/preview")
@require_auth
def preview():
    try:
        path = resolve_existing(request.args.get("path", ""), "file")
    except FileNotFoundError:
        return api_error("File not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid path", 400)

    stat = path.stat()
    max_preview = 512 * 1024
    is_truncated = False
    try:
        with path.open("rb") as f:
            chunk = f.read(max_preview + 1)
        if len(chunk) > max_preview:
            chunk = chunk[:max_preview]
            is_truncated = True
        content = chunk.decode("utf-8", errors="replace")
    except (OSError, UnicodeDecodeError) as exc:
        return api_error(f"Cannot read file: {exc}", 400)

    mimetype = mimetypes.guess_type(path.name)[0] or "text/plain"
    return jsonify({
        "name": path.name,
        "path": relative_string(path),
        "size": stat.st_size,
        "mimetype": mimetype,
        "content": content,
        "truncated": is_truncated,
    })


@app.post("/api/files/rename")
@require_auth
@require_same_origin
def rename_entry():
    payload = request.get_json(silent=True) or {}
    try:
        target = resolve_existing(payload.get("path", ""))
        new_name = normalize_filename(payload.get("new_name"))
    except FileNotFoundError:
        return api_error("Item not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid path", 400)

    if target == HOME_DIR:
        return api_error("Cannot rename the shared root", 400)

    destination = target.parent / new_name
    try:
        destination.resolve().relative_to(HOME_DIR)
    except (OSError, ValueError):
        return api_error("Invalid destination", 400)

    if destination.exists():
        return api_error("An item with that name already exists", 409)

    try:
        shutil.move(str(target), str(destination))
    except OSError as exc:
        return api_error(f"Could not rename: {exc}", 500)

    return jsonify({"status": "ok", "entry": entry_info(destination)})


@app.post("/api/files/move")
@require_auth
@require_same_origin
def move_entries():
    payload = request.get_json(silent=True) or {}
    paths = payload.get("paths", [])
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, list) or not paths:
        return api_error("At least one path is required", 400)

    try:
        dest_dir = resolve_existing(payload.get("target_dir", "/"), "dir")
    except FileNotFoundError:
        return api_error("Target directory not found", 404)
    except (OSError, ValueError) as exc:
        return api_error(str(exc) or "Invalid target directory", 400)

    moved = []
    for raw_path in paths:
        try:
            target = resolve_existing(raw_path)
            if target == HOME_DIR:
                continue
            if target == dest_dir or dest_dir.is_relative_to(target):
                continue
            destination = dest_dir / target.name
            if destination.exists():
                destination = unique_destination(dest_dir, target.name)
            shutil.move(str(target), str(destination))
            moved.append(relative_string(destination))
        except (OSError, ValueError):
            continue

    return jsonify({"status": "ok", "moved": len(moved), "paths": moved})


@app.route("/api/download-batch", methods=["GET", "POST"])
@require_auth
def download_batch():
    if zipstream is None:
        return api_error("Batch downloads require zipstream-ng", 503)

    paths = []
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        paths = payload.get("paths", [])
        if isinstance(paths, str):
            paths = [paths]
    else:
        raw_paths = request.args.getlist("paths")
        if not raw_paths:
            p_arg = request.args.get("paths", "")
            try:
                paths = json.loads(p_arg) if p_arg.startswith("[") else [p.strip() for p in p_arg.split(",") if p.strip()]
            except json.JSONDecodeError:
                paths = [p.strip() for p in p_arg.split(",") if p.strip()]
        else:
            paths = raw_paths

    if not paths:
        return api_error("No paths specified", 400)

    archive = zipstream.ZipStream(compress_type=zipstream.ZIP_DEFLATED)
    added = 0
    used_names = set()

    for raw in paths:
        try:
            target = resolve_existing(raw)
        except (OSError, ValueError, FileNotFoundError):
            continue

        base_name = target.name or "root"
        archive_name = base_name
        counter = 1
        stem, suffix = Path(base_name).stem, Path(base_name).suffix
        while archive_name in used_names:
            archive_name = f"{stem}_{counter}{suffix}"
            counter += 1
        used_names.add(archive_name)

        if target.is_file():
            archive.add_path(target, archive_name, recurse=False)
            added += 1
        elif target.is_dir():
            for current, dirs, files in os.walk(target, followlinks=False):
                current_path = Path(current)
                valid_dirs = []
                for name in dirs:
                    cand = current_path / name
                    try:
                        cand.resolve().relative_to(HOME_DIR)
                        if not cand.is_symlink() and not is_protected(cand):
                            valid_dirs.append(name)
                    except (OSError, ValueError):
                        pass
                dirs[:] = valid_dirs
                rel_dir = current_path.relative_to(target)
                if not files and not dirs:
                    archive.add(b"", (Path(archive_name) / rel_dir).as_posix().rstrip("/") + "/")
                for name in files:
                    source = current_path / name
                    try:
                        res = source.resolve(strict=True)
                        res.relative_to(HOME_DIR)
                    except (OSError, ValueError):
                        continue
                    if is_protected(res):
                        continue
                    archive.add_path(res, (Path(archive_name) / rel_dir / name).as_posix(), recurse=False)
            added += 1

    if added == 0:
        return api_error("No valid items to download", 404)

    return Response(
        archive,
        mimetype="application/zip",
        headers={"Content-Disposition": content_disposition("wormhole-selection.zip")},
    )


@app.post("/api/files/batch-delete")
@require_auth
@require_same_origin
def batch_delete():
    payload = request.get_json(silent=True) or {}
    paths = payload.get("paths", [])
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, list) or not paths:
        return api_error("At least one path is required", 400)

    permanent = payload.get("permanent") is True
    deleted = 0
    TRASH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)

    for raw in paths:
        try:
            target = resolve_existing(raw)
            if target == HOME_DIR:
                continue
            if permanent:
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
            else:
                move_to_trash(target)
            deleted += 1
        except (OSError, ValueError, FileNotFoundError):
            continue

    return jsonify({"status": "ok", "deleted": deleted})


@app.get("/api/trash")
@require_auth
def list_trash():
    if not TRASH_DIR.exists():
        return jsonify({"items": []})
    items = []
    for item_dir in TRASH_DIR.iterdir():
        if not item_dir.is_dir():
            continue
        meta_file = item_dir / "meta.json"
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                items.append(meta)
            except (OSError, json.JSONDecodeError):
                continue
    items.sort(key=lambda x: x.get("trashed_at", 0), reverse=True)
    return jsonify({"items": items})


@app.post("/api/trash/restore")
@require_auth
@require_same_origin
def restore_trash():
    payload = request.get_json(silent=True) or {}
    trash_id = payload.get("id")
    if not isinstance(trash_id, str) or not SAFE_UPLOAD_ID.fullmatch(trash_id):
        return api_error("Invalid trash ID", 400)

    trash_item_dir = TRASH_DIR / trash_id
    meta_file = trash_item_dir / "meta.json"
    if not trash_item_dir.is_dir() or not meta_file.is_file():
        return api_error("Item not found in trash", 404)

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        original_rel = meta.get("original_path", "")
        clean_rel = clean_relative_path(original_rel)
        dest_path = (HOME_DIR / clean_rel).resolve()
        dest_path.relative_to(HOME_DIR)
    except (OSError, ValueError, json.JSONDecodeError):
        return api_error("Invalid restore destination", 400)

    parent = dest_path.parent
    if not parent.exists():
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    stored_file = trash_item_dir / meta.get("name", dest_path.name)
    if not stored_file.exists():
        candidates = [c for c in trash_item_dir.iterdir() if c.name != "meta.json"]
        if candidates:
            stored_file = candidates[0]
        else:
            return api_error("Trash item data missing", 404)

    final_dest = dest_path
    if final_dest.exists():
        final_dest = unique_destination(parent, stored_file.name)

    try:
        shutil.move(str(stored_file), str(final_dest))
        shutil.rmtree(trash_item_dir)
    except OSError as exc:
        return api_error(f"Could not restore item: {exc}", 500)

    return jsonify({"status": "ok", "entry": entry_info(final_dest)})


@app.delete("/api/trash")
@require_auth
@require_same_origin
def empty_or_delete_trash():
    trash_id = request.args.get("id")
    if trash_id:
        if not isinstance(trash_id, str) or not SAFE_UPLOAD_ID.fullmatch(trash_id):
            return api_error("Invalid trash ID", 400)
        target = TRASH_DIR / trash_id
        if not target.is_dir():
            return api_error("Trash item not found", 404)
        try:
            shutil.rmtree(target)
        except OSError as exc:
            return api_error(f"Could not remove trash item: {exc}", 500)
        return jsonify({"status": "ok"})

    if TRASH_DIR.exists():
        for item in TRASH_DIR.iterdir():
            try:
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    item.unlink()
            except OSError:
                pass
    return jsonify({"status": "ok"})


@app.post("/api/uploads")
@require_auth
@require_same_origin
def start_upload():
    cleanup_stale_uploads()
    payload = request.get_json(silent=True) or {}
    try:
        directory = resolve_existing(payload.get("path", "/"), "dir")
        filename = normalize_filename(payload.get("filename"))
        size = int(payload.get("size", -1))
    except (TypeError, ValueError, FileNotFoundError):
        return api_error("Invalid upload request")
    if size < 0 or size > MAX_UPLOAD:
        return api_error("File exceeds the 10 GB limit", 413)
    upload_id = uuid.uuid4().hex
    workspace = UPLOAD_DIR / upload_id
    workspace.mkdir(parents=True, mode=0o700)
    (workspace / "meta.json").write_text(json.dumps({"path": relative_string(directory), "filename": filename, "size": size, "created": time.time()}), encoding="utf-8")
    return jsonify({"upload_id": upload_id, "chunk_size": CHUNK_SIZE}), 201


def save_upload_chunk(upload_id, index, data):
    try:
        workspace = upload_workspace(upload_id)
        meta = read_upload_meta(workspace)
    except (OSError, ValueError, FileNotFoundError, json.JSONDecodeError):
        return api_error("Upload not found", 404)
    expected_chunks = max(1, (meta["size"] + CHUNK_SIZE - 1) // CHUNK_SIZE)
    if len(data) > CHUNK_SIZE:
        return api_error("Chunk is too large", 413)
    if index < 0 or index >= expected_chunks:
        return api_error("Invalid chunk index")
    chunk_path = workspace / f"chunk-{index:08d}"
    temporary = workspace / f".{chunk_path.name}.{secrets.token_hex(4)}"
    temporary.write_bytes(data)
    os.replace(temporary, chunk_path)
    os.utime(workspace, None)
    return jsonify({"status": "ok", "index": index})


@app.route("/api/uploads/<upload_id>/<int:index>", methods=["POST", "PUT"])
@require_auth
@require_same_origin
def upload_chunk(upload_id, index):
    return save_upload_chunk(upload_id, index, request.get_data(cache=False))


@app.post("/api/uploads/<upload_id>/<int:index>/encoded")
@require_auth
@require_same_origin
def upload_encoded_chunk(upload_id, index):
    encoded = (request.get_json(silent=True) or {}).get("data")
    if not isinstance(encoded, str):
        return api_error("Encoded chunk is required")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        return api_error("Encoded chunk is invalid")
    return save_upload_chunk(upload_id, index, data)


@app.post("/api/uploads/<upload_id>/complete")
@require_auth
@require_same_origin
def complete_upload(upload_id):
    try:
        workspace = upload_workspace(upload_id)
        meta = read_upload_meta(workspace)
        directory = resolve_existing(meta["path"], "dir")
    except (OSError, ValueError, FileNotFoundError, json.JSONDecodeError):
        return api_error("Upload not found", 404)
    count = max(1, (meta["size"] + CHUNK_SIZE - 1) // CHUNK_SIZE)
    chunks = [workspace / f"chunk-{index:08d}" for index in range(count)]
    if any(not chunk.is_file() for chunk in chunks):
        return api_error("Upload is incomplete", 409)
    destination = unique_destination(directory, meta["filename"])
    temporary = directory / f".{destination.name}.wormhole-{upload_id}"
    written = 0
    try:
        with temporary.open("xb") as output:
            for chunk in chunks:
                with chunk.open("rb") as source:
                    shutil.copyfileobj(source, output, CHUNK_SIZE)
                written += chunk.stat().st_size
        if written != meta["size"]:
            temporary.unlink(missing_ok=True)
            return api_error("Uploaded size does not match", 409)
        os.replace(temporary, destination)
        shutil.rmtree(workspace)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        return api_error(f"Could not save file: {exc}", 500)
    return jsonify({"status": "ok", "file": entry_info(destination)})


@app.delete("/api/uploads/<upload_id>")
@require_auth
@require_same_origin
def cancel_upload(upload_id):
    try:
        shutil.rmtree(upload_workspace(upload_id))
    except (OSError, ValueError, FileNotFoundError):
        pass
    return jsonify({"status": "ok"})


@app.errorhandler(413)
def request_too_large(_error):
    return api_error("Request is too large", 413)


# ---------- System, desktop and services APIs & WebSockets ----------

def _make_ws_response(ws):
    class WebSocketResponse(Response):
        def __call__(self, *args, **kwargs):
            if getattr(ws, "mode", None) == "gunicorn":
                raise StopIteration()
            if getattr(ws, "mode", None) == "werkzeug":
                return super().__call__(*args, **kwargs)
            return []
    return WebSocketResponse()


def _check_ws_security():
    if not authenticated():
        return api_error("Authentication required", 401)
    origin = request.headers.get("Origin")
    expected = external_request_origin()
    normalized = normalize_origin(origin) if origin else None
    if origin and (not normalized or not hmac.compare_digest(normalized, expected)):
        return api_error("Invalid request origin", 403)
    if WSServer is None:
        return api_error("WebSocket support unavailable", 503)
    return None


@app.get("/api/system/overview")
@require_auth
def system_overview():
    return jsonify({
        "hostname": socket.gethostname(),
        "os": hub.os_pretty_name(),
        "kernel": os.uname().release,
        "arch": os.uname().machine,
        "uptime": hub.uptime_seconds(),
        "load": hub.load_averages(),
        "cpu": cpu_percent(),
        "cores": os.cpu_count(),
        "cpu_model": hub.cpu_model_name(),
        "memory": memory_info(),
        "swap": hub.swap_info(),
        "disk": disk_info(),
        "disks": hub.all_disks(),
        "gpus": gpu_info(),
        "temps": hub.system_temperatures(),
        "network": hub.network_rates(),
        "addresses": network_addresses(),
        "desktop": _desktop_overview(),
    })


def _desktop_overview():
    if not features().get("desktop"):
        return {"enabled": False, "ready": False}
    hub.configure_desktop(load_config().get("desktop"))
    return {"enabled": True, **hub.desktop_status()}


@app.get("/api/places")
@require_auth
def list_places():
    return jsonify({"places": hub.quick_places(HOME_DIR)})


@app.get("/api/desktop/status")
@require_auth
@require_feature("desktop")
def api_desktop_status():
    hub.configure_desktop(load_config().get("desktop"))
    return jsonify(hub.desktop_status())


@app.post("/api/desktop/ensure")
@require_auth
@require_feature("desktop")
@require_same_origin
def api_desktop_ensure():
    hub.configure_desktop(load_config().get("desktop"))
    return jsonify(hub.ensure_desktop_ready())


@app.get("/api/docker/containers")
@require_auth
@require_feature("services")
def api_docker_containers():
    return jsonify(hub.list_docker_containers())


@app.post("/api/docker/containers/<container_id>/<action>")
@require_auth
@require_feature("services")
@require_same_origin
def api_docker_action(container_id, action):
    ok, msg = hub.docker_container_action(container_id, action)
    if not ok:
        return api_error(msg, 400)
    return jsonify({"status": "ok", "message": msg})


@app.get("/api/docker/containers/<container_id>/logs")
@require_auth
@require_feature("services")
def api_docker_logs(container_id):
    tail = request.args.get("tail", "200")
    ok, data = hub.docker_container_logs(container_id, tail=tail)
    if not ok:
        return api_error(data, 400)
    return jsonify({"logs": data})


@app.get("/api/services")
@require_auth
@require_feature("services")
def api_services():
    return jsonify(hub.list_services())


@app.post("/api/services/<scope>/<unit>/<action>")
@require_auth
@require_feature("services")
@require_same_origin
def api_service_action(scope, unit, action):
    ok, msg = hub.service_action(scope, unit, action)
    if not ok:
        return api_error(msg, 400)
    return jsonify({"status": "ok", "message": msg})


@app.get("/api/services/<scope>/<unit>/logs")
@require_auth
@require_feature("services")
def api_service_logs(scope, unit):
    lines = request.args.get("lines", "150")
    ok, data = hub.service_logs(scope, unit, lines=lines)
    if not ok:
        return api_error(data, 400)
    return jsonify({"logs": data})


@app.get("/api/processes")
@require_auth
@require_feature("services")
def api_processes():
    sort_by = request.args.get("sort", "cpu")
    return jsonify({"processes": hub.list_processes(sort_by=sort_by)})


@app.post("/api/processes/<int:pid>/signal")
@require_auth
@require_feature("services")
@require_same_origin
def api_process_signal(pid):
    sig = (request.get_json(silent=True) or {}).get("signal", "TERM")
    ok, msg = hub.signal_process(pid, sig)
    if not ok:
        return api_error(msg, 400)
    return jsonify({"status": "ok", "message": msg})


# ---------- Home Assistant (optional) ----------

def _ha_credentials():
    cfg = load_config()
    ha = cfg.get("home_assistant") if isinstance(cfg.get("home_assistant"), dict) else {}
    ha_url = os.environ.get("WORMHOLE_HA_URL") or ha.get("url") or cfg.get("ha_url") or "http://127.0.0.1:8123"
    ha_token = os.environ.get("WORMHOLE_HA_TOKEN") or ha.get("token") or cfg.get("ha_token") or ""
    # The address a browser opens HA at. Default: same host as Wormhole, port 8123.
    public = ha.get("public_url") or cfg.get("ha_public_url")
    if not public:
        parsed = urlsplit(ha_url)
        local = (parsed.hostname or "") in ("127.0.0.1", "localhost", "::1")
        host = urlsplit(external_request_origin()).hostname if local else parsed.hostname
        public = f"{parsed.scheme or 'http'}://{host}:{parsed.port or 8123}"
    return ha_url, public, ha_token


@app.get("/api/ha/state")
@require_auth
@require_feature("home_assistant")
def api_ha_state():
    """Raw HA states. ?ids=light.a,sensor.b for only those (custom panels use this)."""
    ha_url, ha_public, ha_token = _ha_credentials()
    if not ha_token:
        return jsonify({"configured": False, "ha_url": ha_public, "states": {}})
    ids = [x for x in (request.args.get("ids") or "").split(",") if x]
    ok, data = hub.ha_get_states(ha_url, ha_token, ids or None)
    if not ok:
        return jsonify({"configured": True, "ha_url": ha_public, "states": {}, "error": data}), 502
    return jsonify({"configured": True, "ha_url": ha_public, "states": data})


@app.get("/api/ha/overview")
@require_auth
@require_feature("home_assistant")
def api_ha_overview():
    """Entities grouped by HA area, for the built-in Home tab."""
    ha_url, ha_public, ha_token = _ha_credentials()
    if not ha_token:
        return jsonify({"configured": False, "ha_url": ha_public, "areas": []})
    ok, data = hub.ha_overview(ha_url, ha_token)
    if not ok:
        return jsonify({"configured": True, "ha_url": ha_public, "areas": [], "error": data}), 502
    return jsonify({"configured": True, "ha_url": ha_public, **data})


@app.post("/api/ha/service/<domain>/<service>")
@require_auth
@require_feature("home_assistant")
@require_same_origin
def api_ha_service(domain, service):
    ha_url, _ha_public, ha_token = _ha_credentials()
    if not ha_token:
        return api_error("Home Assistant is not connected yet", 503)
    payload = request.get_json(silent=True) or {}
    ok, data = hub.ha_call_service(ha_url, ha_token, domain, service, payload)
    if not ok:
        return api_error(data, 400)
    return jsonify({"status": "ok"})


@app.get("/api/ha/history")
@require_auth
@require_feature("home_assistant")
def api_ha_history():
    """?entity_id=sensor.a,sensor.b&hours=24 -> {start, end, series: {entity_id: [{t, s, v?, a?}]}}"""
    ha_url, _ha_public, ha_token = _ha_credentials()
    if not ha_token:
        return api_error("Home Assistant is not connected yet", 503)
    try:
        hours = int(request.args.get("hours", "24"))
    except ValueError:
        hours = 24
    ids = [x.strip() for x in (request.args.get("entity_id") or "").split(",") if x.strip()]
    ok, data = hub.ha_get_history(ha_url, ha_token, ids, hours=hours)
    if not ok:
        return api_error(data, 400 if "entity_id" in data else 502)
    return jsonify(data)


@app.post("/api/ha/config")
@require_auth
@require_feature("home_assistant")
@require_same_origin
def api_ha_config():
    """Connect to Home Assistant: {"token": "...", "url": "http://127.0.0.1:8123"} (url optional)."""
    payload = request.get_json(silent=True) or {}
    token = (payload.get("token") or "").strip()
    current_url, _ha_public, _existing = _ha_credentials()
    url = (payload.get("url") or "").strip().rstrip("/") or current_url
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return api_error("Home Assistant URL must look like http://192.168.1.20:8123", 400)
    ok, msg = hub.ha_verify_token(url, token)
    if not ok:
        return api_error(msg, 400)
    cfg = load_config()
    ha = cfg.get("home_assistant") if isinstance(cfg.get("home_assistant"), dict) else {}
    ha.update({"url": url, "token": token})
    cfg["home_assistant"] = ha
    cfg.pop("ha_url", None)
    cfg.pop("ha_token", None)
    save_config(cfg)
    return jsonify({"status": "ok"})


# ---------- Audio (optional, experimental): speakers, Bluetooth, any MPRIS player ----------

@app.get("/api/audio")
@require_auth
@require_feature("audio")
def api_audio():
    return jsonify(audio.status())


@app.post("/api/audio/<action>")
@require_auth
@require_feature("audio")
@require_same_origin
def api_audio_action(action):
    body = request.get_json(silent=True) or {}
    ok, msg = audio.action(action, body)
    if not ok:
        return api_error(msg, 400)
    return jsonify({"status": "ok", "message": msg, "audio": audio.status()})


# ---------- Custom panels written by you or your AI agent ----------
# Files in ~/.config/wormhole/custom/ are served at /custom/. If home.js is there, the
# Home tab loads it instead of the built-in panel. See docs/custom-home.md.

@app.get("/custom/<path:name>")
@require_auth
def custom_file(name):
    try:
        rel = clean_relative_path(name)
        target = (CUSTOM_DIR / rel).resolve(strict=True)
        target.relative_to(CUSTOM_DIR.resolve())
    except (OSError, ValueError):
        return api_error("Not found", 404)
    if not target.is_file():
        return api_error("Not found", 404)
    return send_file(target, conditional=True, max_age=0)


@app.route("/ws/desktop", websocket=True)
def ws_desktop():
    err = _check_ws_security()
    if err is not None:
        return err
    if not features().get("desktop"):
        return api_error("The desktop feature is turned off", 404)
    hub.configure_desktop(load_config().get("desktop"))
    width = request.args.get("width", "1280")
    height = request.args.get("height", "800")
    dpi = request.args.get("dpi", "96")
    audio = request.args.get("audio", "1") not in ("0", "false")
    ws = WSServer.accept(request.environ, subprotocols=["guacamole"], ping_interval=25)
    try:
        hub.bridge_desktop_websocket(ws, width=width, height=height, dpi=dpi, enable_audio=audio)
    except ConnectionClosed:
        pass
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return _make_ws_response(ws)


@app.route("/ws/terminal", websocket=True)
def ws_terminal():
    err = _check_ws_security()
    if err is not None:
        return err
    if not features().get("terminal"):
        return api_error("The terminal feature is turned off", 404)
    cwd_arg = request.args.get("cwd")
    start_cwd = None
    if cwd_arg:
        try:
            start_cwd = str(resolve_existing(cwd_arg, "dir"))
        except (OSError, ValueError, FileNotFoundError):
            start_cwd = None
    ws = WSServer.accept(request.environ, ping_interval=25)
    try:
        hub.bridge_terminal_websocket(ws, start_cwd=start_cwd)
    except ConnectionClosed:
        pass
    finally:
        try:
            ws.close()
        except Exception:
            pass
    return _make_ws_response(ws)


if __name__ == "__main__":
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    app.run(host=CONFIG.get("bind", "0.0.0.0"), port=int(CONFIG.get("port", 5001)), threaded=True)
