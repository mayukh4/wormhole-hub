# Home Assistant

The Home tab shows your [Home Assistant](https://www.home-assistant.io/) devices grouped by area: lights (on/off,
brightness, colour), switches, fans, covers, media players, scenes, scripts, and sensors (temperature, humidity,
power, doors and windows).

## Set up

- **Install Home Assistant here:** `--home-assistant` (or `wormhole enable home-assistant`). It runs in Docker
  (`homeassistant` container, host network, settings in `~/.local/share/wormhole/homeassistant`). Open
  `http://<machine>:8123` and finish its setup.
- **Already run it:** `--home-assistant-url http://192.168.1.20:8123`.

Then connect: in Home Assistant, open your profile > **Security** > **Long-lived access tokens** > **Create
token**, and paste it into Wormhole's Home tab.

The token is stored in `~/.config/wormhole/config.json` (mode 600). The browser never sees it: Wormhole makes the
calls, and only allows the services listed in [custom-home.md](custom-home.md#api-your-panel-can-use).

## Choose what shows

- Give devices an **area** in Home Assistant to group them. Devices without one go under "Other".
- **Hide** an entity in Home Assistant (entity settings > Visible off) to hide it here.
- Want a different layout? Build a [custom Home panel](custom-home.md).
