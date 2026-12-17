// Known devices, alerts and exports.
// Loaded before app.js, which calls these functions and provides esc(), the
// map and the tabs; nothing here uses app.js until the page has loaded.

async function _api(path, method, body) {
  const r = await fetch(path, {
    method: method || 'GET',
    headers: body ? {'Content-Type': 'application/json'} : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return r.json();
}

// Settings that belong to this browser. Private windows may refuse storage.
function _getPref(name, fallback) {
  try { return localStorage.getItem('sdrtak.' + name) ?? fallback; } catch (e) { return fallback; }
}
function _setPref(name, value) {
  try { localStorage.setItem('sdrtak.' + name, value); } catch (e) {}
}

// --- Known devices ---
function _hideKnown() {
  return document.getElementById('hide-known').checked;
}

function _isHidden(row) {
  return !!row.known && _hideKnown();
}

// Star, name and NEW badge shown next to whatever identifies a row
function _marks(r) {
  if (!r.entity) return '';
  const name = r.known || r.label || r.name || r.callsign || r.node_name || '';
  const star = '<button class="star' + (r.known ? ' on' : '') + '" data-key="' + esc(r.entity)
    + '" data-name="' + esc(name) + '" title="'
    + esc(T(r.known ? 'Rename or remove from your known list' : 'Add to your known list'))
    + '">' + (r.known ? '★' : '☆') + '</button>';
  return star + (r.known ? '<span class="known-name">' + esc(r.known) + '</span>'
    : r.is_new ? '<span class="badge-new" title="' + esc(T('First heard less than 10 minutes ago'))
      + '">' + esc(T('NEW')) + '</span>' : '');
}

// First line of a map popup
function _popupName(r, title) {
  return '<b>' + esc(title) + '</b>' + _marks(r) + '<br>';
}

async function _editKnown(key, name, isKnown) {
  const answer = prompt(T(isKnown
    ? 'Name of this device (leave it empty to remove it from the list):'
    : 'Name for this device:'), name);
  if (answer === null) return;
  try {
    if (isKnown && !answer.trim()) {
      await _api('/api/known?key=' + encodeURIComponent(key), 'DELETE');
    } else {
      await _api('/api/known', 'POST', {key, name: answer.trim() || name});
    }
  } catch (e) {
    alert(T('Could not save:') + ' ' + e.message);
  }
  _refreshTab();
}

// Capture phase: device rows expand on click, and the star must not do that
document.addEventListener('click', e => {
  const star = e.target.closest && e.target.closest('.star');
  if (!star) return;
  e.stopPropagation();
  e.preventDefault();
  _editKnown(star.dataset.key, star.dataset.name, star.classList.contains('on'));
}, true);

function _refreshTab() {
  const btn = document.querySelector('.tab-btn.active');
  const tab = btn && btn.dataset.tab;
  if (tab === 'signals') loadCategory(_sigSubtab);
  if (tab === 'devices') loadDevices();
  if (tab === 'map') loadMap();
  if (tab === 'known') loadKnownTab();
  if (tab === 'alerts') loadAlertsTab();
}

const _KINDS = {
  aircraft: 'Aircraft', vessel: 'Vessel', drone: 'Drone', keyfob: 'Keyfob',
  tpms: 'Car tyre', ap: 'WiFi network', wifi: 'WiFi device', ble: 'Bluetooth device',
  mesh: 'Meshtastic node', ism: 'Sensor',
};

async function loadKnownTab() {
  const body = document.getElementById('known-body');
  let known;
  try {
    known = (await _api('/api/known')).known;
  } catch (e) { return; }
  const keys = Object.keys(known).sort((a, b) => known[a].name.localeCompare(known[b].name));
  body.innerHTML = keys.map(key => {
    const [kind, ...id] = key.split(':');
    return '<tr><td>' + _marks({entity: key, known: known[key].name}) + '</td>'
      + '<td>' + esc(T(_KINDS[kind] || kind)) + '</td>'
      + '<td class="mono">' + esc(id.join(':')) + '</td>'
      + '<td>' + esc(fmtTs(known[key].added)) + '</td></tr>';
  }).join('') || '<tr><td colspan="4" class="empty">'
    + T('Nothing yet. Press ☆ next to any device, aircraft, vessel or drone.') + '</td></tr>';
}

// --- Alerts ---
const _RULES = [
  ['drone_new', 'Unknown drone',
   'A drone that is not on your known list appears.'],
  ['drone_near', 'Unknown drone inside a zone',
   'It enters one of the zones below.'],
  ['drone_link', 'Possible drone control or video link',
   'Often wrong: other devices on the same band look alike.'],
  ['returning', 'A device is back',
   'A phone, car or keyfob already seen comes back after being away for those minutes.'],
  ['interference', 'Interference and WiFi attacks',
   'Possible jamming, WiFi disconnection attacks and fake networks.'],
  ['emergency', 'Aircraft in emergency',
   'It transmits 7500, 7600, 7700 or an emergency code.'],
];

let _alerts = [];             // newest first
let _alertLast = null;        // highest id received; null until the first answer
let _alertSettings = null;
let _alertHome = null;

async function _pollAlerts() {
  try {
    const first = _alertLast === null;
    const data = await _api('/api/alerts?lang=' + LANG + '&limit=100&since=' + (_alertLast || 0));
    if (!data.alerts.length) {
      if (first) _alertLast = 0;
      return;
    }
    _alertLast = data.alerts[0].id;
    _alerts = data.alerts.concat(_alerts).slice(0, 500);
    if (_seenId() > _alertLast) _setPref('seen', 0);    // another database
    if (!first) {
      data.alerts.slice(0, 4).reverse().forEach(_toast);
      _beep();
    }
    _renderAlerts();
  } catch (e) {
  } finally {
    setTimeout(_pollAlerts, 3000);
  }
}

function _seenId() {
  return parseInt(_getPref('seen', '0'), 10) || 0;
}

function _renderAlerts() {
  const showing = document.getElementById('tab-alerts').classList.contains('active')
    && !document.hidden;
  if (showing && _alerts.length) _setPref('seen', _alerts[0].id);
  const unseen = _alerts.filter(a => a.id > _seenId()).length;
  const badge = document.getElementById('alerts-badge');
  badge.textContent = unseen > 99 ? '99+' : unseen;
  badge.hidden = !unseen;
  document.getElementById('alerts-body').innerHTML = _alerts.map(a => {
    const place = a.latitude != null
      ? '<button class="js-alert-map" data-lat="' + a.latitude + '" data-lon="' + a.longitude + '">'
        + T('See on the map') + '</button>' : '-';
    return '<tr><td>' + new Date(a.ts_epoch * 1000).toLocaleString(LANG) + '</td>'
      + '<td>' + esc(a.text) + '</td><td>' + place + '</td>'
      + '<td>' + (a.tak_sent ? '✓' : '-') + '</td></tr>';
  }).join('') || '<tr><td colspan="4" class="empty">' + T('no alerts yet') + '</td></tr>';
}

function _toast(a) {
  const el = document.createElement('div');
  el.className = 'toast';
  el.textContent = '⚠ ' + a.text;
  el.onclick = () => { el.remove(); goToTab('alerts'); };
  const box = document.getElementById('toasts');
  box.appendChild(el);
  while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => el.remove(), 12000);
}

// Browsers keep sound off until the page has been touched once
let _audioCtx = null;
document.addEventListener('pointerdown', () => {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!_audioCtx && Ctx) _audioCtx = new Ctx();
  if (_audioCtx && _audioCtx.state === 'suspended') _audioCtx.resume();
});

function _beep() {
  if (!_audioCtx || !document.getElementById('alerts-sound').checked) return;
  [0, 0.22].forEach(delay => {
    const start = _audioCtx.currentTime + delay;
    const osc = _audioCtx.createOscillator(), gain = _audioCtx.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.2, start);
    gain.gain.exponentialRampToValueAtTime(0.001, start + 0.18);
    osc.connect(gain).connect(_audioCtx.destination);
    osc.start(start);
    osc.stop(start + 0.2);
  });
}

async function _loadAlertSettings() {
  try {
    const d = await _api('/api/alerts/rules');
    _alertSettings = d.settings;
    _alertHome = d.home;
    document.getElementById('alerts-tak-status').textContent =
      T(d.tak_connected ? 'TAK connected' : 'TAK not connected');
  } catch (e) {}
}

async function loadAlertsTab() {
  _renderAlerts();
  await _loadAlertSettings();
  if (_alertSettings) _renderAlertSettings();
}

function _renderAlertSettings() {
  const s = _alertSettings;
  document.getElementById('alerts-rules').innerHTML = _RULES.map(([id, title, text]) =>
    '<tr><td><label class="rule"><input type="checkbox" data-rule="' + id + '"'
    + (s.rules[id].on ? ' checked' : '') + '><span><b>' + T(title) + '</b><br><small>'
    + T(text) + '</small></span></label></td>'
    + '<td><input type="number" min="1" max="1440" data-gap="' + id + '" value="'
    + s.rules[id].gap_min + '"></td></tr>').join('');
  const num = v => (v == null ? '' : v);
  document.getElementById('alerts-zones').innerHTML = s.zones.map((z, i) =>
    '<tr data-zone="' + i + '"><td><input data-f="name" maxlength="40" value="' + esc(z.name)
    + '" placeholder="' + T('your position') + '"></td>'
    + '<td><input data-f="lat" inputmode="text" value="' + num(z.lat)
    + '" placeholder="' + T('sensor') + '"></td>'
    + '<td><input data-f="lon" inputmode="text" value="' + num(z.lon)
    + '" placeholder="' + T('sensor') + '"></td>'
    + '<td><input data-f="radius_m" type="number" min="10" max="100000" value="' + z.radius_m + '"></td>'
    + '<td><button class="js-zone-del">' + T('Remove') + '</button></td></tr>').join('')
    || '<tr><td colspan="5" class="empty">' + T('no zones') + '</td></tr>';
  document.getElementById('alerts-tak').checked = s.tak;
  document.getElementById('alerts-tak-lang').value = s.lang;
  const usesSensor = s.zones.some(z => z.lat == null);
  document.getElementById('alerts-no-home').hidden = !usesSensor || !!_alertHome;
}

async function _saveAlertSettings() {
  try {
    _alertSettings = (await _api('/api/alerts/rules', 'POST', _alertSettings)).settings;
  } catch (e) {
    alert(T('Could not save:') + ' ' + e.message);
    await _loadAlertSettings();
  }
  _renderAlertSettings();
}

function _onAlertSettingChange(e) {
  const el = e.target, s = _alertSettings;
  if (!s) return;
  if (el.dataset.rule) s.rules[el.dataset.rule].on = el.checked;
  else if (el.dataset.gap) s.rules[el.dataset.gap].gap_min = el.value;
  else if (el.id === 'alerts-tak') s.tak = el.checked;
  else if (el.id === 'alerts-tak-lang') s.lang = el.value;
  else if (el.dataset.f) {
    const zone = s.zones[el.closest('tr').dataset.zone];
    const value = el.value.trim();
    if (el.dataset.f !== 'lat' && el.dataset.f !== 'lon') {
      zone[el.dataset.f] = value;
    } else {
      zone[el.dataset.f] = value === '' ? null : value.replace(',', '.');
      // Half a position can't be saved: wait for the other box
      if ((zone.lat == null) !== (zone.lon == null)) return;
    }
  } else return;
  _saveAlertSettings();
}

function _addZone() {
  if (!_alertSettings) return;
  // Where the map is looking, if it has been opened
  const c = _map && _map.getZoom() > 4 ? _map.getCenter() : null;
  _alertSettings.zones.push({
    name: T('Zone') + ' ' + (_alertSettings.zones.length + 1),
    lat: c ? +c.lat.toFixed(5) : null, lon: c ? +c.lng.toFixed(5) : null, radius_m: 1000,
  });
  _saveAlertSettings();
}

async function _clearAlerts() {
  if (!confirm(T('Delete every alert from the history?'))) return;
  await _api('/api/alerts', 'DELETE');
  _alerts = [];
  _renderAlerts();
}

function _drawZones() {
  if (!_alertSettings) return;
  _alertSettings.zones.forEach(z => {
    const lat = z.lat != null ? z.lat : _alertHome && _alertHome.lat;
    const lon = z.lat != null ? z.lon : _alertHome && _alertHome.lon;
    if (lat == null) return;
    L.circle([lat, lon], {
      radius: z.radius_m, color: _MAP_COLORS.zones, weight: 1.5,
      dashArray: '8 6', fillOpacity: 0.04, interactive: false,
    }).addTo(_mapLayers.zones);
  });
}

async function _showOnMap(lat, lon) {
  goToTab('map');
  _map.invalidateSize();
  _map._hasFit = true;    // keep loadMap() from moving somewhere else
  _map.setView([lat, lon], Math.max(_map.getZoom(), 14));
}

// --- Exports ---
async function _export(format) {
  const status = document.getElementById('export-status');
  const params = new URLSearchParams({format, lang: LANG});
  const cat = document.getElementById('export-cat').value;
  if (cat) params.set('cat', cat);
  if (_selectedSession) params.set('session', _selectedSession);
  const hours = _globalAgeWindowHours();
  if (hours != null) params.set('window', hours);
  if (_hideKnown()) params.set('known', '0');
  status.textContent = T('Preparing the file…');
  try {
    const r = await fetch('/api/export?' + params);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const name = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await r.blob());
    link.download = name ? name[1] : 'sdrtak.' + format;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    status.textContent = T('Done:') + ' ' + link.download;
  } catch (e) {
    status.textContent = T('Could not export:') + ' ' + e.message;
  }
}

// --- Narrow screens: tables become cards, labelled with their headers ---
function _labelCells(table) {
  const heads = Array.from(table.tHead.rows[0].cells).map(th => th.textContent.trim());
  for (const row of table.tBodies[0].rows) {
    if (row.cells.length !== heads.length) continue;
    Array.from(row.cells).forEach((td, i) => { td.dataset.label = heads[i]; });
  }
}

// --- Start ---
document.addEventListener('DOMContentLoaded', () => {
  const hide = document.getElementById('hide-known');
  hide.checked = _getPref('hideKnown', '') === '1';
  hide.addEventListener('change', () => {
    _setPref('hideKnown', hide.checked ? '1' : '');
    _categoryOffset[_sigSubtab] = 0;
    _refreshTab();
  });

  const sound = document.getElementById('alerts-sound');
  sound.checked = _getPref('sound', '1') === '1';
  sound.addEventListener('change', () => {
    _setPref('sound', sound.checked ? '1' : '0');
    _beep();
  });

  const tab = document.getElementById('tab-alerts');
  tab.addEventListener('change', _onAlertSettingChange);
  tab.addEventListener('click', e => {
    const where = e.target.closest('.js-alert-map');
    if (where) _showOnMap(+where.dataset.lat, +where.dataset.lon);
    if (e.target.closest('.js-zone-del')) {
      _alertSettings.zones.splice(e.target.closest('tr').dataset.zone, 1);
      _saveAlertSettings();
    }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) _renderAlerts(); });

  const menu = document.getElementById('export-menu');
  document.addEventListener('click', e => { if (!menu.contains(e.target)) menu.open = false; });

  document.querySelectorAll('table').forEach(table => {
    table.classList.add('cards');
    new MutationObserver(() => _labelCells(table)).observe(table.tBodies[0], {childList: true});
    _labelCells(table);
  });

  _api('/api/config').then(cfg => {
    document.getElementById('demo-badge').hidden = !cfg.demo;
  }).catch(() => {});
  _loadAlertSettings();
  _pollAlerts();
});
