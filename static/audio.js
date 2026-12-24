// Audio tab (experimental): what is playing, where it plays, and Bluetooth speakers.
// Works with any MPRIS player (Spotify, spotifyd, ncspot, mpv, VLC, browser tabs) via playerctl,
// and any output PipeWire or PulseAudio knows (built-in, HDMI, Bluetooth, AirPlay/network).

const JSON_H = { 'Content-Type': 'application/json' };
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

async function call(url, options = {}) {
  const res = await fetch(url, options);
  let data = {};
  try { data = await res.json(); } catch {}
  if (!res.ok) throw Error(data.error || `Request failed (${res.status})`);
  return data;
}

class WormholeAudio extends HTMLElement {
  connectedCallback() {
    this.innerHTML = '<div class="home"><div class="empty">Loading audio…</div></div>';
    this.timer = setInterval(() => {
      if (!this.closest('.view')?.classList.contains('hidden') && !document.hidden) this.refresh();
    }, 4000);
  }

  disconnectedCallback() { clearInterval(this.timer); }

  async refresh() {
    try {
      this.data = await call('/api/audio');
      this.error = null;
    } catch (e) {
      this.error = e.message;
    }
    if (this.querySelector('input[type=range]:active')) return;
    this.render();
  }

  async act(name, body, note) {
    try {
      if (note) this.note = note;
      this.render();
      const res = await call(`/api/audio/${name}`, { method: 'POST', headers: JSON_H, body: JSON.stringify(body) });
      this.data = res.audio;
      this.note = res.message;
      this.error = null;
    } catch (e) {
      this.error = e.message;
      this.note = null;
    }
    this.render();
  }

  render() {
    const d = this.data || { speakers: { sinks: [] }, bluetooth: { devices: [] }, now_playing: { players: [] } };
    const sp = d.speakers || { sinks: [] };
    const bt = d.bluetooth || { devices: [] };
    const np = d.now_playing || { players: [] };
    const p = np.players?.[0];
    const html = `
      <header class="home-head">
        <div><h1>Audio <span class="home-tag">experimental</span></h1>
        <p class="home-sub">Any player that supports MPRIS, any speaker ${esc(sp.backend || 'PipeWire')} can reach</p></div>
      </header>
      ${this.error ? `<p class="home-error" role="alert">${esc(this.error)}</p>` : ''}
      ${this.note && !this.error ? `<p class="home-note">${esc(this.note)}</p>` : ''}

      <section class="home-area">
        <div class="block-head"><h2>Now playing</h2><span class="block-aux">${esc(p?.player || '')}</span></div>
        ${!np.available ? '<div class="empty small"><span>Install <b>playerctl</b> to control players.</span></div>'
          : !p ? '<div class="empty small"><span>Nothing is playing. Start Spotify, spotifyd, ncspot, mpv or a browser tab on this machine.</span></div>'
          : `<div class="audio-now">
              <div><b>${esc(p.title || 'Unknown title')}</b><span>${esc([p.artist, p.album].filter(Boolean).join(' · '))}</span></div>
              <div class="audio-transport">
                <button class="btn sm ghost" data-player="previous" aria-label="Previous">Prev</button>
                <button class="btn sm primary" data-player="play-pause">${p.status === 'Playing' ? 'Pause' : 'Play'}</button>
                <button class="btn sm ghost" data-player="next" aria-label="Next">Next</button>
              </div>
            </div>`}
      </section>

      <section class="home-area">
        <div class="block-head"><h2>Output</h2>
          ${sp.volume != null ? `<span class="block-aux">${Math.round(sp.volume * 100)}%${sp.muted ? ', muted' : ''}</span>` : ''}</div>
        ${!sp.backend ? '<div class="empty small"><span>No PipeWire or PulseAudio found on this machine.</span></div>' : `
          <div class="audio-out">
            <select class="select" data-sink aria-label="Output device">
              ${sp.sinks.map(s => `<option value="${esc(s.id)}" ${s.default ? 'selected' : ''}>${esc(s.label)}${s.bluetooth ? ' (Bluetooth)' : ''}</option>`).join('')}
            </select>
            <input type="range" min="0" max="100" value="${Math.round((sp.volume || 0) * 100)}" data-volume aria-label="Volume">
            <button class="btn sm ghost" data-mute="${sp.muted ? '0' : '1'}">${sp.muted ? 'Unmute' : 'Mute'}</button>
          </div>`}
      </section>

      <section class="home-area">
        <div class="block-head"><h2>Bluetooth</h2>
          ${bt.available ? '<button class="btn link" data-scan>Scan for devices</button>' : ''}</div>
        ${!bt.available ? '<div class="empty small"><span>Install <b>bluez</b> (bluetoothctl) to pair speakers.</span></div>'
          : !bt.devices.length ? '<div class="empty small"><span>No devices yet. Put your speaker in pairing mode, then Scan.</span></div>'
          : `<div class="audio-bt">${bt.devices.map(dv => `
              <div class="audio-bt-row">
                <span class="led ${dv.connected ? 'running' : 'stopped'}"></span>
                <span class="audio-bt-name">${esc(dv.name)}${dv.audio ? '' : ' <small>not audio</small>'}</span>
                <button class="btn sm ${dv.connected ? 'ghost' : ''}" data-bt="${dv.connected ? 'disconnect' : 'connect'}" data-mac="${esc(dv.mac)}">${dv.connected ? 'Disconnect' : dv.paired ? 'Connect' : 'Pair'}</button>
              </div>`).join('')}</div>`}
      </section>`;
    if (html === this.lastHtml) return;
    this.lastHtml = html;
    const root = document.createElement('div');
    root.className = 'home';
    root.innerHTML = html;
    this.replaceChildren(root);
    this.querySelectorAll('[data-player]').forEach(b => { b.onclick = () => this.act('player', { action: b.dataset.player, player: p?.player }); });
    const sink = this.querySelector('[data-sink]');
    if (sink) sink.onchange = () => this.act('output', { sink: sink.value });
    const vol = this.querySelector('[data-volume]');
    if (vol) vol.onchange = () => this.act('volume', { volume: Number(vol.value) / 100 });
    const mute = this.querySelector('[data-mute]');
    if (mute) mute.onclick = () => this.act('mute', { muted: mute.dataset.mute === '1' });
    const scan = this.querySelector('[data-scan]');
    if (scan) scan.onclick = () => this.act('bluetooth', { action: 'scan' }, 'Scanning for 8 seconds…');
    this.querySelectorAll('[data-bt]').forEach(b => {
      b.onclick = () => this.act('bluetooth', { action: b.dataset.bt, mac: b.dataset.mac }, b.dataset.bt === 'connect' ? 'Connecting…' : 'Disconnecting…');
    });
  }
}

customElements.define('wormhole-audio', WormholeAudio);
