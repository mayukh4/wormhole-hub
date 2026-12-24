# Build your own Home panel

The built-in Home tab lists your Home Assistant devices by area. If you want something that looks like *your*
home (a floor plan, an isometric 3D room, buttons for your own scenes), write a custom panel. You don't need to
touch Wormhole's code, and updates won't overwrite it.

**Let your AI agent do it.** Paste this into Claude Code, Codex or any agent running on the machine:

```text
Build me a custom Wormhole Home panel. Read
https://raw.githubusercontent.com/mayukh4/wormhole-hub/main/docs/custom-home.md and follow it.
Ask me what my rooms look like (or use the photos I give you) and which devices go where.
```

## The contract

1. Create `~/.config/wormhole/custom/home.js`.
2. In it, define a custom element named **`wormhole-home-custom`**.
3. Reload Wormhole. The Home tab loads your element instead of the built-in one.
   If your file throws an error, Wormhole shows a notice and falls back to the built-in panel.

Everything in `~/.config/wormhole/custom/` is served at `/custom/` (only to signed-in users), so images, models
and extra scripts can sit next to `home.js` and load from `/custom/your-file.png`.

The page's Content Security Policy allows only same-origin scripts, styles and images: no CDNs. Copy any library
you need into `custom/`.

## API your panel can use

All calls are same-origin `fetch` with the session cookie, which the browser sends for you. Send JSON with
`Content-Type: application/json`.

| Call | Returns / does |
|---|---|
| `GET /api/ha/overview` | `{configured, ha_url, areas: [{id, name, entities: [state, ...]}]}`: what the built-in panel shows |
| `GET /api/ha/state?ids=light.a,sensor.b` | `{configured, states: {entity_id: state}}`. Leave out `ids` for every entity |
| `POST /api/ha/service/<domain>/<service>` | Calls a Home Assistant service. Body: `{"entity_id": "light.desk", "brightness_pct": 40}` |
| `GET /api/ha/history?entity_id=sensor.t,light.a&hours=24` | `{start, end, series: {entity_id: [{t, s, v?, a?}]}}`: `t` ms, `s` state, `v` number, `a` light attributes |
| `GET /api/stats` | This machine's CPU, memory, temperatures |

A `state` is Home Assistant's own state object: `{entity_id, state, attributes, last_changed}`.

Allowed services: `light`, `switch`, `fan`, `input_boolean` (turn_on/turn_off/toggle), `cover` (open/close/stop/
position), `scene.turn_on`, `script.*`, `automation` (on/off/trigger), `button.press`, `media_player` (play/pause/
next/volume), `climate` (temperature, mode), `vacuum`, `input_number`/`number`/`input_select`/`select`/`input_text`.
The `entity_id` must belong to the domain you call. Anything else is refused. The token stays on the server.

## Minimal example

```js
// ~/.config/wormhole/custom/home.js
class MyHome extends HTMLElement {
  connectedCallback() {
    this.innerHTML = '<div class="home"><h1>My room</h1><div id="lights"></div></div>';
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 5000);
  }
  disconnectedCallback() { clearInterval(this.timer); }
  // Wormhole calls refresh() when you open the tab.
  async refresh() {
    const ids = ['light.desk', 'light.ceiling'];
    const { states } = await (await fetch(`/api/ha/state?ids=${ids.join(',')}`)).json();
    this.querySelector('#lights').innerHTML = ids.map(id => `
      <button class="btn" data-id="${id}">${states[id]?.attributes.friendly_name ?? id}: ${states[id]?.state ?? '?'}</button>`).join('');
    this.querySelectorAll('[data-id]').forEach(b => b.onclick = async () => {
      await fetch('/api/ha/service/light/toggle', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entity_id: b.dataset.id }),
      });
      this.refresh();
    });
  }
}
customElements.define('wormhole-home-custom', MyHome);
```

A fuller example with a floor plan is in [`examples/custom-home/`](../examples/custom-home/):

![Floor plan example: each light glows in its live colour](images/custom-home.jpg)

## Notes for agents

- Get the real entity ids first: `curl -s -b cookies http://localhost:5001/api/ha/overview` after signing in, or
  ask the user to open the built-in Home tab. Hovering a tile name shows its entity id.
- Look: reuse Wormhole's CSS classes and variables (`.home`, `.home-tile`, `.btn`, `.block-head`, `--panel`,
  `--line`, `--ink`, `--amber`) so the panel matches the rest of the app. Dark theme, one amber accent.
- Floor plans: an inline SVG with one shape per light, filled with the light's `rgb_color` and opacity from
  `brightness`, is simple and looks good.
- 3D: render the room once with any 3D tool, save a base image plus one image per lamp (that lamp's light only),
  and stack them in the browser with `mix-blend-mode: screen`, tinted by each lamp's live colour. Real-looking light,
  no 3D engine in the page.
- Keep polling at 3 to 10 seconds, and stop when the tab is hidden (`document.hidden`).
- Only redraw what changed, or sliders jump while the user drags them.
- Test: reload the page, open the Home tab, check the browser console, toggle one light.
- Never put the Home Assistant token in `custom/`. The panel never needs it.
