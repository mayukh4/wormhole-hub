// Example custom Home panel: a floor plan where each light glows in its live colour.
//
// Use it:  mkdir -p ~/.config/wormhole/custom && cp home.js ~/.config/wormhole/custom/
// Then edit PLAN below: your rooms (x, y, w, h on a 100 x 60 grid) and your entity ids.
// Click a light to toggle it. Reload Wormhole after editing.

const PLAN = {
  rooms: [
    { name: 'Living room', x: 0, y: 0, w: 55, h: 36 },
    { name: 'Kitchen', x: 55, y: 0, w: 45, h: 36 },
    { name: 'Bedroom', x: 0, y: 36, w: 55, h: 24 },
    { name: 'Office', x: 55, y: 36, w: 45, h: 24 },
  ],
  // Lights and switches: where they sit on the plan.
  devices: [
    { id: 'light.living_room_ceiling', x: 27, y: 18 },
    { id: 'light.floor_lamp', x: 8, y: 30 },
    { id: 'light.kitchen_pendants', x: 77, y: 18 },
    { id: 'light.bedside_lamp', x: 10, y: 48 },
    { id: 'fan.bedroom_fan', x: 30, y: 48 },
    { id: 'switch.coffee_maker', x: 92, y: 8 },
  ],
  // Readings shown in a room's corner.
  sensors: [
    { id: 'sensor.living_room_temperature', room: 'Living room' },
    { id: 'sensor.bedroom_temperature', room: 'Bedroom' },
  ],
};

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function glow(st) {
  if (!st || st.state !== 'on') return null;
  const a = st.attributes || {};
  const rgb = Array.isArray(a.rgb_color) ? a.rgb_color : [255, 190, 120];
  const level = typeof a.brightness === 'number' ? a.brightness / 255 : 1;
  return { color: `rgb(${rgb.join(',')})`, level };
}

class FloorPlanHome extends HTMLElement {
  connectedCallback() {
    this.innerHTML = '<div class="home"><div class="empty">Loading…</div></div>';
    this.refresh();
    this.timer = setInterval(() => { if (!document.hidden) this.refresh(); }, 4000);
  }

  disconnectedCallback() { clearInterval(this.timer); }

  async refresh() {
    const ids = [...PLAN.devices.map(d => d.id), ...PLAN.sensors.map(s => s.id)];
    try {
      const res = await fetch(`/api/ha/state?ids=${ids.join(',')}`);
      const data = await res.json();
      if (!data.configured) {
        this.innerHTML = '<div class="home"><div class="empty"><strong>Connect Home Assistant first</strong>Remove ~/.config/wormhole/custom/home.js, connect it in the built-in Home tab, then put this file back.</div></div>';
        return;
      }
      this.states = data.states || {};
      this.render();
    } catch (e) {
      this.innerHTML = `<div class="home"><p class="home-error">${esc(e.message)}</p></div>`;
    }
  }

  render() {
    const s = this.states;
    const defs = PLAN.devices.map((d, i) => {
      const g = glow(s[d.id]);
      return g ? `<radialGradient id="g${i}"><stop offset="0" stop-color="${g.color}" stop-opacity="${0.55 * g.level + 0.15}"/><stop offset="1" stop-color="${g.color}" stop-opacity="0"/></radialGradient>` : '';
    }).join('');
    const rooms = PLAN.rooms.map(r => {
      const readings = PLAN.sensors.filter(x => x.room === r.name && s[x.id])
        .map(x => `${s[x.id].state}${s[x.id].attributes?.unit_of_measurement || ''}`).join('  ');
      return `<rect x="${r.x}" y="${r.y}" width="${r.w}" height="${r.h}" fill="var(--panel)" stroke="var(--line-2)" stroke-width="0.4"/>
        <text x="${r.x + 1.6}" y="${r.y + 3.6}" font-size="2.2" fill="var(--ink-2)">${esc(r.name)}</text>
        <text x="${r.x + r.w - 1.6}" y="${r.y + 3.6}" font-size="2" text-anchor="end" fill="var(--ink-3)" font-family="var(--mono)">${esc(readings)}</text>`;
    }).join('');
    const halos = PLAN.devices.map((d, i) => glow(s[d.id]) ? `<circle cx="${d.x}" cy="${d.y}" r="14" fill="url(#g${i})" pointer-events="none"/>` : '').join('');
    const dots = PLAN.devices.map(d => {
      const st = s[d.id];
      const on = st?.state === 'on';
      const name = st?.attributes?.friendly_name || d.id;
      return `<g class="fp-dev" data-id="${esc(d.id)}" style="cursor:pointer">
        <circle cx="${d.x}" cy="${d.y}" r="1.6" fill="${on ? (glow(st)?.color || 'var(--amber)') : 'var(--well)'}" stroke="${on ? 'none' : 'var(--ink-3)'}" stroke-width="0.3"/>
        <text x="${d.x}" y="${d.y + 4.2}" font-size="1.8" text-anchor="middle" fill="var(--ink-2)">${esc(name)}</text>
        <title>${esc(name)}: ${esc(st?.state ?? 'unknown')}</title></g>`;
    }).join('');
    this.innerHTML = `<div class="home">
      <header class="home-head"><div><h1>Home</h1><p class="home-sub">Click a light to switch it</p></div></header>
      <svg viewBox="-1 -1 102 62" style="width:100%;height:auto;max-height:72vh" role="img" aria-label="Floor plan">
        <defs>${defs}<clipPath id="fp-clip"><rect x="0" y="0" width="100" height="60"/></clipPath></defs>${rooms}<g clip-path="url(#fp-clip)">${halos}</g>${dots}
      </svg></div>`;
    this.querySelectorAll('.fp-dev').forEach(el => {
      el.onclick = async () => {
        const id = el.dataset.id;
        await fetch(`/api/ha/service/${id.split('.')[0]}/toggle`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ entity_id: id }),
        });
        setTimeout(() => this.refresh(), 300);
      };
    });
  }
}

customElements.define('wormhole-home-custom', FloorPlanHome);
