// Built-in Home tab: your Home Assistant lights, switches, scenes and sensors, grouped by area.
// Wormhole talks to Home Assistant for the browser, so the token never reaches the page.
//
// Want something else (a floor plan, a 3D room, your own moods)? Put a custom element named
// <wormhole-home-custom> in ~/.config/wormhole/custom/home.js and it replaces this panel.
// See docs/custom-home.md.

const JSON_H = { 'Content-Type': 'application/json' };
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const domainOf = id => id.split('.', 1)[0];
const TOGGLES = new Set(['light', 'switch', 'fan', 'input_boolean']);
const POLL_MS = 5000;
const cap = s => { const t = String(s ?? '').replace(/_/g, ' '); return t.charAt(0).toUpperCase() + t.slice(1); };
const WEATHER = { partlycloudy: 'partly cloudy', clear_night: 'clear', lightning_rainy: 'thunderstorms', snowy_rainy: 'sleet' };
const BINARY = {
  door: ['Closed', 'Open'], window: ['Closed', 'Open'], opening: ['Closed', 'Open'], motion: ['Clear', 'Motion'],
  occupancy: ['Clear', 'Occupied'], presence: ['Away', 'Home'], moisture: ['Dry', 'Wet'], smoke: ['Clear', 'Smoke'],
};

async function call(url, options = {}) {
  const res = await fetch(url, options);
  let data = {};
  try { data = await res.json(); } catch {}
  if (!res.ok) throw Error(data.error || `Request failed (${res.status})`);
  return data;
}

function nameOf(st) {
  return st.attributes?.friendly_name || st.entity_id;
}

function rgbOf(st) {
  const a = st.attributes || {};
  if (Array.isArray(a.rgb_color)) return `rgb(${a.rgb_color.join(',')})`;
  if (a.color_temp_kelvin) {
    const k = a.color_temp_kelvin;
    return k < 3200 ? '#f6c27a' : k < 4500 ? '#f5dcb0' : '#e8eefc';
  }
  return 'var(--amber)';
}

function pct(st) {
  const b = st.attributes?.brightness;
  return typeof b === 'number' ? Math.round((b / 255) * 100) : null;
}

class WormholeHome extends HTMLElement {
  connectedCallback() {
    this.data = null;
    this.busy = new Set();
    this.innerHTML = '<div class="home"><div class="empty">Loading Home Assistant…</div></div>';
    this.refresh();
    this.timer = setInterval(() => {
      if (!this.closest('.view')?.classList.contains('hidden') && !document.hidden) this.refresh(true);
    }, POLL_MS);
  }

  disconnectedCallback() {
    clearInterval(this.timer);
  }

  async refresh(quiet = false) {
    try {
      this.data = await call('/api/ha/overview');
      this.error = null;
    } catch (e) {
      this.error = e.message;
      if (!this.data) this.data = { configured: true, areas: [] };
    }
    if (quiet && this.querySelector('input[type=range]:active')) return;
    this.render();
  }

  render() {
    const d = this.data || {};
    const root = document.createElement('div');
    root.className = 'home';
    if (!d.configured) {
      root.innerHTML = this.connectForm(d.ha_url);
    } else {
      const total = (d.areas || []).reduce((n, a) => n + a.entities.length, 0);
      root.innerHTML = `
        <header class="home-head">
          <div>
            <h1>Home</h1>
            <p class="home-sub">${total} devices from Home Assistant${this.error ? '' : ', live'}</p>
          </div>
          <div class="home-acts">
            ${d.ha_url ? `<a class="btn sm ghost" href="${esc(d.ha_url)}" target="_blank" rel="noopener">Open Home Assistant</a>` : ''}
            <button class="btn sm ghost" data-act="reconnect">Change token</button>
          </div>
        </header>
        ${this.error ? `<p class="home-error" role="alert">${esc(this.error)}</p>` : ''}
        ${(d.areas || []).map(a => this.area(a)).join('') || '<div class="empty"><strong>Nothing to show yet</strong>Add devices in Home Assistant and give them an area.</div>'}`;
    }
    const html = root.innerHTML;
    if (html === this.lastHtml) return;
    this.lastHtml = html;
    this.replaceChildren(root);
    this.wire();
  }

  connectForm(url) {
    return `
      <div class="home-connect">
        <h1>Connect Home Assistant</h1>
        <ol>
          <li>Open Home Assistant${url ? ` at <a href="${esc(url)}" target="_blank" rel="noopener">${esc(url)}</a>` : ''} and finish its first-run setup.</li>
          <li>Click your name (bottom left), open <b>Security</b>, and create a <b>Long-lived access token</b>.</li>
          <li>Paste it below. It is stored on this machine only, never in the browser.</li>
        </ol>
        <form data-form="connect">
          <label class="field"><span class="field-label">Home Assistant address</span>
            <input name="url" placeholder="http://127.0.0.1:8123" autocomplete="off"></label>
          <label class="field"><span class="field-label">Long-lived access token</span>
            <input name="token" type="password" required autocomplete="off"></label>
          <button class="btn primary" type="submit">Connect</button>
          <p class="home-error" data-msg role="alert"></p>
        </form>
      </div>`;
  }

  area(a) {
    const controls = a.entities.filter(e => !['sensor', 'binary_sensor', 'weather', 'scene', 'script'].includes(domainOf(e.entity_id)));
    const actions = a.entities.filter(e => ['scene', 'script'].includes(domainOf(e.entity_id)));
    const readings = a.entities.filter(e => ['sensor', 'binary_sensor', 'weather'].includes(domainOf(e.entity_id)));
    return `
      <section class="home-area">
        <div class="block-head"><h2>${esc(a.name)}</h2>
          ${readings.length ? `<span class="home-readings">${readings.map(r => this.reading(r)).join('')}</span>` : ''}</div>
        ${controls.length ? `<div class="home-grid">${controls.map(e => this.tile(e)).join('')}</div>` : ''}
        ${actions.length ? `<div class="home-chips">${actions.map(e => `<button class="btn sm" data-run="${esc(e.entity_id)}">${esc(nameOf(e))}</button>`).join('')}</div>` : ''}
      </section>`;
  }

  reading(st) {
    const domain = domainOf(st.entity_id);
    let value = st.state;
    if (domain === 'weather') value = `${st.attributes?.temperature ?? '—'}${st.attributes?.temperature_unit || ''}, ${WEATHER[st.state] || st.state.replace(/_/g, ' ')}`;
    else if (domain === 'binary_sensor') value = (BINARY[st.attributes?.device_class] || ['Off', 'On'])[st.state === 'on' ? 1 : 0];
    else if (st.attributes?.unit_of_measurement) value = `${st.state} ${st.attributes.unit_of_measurement}`;
    return `<span class="home-reading" title="${esc(st.entity_id)}"><span>${esc(nameOf(st))}</span><b>${esc(value)}</b></span>`;
  }

  tile(st) {
    const id = st.entity_id;
    const domain = domainOf(id);
    const on = st.state === 'on' || st.state === 'open' || st.state === 'playing';
    const off = st.state === 'unavailable' || st.state === 'unknown';
    const level = domain === 'light' ? pct(st) : null;
    const dims = domain === 'light' && (st.attributes?.supported_color_modes || []).some(m => m !== 'onoff');
    const color = domain === 'light' && (st.attributes?.supported_color_modes || []).some(m => ['rgb', 'hs', 'xy', 'rgbw', 'rgbww'].includes(m));
    const swatch = on && domain === 'light' ? `style="--glow:${rgbOf(st)}"` : '';
    let control = '';
    if (TOGGLES.has(domain)) {
      control = `<button class="home-power ${on ? 'on' : ''}" data-toggle="${esc(id)}" ${off ? 'disabled' : ''} aria-pressed="${on}" aria-label="Toggle ${esc(nameOf(st))}"></button>`;
    } else if (domain === 'cover') {
      control = `<span class="home-cover"><button class="btn sm ghost" data-svc="cover.open_cover" data-id="${esc(id)}">Open</button><button class="btn sm ghost" data-svc="cover.close_cover" data-id="${esc(id)}">Close</button></span>`;
    } else if (domain === 'media_player') {
      control = `<button class="btn sm ghost" data-svc="media_player.media_play_pause" data-id="${esc(id)}">${on ? 'Pause' : 'Play'}</button>`;
    }
    const detail = off ? 'Offline'
      : domain === 'light' ? (on ? (level != null ? `${level}%` : 'On') : 'Off')
      : domain === 'climate' ? `${st.attributes?.current_temperature ?? '—'}° now, set ${st.attributes?.temperature ?? '—'}°`
      : domain === 'media_player' ? (st.attributes?.media_title || st.state)
      : cap(st.state);
    return `
      <div class="home-tile ${on ? 'on' : ''} ${off ? 'offline' : ''}" ${swatch}>
        <div class="home-tile-top">
          <span class="home-dot" aria-hidden="true"></span>
          <span class="home-name" title="${esc(id)}">${esc(nameOf(st))}</span>
          ${control}
        </div>
        <span class="home-detail">${esc(detail)}</span>
        ${dims && !off ? `<input type="range" min="1" max="100" value="${level ?? 0}" data-dim="${esc(id)}" aria-label="Brightness of ${esc(nameOf(st))}">` : ''}
        ${color && on ? `<input type="color" value="${this.hex(st)}" data-color="${esc(id)}" aria-label="Colour of ${esc(nameOf(st))}">` : ''}
      </div>`;
  }

  hex(st) {
    const c = st.attributes?.rgb_color;
    if (!Array.isArray(c)) return '#ffb45a';
    return '#' + c.map(v => Number(v).toString(16).padStart(2, '0')).join('');
  }

  async service(domain, service, body) {
    const key = `${domain}.${service}.${body.entity_id || ''}`;
    if (this.busy.has(key)) return;
    this.busy.add(key);
    try {
      await call(`/api/ha/service/${domain}/${service}`, { method: 'POST', headers: JSON_H, body: JSON.stringify(body) });
      setTimeout(() => this.refresh(true), 350);
    } catch (e) {
      this.error = e.message;
      this.render();
    } finally {
      this.busy.delete(key);
    }
  }

  wire() {
    this.querySelectorAll('[data-toggle]').forEach(b => {
      b.onclick = () => this.service(domainOf(b.dataset.toggle), 'toggle', { entity_id: b.dataset.toggle });
    });
    this.querySelectorAll('[data-run]').forEach(b => {
      b.onclick = () => this.service(domainOf(b.dataset.run), 'turn_on', { entity_id: b.dataset.run });
    });
    this.querySelectorAll('[data-svc]').forEach(b => {
      const [domain, service] = b.dataset.svc.split('.');
      b.onclick = () => this.service(domain, service, { entity_id: b.dataset.id });
    });
    this.querySelectorAll('[data-dim]').forEach(r => {
      r.onchange = () => this.service('light', 'turn_on', { entity_id: r.dataset.dim, brightness_pct: Number(r.value) });
    });
    this.querySelectorAll('[data-color]').forEach(c => {
      c.onchange = () => {
        const v = c.value.replace('#', '');
        const rgb = [0, 2, 4].map(i => parseInt(v.slice(i, i + 2), 16));
        this.service('light', 'turn_on', { entity_id: c.dataset.color, rgb_color: rgb });
      };
    });
    const re = this.querySelector('[data-act=reconnect]');
    if (re) re.onclick = () => { this.data = { configured: false, ha_url: this.data?.ha_url }; this.lastHtml = null; this.render(); };
    const form = this.querySelector('[data-form=connect]');
    if (form) {
      form.onsubmit = async e => {
        e.preventDefault();
        const msg = form.querySelector('[data-msg]');
        msg.textContent = 'Checking…';
        try {
          const body = { token: form.token.value.trim() };
          if (form.url.value.trim()) body.url = form.url.value.trim();
          await call('/api/ha/config', { method: 'POST', headers: JSON_H, body: JSON.stringify(body) });
          msg.textContent = '';
          this.lastHtml = null;
          this.refresh();
        } catch (err) {
          msg.textContent = err.message;
        }
      };
    }
  }
}

customElements.define('wormhole-home', WormholeHome);
