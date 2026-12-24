import Guacamole from '/static/vendor/guacamole-common.mjs';

const $ = id => document.getElementById(id);
const JSON_H = { 'Content-Type': 'application/json' };
const FILE_CONCURRENCY = 4;
const CHUNK_CONCURRENCY = 3;

const state = {
  activeTab: localStorage.getItem('wormhole_tab') || 'overview',
  svcSubtab: 'docker',
  status: null,
  overview: null,
  overviewTimer: null,
  svcTimer: null,
  history: { cpu: [], mem: [], gpu: [], net: [] },
  deskStatus: null,
  // Files
  path: '/',
  files: [],
  places: [],
  selected: new Set(),
  sortCol: 'name',
  sortAsc: true,
  viewMode: localStorage.getItem('wormhole_view') === 'grid' ? 'grid' : 'list',
  trashCount: 0,
  jobs: new Map(),
  jobSeq: 0,
  previewList: [],
  previewIdx: 0,
  // Logs modal
  logFetcher: null,
  // Desktop
  desk: {
    client: null,
    tunnel: null,
    keyboard: null,
    connected: false,
    connecting: false,
    audio: true,
    resizeTimer: null,
    lastW: 0,
    lastH: 0,
  },
  // Terminal
  term: {
    instance: null,
    fitAddon: null,
    ws: null,
    connected: false,
    fontSize: 13.5,
    cwd: null,
  },
};

const ICONS = {
  folder: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4l2 2.2h7A1.5 1.5 0 0 1 19 9.7V17a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 3 17z"/></svg>',
  file: '<svg class="ic" viewBox="0 0 24 24"><path d="M6 3h7l5 5v12.5a.5.5 0 0 1-.5.5h-11a.5.5 0 0 1-.5-.5z"/><path d="M13 3v5h5"/></svg>',
  image: '<svg class="ic" viewBox="0 0 24 24"><rect x="4" y="5" width="16" height="14" rx="2"/><circle cx="9" cy="10" r="1.5"/><path d="M5 17l4.5-4 3 2.5L16 11l3 3.2"/></svg>',
  video: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3z"/></svg>',
  audio: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 17V6l9-2v11"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="15.5" cy="15.5" r="2.5"/></svg>',
  code: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 8l-4 4 4 4m6-8l4 4-4 4"/></svg>',
  archive: '<svg class="ic" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M10 4v4m4-4v4M10 12h4m-4 3h4"/></svg>',
  eye: '<svg class="ic" viewBox="0 0 24 24"><path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>',
  download: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 4v11m-4-4 4 4 4-4M5 20h14"/></svg>',
  edit: '<svg class="ic" viewBox="0 0 24 24"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg>',
  trash: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 7h16M9 7V5a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2m-9 0 1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13"/></svg>',
  home: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 11.5 12 4l8 7.5M6 10v9h5v-6h2v6h5v-9"/></svg>',
  desktop: '<svg class="ic" viewBox="0 0 24 24"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg>',
  doc: '<svg class="ic" viewBox="0 0 24 24"><path d="M6 3h7l5 5v13H6z"/><path d="M13 3v5h5"/></svg>',
  app: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/></svg>',
  disk: '<svg class="ic" viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="12" rx="2"/><circle cx="8" cy="12" r="1.5"/></svg>',
};

// ---------- Helpers ----------

function esc(str) {
  return String(str ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function formatBytes(n) {
  if (n == null || isNaN(n)) return '—';
  if (n === 0) return '0 B';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.min(Math.floor(Math.log(Math.abs(n)) / Math.log(1024)), 4);
  return (n / 1024 ** i).toFixed(i ? 1 : 0) + ' ' + u[i];
}

function formatUptime(sec) {
  if (sec == null) return '—';
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

function formatDate(ts) {
  if (!ts) return '';
  return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric' }).format(new Date(ts * 1000));
}

function fileKind(name) {
  const ext = (name.split('.').pop() || '').toLowerCase();
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'bmp', 'ico'].includes(ext)) return 'image';
  if (['mp4', 'mov', 'mkv', 'webm', 'avi', 'm4v'].includes(ext)) return 'video';
  if (['mp3', 'wav', 'flac', 'aac', 'm4a', 'ogg'].includes(ext)) return 'audio';
  if (['zip', 'tar', 'gz', 'tgz', '7z', 'rar', 'bz2', 'xz'].includes(ext)) return 'archive';
  if (['py', 'js', 'mjs', 'ts', 'tsx', 'jsx', 'sh', 'c', 'cpp', 'h', 'java', 'go', 'rs', 'rb', 'html', 'css', 'json', 'yml', 'yaml', 'toml'].includes(ext)) return 'code';
  if (ext === 'pdf') return 'pdf';
  if (['txt', 'md', 'rst', 'csv', 'log', 'cfg', 'ini', 'conf', 'service'].includes(ext)) return 'text';
  return 'file';
}

function toast(msg, error = false) {
  const el = document.createElement('div');
  el.className = 'toast' + (error ? ' error' : '');
  el.textContent = msg;
  $('toasts').append(el);
  setTimeout(() => el.remove(), 4200);
}

async function copyText(t) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(t);
    } else {
      const ta = document.createElement('textarea');
      ta.value = t;
      ta.style.cssText = 'position:fixed;opacity:0';
      document.body.append(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    toast('Copied to clipboard');
  } catch {
    toast('Could not copy', true);
  }
}

async function api(url, options = {}) {
  let res;
  try {
    res = await fetch(url, options);
  } catch {
    throw Error('Wormhole is unreachable. Check that the machine is online.');
  }
  let data = {};
  try { data = await res.json(); } catch {}
  if (res.status === 401) {
    showLogin();
    throw Error('Session expired');
  }
  if (!res.ok) {
    const e = Error(data.error || `Request failed (${res.status})`);
    e.status = res.status;
    throw e;
  }
  return data;
}

function wsOrigin() {
  return (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host;
}

// ---------- Auth & Shell Navigation ----------

function showLogin(msg = '') {
  stopPolling();
  disconnectDesktop();
  disconnectTerminal();
  $('appView').classList.add('hidden');
  $('loginView').classList.remove('hidden');
  $('loginError').textContent = msg;
  if (state.status?.hostname) {
    $('loginHost').textContent = state.status.hostname;
    document.title = `${state.status.hostname} – Wormhole`;
  }
  setTimeout(() => $('passcode').focus(), 20);
}

function showApp() {
  $('loginView').classList.add('hidden');
  $('appView').classList.remove('hidden');
  const host = state.status?.hostname || 'Wormhole';
  applyFeatures(state.status?.features || {});
  $('hostNameSmall').textContent = host;
  document.title = `${host} – Wormhole`;
  const pill = $('connectionPill');
  pill.textContent = state.status?.secure ? 'Secure, via Tailscale' : 'Direct, unencrypted';
  pill.title = state.status?.origin || '';
  pill.className = 'link-mode' + (state.status?.secure ? '' : ' warn');
  switchTab(state.activeTab, { initial: true });
  startOverviewPolling();
  updateTrashCount();
}

function stopPolling() {
  if (state.overviewTimer) { clearInterval(state.overviewTimer); state.overviewTimer = null; }
  if (state.svcTimer) { clearInterval(state.svcTimer); state.svcTimer = null; }
}

const ALL_TABS = ['overview', 'home', 'desktop', 'terminal', 'services', 'files', 'audio'];
const TAB_FEATURE = { home: 'home_assistant', desktop: 'desktop', terminal: 'terminal', services: 'services', audio: 'audio' };

function tabEnabled(tab) {
  const feature = TAB_FEATURE[tab];
  return !feature || Boolean(state.status?.features?.[feature]);
}

// Hide the tabs (and Overview shortcuts) of features the installer left off.
function applyFeatures(f) {
  const show = (id, on) => { const el = $(id); if (el) el.classList.toggle('hidden', !on); };
  show('navHomeTab', f.home_assistant);
  show('navDesktopTab', f.desktop);
  show('navTerminalTab', f.terminal);
  show('navServicesTab', f.services);
  show('navAudioTab', f.audio);
  show('ovOpenHomeBtn', f.home_assistant);
  show('ovOpenDesktopBtn', f.desktop);
  show('ovOpenTermBtn', f.terminal);
  const engine = $('ovDesktopDetails')?.closest('.rail-block');
  if (engine) engine.classList.toggle('hidden', !f.desktop);
  const containers = $('ovDockerSummary')?.closest('.rail-block');
  if (containers) containers.classList.toggle('hidden', !f.services);
  if (f.home_assistant) mountHomePanel();
}

let homeMounted = false;
async function mountHomePanel() {
  if (homeMounted) return;
  homeMounted = true;
  const host = $('homeHost');
  let tag = 'wormhole-home';
  if (state.status?.custom_home) {
    try {
      await import('/custom/home.js');
      tag = customElements.get('wormhole-home-custom') ? 'wormhole-home-custom' : tag;
    } catch (e) {
      toast(`Custom Home panel failed to load: ${e.message}. Showing the built-in one.`, true);
    }
  }
  host.innerHTML = '';
  const el = document.createElement(tag);
  el.id = 'homePanel';
  host.appendChild(el);
}

function switchTab(tab, opts = {}) {
  const valid = ALL_TABS;
  if (!valid.includes(tab) || !tabEnabled(tab)) tab = 'overview';
  state.activeTab = tab;
  localStorage.setItem('wormhole_tab', tab);

  // Release desktop keyboard when leaving desktop tab
  if (tab !== 'desktop' && state.desk.keyboard) {
    state.desk.keyboard.reset();
  }

  document.querySelectorAll('.nav-tab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === tab);
  });
  valid.forEach(t => {
    $('view-' + t).classList.toggle('hidden', t !== tab);
  });

  if (tab === 'overview') {
    refreshOverview();
    refreshDockerSummary();
  } else if (tab === 'home') {
    const panel = $('homePanel');
    if (panel && typeof panel.refresh === 'function') panel.refresh();
  } else if (tab === 'audio') {
    const panel = $('audioPanel');
    if (panel && typeof panel.refresh === 'function') panel.refresh();
  } else if (tab === 'desktop') {
    fitDesktopCanvas();
    if (!state.deskStatus) {
      api('/api/desktop/status').then(renderDesktopEngine).catch(() => {});
    }
    if (opts.autoConnect && !state.desk.connected && !state.desk.connecting) {
      connectDesktop();
    }
  } else if (tab === 'terminal') {
    ensureTerminalInit();
    setTimeout(() => fitTerminal(), 40);
    if (!state.term.connected || opts.cwd) {
      connectTerminal(opts.cwd || null);
    }
  } else if (tab === 'services') {
    refreshServicesTab();
  } else if (tab === 'files') {
    if (!state.places.length) loadPlaces();
    if (!state.files.length || state.path === '/') {
      loadFiles(state.path === '/' ? (state.status?.home || '/') : state.path);
    }
  }
}

document.querySelectorAll('.nav-tab').forEach(btn => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
});

// ---------- TAB 1: OVERVIEW ----------

const HISTORY_LEN = 32; // 32 samples × 2.8 s ≈ 90 s

function pushHistory(key, val, clamp = true) {
  if (val == null || isNaN(val)) return;
  const arr = state.history[key];
  arr.push(clamp ? Math.max(0, Math.min(100, Number(val))) : Math.max(0, Number(val)));
  if (arr.length > HISTORY_LEN) arr.shift();
}

// Strip-chart trace drawn at the element's real pixel size so hairlines and the
// "now" marker stay crisp. Values are 0..max; x spans the full 90 s window.
function renderTrace(svgId, values, max = 100) {
  const svg = $(svgId);
  if (!svg) return;
  const w = Math.round(svg.clientWidth || 300);
  const h = Math.round(svg.clientHeight || 48);
  if (w < 20) return;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  const top = 4, bottom = h - 1.5;
  const span = bottom - top;
  const y = v => (bottom - (Math.min(max, v) / (max || 1)) * span).toFixed(1);
  const step = w / (HISTORY_LEN - 1);
  const x0 = w - (values.length - 1) * step;
  const pts = values.map((v, i) => `${(x0 + i * step).toFixed(1)},${y(v)}`);
  let out =
    `<line class="grid" x1="0" x2="${w}" y1="${top + .5}" y2="${top + .5}"/>` +
    `<line class="grid mid" x1="0" x2="${w}" y1="${(top + span / 2).toFixed(0)}.5" y2="${(top + span / 2).toFixed(0)}.5"/>` +
    `<line class="base" x1="0" x2="${w}" y1="${(bottom).toFixed(0)}.5" y2="${(bottom).toFixed(0)}.5"/>`;
  if (values.length >= 2) {
    out += `<polygon class="area" points="${x0.toFixed(1)},${bottom} ${pts.join(' ')} ${w},${bottom}"/>` +
      `<polyline class="line" points="${pts.join(' ')}"/>`;
  }
  if (values.length) {
    const ly = y(values[values.length - 1]);
    out += `<circle class="now-ring" cx="${w}" cy="${ly}" r="5.5"/><circle class="now" cx="${w}" cy="${ly}" r="2.75"/>`;
  }
  svg.innerHTML = out;
}

function gaugeClass(pct) {
  if (pct >= 88) return 'gauge-fill hot';
  if (pct >= 75) return 'gauge-fill warn';
  return 'gauge-fill';
}

function readout(el, value, unit) {
  el.classList.remove('na');
  el.innerHTML = `${esc(value)}<small>${esc(unit)}</small>`;
}

function splitRate(bps) {
  const s = formatBytes(bps);
  const i = s.lastIndexOf(' ');
  return i > 0 ? [s.slice(0, i), s.slice(i + 1) + '/s'] : [s, ''];
}

function setState(el, kind, label) {
  if (!el) return;
  el.className = 'state ' + kind;
  el.textContent = label;
}

const DESKTOP_MODES = {
  gnome: 'GNOME Remote Desktop',
  rdp: 'RDP server',
  vnc: 'VNC server',
};

function desktopFactsHtml(dk) {
  const row = (k, v, bad = false) => `<div><dt>${esc(k)}</dt><dd${bad ? ' class="bad"' : ''}>${esc(v)}</dd></div>`;
  if (!dk.mode) {
    return row('Remote desktop', 'Not set up', true) + row('Fix', 'wormhole enable desktop');
  }
  const display = dk.mode === 'gnome'
    ? (dk.headless ? `Headless, ${dk.screen_share_mode || 'virtual'}` : (dk.screen_share_mode || 'Monitor'))
    : (dk.headless ? 'Headless' : 'Monitor attached');
  return row(DESKTOP_MODES[dk.mode] || 'Remote desktop', dk.rdp_running ? `Running on ${dk.rdp_port}` : 'Stopped', !dk.rdp_running) +
    row('Display', display) +
    row('Stream relay', dk.guacd_running ? 'Online' : 'Offline', !dk.guacd_running) +
    (dk.screen_locked ? row('Screen', 'Locked', true) : '');
}

function renderDesktopEngine(dk) {
  if (!dk) return;
  state.deskStatus = dk;
  const pill = $('ovDesktopPill');
  if (dk.enabled === false) setState(pill, 'off', 'Off');
  else if (dk.ready) setState(pill, 'ok', 'Ready');
  else if (!dk.mode) setState(pill, 'err', 'Not set up');
  else if (dk.screen_locked) setState(pill, 'warn', 'Screen locked');
  else setState(pill, 'err', 'Needs repair');
  const html = desktopFactsHtml(dk);
  $('ovDesktopDetails').innerHTML = html;
  $('deskEngineFacts').innerHTML = html;
}

function startOverviewPolling() {
  if (state.overviewTimer) clearInterval(state.overviewTimer);
  refreshOverview();
  refreshDockerSummary();
  state.overviewTimer = setInterval(() => {
    if (state.activeTab === 'overview') {
      refreshOverview();
    }
  }, 2800);
}

async function refreshOverview() {
  try {
    const d = await api('/api/system/overview');
    state.overview = d;

    $('ovHost').textContent = d.hostname || '';
    $('ovOsTag').textContent = d.os || 'Linux';
    $('ovUptime').textContent = formatUptime(d.uptime);
    $('ovKernel').textContent = d.kernel || '—';
    $('ovLoad').innerHTML = d.load
      ? `<span class="load-vals">${d.load.map(v => `<span>${esc(Number(v).toFixed(2))}</span>`).join('')}</span>`
      : '—';

    // Processor
    const cpu = d.cpu ?? 0;
    pushHistory('cpu', cpu);
    readout($('ovCpuVal'), cpu.toFixed(1), '%');
    $('ovCpuTemp').textContent = d.temps?.cpu != null ? `${d.temps.cpu} °C` : `${d.cores || '?'} threads`;
    $('ovCpuSub').innerHTML = `<span>${esc(d.cpu_model || 'CPU')}</span><span class="dim">${esc(d.cores || '?')} threads</span>`;
    renderTrace('ovCpuSpark', state.history.cpu);

    // Memory
    if (d.memory) {
      pushHistory('mem', d.memory.percent);
      readout($('ovMemVal'), d.memory.percent.toFixed(1), '%');
      $('ovMemSub').innerHTML = `<span>${esc(formatBytes(d.memory.used))} of ${esc(formatBytes(d.memory.total))}</span>`;
      $('ovSwapBadge').textContent = d.swap ? `Swap ${d.swap.percent}%` : 'No swap';
      renderTrace('ovMemSpark', state.history.mem);
    }

    // Graphics
    const gpu = (d.gpus || [])[0];
    if (gpu) {
      const gu = gpu.util ?? 0;
      pushHistory('gpu', gu);
      readout($('ovGpuVal'), gu.toFixed(0), '%');
      const aux = [];
      if (gpu.temp != null) aux.push(`${gpu.temp} °C`);
      if (gpu.power != null) aux.push(`${gpu.power} W`);
      $('ovGpuTemp').textContent = aux.join(', ') || 'Active';
      const vram = gpu.mem_total ? `${formatBytes(gpu.mem_used)} of ${formatBytes(gpu.mem_total)} VRAM` : '';
      $('ovGpuSub').innerHTML = `<span>${esc(gpu.name || 'GPU')}</span>${vram ? `<span class="dim">${esc(vram)}</span>` : ''}`;
      renderTrace('ovGpuSpark', state.history.gpu);
    } else {
      $('ovGpuVal').textContent = 'n/a';
      $('ovGpuVal').classList.add('na');
      $('ovGpuTemp').textContent = '';
      $('ovGpuSub').innerHTML = '<span class="dim">No GPU telemetry</span>';
      renderTrace('ovGpuSpark', []);
    }

    // Network: trace scales to the busiest sample in the window
    if (d.network) {
      pushHistory('net', d.network.rx_bps, false);
      const [rv, ru] = splitRate(d.network.rx_bps);
      readout($('ovNetVal'), rv, ru);
      $('ovNetUp').textContent = `Up ${formatBytes(d.network.tx_bps)}/s`;
      const peak = Math.max(1024, ...state.history.net);
      $('ovNetTotal').innerHTML =
        `<span>Peak ${esc(formatBytes(peak))}/s down</span>` +
        `<span class="dim">${esc(formatBytes(d.network.rx_total))} in, ${esc(formatBytes(d.network.tx_total))} out since boot</span>`;
      renderTrace('ovNetSpark', state.history.net, peak * 1.1);
    }

    // Storage
    $('ovNvmeTemp').textContent = d.temps?.nvme != null ? `SSD ${d.temps.nvme} °C` : '';
    const disks = d.disks || [];
    $('ovDisksList').innerHTML = disks.length ? disks.map(dk => `
      <div class="disk">
        <span class="disk-mount">${esc(dk.mount)}</span>
        <div class="gauge" role="meter" aria-valuenow="${dk.percent}" aria-valuemin="0" aria-valuemax="100" aria-label="${esc(dk.mount)} used"><div class="${gaugeClass(dk.percent)}" style="width:${Math.min(100, dk.percent)}%"></div></div>
        <span class="disk-figs"><b>${esc(formatBytes(dk.total - dk.used))}</b> free of ${esc(formatBytes(dk.total))}</span>
      </div>
    `).join('') : '<div class="empty small">No mounted drives found</div>';

    renderDesktopEngine(d.desktop || {});

    // Addresses
    const addrs = [];
    const p = state.status?.port || 5001;
    if (state.status?.tailscale_https) addrs.push({ k: 'Tailscale, HTTPS', v: state.status.tailscale_https });
    if (d.addresses?.tailscale) addrs.push({ k: 'Tailscale', v: `http://${d.addresses.tailscale}:${p}` });
    if (d.addresses?.lan) addrs.push({ k: 'Local network', v: `http://${d.addresses.lan}:${p}` });
    $('ovAddresses').innerHTML = addrs.length ? addrs.map(a => `
      <button class="endpoint" data-copy="${esc(a.v)}" title="Copy ${esc(a.v)}">
        <span class="endpoint-k">${esc(a.k)}</span>
        <span class="endpoint-v">${esc(a.v)}</span>
        <svg class="ic" viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8"/></svg>
      </button>
    `).join('') : '<div class="empty small">No network addresses</div>';
    $('ovAddresses').querySelectorAll('[data-copy]').forEach(el => {
      el.onclick = () => copyText(el.dataset.copy);
    });
  } catch {
    // handled by api()
  }
}

async function refreshDockerSummary() {
  if (!tabEnabled('services')) return;
  try {
    const res = await api('/api/docker/containers');
    const box = $('ovDockerSummary');
    if (!res.available) {
      box.innerHTML = `<div class="empty small">${esc(res.error || 'Docker is not available')}</div>`;
      return;
    }
    const list = res.containers || [];
    const running = list.filter(c => c.state === 'running').length;
    $('svcCountDocker').textContent = list.length || '';
    if (!list.length) { box.innerHTML = '<div class="empty small">No containers</div>'; return; }
    const shown = [...list].sort((a, b) => (b.state === 'running') - (a.state === 'running')).slice(0, 6);
    box.innerHTML = `<div class="glance-total"><b>${running}</b> of ${list.length} running</div>` +
      shown.map(c => {
        const run = c.state === 'running';
        return `<div class="glance-row">
          <span class="led ${run ? 'running' : 'stopped'}"></span>
          <span class="glance-name">${esc(c.name)}</span>
          <span class="glance-state">${esc(run ? 'running' : c.state)}</span>
        </div>`;
      }).join('') +
      (list.length > shown.length ? `<div class="glance-total" style="margin:8px 0 0">${list.length - shown.length} more in Services</div>` : '');
  } catch {}
}

$('ovOpenDesktopBtn').onclick = () => switchTab('desktop', { autoConnect: true });
$('ovOpenHomeBtn').onclick = () => switchTab('home');
$('ovOpenTermBtn').onclick = () => switchTab('terminal');
$('ovOpenFilesBtn').onclick = () => switchTab('files');
$('ovGotoServicesBtn').onclick = () => switchTab('services');
$('ovEnsureDesktopBtn').onclick = async () => {
  try {
    toast('Checking desktop services…');
    const st = await api('/api/desktop/ensure', { method: 'POST' });
    toast(st.ready ? 'Desktop is ready' : 'Desktop check finished. See the engine status.');
    refreshOverview();
  } catch (e) { toast(e.message, true); }
};

// Redraw traces at the new width when the window changes size
new ResizeObserver(() => {
  if (state.activeTab !== 'overview') return;
  renderTrace('ovCpuSpark', state.history.cpu);
  renderTrace('ovMemSpark', state.history.mem);
  renderTrace('ovGpuSpark', state.history.gpu);
  const peak = Math.max(1024, ...state.history.net);
  renderTrace('ovNetSpark', state.history.net, peak * 1.1);
}).observe($('view-overview'));

// ---------- TAB 2: LIVE DESKTOP (GUACAMOLE: GNOME RDP, xrdp or VNC) ----------

function getDesiredDesktopSize() {
  const mode = $('deskResSelect').value;
  if (mode !== 'auto' && mode.includes('x')) {
    const [w, h] = mode.split('x').map(Number);
    return { width: w, height: h };
  }
  const rect = $('desktopStage').getBoundingClientRect();
  return {
    width: Math.max(800, Math.round(rect.width || 1280)),
    height: Math.max(540, Math.round(rect.height || 800)),
  };
}

function setDesktopUIState(status, label) {
  setState($('deskStatusPill'), status === 'connected' ? 'ok' : status === 'connecting' ? 'warn' : status === 'error' ? 'err' : 'off', label);
  $('navDesktopTab').classList.toggle('connected', status === 'connected');
  $('deskConnectBtn').classList.toggle('hidden', status === 'connected' || status === 'connecting');
  $('deskDisconnectBtn').classList.toggle('hidden', status !== 'connected' && status !== 'connecting');
  $('deskOverlay').classList.toggle('hidden', status === 'connected');
}

function fitDesktopCanvas() {
  const client = state.desk.client;
  if (!client) return;
  const display = client.getDisplay();
  const dw = display.getWidth();
  const dh = display.getHeight();
  if (!dw || !dh) return;
  const rect = $('desktopStage').getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const scale = Math.min(rect.width / dw, rect.height / dh);
  display.scale(scale);
}

function connectDesktop() {
  disconnectDesktop();
  const { width, height } = getDesiredDesktopSize();
  state.desk.connecting = true;
  state.desk.lastW = width;
  state.desk.lastH = height;
  setDesktopUIState('connecting', `Connecting at ${width} × ${height}`);
  $('deskOverlayTitle').textContent = 'Connecting…';
  $('deskOverlayMsg').textContent = `Opening the desktop${state.deskStatus?.mode ? ' over ' + (state.deskStatus.mode === 'vnc' ? 'VNC' : 'RDP') : ''}. This usually takes a few seconds.`;

  const tunnel = new Guacamole.WebSocketTunnel(`${wsOrigin()}/ws/desktop`);
  const client = new Guacamole.Client(tunnel);
  state.desk.tunnel = tunnel;
  state.desk.client = client;

  const host = $('desktopCanvasHost');
  host.innerHTML = '';
  const display = client.getDisplay();
  const displayEl = display.getElement();
  host.appendChild(displayEl);

  display.onresize = (w, h) => {
    fitDesktopCanvas();
    if (state.desk.connected) {
      setDesktopUIState('connected', `Connected, ${w} × ${h}`);
    }
  };

  client.onstatechange = s => {
    // 0 IDLE, 1 CONNECTING, 2 WAITING, 3 CONNECTED, 4 DISCONNECTING, 5 DISCONNECTED
    if (s === 3) {
      state.desk.connecting = false;
      state.desk.connected = true;
      const w = display.getWidth() || width;
      const h = display.getHeight() || height;
      setDesktopUIState('connected', `Connected, ${w} × ${h}`);
      fitDesktopCanvas();
      host.focus();
    } else if (s === 5) {
      const wasConnected = state.desk.connected;
      state.desk.connecting = false;
      state.desk.connected = false;
      setDesktopUIState('disconnected', 'Disconnected');
      $('deskOverlayTitle').textContent = wasConnected ? 'Disconnected' : 'Could not connect';
      $('deskOverlayMsg').textContent = wasConnected
        ? 'The session ended. Connect again to pick up where you left off.'
        : 'The desktop did not answer. Repair services restarts the desktop server and the stream relay, then try Connect again. Still stuck? Run wormhole doctor on the machine.';
      api('/api/desktop/status').then(renderDesktopEngine).catch(() => {});
    }
  };

  client.onerror = err => {
    toast(`Desktop error: ${err.message || err.code}`, true);
    state.desk.connecting = false;
    state.desk.connected = false;
    setDesktopUIState('error', 'Connection failed');
    $('deskOverlayTitle').textContent = 'Connection failed';
    $('deskOverlayMsg').textContent = `${err.message || `Error code ${err.code}`}. Repair services, then connect again.`;
  };

  client.onclipboard = (stream, mimetype) => {
    if (mimetype && mimetype.startsWith('text/')) {
      const reader = new Guacamole.StringReader(stream);
      let text = '';
      reader.ontext = chunk => { text += chunk; };
      reader.onend = () => {
        $('deskClipText').value = text;
        if (navigator.clipboard && window.isSecureContext) {
          navigator.clipboard.writeText(text).catch(() => {});
        }
      };
    }
  };

  // Mouse input with accurate scale adjustment
  const mouse = new Guacamole.Mouse(displayEl);
  const sendMouse = ms => {
    if (!state.desk.connected) return;
    const sc = display.getScale() || 1;
    client.sendMouseState(new Guacamole.Mouse.State(
      ms.x / sc, ms.y / sc, ms.left, ms.middle, ms.right, ms.up, ms.down
    ));
  };
  mouse.onmousedown = ms => { host.focus(); sendMouse(ms); };
  mouse.onmouseup = sendMouse;
  mouse.onmousemove = sendMouse;

  displayEl.addEventListener('contextmenu', e => e.preventDefault());

  // Touch support
  const touch = new Guacamole.Mouse.Touchscreen(displayEl);
  touch.onmousedown = sendMouse;
  touch.onmouseup = sendMouse;
  touch.onmousemove = sendMouse;

  // Keyboard capture (only while Desktop tab is active and no input focused)
  const keyboard = new Guacamole.Keyboard(document);
  state.desk.keyboard = keyboard;
  const shouldCaptureKey = () => {
    if (state.activeTab !== 'desktop' || !state.desk.connected) return false;
    if (!$('deskClipPanel').classList.contains('hidden')) return false;
    const tag = (document.activeElement?.tagName || '').toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false;
    return true;
  };
  keyboard.onkeydown = keysym => {
    if (!shouldCaptureKey()) return true;
    client.sendKeyEvent(1, keysym);
    return false;
  };
  keyboard.onkeyup = keysym => {
    if (!shouldCaptureKey()) return;
    client.sendKeyEvent(0, keysym);
  };

  const audioFlag = state.desk.audio ? 1 : 0;
  client.connect(`width=${width}&height=${height}&dpi=96&audio=${audioFlag}`);
}

function disconnectDesktop() {
  if (state.desk.keyboard) {
    state.desk.keyboard.onkeydown = null;
    state.desk.keyboard.onkeyup = null;
    state.desk.keyboard.reset();
    state.desk.keyboard = null;
  }
  if (state.desk.client) {
    try { state.desk.client.disconnect(); } catch {}
    state.desk.client = null;
  }
  state.desk.tunnel = null;
  state.desk.connected = false;
  state.desk.connecting = false;
  $('desktopCanvasHost').innerHTML = '';
  setDesktopUIState('disconnected', 'Disconnected');
}

function sendKeyCombo(keysyms) {
  if (!state.desk.client || !state.desk.connected) return toast('Connect to Desktop first', true);
  keysyms.forEach(k => state.desk.client.sendKeyEvent(1, k));
  setTimeout(() => {
    [...keysyms].reverse().forEach(k => state.desk.client.sendKeyEvent(0, k));
  }, 60);
}

const KEY_MACROS = {
  super: [0xFFEB],
  terminal: [0xFFE3, 0xFFE9, 0x0074],
  alttab: [0xFFE9, 0xFF09],
  altf4: [0xFFE9, 0xFFC1],
  ctrlc: [0xFFE3, 0x0063],
  ctrlv: [0xFFE3, 0x0076],
  escape: [0xFF1B],
};

$('deskConnectBtn').onclick = connectDesktop;
$('deskOverlayConnectBtn').onclick = connectDesktop;
$('deskDisconnectBtn').onclick = disconnectDesktop;
$('deskOverlayFixBtn').onclick = async () => {
  try {
    const st = await api('/api/desktop/ensure', { method: 'POST' });
    renderDesktopEngine(st);
    if (st.ready) {
      toast('Desktop is ready. Connecting…');
      connectDesktop();
    } else {
      toast('Desktop services still need attention. See the status above.', true);
    }
  } catch (e) { toast(e.message, true); }
};

$('deskAudioBtn').onclick = () => {
  state.desk.audio = !state.desk.audio;
  $('deskAudioBtn').textContent = `Audio ${state.desk.audio ? 'on' : 'off'}`;
  $('deskAudioBtn').classList.toggle('active', state.desk.audio);
  if (state.desk.connected) {
    toast('Reconnect desktop to apply audio change');
  }
};

$('deskResSelect').onchange = () => {
  if (!state.desk.connected || !state.desk.client) return;
  const { width, height } = getDesiredDesktopSize();
  state.desk.client.sendSize(width, height);
  setTimeout(fitDesktopCanvas, 150);
};

$('deskKeysBtn').onclick = e => {
  e.stopPropagation();
  const dd = $('deskKeysDropdown');
  dd.classList.toggle('open');
  if (dd.classList.contains('open')) {
    // The strip scrolls horizontally on narrow screens, so the menu is fixed-positioned
    const r = $('deskKeysBtn').getBoundingClientRect();
    const menu = dd.querySelector('.dropdown-menu');
    menu.style.top = `${r.bottom}px`;
    menu.style.right = `${Math.max(8, window.innerWidth - r.right)}px`;
  }
};
$('deskKeysDropdown').querySelector('.dropdown-menu').addEventListener('click', e => e.stopPropagation());
document.addEventListener('click', () => $('deskKeysDropdown').classList.remove('open'));
$('deskKeysDropdown').querySelectorAll('[data-keys]').forEach(btn => {
  btn.onclick = () => {
    const seq = KEY_MACROS[btn.dataset.keys];
    if (seq) sendKeyCombo(seq);
    $('deskKeysDropdown').classList.remove('open');
  };
});

$('deskClipBtn').onclick = () => {
  $('deskClipPanel').classList.toggle('hidden');
  if (!$('deskClipPanel').classList.contains('hidden')) $('deskClipText').focus();
};
$('deskClipCloseBtn').onclick = () => $('deskClipPanel').classList.add('hidden');
$('deskClipCopyLocalBtn').onclick = () => copyText($('deskClipText').value);
$('deskClipSendBtn').onclick = () => {
  if (!state.desk.client || !state.desk.connected) return toast('Connect to Desktop first', true);
  const text = $('deskClipText').value;
  const stream = state.desk.client.createClipboardStream('text/plain');
  const writer = new Guacamole.StringWriter(stream);
  writer.sendText(text);
  writer.sendEnd();
  toast('Sent text to the desktop clipboard');
  $('deskClipPanel').classList.add('hidden');
};

$('deskFullscreenBtn').onclick = () => {
  const stage = $('desktopStage');
  if (!document.fullscreenElement) stage.requestFullscreen?.().catch(() => {});
  else document.exitFullscreen?.();
};
$('deskExitFsBtn').onclick = () => document.exitFullscreen?.();

window.addEventListener('blur', () => {
  if (state.desk.keyboard) state.desk.keyboard.reset();
});

new ResizeObserver(() => {
  if (state.activeTab !== 'desktop' || !state.desk.connected) return;
  fitDesktopCanvas();
  if ($('deskResSelect').value === 'auto' && state.desk.client) {
    clearTimeout(state.desk.resizeTimer);
    state.desk.resizeTimer = setTimeout(() => {
      const { width, height } = getDesiredDesktopSize();
      if (Math.abs(width - state.desk.lastW) > 12 || Math.abs(height - state.desk.lastH) > 12) {
        state.desk.lastW = width;
        state.desk.lastH = height;
        state.desk.client?.sendSize(width, height);
      }
    }, 320);
  }
}).observe($('desktopStage'));

// ---------- TAB 3: INTERACTIVE TERMINAL ----------

const TERM_FONT = '"JetBrains Mono", ui-monospace, "SF Mono", Menlo, monospace';
// Palette tuned to the hub tokens: graphite well, warm ink, amber cursor, muted ANSI hues.
const TERM_THEME = {
  background: '#121316',
  foreground: '#e2ded6',
  cursor: '#e8a13a',
  cursorAccent: '#121316',
  selectionBackground: 'rgba(232, 161, 58, 0.28)',
  selectionForeground: '#f3efe7',
  black: '#2a2b30', brightBlack: '#6a6863',
  red: '#e0685d', brightRed: '#f08a80',
  green: '#9cbf86', brightGreen: '#b6d6a1',
  yellow: '#e8a13a', brightYellow: '#f2c070',
  blue: '#8aa6c1', brightBlue: '#a9c2d9',
  magenta: '#c19ab6', brightMagenta: '#d6b5cd',
  cyan: '#8fbdb5', brightCyan: '#abd4cd',
  white: '#d8d4cb', brightWhite: '#f5f2ec',
};

function ensureTerminalInit() {
  if (state.term.instance) return;
  const term = new window.Terminal({
    fontFamily: TERM_FONT,
    fontSize: state.term.fontSize,
    lineHeight: 1.18,
    cursorBlink: true,
    cursorStyle: 'bar',
    cursorWidth: 2,
    scrollback: 5000,
    theme: TERM_THEME,
  });
  const fitAddon = new window.FitAddon.FitAddon();
  term.loadAddon(fitAddon);
  term.open($('termMount'));
  // Re-measure once the vendored mono face has loaded so cell metrics are exact
  if (document.fonts?.load) {
    document.fonts.load(`400 ${state.term.fontSize}px "JetBrains Mono"`).then(() => {
      term.options.fontFamily = TERM_FONT;
      fitTerminal();
    }).catch(() => {});
  }
  term.onData(data => {
    if (state.term.ws && state.term.ws.readyState === WebSocket.OPEN) {
      state.term.ws.send(JSON.stringify({ type: 'input', data }));
    }
  });
  state.term.instance = term;
  state.term.fitAddon = fitAddon;
}

function fitTerminal() {
  if (!state.term.fitAddon || !state.term.instance) return;
  try {
    state.term.fitAddon.fit();
    const { cols, rows } = state.term.instance;
    if (state.term.ws && state.term.ws.readyState === WebSocket.OPEN) {
      state.term.ws.send(JSON.stringify({ type: 'resize', cols, rows }));
    }
  } catch {}
}

function connectTerminal(cwd = null) {
  ensureTerminalInit();
  disconnectTerminal();
  state.term.cwd = cwd;
  $('termCwdTag').textContent = cwd || '~';
  const pill = $('termStatusPill');
  setState(pill, 'warn', 'Connecting');

  const qs = cwd ? `?cwd=${encodeURIComponent(cwd)}` : '';
  const ws = new WebSocket(`${wsOrigin()}/ws/terminal${qs}`);
  state.term.ws = ws;

  ws.onopen = () => {
    state.term.connected = true;
    setState(pill, 'ok', 'Connected');
    $('navTerminalTab').classList.add('connected');
    state.term.instance.focus();
    setTimeout(fitTerminal, 50);
  };
  ws.onmessage = ev => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === 'output') state.term.instance.write(msg.data);
      else if (msg.type === 'exit') state.term.instance.writeln(`\r\n\x1b[90m[Process exited (${msg.code ?? 0})]\x1b[0m`);
    } catch {
      state.term.instance.write(ev.data);
    }
  };
  ws.onclose = () => {
    state.term.connected = false;
    setState(pill, 'off', 'Disconnected');
    $('navTerminalTab').classList.remove('connected');
  };
  ws.onerror = () => toast('Terminal connection error', true);
}

function disconnectTerminal() {
  if (state.term.ws) {
    try { state.term.ws.close(); } catch {}
    state.term.ws = null;
  }
  state.term.connected = false;
  $('navTerminalTab').classList.remove('connected');
}

$('termReconnectBtn').onclick = () => connectTerminal(state.term.cwd);
$('termClearBtn').onclick = () => state.term.instance?.clear();
$('termCtrlCBtn').onclick = () => {
  if (state.term.ws?.readyState === WebSocket.OPEN) {
    state.term.ws.send(JSON.stringify({ type: 'input', data: '\x03' }));
    state.term.instance?.focus();
  }
};
$('termFontDown').onclick = () => {
  state.term.fontSize = Math.max(10, state.term.fontSize - 1);
  $('termFontSize').textContent = state.term.fontSize;
  if (state.term.instance) { state.term.instance.options.fontSize = state.term.fontSize; fitTerminal(); }
};
$('termFontUp').onclick = () => {
  state.term.fontSize = Math.min(22, state.term.fontSize + 1);
  $('termFontSize').textContent = state.term.fontSize;
  if (state.term.instance) { state.term.instance.options.fontSize = state.term.fontSize; fitTerminal(); }
};
document.querySelectorAll('.chip-btn[data-cmd]').forEach(btn => {
  btn.onclick = () => {
    if (state.term.ws?.readyState === WebSocket.OPEN) {
      state.term.ws.send(JSON.stringify({ type: 'input', data: btn.dataset.cmd + '\n' }));
      state.term.instance?.focus();
    }
  };
});
new ResizeObserver(() => {
  if (state.activeTab === 'terminal') fitTerminal();
}).observe($('termMount'));

// ---------- TAB 4: SERVICES, DOCKER & PROCESSES ----------

document.querySelectorAll('.subtab').forEach(btn => {
  btn.onclick = () => {
    state.svcSubtab = btn.dataset.subtab;
    document.querySelectorAll('.subtab').forEach(b => b.classList.toggle('active', b === btn));
    ['docker', 'systemd', 'processes'].forEach(k => {
      $('subview-' + k).classList.toggle('hidden', k !== state.svcSubtab);
    });
    $('procSortSelect').classList.toggle('hidden', state.svcSubtab !== 'processes');
    refreshServicesTab();
  };
});
$('svcRefreshBtn').onclick = () => refreshServicesTab();
$('svcSearch').oninput = () => refreshServicesTab();
$('procSortSelect').onchange = () => refreshServicesTab();

async function refreshServicesTab() {
  if (state.svcSubtab === 'docker') await loadDocker();
  else if (state.svcSubtab === 'systemd') await loadSystemd();
  else await loadProcesses();
}

async function loadDocker() {
  const box = $('dockerList');
  try {
    const res = await api('/api/docker/containers');
    if (!res.available) {
      box.innerHTML = `<div class="empty"><strong>Docker is not available</strong>${esc(res.error || '')}</div>`;
      return;
    }
    $('svcCountDocker').textContent = res.containers.length || '';
    const q = $('svcSearch').value.trim().toLowerCase();
    const items = res.containers.filter(c => !q || `${c.name} ${c.image} ${c.status}`.toLowerCase().includes(q));
    if (!items.length) {
      box.innerHTML = q ? '<div class="empty">No containers match the filter</div>' : '<div class="empty"><strong>No containers</strong>Containers you create with Docker show up here.</div>';
      return;
    }
    box.innerHTML = items.map(c => {
      const running = c.state === 'running';
      return `<div class="svc-row svc-cols-docker">
        <span class="led ${running ? 'running' : c.state === 'dead' ? 'failed' : 'stopped'}" title="${esc(c.state)}"></span>
        <div class="svc-main">
          <div class="svc-name"><span>${esc(c.name)}</span>${c.managed ? '<span class="tag amber">Desktop engine</span>' : ''}</div>
          <div class="svc-meta mono">${esc(c.image)}</div>
        </div>
        <div class="svc-state">${esc(c.status || c.state)}</div>
        <div class="svc-ports hide-md" title="${esc(c.ports || '')}">${esc(c.ports || '—')}</div>
        <div class="svc-acts">
          ${running
            ? `<button class="btn sm ghost" data-dact="restart" data-did="${esc(c.name)}">Restart</button>
               <button class="btn sm ghost danger" data-dact="stop" data-did="${esc(c.name)}">Stop</button>`
            : `<button class="btn sm" data-dact="start" data-did="${esc(c.name)}">Start</button>`}
          <button class="btn sm ghost" data-dlog="${esc(c.name)}">Logs</button>
        </div>
      </div>`;
    }).join('');
    box.querySelectorAll('[data-dact]').forEach(btn => {
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const r = await api(`/api/docker/containers/${encodeURIComponent(btn.dataset.did)}/${btn.dataset.dact}`, { method: 'POST' });
          toast(r.message || 'Done');
          loadDocker();
          refreshDockerSummary();
        } catch (e) { toast(e.message, true); btn.disabled = false; }
      };
    });
    box.querySelectorAll('[data-dlog]').forEach(btn => {
      btn.onclick = () => openLogsModal(btn.dataset.dlog, "Container, last 250 lines", async () => {
        const r = await api(`/api/docker/containers/${encodeURIComponent(btn.dataset.dlog)}/logs?tail=250`);
        return r.logs || '(no logs)';
      });
    });
  } catch (e) {
    box.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

async function loadSystemd() {
  try {
    const res = await api('/api/services');
    const q = $('svcSearch').value.trim().toLowerCase();
    const renderList = (list, elId) => {
      const box = $(elId);
      const filtered = list.filter(s => !q || `${s.unit} ${s.description}`.toLowerCase().includes(q));
      if (!filtered.length) { box.innerHTML = '<div class="empty small">No services match</div>'; return; }
      box.innerHTML = filtered.map(s => {
        const cls = s.active === 'active' ? 'running' : s.active === 'failed' ? 'failed' : 'stopped';
        const res = [s.pid ? `PID ${s.pid}` : '', s.memory ? formatBytes(s.memory) : ''].filter(Boolean).join(', ');
        return `<div class="svc-row svc-cols-unit">
          <span class="led ${cls}" title="${esc(s.active)}"></span>
          <div class="svc-main">
            <div class="svc-name mono"><span>${esc(s.unit)}</span></div>
            <div class="svc-meta">${esc(s.description)}</div>
          </div>
          <div class="svc-state${cls === 'failed' ? ' failed' : ''}">${esc(s.sub || s.active)}</div>
          <div class="svc-state hide-md">${esc(res)}</div>
          <div class="svc-acts">
            ${s.controllable ? `
              ${s.active === 'active'
                ? `<button class="btn sm ghost" data-sact="restart" data-sscope="${esc(s.scope)}" data-sunit="${esc(s.unit)}">Restart</button>
                   ${s.unit !== 'wormhole.service' ? `<button class="btn sm ghost danger" data-sact="stop" data-sscope="${esc(s.scope)}" data-sunit="${esc(s.unit)}">Stop</button>` : ''}`
                : `<button class="btn sm" data-sact="start" data-sscope="${esc(s.scope)}" data-sunit="${esc(s.unit)}">Start</button>`}
            ` : ''}
            <button class="btn sm ghost" data-slog="${esc(s.unit)}" data-sscope="${esc(s.scope)}">Logs</button>
          </div>
        </div>`;
      }).join('');
      box.querySelectorAll('[data-sact]').forEach(btn => {
        btn.onclick = async () => {
          btn.disabled = true;
          try {
            const r = await api(`/api/services/${btn.dataset.sscope}/${encodeURIComponent(btn.dataset.sunit)}/${btn.dataset.sact}`, { method: 'POST' });
            toast(r.message || 'Done');
            setTimeout(loadSystemd, 500);
          } catch (e) { toast(e.message, true); btn.disabled = false; }
        };
      });
      box.querySelectorAll('[data-slog]').forEach(btn => {
        btn.onclick = () => openLogsModal(btn.dataset.slog, `${btn.dataset.sscope === 'user' ? 'User' : 'System'} service, last 180 lines`, async () => {
          const r = await api(`/api/services/${btn.dataset.sscope}/${encodeURIComponent(btn.dataset.slog)}/logs?lines=180`);
          return r.logs || '(no logs)';
        });
      });
    };
    $('svcCountSystemd').textContent = ((res.user || []).length + (res.system || []).length) || '';
    renderList(res.user || [], 'userServicesList');
    renderList(res.system || [], 'systemServicesList');
  } catch (e) {
    toast(e.message, true);
  }
}

async function loadProcesses() {
  const tbody = $('procTableBody');
  try {
    const sort = $('procSortSelect').value;
    const res = await api(`/api/processes?sort=${encodeURIComponent(sort)}`);
    const q = $('svcSearch').value.trim().toLowerCase();
    const procs = (res.processes || []).filter(p => !q || `${p.pid} ${p.user} ${p.comm} ${p.args}`.toLowerCase().includes(q));
    $('svcCountProc').textContent = (res.processes || []).length || '';
    const bar = (v, hot) => `<span class="cell-bar${hot ? ' hot' : ''}"><span>${v.toFixed(1)}</span><i><b style="width:${Math.min(100, v)}%"></b></i></span>`;
    tbody.innerHTML = procs.length ? procs.map(p => `
      <tr>
        <td class="num mono dim">${p.pid}</td>
        <td>${esc(p.user)}</td>
        <td class="num${p.cpu > 25 ? ' hot' : ''}">${bar(p.cpu, p.cpu > 25)}</td>
        <td class="num">${bar(p.mem, p.mem > 25)}</td>
        <td class="num dim hide-sm">${formatBytes(p.rss)}</td>
        <td><div class="proc-cmd" title="${esc(p.args)}">${esc(p.args)}</div></td>
        <td class="num">
          ${p.killable ? `<button class="btn sm ghost danger" data-kill="${p.pid}" data-comm="${esc(p.comm)}">End</button>` : ''}
        </td>
      </tr>
    `).join('') : '<tr><td colspan="7"><div class="empty">No processes match the filter</div></td></tr>';
    tbody.querySelectorAll('[data-kill]').forEach(btn => {
      btn.onclick = async () => {
        if (!confirm(`Send SIGTERM to ${btn.dataset.comm} (PID ${btn.dataset.kill})?`)) return;
        try {
          const r = await api(`/api/processes/${btn.dataset.kill}/signal`, { method: 'POST', headers: JSON_H, body: JSON.stringify({ signal: 'TERM' }) });
          toast(r.message);
          setTimeout(loadProcesses, 400);
        } catch (e) { toast(e.message, true); }
      };
    });
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7">${esc(e.message)}</td></tr>`;
  }
}

// Logs Modal
async function openLogsModal(title, subtitle, fetcher) {
  state.logFetcher = fetcher;
  $('logsModalTitle').textContent = title;
  $('logsModalMeta').textContent = subtitle;
  $('logsPre').textContent = 'Loading…';
  $('logsModal').classList.add('show');
  await refreshLogsModal();
}
async function refreshLogsModal() {
  if (!state.logFetcher) return;
  try {
    const txt = await state.logFetcher();
    const pre = $('logsPre');
    pre.textContent = txt;
    pre.scrollTop = pre.scrollHeight;
  } catch (e) {
    $('logsPre').textContent = `Could not load logs: ${e.message}`;
  }
}
$('logsRefreshBtn').onclick = refreshLogsModal;
$('logsCloseBtn').onclick = () => $('logsModal').classList.remove('show');
$('logsModal').onclick = e => { if (e.target === $('logsModal')) $('logsModal').classList.remove('show'); };

// ---------- TAB 5: FILES (FULL WORMHOLE) ----------

async function loadPlaces() {
  try {
    const res = await api('/api/places');
    state.places = res.places || [];
    renderPlaces();
  } catch {}
}

function renderPlaces() {
  const box = $('placesList');
  box.innerHTML = state.places.map(p => `
    <button class="place-btn${state.path === p.path ? ' active' : ''}" data-place="${esc(p.path)}">
      ${ICONS[p.icon] || ICONS.folder}
      <span>${esc(p.label)}</span>
    </button>
  `).join('');
  box.querySelectorAll('[data-place]').forEach(btn => {
    btn.onclick = () => loadFiles(btn.dataset.place);
  });
}

async function loadFiles(path) {
  try {
    const data = await api('/api/files?path=' + encodeURIComponent(path));
    state.path = data.path;
    state.files = data.files;
    state.selected.clear();
    renderBatchBar();
    renderPlaces();
    renderBreadcrumbs();
    renderFiles();
  } catch (e) {
    toast(e.message, true);
  }
}

function renderBreadcrumbs() {
  const nav = $('breadcrumbs');
  nav.innerHTML = '';
  const parts = state.path.split('/').filter(Boolean);
  const all = [{ name: state.status?.root_name || '/', path: '/' }];
  let acc = '';
  parts.forEach(p => { acc += '/' + p; all.push({ name: p, path: acc }); });
  all.forEach((part, i) => {
    if (i) { const s = document.createElement('span'); s.className = 'sep'; s.textContent = '/'; nav.append(s); }
    const b = document.createElement('button');
    b.className = 'crumb' + (i === all.length - 1 ? ' here' : '');
    b.textContent = part.name;
    b.onclick = () => loadFiles(part.path);
    nav.append(b);
  });
}

function getFilteredFiles() {
  const q = $('searchInput').value.trim().toLowerCase();
  const list = state.files.filter(f => !q || f.name.toLowerCase().includes(q));
  const col = state.sortCol, dir = state.sortAsc ? 1 : -1;
  return list.sort((a, b) => {
    if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1;
    if (col === 'size') return ((a.size || 0) - (b.size || 0)) * dir || a.name.localeCompare(b.name);
    if (col === 'modified') return ((a.modified || 0) - (b.modified || 0)) * dir || a.name.localeCompare(b.name);
    return a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }) * dir;
  });
}

function renderFiles() {
  const listEl = $('fileList');
  const items = getFilteredFiles();
  const isGrid = state.viewMode === 'grid';
  listEl.classList.toggle('grid-view', isGrid);
  $('listHead').classList.toggle('hidden', isGrid);
  $('viewToggleText').dataset.mode = isGrid ? 'list' : 'grid';
  $('viewToggleBtn').title = isGrid ? 'Show as list' : 'Show as grid';

  if (!items.length) {
    listEl.innerHTML = $('searchInput').value.trim()
      ? '<div class="empty">Nothing here matches the filter</div>'
      : '<div class="empty"><strong>This folder is empty</strong>Drop files or folders here, or use Upload.</div>';
    return;
  }

  if (isGrid) {
    listEl.innerHTML = items.map(f => {
      const kind = f.is_dir ? 'folder' : fileKind(f.name);
      const checked = state.selected.has(f.path);
      return `<div class="grid-card${checked ? ' selected' : ''}" data-open="${esc(f.path)}" data-isdir="${f.is_dir ? 1 : 0}">
        <label class="check-wrap card-check"><input type="checkbox" data-sel="${esc(f.path)}" ${checked ? 'checked' : ''}><span class="custom-check"></span></label>
        <span class="ficon ${kind}">${ICONS[kind] || ICONS.file}</span>
        <div class="fname" title="${esc(f.name)}">${esc(f.name)}</div>
        <div class="fmeta">${f.is_dir ? 'Folder' : formatBytes(f.size)}</div>
      </div>`;
    }).join('');
  } else {
    listEl.innerHTML = items.map(f => {
      const kind = f.is_dir ? 'folder' : fileKind(f.name);
      const checked = state.selected.has(f.path);
      const dlUrl = f.is_dir
        ? `/api/download-folder?path=${encodeURIComponent(f.path)}`
        : `/api/download?path=${encodeURIComponent(f.path)}`;
      return `<div class="file-row${checked ? ' selected' : ''}">
        <label class="check-wrap"><input type="checkbox" data-sel="${esc(f.path)}" ${checked ? 'checked' : ''}><span class="custom-check"></span></label>
        <div class="file-name-cell" data-open="${esc(f.path)}" data-isdir="${f.is_dir ? 1 : 0}">
          <span class="ficon ${kind}">${ICONS[kind] || ICONS.file}</span>
          <span class="fname" title="${esc(f.name)}">${esc(f.name)}</span>
        </div>
        <span class="fmeta size">${f.is_dir ? '' : formatBytes(f.size)}</span>
        <span class="fmeta hide-sm">${formatDate(f.modified)}</span>
        <div class="row-acts">
          ${!f.is_dir ? `<button class="ic-btn" data-prev="${esc(f.path)}" title="Preview">${ICONS.eye}</button>` : ''}
          <a class="ic-btn" href="${dlUrl}" title="Download">${ICONS.download}</a>
          <button class="ic-btn" data-ren="${esc(f.path)}" data-name="${esc(f.name)}" title="Rename">${ICONS.edit}</button>
          <button class="ic-btn del" data-del="${esc(f.path)}" data-name="${esc(f.name)}" title="Move to trash">${ICONS.trash}</button>
        </div>
      </div>`;
    }).join('');
  }

  listEl.querySelectorAll('[data-sel]').forEach(cb => {
    cb.onclick = e => e.stopPropagation();
    cb.onchange = () => {
      if (cb.checked) state.selected.add(cb.dataset.sel);
      else state.selected.delete(cb.dataset.sel);
      renderBatchBar();
      renderFiles();
    };
  });
  listEl.querySelectorAll('[data-open]').forEach(el => {
    el.onclick = () => {
      if (el.dataset.isdir === '1') loadFiles(el.dataset.open);
      else openPreview(el.dataset.open);
    };
  });
  listEl.querySelectorAll('[data-prev]').forEach(b => { b.onclick = () => openPreview(b.dataset.prev); });
  listEl.querySelectorAll('[data-ren]').forEach(b => {
    b.onclick = async () => {
      const next = prompt('Rename to:', b.dataset.name);
      if (!next || next === b.dataset.name) return;
      try {
        await api('/api/files/rename', { method: 'POST', headers: JSON_H, body: JSON.stringify({ path: b.dataset.ren, new_name: next }) });
        toast('Renamed');
        loadFiles(state.path);
      } catch (e) { toast(e.message, true); }
    };
  });
  listEl.querySelectorAll('[data-del]').forEach(b => {
    b.onclick = async () => {
      try {
        await api('/api/files?path=' + encodeURIComponent(b.dataset.del), { method: 'DELETE' });
        toast(`Moved ${b.dataset.name} to Trash`);
        loadFiles(state.path);
        updateTrashCount();
      } catch (e) { toast(e.message, true); }
    };
  });
}

function renderBatchBar() {
  const n = state.selected.size;
  $('batchBar').classList.toggle('hidden', n === 0);
  $('batchCountNum').textContent = n;
  let bytes = 0;
  state.files.forEach(f => { if (state.selected.has(f.path) && f.size) bytes += f.size; });
  $('batchSize').textContent = bytes ? formatBytes(bytes) : '';
  $('selectAllCheckbox').checked = n > 0 && n === getFilteredFiles().length;
}

$('selectAllCheckbox').onchange = e => {
  state.selected.clear();
  if (e.target.checked) getFilteredFiles().forEach(f => state.selected.add(f.path));
  renderBatchBar();
  renderFiles();
};
$('batchClearBtn').onclick = () => { state.selected.clear(); renderBatchBar(); renderFiles(); };
$('batchDownloadBtn').onclick = () => {
  const paths = [...state.selected];
  if (!paths.length) return;
  location.href = '/api/download-batch?paths=' + encodeURIComponent(JSON.stringify(paths));
};
$('batchMoveBtn').onclick = async () => {
  const target = prompt('Move selected items to folder path:', state.path);
  if (!target) return;
  try {
    const r = await api('/api/files/move', { method: 'POST', headers: JSON_H, body: JSON.stringify({ paths: [...state.selected], target_dir: target }) });
    toast(`Moved ${r.moved} item(s)`);
    loadFiles(state.path);
  } catch (e) { toast(e.message, true); }
};
$('batchDeleteBtn').onclick = async () => {
  if (!confirm(`Move ${state.selected.size} selected item(s) to Trash?`)) return;
  try {
    const r = await api('/api/files/batch-delete', { method: 'POST', headers: JSON_H, body: JSON.stringify({ paths: [...state.selected] }) });
    toast(`Moved ${r.deleted} item(s) to Trash`);
    loadFiles(state.path);
    updateTrashCount();
  } catch (e) { toast(e.message, true); }
};

$('searchInput').oninput = renderFiles;
$('filesRefreshBtn').onclick = () => loadFiles(state.path);
$('openTermHereBtn').onclick = () => switchTab('terminal', { cwd: state.path });
$('viewToggleBtn').onclick = () => {
  state.viewMode = state.viewMode === 'grid' ? 'list' : 'grid';
  localStorage.setItem('wormhole_view', state.viewMode);
  renderFiles();
};
$('newFolderBtn').onclick = async () => {
  const name = prompt('New folder name:');
  if (!name) return;
  try {
    await api('/api/folders', { method: 'POST', headers: JSON_H, body: JSON.stringify({ path: state.path, name }) });
    toast('Folder created');
    loadFiles(state.path);
  } catch (e) { toast(e.message, true); }
};

['Name', 'Size', 'Date'].forEach(key => {
  const col = key === 'Date' ? 'modified' : key.toLowerCase();
  $('sort' + key + 'Btn').onclick = () => {
    if (state.sortCol === col) state.sortAsc = !state.sortAsc;
    else { state.sortCol = col; state.sortAsc = true; }
    ['Name', 'Size', 'Date'].forEach(k => {
      const c = k === 'Date' ? 'modified' : k.toLowerCase();
      const b = $('sort' + k + 'Btn');
      b.classList.toggle('active', state.sortCol === c);
      b.querySelector('.sort-arrow').textContent = state.sortCol === c ? (state.sortAsc ? '↑' : '↓') : '';
    });
    renderFiles();
  };
});

// Preview Lightbox
function openPreview(filePath) {
  const files = getFilteredFiles().filter(f => !f.is_dir);
  const idx = files.findIndex(f => f.path === filePath);
  if (idx === -1) return;
  state.previewList = files;
  state.previewIdx = idx;
  $('previewModal').classList.add('show');
  renderPreview();
}

async function renderPreview() {
  const f = state.previewList[state.previewIdx];
  if (!f) return;
  const kind = fileKind(f.name);
  $('previewTitle').textContent = f.name;
  $('previewMeta').textContent = `${formatBytes(f.size)}, modified ${formatDate(f.modified)}` + (state.previewList.length > 1 ? `  (${state.previewIdx + 1} of ${state.previewList.length})` : '');
  $('previewDownloadBtn').onclick = () => { location.href = '/api/download?path=' + encodeURIComponent(f.path); };
  $('previewPrevBtn').classList.toggle('hidden', state.previewList.length <= 1);
  $('previewNextBtn').classList.toggle('hidden', state.previewList.length <= 1);
  $('previewWrapBtn').classList.add('hidden');
  $('previewCopyBtn').classList.add('hidden');

  const body = $('previewContent');
  const inlineUrl = `/api/download?path=${encodeURIComponent(f.path)}&inline=1`;
  if (kind === 'image') {
    body.innerHTML = `<img src="${inlineUrl}" alt="${esc(f.name)}">`;
    body.querySelector('img').onclick = e => e.target.classList.toggle('zoomed');
  } else if (kind === 'video') {
    body.innerHTML = `<video src="${inlineUrl}" controls autoplay></video>`;
  } else if (kind === 'audio') {
    body.innerHTML = `<audio src="${inlineUrl}" controls autoplay></audio>`;
  } else if (kind === 'pdf') {
    body.innerHTML = `<iframe src="${inlineUrl}"></iframe>`;
  } else {
    body.innerHTML = '<div class="dim">Loading preview…</div>';
    try {
      const data = await api('/api/preview?path=' + encodeURIComponent(f.path));
      const pre = document.createElement('pre');
      pre.className = 'log-pre';
      pre.style.cssText = 'width:100%;height:100%;white-space:pre';
      pre.textContent = data.content;
      body.innerHTML = '';
      body.append(pre);
      $('previewWrapBtn').classList.remove('hidden');
      $('previewCopyBtn').classList.remove('hidden');
      $('previewWrapBtn').textContent = 'Wrap lines';
      $('previewWrapBtn').onclick = () => {
        const wrap = pre.style.whiteSpace === 'pre';
        pre.style.whiteSpace = wrap ? 'pre-wrap' : 'pre';
        $('previewWrapBtn').textContent = wrap ? 'No wrap' : 'Wrap lines';
      };
      $('previewCopyBtn').onclick = () => copyText(data.content);
    } catch (e) {
      body.innerHTML = `<div class="dim">${esc(e.message)}</div>`;
    }
  }
}

$('previewCloseBtn').onclick = () => { $('previewModal').classList.remove('show'); $('previewContent').innerHTML = ''; };
$('previewModal').onclick = e => { if (e.target === $('previewModal')) { $('previewModal').classList.remove('show'); $('previewContent').innerHTML = ''; } };
$('previewPrevBtn').onclick = () => { state.previewIdx = (state.previewIdx - 1 + state.previewList.length) % state.previewList.length; renderPreview(); };
$('previewNextBtn').onclick = () => { state.previewIdx = (state.previewIdx + 1) % state.previewList.length; renderPreview(); };

// Trash Bin
async function updateTrashCount() {
  try {
    const d = await api('/api/trash');
    const n = (d.items || []).length;
    $('trashCountBadge').textContent = n;
    $('trashCountBadge').classList.toggle('hidden', n === 0);
  } catch {}
}

async function openTrashModal() {
  $('trashModal').classList.add('show');
  const box = $('trashList');
  box.innerHTML = '<div class="empty">Loading…</div>';
  try {
    const d = await api('/api/trash');
    const items = d.items || [];
    $('emptyTrashBtn').disabled = !items.length;
    if (!items.length) { box.innerHTML = '<div class="empty"><strong>Trash is empty</strong>Files you delete land here first.</div>'; return; }
    box.innerHTML = items.map(it => `
      <div class="svc-row">
        <div class="svc-main">
          <div class="svc-name"><span>${esc(it.name)}</span><span class="tag">${it.is_dir ? 'Folder' : esc(formatBytes(it.size))}</span></div>
          <div class="svc-meta mono" title="${esc(it.original_path)}">${esc(it.original_path)}</div>
        </div>
        <div class="svc-acts">
          <button class="btn sm" data-trest="${esc(it.id)}">Restore</button>
          <button class="btn sm ghost danger" data-tdel="${esc(it.id)}">Delete</button>
        </div>
      </div>
    `).join('');
    box.querySelectorAll('[data-trest]').forEach(b => {
      b.onclick = async () => {
        try {
          await api('/api/trash/restore', { method: 'POST', headers: JSON_H, body: JSON.stringify({ id: b.dataset.trest }) });
          toast('Restored');
          openTrashModal();
          updateTrashCount();
          loadFiles(state.path);
        } catch (e) { toast(e.message, true); }
      };
    });
    box.querySelectorAll('[data-tdel]').forEach(b => {
      b.onclick = async () => {
        try {
          await api('/api/trash?id=' + encodeURIComponent(b.dataset.tdel), { method: 'DELETE' });
          openTrashModal();
          updateTrashCount();
        } catch (e) { toast(e.message, true); }
      };
    });
  } catch (e) { box.innerHTML = `<div class="empty small">${esc(e.message)}</div>`; }
}
$('trashBtn').onclick = openTrashModal;
$('closeTrashBtn').onclick = () => $('trashModal').classList.remove('show');
$('trashModal').onclick = e => { if (e.target === $('trashModal')) $('trashModal').classList.remove('show'); };
$('emptyTrashBtn').onclick = async () => {
  if (!confirm('Delete everything in Trash for good? This cannot be undone.')) return;
  try {
    await api('/api/trash', { method: 'DELETE' });
    toast('Trash emptied');
    openTrashModal();
    updateTrashCount();
  } catch (e) { toast(e.message, true); }
};

// Chunked Uploads & Drag-and-Drop
function renderTransfers() {
  const box = $('transfers');
  const jobs = [...state.jobs.values()].reverse();
  $('transferCount').textContent = jobs.length;
  $('filesLayout').classList.toggle('has-transfers', jobs.length > 0);
  $('transfersClearBtn').classList.toggle('hidden', !jobs.some(j => j.done || j.error));
  if (!jobs.length) { box.innerHTML = ''; return; }
  box.innerHTML = jobs.map(j => {
    const kind = j.error ? 'err' : j.done ? 'done' : '';
    return `<div class="job">
      <div class="job-top"><span class="job-name" title="${esc(j.name)}">${esc(j.name)}</span><span class="job-pct ${kind}">${j.error ? 'Failed' : j.done ? 'Done' : `${j.pct}%`}</span></div>
      <div class="bar ${kind}"><i style="width:${j.error ? 100 : j.pct}%"></i></div>
      <div class="job-sub"><span>${formatBytes(j.loaded)} of ${formatBytes(j.total)}</span><span title="${esc(j.status)}">${esc(j.status)}</span></div>
    </div>`;
  }).join('');
}

async function uploadSingleFile(file, destDir) {
  const id = ++state.jobSeq;
  const job = { id, name: file.name, total: file.size, loaded: 0, pct: 0, status: 'Starting…', done: false, error: false };
  state.jobs.set(id, job);
  renderTransfers();

  let uploadId = null;
  try {
    const init = await api('/api/uploads', {
      method: 'POST', headers: JSON_H,
      body: JSON.stringify({ path: destDir, filename: file.name, size: file.size }),
    });
    uploadId = init.upload_id;
    const chunkSize = init.chunk_size || (4 * 1024 * 1024);
    const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize));
    const started = performance.now();
    let nextIdx = 0;

    async function worker() {
      while (nextIdx < totalChunks) {
        const idx = nextIdx++;
        const slice = file.slice(idx * chunkSize, Math.min(file.size, (idx + 1) * chunkSize));
        const res = await fetch(`/api/uploads/${uploadId}/${idx}`, {
          method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: slice,
        });
        if (!res.ok) throw Error(`Chunk ${idx} failed (${res.status})`);
        job.loaded = Math.min(file.size, job.loaded + slice.size);
        job.pct = file.size ? Math.round((job.loaded / file.size) * 100) : 100;
        const elapsed = Math.max(0.1, (performance.now() - started) / 1000);
        job.status = `${formatBytes(job.loaded / elapsed)}/s`;
        renderTransfers();
      }
    }
    await Promise.all(Array.from({ length: Math.min(CHUNK_CONCURRENCY, totalChunks) }, worker));
    await api(`/api/uploads/${uploadId}/complete`, { method: 'POST' });
    job.pct = 100; job.done = true; job.status = 'Complete';
    renderTransfers();
  } catch (err) {
    job.error = true; job.status = err.message;
    renderTransfers();
    if (uploadId) fetch(`/api/uploads/${uploadId}`, { method: 'DELETE' }).catch(() => {});
  }
}

async function uploadBatch(items) {
  if (!items.length) return;
  const basePath = state.path;
  const folderCache = new Map([['', basePath]]);

  async function ensureDir(relDir) {
    if (folderCache.has(relDir)) return folderCache.get(relDir);
    const parts = relDir.split('/').filter(Boolean);
    let cur = basePath;
    let built = '';
    for (const part of parts) {
      built = built ? `${built}/${part}` : part;
      if (!folderCache.has(built)) {
        const r = await api('/api/folders', { method: 'POST', headers: JSON_H, body: JSON.stringify({ path: cur, name: part }) });
        folderCache.set(built, r.folder.path);
      }
      cur = folderCache.get(built);
    }
    return cur;
  }

  let idx = 0;
  async function runner() {
    while (idx < items.length) {
      const { file, relDir } = items[idx++];
      const dest = relDir ? await ensureDir(relDir) : basePath;
      await uploadSingleFile(file, dest);
    }
  }
  await Promise.all(Array.from({ length: Math.min(FILE_CONCURRENCY, items.length) }, runner));
  loadFiles(state.path);
}

$('transfersClearBtn').onclick = () => {
  for (const [id, j] of state.jobs) if (j.done || j.error) state.jobs.delete(id);
  renderTransfers();
};

$('uploadBtn').onclick = () => $('fileInput').click();
$('folderBtn').onclick = () => $('folderInput').click();
$('dropZone').onclick = () => $('fileInput').click();

$('fileInput').onchange = e => {
  const items = [...e.target.files].map(f => ({ file: f, relDir: '' }));
  e.target.value = '';
  uploadBatch(items);
};
$('folderInput').onchange = e => {
  const items = [...e.target.files].map(f => {
    const parts = (f.webkitRelativePath || f.name).split('/');
    parts.pop();
    return { file: f, relDir: parts.join('/') };
  });
  e.target.value = '';
  uploadBatch(items);
};

async function collectEntries(entry, prefix = '') {
  if (entry.isFile) {
    const file = await new Promise((res, rej) => entry.file(res, rej));
    return [{ file, relDir: prefix }];
  }
  if (entry.isDirectory) {
    const reader = entry.createReader();
    const children = [];
    while (true) {
      const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
      if (!batch.length) break;
      children.push(...batch);
    }
    const nextPrefix = prefix ? `${prefix}/${entry.name}` : entry.name;
    const out = [];
    for (const c of children) out.push(...(await collectEntries(c, nextPrefix)));
    return out;
  }
  return [];
}

const dz = $('dropZone');
const isFileDrag = e => [...(e.dataTransfer?.types || [])].includes('Files');
$('browserPane').addEventListener('dragenter', e => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  $('dropTarget').textContent = state.path;
  dz.classList.add('drag');
});
['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
dz.addEventListener('dragleave', e => { if (e.target === dz) dz.classList.remove('drag'); });
dz.addEventListener('drop', e => { e.preventDefault(); dz.classList.remove('drag'); });
window.addEventListener('dragend', () => dz.classList.remove('drag'));
dz.addEventListener('drop', async e => {
  const dtItems = [...(e.dataTransfer?.items || [])];
  const entries = dtItems.map(i => i.webkitGetAsEntry?.()).filter(Boolean);
  if (entries.length) {
    const collected = [];
    for (const ent of entries) collected.push(...(await collectEntries(ent)));
    uploadBatch(collected);
  } else {
    uploadBatch([...(e.dataTransfer?.files || [])].map(f => ({ file: f, relDir: '' })));
  }
});

// Global Escape handler for modals
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    if ($('previewModal').classList.contains('show')) { $('previewModal').classList.remove('show'); $('previewContent').innerHTML = ''; }
    if ($('trashModal').classList.contains('show')) $('trashModal').classList.remove('show');
    if ($('logsModal').classList.contains('show')) $('logsModal').classList.remove('show');
  } else if ($('previewModal').classList.contains('show')) {
    if (e.key === 'ArrowLeft') $('previewPrevBtn').click();
    if (e.key === 'ArrowRight') $('previewNextBtn').click();
  }
});

// ---------- Login / Logout / Init ----------

$('loginForm').addEventListener('submit', async e => {
  e.preventDefault();
  $('loginError').textContent = '';
  try {
    await api('/api/login', { method: 'POST', headers: JSON_H, body: JSON.stringify({ passcode: $('passcode').value }) });
    $('passcode').value = '';
    state.status = await api('/api/status');
    showApp();
  } catch (err) {
    $('loginError').textContent = err.message;
  }
});

$('logoutBtn').onclick = async () => {
  try { await api('/api/logout', { method: 'POST' }); } catch {}
  showLogin();
};

async function init() {
  renderTransfers();
  try {
    state.status = await api('/api/status');
    if (!state.status.configured) return showLogin('No passcode is set yet. On the machine, run: wormhole passcode');
    if (state.status.authenticated) showApp();
    else showLogin();
  } catch (e) {
    showLogin(e.message);
  }
}

init();
