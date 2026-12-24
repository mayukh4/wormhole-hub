import codecs
import fcntl
import glob
import json
import os
import platform
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import termios
import threading
import time
from pathlib import Path

GUACD_HOST = os.environ.get("WORMHOLE_GUACD_HOST", "127.0.0.1")
GUACD_PORT = int(os.environ.get("WORMHOLE_GUACD_PORT", "4822"))
GUACD_CONTAINER = os.environ.get("WORMHOLE_GUACD_CONTAINER", "wormhole-guacd")

SAFE_DOCKER_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
SAFE_UNIT_NAME = re.compile(r"^[a-zA-Z0-9@._:-]{1,128}$")

_net_prev = {"ts": 0.0, "rx": 0, "tx": 0}
_net_lock = threading.Lock()
_cpu_model_cache = None
_gpu_name_cache = None
_os_pretty_cache = None

NOTABLE_SYSTEM_UNITS = [
    "docker.service",
    "tailscaled.service",
    "ssh.service",
    "sshd.service",
    "gdm.service",
    "sddm.service",
    "lightdm.service",
    "gnome-remote-desktop.service",
    "xrdp.service",
    "bluetooth.service",
    "NetworkManager.service",
]

NOTABLE_USER_UNITS = [
    "wormhole.service",
    "gnome-remote-desktop.service",
    "pipewire.service",
    "wireplumber.service",
    "xdg-desktop-portal.service",
    "spotifyd.service",
]


def _read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _read_int(path):
    text = _read_text(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _run_cmd(cmd, timeout=5):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))


def os_pretty_name():
    global _os_pretty_cache
    if _os_pretty_cache is not None:
        return _os_pretty_cache
    text = _read_text("/etc/os-release") or ""
    for line in text.splitlines():
        if line.startswith("PRETTY_NAME="):
            _os_pretty_cache = line.split("=", 1)[1].strip().strip('"')
            return _os_pretty_cache
    _os_pretty_cache = f"{platform.system()} {platform.release()}"
    return _os_pretty_cache


def cpu_model_name():
    global _cpu_model_cache
    if _cpu_model_cache is not None:
        return _cpu_model_cache
    text = _read_text("/proc/cpuinfo") or ""
    for line in text.splitlines():
        if line.lower().startswith("model name"):
            _cpu_model_cache = line.split(":", 1)[1].strip()
            return _cpu_model_cache
    _cpu_model_cache = platform.processor() or "CPU"
    return _cpu_model_cache


def gpu_marketing_name():
    global _gpu_name_cache
    if _gpu_name_cache is not None:
        return _gpu_name_cache
    res = _run_cmd(["lspci"], timeout=2)
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            low = line.lower()
            if any(k in low for k in ("vga compatible", "display controller", "3d controller")):
                name = line.split(":", 2)[-1].strip()
                m = re.search(r"\[([^\]]*Radeon[^\]]*|[^\]]*GeForce[^\]]*|[^\]]*RTX[^\]]*|[^\]]*GTX[^\]]*|[^\]]*Arc[^\]]*)\]", name, re.I)
                _gpu_name_cache = m.group(1) if m else name[:64]
                return _gpu_name_cache
    _gpu_name_cache = ""
    return _gpu_name_cache


def system_temperatures():
    temps = {}
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        name = (_read_text(os.path.join(hwmon, "name")) or "").lower()
        val = _read_int(os.path.join(hwmon, "temp1_input"))
        if val is None:
            continue
        c = round(val / 1000.0, 1)
        if name in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "soc_thermal", "rpi_volt") and "cpu" not in temps:
            temps["cpu"] = c
        elif name in ("amdgpu", "nouveau", "radeon") and "gpu" not in temps:
            temps["gpu"] = c
        elif name == "nvme" and "nvme" not in temps:
            temps["nvme"] = c
    if "cpu" not in temps:
        # Raspberry Pi, most ARM boards and many laptops only expose thermal zones.
        for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
            kind = (_read_text(os.path.join(zone, "type")) or "").lower()
            val = _read_int(os.path.join(zone, "temp"))
            if val and any(k in kind for k in ("cpu", "soc", "x86_pkg", "acpitz")):
                temps["cpu"] = round(val / 1000.0, 1)
                break
    return temps


def interface_ipv4s():
    """IPv4 addresses on this machine's interfaces (from `ip`, no DNS lookups)."""
    res = _run_cmd(["ip", "-4", "-o", "addr", "show", "up"], timeout=2)
    found = []
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/", line)
            if m:
                found.append(m.group(1))
    return found


def uptime_seconds():
    text = _read_text("/proc/uptime")
    if not text:
        return None
    try:
        return int(float(text.split()[0]))
    except (ValueError, IndexError):
        return None


def load_averages():
    try:
        a, b, c = os.getloadavg()
        return [round(a, 2), round(b, 2), round(c, 2)]
    except OSError:
        return None


def swap_info():
    text = _read_text("/proc/meminfo") or ""
    info = {}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        if k in ("SwapTotal", "SwapFree"):
            try:
                info[k] = int(v.split()[0]) * 1024
            except (ValueError, IndexError):
                pass
    total = info.get("SwapTotal", 0)
    free = info.get("SwapFree", 0)
    if total <= 0:
        return None
    used = max(0, total - free)
    return {"used": used, "total": total, "percent": round(used / total * 100, 1)}


def all_disks():
    disks = []
    seen_devs = set()
    mounts = _read_text("/proc/mounts") or ""
    skip_fs = {"tmpfs", "devtmpfs", "squashfs", "overlay", "proc", "sysfs", "cgroup", "cgroup2", "devpts", "fusectl", "mqueue", "hugetlbfs", "debugfs", "tracefs", "securityfs", "pstore", "bpf", "autofs", "efivarfs", "ramfs", "nsfs", "rpc_pipefs", "configfs"}
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        dev, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype in skip_fs or not dev.startswith("/dev/"):
            continue
        if mnt.startswith(("/boot/efi", "/snap/", "/var/snap/")):
            continue
        if dev in seen_devs:
            continue
        seen_devs.add(dev)
        try:
            usage = shutil.disk_usage(mnt)
            if usage.total <= 0:
                continue
            disks.append({
                "device": dev,
                "mount": mnt,
                "fstype": fstype,
                "used": usage.used,
                "total": usage.total,
                "free": usage.free,
                "percent": round(usage.used / usage.total * 100, 1),
            })
        except OSError:
            continue
    return disks


def network_rates():
    text = _read_text("/proc/net/dev") or ""
    rx_total = tx_total = 0
    for line in text.splitlines()[2:]:
        if ":" not in line:
            continue
        iface, data = line.split(":", 1)
        iface = iface.strip()
        if iface == "lo" or iface.startswith(("veth", "br-", "docker")):
            continue
        cols = data.split()
        if len(cols) >= 9:
            try:
                rx_total += int(cols[0])
                tx_total += int(cols[8])
            except ValueError:
                pass
    now = time.monotonic()
    with _net_lock:
        prev = dict(_net_prev)
        _net_prev.update({"ts": now, "rx": rx_total, "tx": tx_total})
    dt = now - prev["ts"]
    if prev["ts"] <= 0 or dt <= 0.05:
        return {"rx_bps": 0, "tx_bps": 0, "rx_total": rx_total, "tx_total": tx_total}
    return {
        "rx_bps": max(0, int((rx_total - prev["rx"]) / dt)),
        "tx_bps": max(0, int((tx_total - prev["tx"]) / dt)),
        "rx_total": rx_total,
        "tx_total": tx_total,
    }


def quick_places(home_dir: Path):
    user_home = Path.home().resolve()
    candidates = [
        ("Home", user_home, "home"),
        ("Desktop", user_home / "Desktop", "desktop"),
        ("Downloads", user_home / "Downloads", "download"),
        ("Documents", user_home / "Documents", "doc"),
        ("Pictures", user_home / "Pictures", "image"),
        ("Applications", user_home / "Applications", "app"),
        ("Root /", home_dir, "disk"),
    ]
    places = []
    seen = set()
    for label, p, icon in candidates:
        try:
            resolved = p.resolve(strict=True)
            rel = resolved.relative_to(home_dir)
            rel_str = "/" if rel == Path() else "/" + rel.as_posix()
            if rel_str in seen or not resolved.is_dir():
                continue
            seen.add(rel_str)
            places.append({"label": label, "path": rel_str, "icon": icon})
        except (OSError, ValueError):
            continue
    return places


# ---------- Remote desktop (GNOME RDP, xrdp or any VNC server) & guacd ----------
#
# config.json "desktop" block (all keys optional):
#   {"mode": "auto" | "gnome" | "rdp" | "vnc", "host": "127.0.0.1", "port": 3389,
#    "username": "", "password": ""}
# auto: GNOME Remote Desktop if this is a GNOME session with grdctl, else whichever of
# VNC (5900) or RDP (3389, e.g. xrdp) is listening on this machine.

_desktop_config = {}


def configure_desktop(cfg):
    """server.py hands over the "desktop" block of config.json."""
    global _desktop_config
    _desktop_config = dict(cfg or {})


def _guacd_reachable():
    try:
        with socket.create_connection((GUACD_HOST, GUACD_PORT), timeout=1.0):
            return True
    except OSError:
        return False


def _port_open(host, port):
    try:
        with socket.create_connection((host, int(port)), timeout=0.6):
            return True
    except (OSError, ValueError):
        return False


def _gnome_available():
    return bool(shutil.which("grdctl"))


def _gnome_active():
    return _run_cmd(["systemctl", "--user", "is-active", "gnome-remote-desktop.service"], timeout=2).stdout.strip() == "active"


def detect_user_rdp_port():
    res = _run_cmd(["ss", "-tlnp"], timeout=2)
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            if "gnome-remote-de" in line:
                m = re.search(r":(\d+)\s", line)
                if m:
                    return int(m.group(1))
    grd = _run_cmd(["grdctl", "status"], timeout=3)
    if grd.returncode == 0:
        for line in grd.stdout.splitlines():
            if "Port:" in line:
                try:
                    return int(line.split(":", 1)[1].strip())
                except ValueError:
                    pass
    return 3389


def read_grd_credentials():
    res = _run_cmd(["grdctl", "status", "--show-credentials"], timeout=3)
    user = pwd = ""
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            if "Username:" in line:
                user = line.split(":", 1)[1].strip()
            elif "Password:" in line:
                pwd = line.split(":", 1)[1].strip()
    if user == "(hidden)":
        user = ""
    if pwd == "(hidden)":
        pwd = ""
    return user, pwd


def is_headless():
    statuses = []
    for path in glob.glob("/sys/class/drm/card*-*/status"):
        if "Writeback" in path:
            continue
        st = _read_text(path)
        if st:
            statuses.append(st)
    return bool(statuses) and all(s == "disconnected" for s in statuses)


def desktop_mode():
    """Which remote desktop backend to use: gnome, rdp or vnc (None if none was found)."""
    mode = (_desktop_config.get("mode") or "auto").lower()
    if mode in ("gnome", "rdp", "vnc"):
        return mode
    if _gnome_available() and _gnome_active():
        return "gnome"
    host = _desktop_config.get("host") or "127.0.0.1"
    if _port_open(host, _desktop_config.get("port") or 5900):
        return "vnc"
    if _port_open(host, _desktop_config.get("port") or 3389):
        return "rdp"
    if _gnome_available():
        return "gnome"
    return None


def desktop_target():
    """(protocol, host, port, username, password) for guacd. Credentials never leave the server."""
    mode = desktop_mode()
    host = _desktop_config.get("host") or "127.0.0.1"
    user = _desktop_config.get("username") or ""
    pwd = _desktop_config.get("password") or ""
    if mode == "gnome":
        g_user, g_pwd = read_grd_credentials()
        return "rdp", "127.0.0.1", detect_user_rdp_port(), g_user, g_pwd
    if mode == "vnc":
        return "vnc", host, int(_desktop_config.get("port") or 5900), user, pwd
    if mode == "rdp":
        return "rdp", host, int(_desktop_config.get("port") or 3389), user, pwd
    return None, host, None, "", ""


def desktop_status():
    guacd_ok = _guacd_reachable()
    mode = desktop_mode()
    status = {
        "mode": mode,
        "guacd_running": guacd_ok,
        "headless": is_headless(),
        "screen_locked": False,
    }
    if mode == "gnome":
        grd_active = _gnome_active()
        user, pwd = read_grd_credentials() if grd_active else ("", "")
        share_mode = _run_cmd(["gsettings", "get", "org.gnome.desktop.remote-desktop.rdp", "screen-share-mode"], timeout=2).stdout.strip().strip("'")
        locked_out = _run_cmd(
            ["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver", "--object-path", "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.GetActive"],
            timeout=2,
        ).stdout.strip()
        locked = "true" in locked_out.lower()
        rdp_port = detect_user_rdp_port() if grd_active else None
        status.update({
            "rdp_running": grd_active,
            "rdp_port": rdp_port,
            "has_credentials": bool(user and pwd),
            "screen_share_mode": share_mode or None,
            "screen_locked": locked,
            "ready": guacd_ok and grd_active and bool(rdp_port) and bool(user and pwd) and not locked,
        })
    elif mode in ("rdp", "vnc"):
        _proto, host, port, _user, _pwd = desktop_target()
        listening = _port_open(host, port)
        status.update({
            "rdp_running": listening,
            "rdp_port": port,
            "has_credentials": True,
            "ready": guacd_ok and listening,
        })
    else:
        status.update({"rdp_running": False, "rdp_port": None, "has_credentials": False, "ready": False})
    return status


def ensure_desktop_ready():
    actions = []
    mode = desktop_mode()
    if mode == "gnome":
        if is_headless():
            share = _run_cmd(["gsettings", "get", "org.gnome.desktop.remote-desktop.rdp", "screen-share-mode"], timeout=2).stdout.strip().strip("'")
            if share != "extend":
                _run_cmd(["gsettings", "set", "org.gnome.desktop.remote-desktop.rdp", "screen-share-mode", "extend"], timeout=3)
                actions.append("set headless virtual monitor mode (extend)")
        if not _gnome_active():
            _run_cmd(["systemctl", "--user", "start", "gnome-remote-desktop.service"], timeout=5)
            actions.append("started gnome-remote-desktop")

    if not _guacd_reachable():
        res = _run_cmd(["docker", "start", GUACD_CONTAINER], timeout=8)
        if res.returncode == 0:
            actions.append(f"started {GUACD_CONTAINER}")
            for _ in range(15):
                if _guacd_reachable():
                    break
                time.sleep(0.2)
    st = desktop_status()
    st["actions"] = actions
    return st


# ---------- Guacamole Protocol Bridge ----------

def guac_encode(*args):
    return ",".join(f"{len(str(a))}.{a}" for a in args) + ";"


class GuacFramer:
    """Incrementally parses Guacamole wire text and yields complete ;-terminated instructions."""

    def __init__(self):
        self._buf = ""

    def feed(self, text):
        if not text:
            return []
        self._buf += text
        out = []
        pos = 0
        buf = self._buf
        buflen = len(buf)

        while pos < buflen:
            inst_start = pos
            cur = pos
            complete = False
            while cur < buflen:
                dot = buf.find(".", cur)
                if dot == -1:
                    break
                try:
                    length = int(buf[cur:dot])
                except ValueError:
                    # Resync on malformed byte if any
                    semi = buf.find(";", cur)
                    if semi == -1:
                        break
                    pos = semi + 1
                    inst_start = pos
                    cur = pos
                    continue
                val_start = dot + 1
                sep_idx = val_start + length
                if sep_idx >= buflen:
                    break
                sep = buf[sep_idx]
                cur = sep_idx + 1
                if sep == ";":
                    out.append(buf[inst_start:cur])
                    pos = cur
                    complete = True
                    break
                elif sep != ",":
                    pos = cur
                    complete = True
                    break
            if not complete:
                break

        self._buf = buf[pos:]
        return out


def _read_single_guac_inst(sock, framer, decoder):
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            return None, []
        insts = framer.feed(decoder.decode(chunk))
        if insts:
            return insts[0], insts[1:]


def _parse_guac_args(inst):
    parts = []
    i = 0
    n = len(inst)
    while i < n:
        dot = inst.index(".", i)
        length = int(inst[i:dot])
        start = dot + 1
        parts.append(inst[start:start + length])
        i = start + length + 1
    return parts


def bridge_desktop_websocket(ws, width=1280, height=800, dpi=96, enable_audio=True):
    width = max(640, min(int(width), 3840))
    height = max(480, min(int(height), 2160))
    dpi = max(72, min(int(dpi), 240))

    st = ensure_desktop_ready()
    if not st.get("guacd_running"):
        ws.send(guac_encode("error", "The remote desktop engine (guacd) is not running. Run: wormhole doctor", "514"))
        return
    protocol, host, port, user, pwd = desktop_target()
    if not protocol:
        ws.send(guac_encode("error", "No remote desktop server found. See docs/desktop.md, or run: wormhole enable desktop", "514"))
        return
    if not st.get("rdp_running") or not port:
        ws.send(guac_encode("error", f"The {protocol.upper()} server on {host}:{port} is not running.", "514"))
        return
    if st.get("mode") == "gnome" and (not user or not pwd):
        ws.send(guac_encode("error", "GNOME Remote Desktop has no credentials. Run: wormhole enable desktop", "514"))
        return
    guac_sock = None
    stop_event = threading.Event()

    try:
        guac_sock = socket.create_connection((GUACD_HOST, GUACD_PORT), timeout=10)
        guac_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        framer = GuacFramer()
        decoder = codecs.getincrementaldecoder("utf-8")("replace")

        guac_sock.sendall(guac_encode("select", protocol).encode("utf-8"))
        args_raw, leftover = _read_single_guac_inst(guac_sock, framer, decoder)
        if not args_raw:
            ws.send(guac_encode("error", "Failed to handshake with guacd.", "514"))
            return
        args_parts = _parse_guac_args(args_raw)
        if not args_parts or args_parts[0] != "args":
            ws.send(guac_encode("error", "Unexpected handshake response from guacd.", "514"))
            return

        proto_version = args_parts[1]
        arg_names = args_parts[2:]
        params = {
            "hostname": host,
            "port": str(port),
            "username": user,
            "password": pwd,
            "ignore-cert": "true",
            "security": "any",
            "resize-method": "display-update",
            "enable-wallpaper": "true",
            "enable-theming": "true",
            "enable-font-smoothing": "true",
            "enable-desktop-composition": "true",
            "color-depth": "32",
            "width": str(width),
            "height": str(height),
            "dpi": str(dpi),
        }

        guac_sock.sendall(guac_encode("size", str(width), str(height), str(dpi)).encode("utf-8"))
        if enable_audio:
            guac_sock.sendall(guac_encode("audio", "audio/L16").encode("utf-8"))
        else:
            guac_sock.sendall(guac_encode("audio").encode("utf-8"))
        guac_sock.sendall(guac_encode("video").encode("utf-8"))
        guac_sock.sendall(guac_encode("image", "image/jpeg", "image/png", "image/webp").encode("utf-8"))
        guac_sock.sendall(guac_encode("timezone", time.tzname[0] if time.tzname else "UTC").encode("utf-8"))
        vals = [params.get(name, "") for name in arg_names]
        guac_sock.sendall(guac_encode("connect", proto_version, *vals).encode("utf-8"))

        guac_sock.settimeout(30.0)

        if leftover:
            ws.send("".join(leftover))

        def guacd_to_ws():
            try:
                while not stop_event.is_set():
                    try:
                        data = guac_sock.recv(65536)
                    except socket.timeout:
                        continue
                    if not data:
                        break
                    insts = framer.feed(decoder.decode(data))
                    if insts:
                        ws.send("".join(insts))
            except Exception:
                pass
            finally:
                stop_event.set()
                try:
                    ws.close()
                except Exception:
                    pass

        reader_thread = threading.Thread(target=guacd_to_ws, daemon=True)
        reader_thread.start()

        while not stop_event.is_set():
            msg = ws.receive(timeout=15)
            if msg is None:
                # timeout or closed
                if not ws.connected:
                    break
                continue
            if isinstance(msg, bytes):
                guac_sock.sendall(msg)
            elif msg:
                guac_sock.sendall(msg.encode("utf-8"))
    except Exception:
        pass
    finally:
        stop_event.set()
        if guac_sock is not None:
            try:
                guac_sock.sendall(guac_encode("disconnect").encode("utf-8"))
            except OSError:
                pass
            try:
                guac_sock.close()
            except OSError:
                pass


# ---------- Interactive PTY Web Terminal ----------

def bridge_terminal_websocket(ws, start_cwd=None):
    shell = os.environ.get("SHELL") or "/bin/bash"
    if not os.path.isfile(shell):
        shell = "/bin/bash"
    cwd = str(Path.home())
    if start_cwd and os.path.isdir(start_cwd):
        cwd = start_cwd

    master_fd, slave_fd = pty.openpty()
    _set_pty_size(master_fd, 30, 110)

    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["HOME"] = str(Path.home())
    env["LANG"] = env.get("LANG", "C.UTF-8")

    proc = None
    stop_event = threading.Event()
    try:
        proc = subprocess.Popen(
            [shell, "-l"],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=cwd,
            env=env,
            preexec_fn=os.setsid,
            close_fds=True,
        )
        os.close(slave_fd)
        slave_fd = None

        decoder = codecs.getincrementaldecoder("utf-8")("replace")

        def pty_to_ws():
            try:
                while not stop_event.is_set():
                    rlist, _, _ = select.select([master_fd], [], [], 0.5)
                    if not rlist:
                        if proc.poll() is not None:
                            break
                        continue
                    try:
                        chunk = os.read(master_fd, 16384)
                    except OSError:
                        break
                    if not chunk:
                        break
                    text = decoder.decode(chunk)
                    if text:
                        ws.send(json.dumps({"type": "output", "data": text}))
            except Exception:
                pass
            finally:
                stop_event.set()
                try:
                    ws.send(json.dumps({"type": "exit", "code": proc.poll()}))
                except Exception:
                    pass
                try:
                    ws.close()
                except Exception:
                    pass

        reader = threading.Thread(target=pty_to_ws, daemon=True)
        reader.start()

        while not stop_event.is_set():
            msg = ws.receive(timeout=15)
            if msg is None:
                if not ws.connected or proc.poll() is not None:
                    break
                continue
            if isinstance(msg, bytes):
                os.write(master_fd, msg)
                continue
            try:
                payload = json.loads(msg)
                if isinstance(payload, dict):
                    kind = payload.get("type")
                    if kind == "input":
                        data = payload.get("data", "")
                        if isinstance(data, str) and data:
                            os.write(master_fd, data.encode("utf-8"))
                    elif kind == "resize":
                        cols = max(20, min(int(payload.get("cols", 100)), 400))
                        rows = max(5, min(int(payload.get("rows", 30)), 200))
                        _set_pty_size(master_fd, rows, cols)
                    continue
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
            os.write(master_fd, msg.encode("utf-8"))
    except Exception:
        pass
    finally:
        stop_event.set()
        if slave_fd is not None:
            try:
                os.close(slave_fd)
            except OSError:
                pass
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGHUP)
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    pass
        try:
            os.close(master_fd)
        except OSError:
            pass


def _set_pty_size(fd, rows, cols):
    try:
        winsize = struct.pack("HHHH", rows, cols, 0, 0)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)
    except OSError:
        pass


# ---------- Docker, Systemd Services & Processes ----------

def list_docker_containers():
    if not shutil.which("docker"):
        return {"available": False, "containers": [], "error": "Docker CLI not installed"}
    res = _run_cmd(["docker", "ps", "-a", "--format", "{{json .}}"], timeout=5)
    if res.returncode != 0:
        err = res.stderr.strip() or "Docker unavailable"
        if "permission denied" in err.lower():
            err = ("This user can't use Docker yet. Log out and back in (or reboot) once after installing. "
                   "If that doesn't help: sudo usermod -aG docker $USER")
        return {"available": False, "containers": [], "error": err}
    containers = []
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            containers.append({
                "id": obj.get("ID", ""),
                "name": obj.get("Names", ""),
                "image": obj.get("Image", ""),
                "state": obj.get("State", ""),
                "status": obj.get("Status", ""),
                "ports": obj.get("Ports", ""),
                "created": obj.get("RunningFor", ""),
                "managed": obj.get("Names", "") == GUACD_CONTAINER,
            })
        except json.JSONDecodeError:
            continue
    return {"available": True, "containers": containers}


def docker_container_action(container_id, action):
    if not SAFE_DOCKER_ID.fullmatch(container_id or ""):
        return False, "Invalid container ID"
    if action not in ("start", "stop", "restart"):
        return False, "Unsupported action"
    res = _run_cmd(["docker", action, container_id], timeout=20)
    if res.returncode != 0:
        return False, res.stderr.strip() or f"Failed to {action} container"
    return True, f"Container {action}ed"


def docker_container_logs(container_id, tail=200):
    if not SAFE_DOCKER_ID.fullmatch(container_id or ""):
        return False, "Invalid container ID"
    tail = max(10, min(int(tail), 1000))
    res = _run_cmd(["docker", "logs", "--tail", str(tail), "--timestamps", container_id], timeout=6)
    output = (res.stdout or "") + (res.stderr or "")
    if res.returncode != 0 and not output:
        return False, "Unable to fetch container logs"
    return True, output


def _systemctl_show_batch(units, scope="user"):
    if not units:
        return []
    cmd = ["systemctl"]
    if scope == "user":
        cmd.append("--user")
    cmd += ["show", "--property=Id,Description,LoadState,ActiveState,SubState,MainPID,MemoryCurrent"] + list(units)
    res = _run_cmd(cmd, timeout=5)
    if res.returncode != 0 and not res.stdout:
        return []
    items = []
    current = {}
    for line in res.stdout.splitlines():
        if not line.strip():
            if current:
                items.append(current)
                current = {}
            continue
        k, _, v = line.partition("=")
        current[k] = v
    if current:
        items.append(current)
    out = []
    for item in items:
        if item.get("LoadState") == "not-found":
            continue
        mem_raw = item.get("MemoryCurrent", "")
        try:
            mem = int(mem_raw) if mem_raw.isdigit() and int(mem_raw) < (1 << 60) else None
        except ValueError:
            mem = None
        out.append({
            "unit": item.get("Id", ""),
            "description": item.get("Description", ""),
            "scope": scope,
            "active": item.get("ActiveState", ""),
            "sub": item.get("SubState", ""),
            "pid": int(item["MainPID"]) if item.get("MainPID", "").isdigit() and int(item["MainPID"]) > 0 else None,
            "memory": mem,
            "controllable": scope == "user",
        })
    return out


def list_services():
    # Gather notable + running user services
    user_units = list(NOTABLE_USER_UNITS)
    res = _run_cmd(["systemctl", "--user", "list-units", "--type=service", "--state=running,failed", "--no-pager", "--no-legend", "--plain"], timeout=4)
    if res.returncode == 0:
        for line in res.stdout.splitlines():
            parts = line.split()
            if parts and parts[0].endswith(".service") and parts[0] not in user_units:
                if not parts[0].startswith(("gvfs-", "evolution-", "at-spi-", "dconf", "snap.")):
                    user_units.append(parts[0])
    user_list = _systemctl_show_batch(user_units[:25], scope="user")
    system_list = _systemctl_show_batch(NOTABLE_SYSTEM_UNITS, scope="system")
    return {"user": user_list, "system": system_list}


def service_action(scope, unit, action):
    if scope != "user":
        return False, "System-level services require sudo (use the Terminal tab)"
    if not SAFE_UNIT_NAME.fullmatch(unit or ""):
        return False, "Invalid service name"
    if action not in ("start", "stop", "restart"):
        return False, "Unsupported action"
    if unit == "wormhole.service" and action == "stop":
        return False, "Refusing to stop wormhole.service from inside itself"
    res = _run_cmd(["systemctl", "--user", action, unit], timeout=12)
    if res.returncode != 0:
        return False, res.stderr.strip() or f"Could not {action} {unit}"
    return True, f"{unit} {action}ed"


def service_logs(scope, unit, lines=150):
    if scope not in ("user", "system"):
        return False, "Invalid scope"
    if not SAFE_UNIT_NAME.fullmatch(unit or ""):
        return False, "Invalid service name"
    lines = max(10, min(int(lines), 500))
    cmd = ["journalctl"]
    if scope == "user":
        cmd.append("--user")
    cmd += ["-u", unit, "-n", str(lines), "--no-pager", "-o", "short-iso"]
    res = _run_cmd(cmd, timeout=5)
    out = (res.stdout or "") + (res.stderr or "")
    if res.returncode != 0 and not out:
        return False, "Unable to read logs"
    return True, out


def list_processes(sort_by="cpu", limit=40):
    sort_flag = "-%mem" if sort_by == "mem" else "-%cpu"
    res = _run_cmd(
        ["ps", "-eo", "pid,user:16,pcpu,pmem,rss,stat,comm,args", f"--sort={sort_flag}"],
        timeout=4,
    )
    if res.returncode != 0:
        return []
    procs = []
    my_uid_user = os.environ.get("USER", "")
    my_pid = os.getpid()
    parent_pid = os.getppid()
    for line in res.stdout.splitlines()[1:limit + 1]:
        parts = line.split(None, 7)
        if len(parts) < 7:
            continue
        try:
            pid = int(parts[0])
            cpu = float(parts[2])
            mem = float(parts[3])
            rss = int(parts[4]) * 1024
        except ValueError:
            continue
        user = parts[1]
        stat = parts[5]
        comm = parts[6]
        args = parts[7] if len(parts) > 7 else comm
        procs.append({
            "pid": pid,
            "user": user,
            "cpu": cpu,
            "mem": mem,
            "rss": rss,
            "stat": stat,
            "comm": comm,
            "args": args[:240],
            "killable": (user == my_uid_user) and pid not in (my_pid, parent_pid, 1),
        })
    return procs


def signal_process(pid, sig_name="TERM"):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False, "Invalid PID"
    if pid in (1, os.getpid(), os.getppid()):
        return False, "Protected process"
    sig = signal.SIGKILL if sig_name == "KILL" else signal.SIGTERM
    try:
        os.kill(pid, sig)
        return True, f"Sent SIG{sig_name} to PID {pid}"
    except ProcessLookupError:
        return False, "Process not found"
    except PermissionError:
        return False, "Permission denied (not owned by your user)"
    except OSError as exc:
        return False, str(exc)


# ---------- Home Assistant bridge ----------
#
# The browser never talks to Home Assistant and never sees the token: every call goes
# through these helpers, and only the services below may be called.

HA_ALLOWED_SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "fan": {"turn_on", "turn_off", "toggle", "set_percentage", "oscillate"},
    "cover": {"open_cover", "close_cover", "stop_cover", "toggle", "set_cover_position"},
    "input_boolean": {"turn_on", "turn_off", "toggle"},
    "input_number": {"set_value"},
    "input_select": {"select_option"},
    "input_text": {"set_value"},
    "number": {"set_value"},
    "select": {"select_option"},
    "scene": {"turn_on"},
    "script": {"turn_on", "turn_off", "toggle"},
    "automation": {"turn_on", "turn_off", "toggle", "trigger"},
    "button": {"press"},
    "media_player": {"media_play_pause", "media_play", "media_pause", "media_next_track",
                     "media_previous_track", "volume_set", "volume_mute", "turn_on", "turn_off"},
    "climate": {"set_temperature", "set_hvac_mode"},
    "vacuum": {"start", "pause", "return_to_base", "stop"},
}
# Scripts can also be run by name (script.<object_id>), as HA allows.
SAFE_HA_OBJECT = re.compile(r"^[a-z0-9_]{1,128}$")
SAFE_ENTITY_ID = re.compile(r"^[a-z_]{1,64}\.[a-z0-9_]{1,128}$")

# Domains the built-in Home tab shows. Everything else stays reachable for custom panels.
HA_PANEL_DOMAINS = (
    "light", "switch", "fan", "cover", "climate", "media_player", "scene", "script",
    "input_boolean", "sensor", "binary_sensor", "lock", "vacuum", "weather",
)
HA_PANEL_SENSOR_CLASSES = {
    "temperature", "humidity", "power", "energy", "illuminance", "carbon_dioxide",
    "pm25", "pressure", "battery", "moisture", "aqi", "volatile_organic_compounds",
}

_AREAS_TEMPLATE = (
    "{% set ns = namespace(out=[]) %}"
    "{% for a in areas() %}"
    "{% set ns.out = ns.out + [{'id': a, 'name': area_name(a), 'entities': area_entities(a)}] %}"
    "{% endfor %}"
    "{{ ns.out | tojson }}"
)
_HIDDEN_TEMPLATE = (
    "{% set ns = namespace(out=[]) %}"
    "{% for s in states %}{% if is_hidden_entity(s.entity_id) %}"
    "{% set ns.out = ns.out + [s.entity_id] %}{% endif %}{% endfor %}"
    "{{ ns.out | tojson }}"
)


def _ha_request(ha_url, ha_token, path, method="GET", body=None, timeout=6):
    import urllib.error
    import urllib.request

    base = (ha_url or "http://127.0.0.1:8123").rstrip("/")
    url = f"{base}{path}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {ha_token}",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            if not raw:
                return True, resp.status, {}
            try:
                return True, resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return True, resp.status, raw
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="ignore")[:240]
        except Exception:
            pass
        return False, exc.code, detail or f"HTTP {exc.code}"
    except Exception as exc:
        return False, 502, str(exc)


def ha_verify_token(ha_url, ha_token):
    if not ha_token or len(ha_token) < 20:
        return False, "Token looks too short"
    ok, status, data = _ha_request(ha_url, ha_token, "/api/", timeout=4)
    if not ok:
        if status == 401:
            return False, "Home Assistant rejected that token (401)"
        return False, f"Could not reach Home Assistant at {ha_url} ({data})"
    return True, "Connected"


def ha_get_states(ha_url, ha_token, entity_ids=None):
    """All states as {entity_id: state}, or only the ones asked for."""
    ok, _status, data = _ha_request(ha_url, ha_token, "/api/states", timeout=6)
    if not ok:
        return False, str(data)
    wanted = set(entity_ids) if entity_ids else None
    states = {}
    if isinstance(data, list):
        for item in data:
            eid = item.get("entity_id")
            if eid and (wanted is None or eid in wanted):
                states[eid] = item
    return True, states


def _ha_template(ha_url, ha_token, template):
    ok, _status, data = _ha_request(ha_url, ha_token, "/api/template", method="POST", body={"template": template}, timeout=6)
    if not ok:
        return None
    if isinstance(data, str):
        try:
            return json.loads(data)
        except json.JSONDecodeError:
            return None
    return data


def _panel_entity(item):
    eid = item.get("entity_id", "")
    domain = eid.split(".", 1)[0]
    if domain not in HA_PANEL_DOMAINS:
        return False
    attrs = item.get("attributes") or {}
    if domain == "sensor":
        return attrs.get("device_class") in HA_PANEL_SENSOR_CLASSES
    if domain == "binary_sensor":
        return attrs.get("device_class") in {"door", "window", "motion", "occupancy", "presence", "moisture", "smoke", "opening"}
    return True


def ha_overview(ha_url, ha_token):
    """Entities for the built-in Home tab, grouped by Home Assistant area."""
    ok, states = ha_get_states(ha_url, ha_token)
    if not ok:
        return False, states
    hidden = set(_ha_template(ha_url, ha_token, _HIDDEN_TEMPLATE) or [])
    areas = _ha_template(ha_url, ha_token, _AREAS_TEMPLATE) or []
    shown = {eid: st for eid, st in states.items() if eid not in hidden and _panel_entity(st)}
    out, placed = [], set()
    for area in areas if isinstance(areas, list) else []:
        ids = [eid for eid in (area.get("entities") or []) if eid in shown and eid not in placed]
        if ids:
            placed.update(ids)
            out.append({"id": area.get("id"), "name": area.get("name") or area.get("id"), "entities": [shown[e] for e in ids]})
    rest = [st for eid, st in shown.items() if eid not in placed]
    if rest:
        out.append({"id": None, "name": "Other", "entities": rest})
    return True, {"areas": out, "count": len(shown)}


def ha_call_service(ha_url, ha_token, domain, service, payload=None):
    if domain not in HA_ALLOWED_SERVICES:
        return False, "Domain not allowed"
    allowed = HA_ALLOWED_SERVICES[domain]
    if service not in allowed and not (domain == "script" and SAFE_HA_OBJECT.fullmatch(service or "")):
        return False, "Service not allowed"

    body = payload if isinstance(payload, dict) else {}
    targets = body.get("entity_id")
    for eid in ([targets] if isinstance(targets, str) else (targets or [])):
        if not isinstance(eid, str) or not SAFE_ENTITY_ID.fullmatch(eid) or not eid.startswith(domain + "."):
            if not (domain == "script" and isinstance(eid, str) and eid.startswith("script.")):
                return False, "entity_id must belong to the domain being called"
    ok, _status, data = _ha_request(
        ha_url, ha_token, f"/api/services/{domain}/{service}", method="POST", body=body, timeout=10
    )
    if not ok:
        return False, str(data)
    return True, data


def _parse_iso_ms(val):
    from datetime import datetime, timezone

    if not val:
        return None
    try:
        s = str(val)
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return None


def ha_get_history(ha_url, ha_token, entity_ids, hours=24):
    """{entity_id: [{t, s, v?, a?}]} for the last `hours` (max 7 days, 25 entities)."""
    from datetime import datetime, timedelta, timezone
    from urllib.parse import quote

    ids = [e for e in entity_ids if SAFE_ENTITY_ID.fullmatch(e)][:25]
    if not ids:
        return False, "Give entity_id=sensor.a,light.b"
    hours = max(1, min(int(hours), 168))
    end_dt = datetime.now(timezone.utc)
    start_dt = end_dt - timedelta(hours=hours)
    start_iso = quote(start_dt.isoformat(), safe="")
    end_iso = quote(end_dt.isoformat(), safe="")
    filter_ids = quote(",".join(ids), safe=",")
    path = f"/api/history/period/{start_iso}?end_time={end_iso}&filter_entity_id={filter_ids}"
    ok, _status, data = _ha_request(ha_url, ha_token, path, timeout=12)
    if not ok:
        return False, str(data)

    out = {"start": int(start_dt.timestamp() * 1000), "end": int(end_dt.timestamp() * 1000), "series": {}}
    for series in data if isinstance(data, list) else []:
        if not series:
            continue
        eid = series[0].get("entity_id")
        points = []
        for item in series:
            t = _parse_iso_ms(item.get("last_updated") or item.get("last_changed"))
            if t is None:
                continue
            point = {"t": t, "s": item.get("state")}
            try:
                point["v"] = float(item.get("state"))
            except (TypeError, ValueError):
                pass
            attrs = item.get("attributes") or {}
            keep = {k: attrs[k] for k in ("brightness", "rgb_color", "color_temp_kelvin", "temperature") if k in attrs}
            if keep:
                point["a"] = keep
            points.append(point)
        out["series"][eid] = points
    return True, out
