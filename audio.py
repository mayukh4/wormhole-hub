"""Audio (optional, experimental).

Three small things, each built on a standard Linux tool, so it works with whatever you
already use:

* Speakers: pick the output and set the volume. PipeWire (`wpctl`) or PulseAudio
  (`pactl`). Network speakers that PipeWire discovers (AirPlay/RAOP, Snapcast, ...) show
  up here like any other output.
* Bluetooth: list, scan for, pair and connect speakers and headphones (`bluetoothctl`).
* Now playing: play/pause/next/previous for any MPRIS player through `playerctl`:
  Spotify, spotifyd, ncspot, mpv, VLC, Chrome/Firefox tabs, ...

Every command is a fixed argument list (no shell), and every value from the browser is
checked against a pattern first.
"""

import json
import re
import shutil
import subprocess

SAFE_MAC = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")
SAFE_SINK = re.compile(r"^[A-Za-z0-9_.:@-]{1,200}$")
SAFE_PLAYER = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
PLAYER_ACTIONS = {"play-pause", "play", "pause", "next", "previous", "stop"}


def _run(cmd, timeout=5):
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return res.returncode, res.stdout, res.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def _have(tool):
    return shutil.which(tool) is not None


# ---------- Speakers ----------

def _sinks_pipewire():
    code, out, _ = _run(["pw-dump"], timeout=5)
    if code != 0:
        return None
    try:
        objects = json.loads(out)
    except json.JSONDecodeError:
        return None
    default_name = None
    for obj in objects:
        if obj.get("type") == "PipeWire:Interface:Metadata" and (obj.get("props") or {}).get("metadata.name") == "default":
            for entry in obj.get("metadata") or []:
                if entry.get("key") == "default.audio.sink":
                    value = entry.get("value")
                    if isinstance(value, dict):
                        default_name = value.get("name")
                    elif isinstance(value, str):
                        try:
                            default_name = json.loads(value).get("name")
                        except (json.JSONDecodeError, AttributeError):
                            pass
    sinks = []
    for obj in objects:
        props = ((obj.get("info") or {}).get("props")) or {}
        if obj.get("type") != "PipeWire:Interface:Node" or props.get("media.class") != "Audio/Sink":
            continue
        name = props.get("node.name") or str(obj.get("id"))
        sinks.append({
            "id": str(obj.get("id")),
            "name": name,
            "label": props.get("node.description") or props.get("node.nick") or name,
            "bluetooth": name.startswith("bluez_"),
            "default": name == default_name,
        })
    volume = None
    code, out, _ = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3)
    if code == 0:
        m = re.search(r"Volume:\s*([\d.]+)", out)
        if m:
            volume = float(m.group(1))
        muted = "MUTED" in out
    else:
        muted = None
    return {"backend": "pipewire", "sinks": sinks, "volume": volume, "muted": muted}


def _sinks_pulse():
    code, out, _ = _run(["pactl", "-f", "json", "list", "sinks"], timeout=5)
    if code != 0:
        return None
    try:
        items = json.loads(out)
    except json.JSONDecodeError:
        return None
    _c, default_name, _e = _run(["pactl", "get-default-sink"], timeout=3)
    default_name = default_name.strip()
    sinks, volume, muted = [], None, None
    for item in items:
        name = item.get("name", "")
        is_default = name == default_name
        sinks.append({
            "id": name,
            "name": name,
            "label": item.get("description") or name,
            "bluetooth": name.startswith("bluez_"),
            "default": is_default,
        })
        if is_default:
            try:
                first = next(iter((item.get("volume") or {}).values()))
                volume = int(str(first.get("value_percent", "0")).rstrip("%")) / 100.0
            except (StopIteration, ValueError, AttributeError):
                pass
            muted = bool(item.get("mute"))
    return {"backend": "pulseaudio", "sinks": sinks, "volume": volume, "muted": muted}


def speakers():
    if _have("pw-dump") and _have("wpctl"):
        found = _sinks_pipewire()
        if found is not None:
            return found
    if _have("pactl"):
        found = _sinks_pulse()
        if found is not None:
            return found
    return {"backend": None, "sinks": [], "volume": None, "muted": None}


def set_default_sink(sink):
    if not SAFE_SINK.fullmatch(str(sink or "")):
        return False, "Unknown output"
    info = speakers()
    match = next((s for s in info["sinks"] if sink in (s["id"], s["name"])), None)
    if not match:
        return False, "Unknown output"
    if info["backend"] == "pipewire":
        code, _o, err = _run(["wpctl", "set-default", match["id"]])
    else:
        code, _o, err = _run(["pactl", "set-default-sink", match["name"]])
    return (True, f"Playing on {match['label']}") if code == 0 else (False, err.strip() or "Could not switch output")


def set_volume(volume):
    try:
        volume = max(0.0, min(float(volume), 1.5))
    except (TypeError, ValueError):
        return False, "Volume must be a number from 0 to 1.5"
    backend = speakers()["backend"]
    if backend == "pipewire":
        code, _o, err = _run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{volume:.2f}"])
    elif backend == "pulseaudio":
        code, _o, err = _run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{round(volume * 100)}%"])
    else:
        return False, "No PipeWire or PulseAudio found"
    return (True, "Volume set") if code == 0 else (False, err.strip() or "Could not set volume")


def set_mute(muted):
    backend = speakers()["backend"]
    flag = "1" if muted else "0"
    if backend == "pipewire":
        code, _o, err = _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", flag])
    elif backend == "pulseaudio":
        code, _o, err = _run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", flag])
    else:
        return False, "No PipeWire or PulseAudio found"
    return (True, "Muted" if muted else "Unmuted") if code == 0 else (False, err.strip() or "Could not mute")


# ---------- Bluetooth ----------

def _bt_info(mac):
    _c, out, _e = _run(["bluetoothctl", "info", mac], timeout=4)
    info = {}
    for line in out.splitlines():
        if ":" in line:
            key, _, value = line.strip().partition(":")
            info[key.strip()] = value.strip()
    return info


def bluetooth():
    if not _have("bluetoothctl"):
        return {"available": False, "powered": False, "devices": []}
    _c, out, _e = _run(["bluetoothctl", "show"], timeout=4)
    powered = "Powered: yes" in out
    _c, out, _e = _run(["bluetoothctl", "devices"], timeout=4)
    devices = []
    for line in out.splitlines():
        parts = line.strip().split(" ", 2)
        if len(parts) >= 2 and parts[0] == "Device" and SAFE_MAC.fullmatch(parts[1]):
            name = parts[2] if len(parts) > 2 else ""
            if not name or name.replace("-", ":").upper() == parts[1]:
                continue  # nameless beacons nearby, not something to pair with
            info = _bt_info(parts[1])
            icon = info.get("Icon", "")
            devices.append({
                "mac": parts[1],
                "name": name,
                "paired": info.get("Paired") == "yes",
                "connected": info.get("Connected") == "yes",
                "audio": icon.startswith("audio") or "Audio Sink" in " ".join(info.values()),
            })
    devices.sort(key=lambda d: (not d["connected"], not d["paired"], not d["audio"], d["name"].lower()))
    return {"available": True, "powered": powered, "devices": devices[:40]}


def bluetooth_action(action, mac=None):
    if not _have("bluetoothctl"):
        return False, "bluetoothctl is not installed (package: bluez)"
    if action == "scan":
        _run(["bluetoothctl", "power", "on"], timeout=4)
        _run(["bluetoothctl", "--timeout", "8", "scan", "on"], timeout=12)
        return True, "Scanned for 8 seconds"
    mac = str(mac or "").upper()
    if not SAFE_MAC.fullmatch(mac):
        return False, "Invalid device address"
    if action == "connect":
        info = _bt_info(mac)
        if info.get("Paired") != "yes":
            _run(["bluetoothctl", "pair", mac], timeout=20)
            _run(["bluetoothctl", "trust", mac], timeout=5)
        code, out, err = _run(["bluetoothctl", "connect", mac], timeout=20)
        ok = code == 0 and "Failed" not in out
        return (True, "Connected") if ok else (False, (err or out).strip().splitlines()[-1:][0] if (err or out).strip() else "Could not connect")
    if action == "disconnect":
        code, _o, err = _run(["bluetoothctl", "disconnect", mac], timeout=10)
        return (True, "Disconnected") if code == 0 else (False, err.strip() or "Could not disconnect")
    if action == "forget":
        code, _o, err = _run(["bluetoothctl", "remove", mac], timeout=10)
        return (True, "Removed") if code == 0 else (False, err.strip() or "Could not remove")
    return False, "Unknown Bluetooth action"


# ---------- Now playing (MPRIS via playerctl) ----------

def now_playing():
    if not _have("playerctl"):
        return {"available": False, "players": []}
    code, out, _ = _run(["playerctl", "-a", "metadata", "--format",
                         "{{playerName}}\t{{status}}\t{{artist}}\t{{title}}\t{{album}}"], timeout=4)
    players = []
    if code == 0:
        for line in out.splitlines():
            parts = (line.split("\t") + [""] * 5)[:5]
            if parts[0]:
                players.append({"player": parts[0], "status": parts[1], "artist": parts[2], "title": parts[3], "album": parts[4]})
    players.sort(key=lambda p: p["status"] != "Playing")
    return {"available": True, "players": players}


def player_action(action, player=None):
    if not _have("playerctl"):
        return False, "playerctl is not installed"
    if action not in PLAYER_ACTIONS:
        return False, "Unknown player action"
    cmd = ["playerctl"]
    if player:
        if not SAFE_PLAYER.fullmatch(str(player)):
            return False, "Invalid player name"
        cmd += ["-p", str(player)]
    code, _o, err = _run(cmd + [action])
    return (True, action) if code == 0 else (False, err.strip() or "No player is running")


# ---------- API glue ----------

def status():
    return {"speakers": speakers(), "bluetooth": bluetooth(), "now_playing": now_playing()}


def action(name, body):
    body = body if isinstance(body, dict) else {}
    if name == "output":
        return set_default_sink(body.get("sink"))
    if name == "volume":
        return set_volume(body.get("volume"))
    if name == "mute":
        return set_mute(bool(body.get("muted")))
    if name == "player":
        return player_action(body.get("action"), body.get("player"))
    if name == "bluetooth":
        return bluetooth_action(body.get("action"), body.get("mac"))
    return False, "Unknown audio action"
