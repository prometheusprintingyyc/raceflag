const POLL_MS = 2000;
let manualView = null;
let replayMode = false;
let _savedDelay = 0;
let _clockBase = null;
let _clockKey = '';    // the reading _clockBase was made from

function _parseRemainingToSeconds(timeStr) {
  if (!timeStr) return null;
  const parts = timeStr.split(':').map(Number);
  if (parts.some(isNaN) || parts.length < 2) return null;
  return parts.length === 3
    ? parts[0] * 3600 + parts[1] * 60 + parts[2]
    : parts[0] * 60 + parts[1];
}

function _formatSeconds(totalSec) {
  const s = Math.max(0, Math.floor(totalSec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
  return `${m}:${String(sec).padStart(2, '0')}`;
}

function _tickClock() {
  if (_contactLost) return;  // don't count on while showing old information
  if (!_clockBase || !_clockBase.extrapolating) return;
  const elapsed = (Date.now() - _clockBase.receivedAt) / 1000;
  const remaining = _clockBase.totalSeconds - elapsed;
  const el = document.getElementById('time-remaining');
  if (el) el.textContent = remaining > 0 ? _formatSeconds(remaining) : '0:00';
}

// The box's reading is aged by the box's own clock, then counted down on this device's.
// The two clocks are never compared, so it doesn't matter if they disagree.
function _setClock(s, serverTime) {
  const el = document.getElementById('time-remaining');
  const totalSeconds = s.time_remaining ? _parseRemainingToSeconds(s.time_remaining) : null;
  if (totalSeconds === null) {
    _clockBase = null;
    _clockKey = '';
    el.textContent = s.time_remaining || '—';
    return;
  }
  const key = `${s.time_remaining}|${s.time_remaining_at}|${!!s.extrapolating}`;
  // Once per reading: redoing it on every poll would make the count jitter with the network.
  if (key !== _clockKey) {
    _clockKey = key;
    const takenAt = s.time_remaining_at ? Date.parse(s.time_remaining_at) : NaN;
    let receivedAt = Date.now();
    if (!Number.isNaN(takenAt)) {
      receivedAt = serverTime ? receivedAt - Math.max(0, Date.parse(serverTime) - takenAt) : takenAt;
    }
    _clockBase = { totalSeconds, receivedAt, extrapolating: !!s.extrapolating };
  }
  if (_clockBase.extrapolating) _tickClock();
  else el.textContent = s.time_remaining;
}

// ── Lost contact ────────────────────────────────────────────────────────────
// Updates stopping would otherwise just look like a frozen page.
const LOST_AFTER_MS = 6000;   // three missed polls
let _lastHeard = Date.now();
let _shownSince = Date.now();  // a tab left in the background gets a moment on return
let _contactLost = false;

function _setContactLost(lost) {
  _contactLost = lost;
  document.getElementById('lost-contact').style.display = lost ? 'block' : 'none';
  document.body.classList.toggle('stale', lost);
}

function _heardFromBox() {
  _lastHeard = Date.now();
  if (_contactLost) _setContactLost(false);
}

// By elapsed time, not failed requests: a request can hang for minutes without failing.
function _checkContact() {
  if (document.hidden || Date.now() - Math.max(_lastHeard, _shownSince) < LOST_AFTER_MS) return;
  const seconds = Math.round((Date.now() - _lastHeard) / 1000);
  const minutes = Math.floor(seconds / 60);
  document.getElementById('lost-contact-age').textContent =
    minutes ? `${minutes} minute${minutes > 1 ? 's' : ''}` : `${seconds} seconds`;
  _setContactLost(true);
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  _shownSince = Date.now();
  fetchState();
});
// ── Lost contact end ────────────────────────────────────────────────────────

// ── Delay bar ───────────────────────────────────────────────────────────────
// One slider, two jobs, chosen by the page it is on: LED Delay on Live Race, Replay
// Offset on Replay, whether or not a replay is loaded.
let _barIsReplay = null;    // not set up yet
let _shownOffset = null;   // last offset taken from the box, so a poll doesn't undo a drag

function _syncDelayBar(isReplay, data) {
  const slider = document.getElementById('delay-slider');
  const value = document.getElementById('delay-value');
  if (isReplay !== _barIsReplay) {
    _barIsReplay = isReplay;
    _shownOffset = null;
    document.getElementById('delay-label').textContent = isReplay ? 'Replay Offset' : 'LED Delay';
    slider.min = isReplay ? -30 : 0;
    slider.max = isReplay ? 30 : 90;
    slider.step = isReplay ? 1 : 0.1;
    document.getElementById('btn-delay-sync').hidden = isReplay;
    if (isReplay) {
      document.getElementById('delay-sync-msg').hidden = true;
    } else {
      slider.value = _savedDelay;
      value.textContent = _savedDelay;
    }
  }
  const offset = data.replay_offset || 0;
  if (isReplay && offset !== _shownOffset) {
    _shownOffset = offset;
    slider.value = offset;
    value.textContent = offset;
  }
}
// ── Delay bar end ───────────────────────────────────────────────────────────

async function fetchState() {
  try {
    const resp = await fetch('/api/state');
    if (!resp.ok) return;
    const data = await resp.json();
    _heardFromBox();
    updateUI(data);
  } catch (e) {
    console.warn('state fetch failed', e);
  }
}

function updateUI(data) {
  const isActive = data.session && data.session.is_active;
  // A replay keeps running on the unit with no page open: a page opened mid-replay
  // goes straight to its controls instead of Live/Standings.
  if (manualView === null && data.replay_mode) manualView = 'replay';
  const targetView = manualView || (isActive ? 'live' : 'standings');
  // Both 'live' and 'replay' render view-live content
  document.getElementById('view-live').classList.toggle('active', targetView === 'live' || targetView === 'replay');
  document.getElementById('view-standings').classList.toggle('active', targetView === 'standings');
  document.getElementById('btn-live').classList.toggle('active', targetView === 'live');
  document.getElementById('btn-replay').classList.toggle('active', targetView === 'replay');
  document.getElementById('btn-standings').classList.toggle('active', targetView === 'standings');
  const _pill = document.getElementById('view-toggle-pill');
  if (_pill) {
    _pill.classList.remove('centre', 'right');
    if (targetView === 'replay') _pill.classList.add('centre');
    else if (targetView === 'standings') _pill.classList.add('right');
  }

  const isReplay = targetView === 'replay';
  document.getElementById('replay-bar').style.display = isReplay ? 'flex' : 'none';

  const rs = data.replay_status || 'idle';
  _syncReplayRows(isReplay, rs, data.replay_session_name || '');
  _syncReplayJump(isReplay, rs, data);
  const autoLabel = document.getElementById('auto-label');
  if (autoLabel) {
    const rn = data.replay_session_name || '';
    if (!isReplay) {
      autoLabel.textContent = 'Switches automatically · Manual override above';
    } else if (rs === 'idle' || rs === 'loading') {
      autoLabel.textContent = 'Select a session to begin';
    } else if (rs === 'ready') {
      const cue = _jumped ? 'as you play your recording'
        : data.replay_jump?.by === 'time' ? 'at the green light' : 'at lights out';
      autoLabel.textContent = `Press Play ${cue} · Use slider to fine-tune sync`;
    } else if (rs === 'playing') {
      autoLabel.textContent = `Replaying: ${rn}`;
    } else if (rs === 'paused') {
      autoLabel.textContent = `Paused · ${rn}`;
    }
  }

  document.getElementById('replay-idle-row').style.display =
    (isReplay && (rs === 'idle' || rs === 'loading')) ? 'flex' : 'none';
  document.getElementById('replay-ready-row').style.display =
    (isReplay && rs === 'ready') ? 'flex' : 'none';
  document.getElementById('replay-playback-row').style.display =
    (isReplay && (rs === 'playing' || rs === 'paused')) ? 'flex' : 'none';

  const pauseBtn = document.getElementById('btn-replay-pause');
  if (pauseBtn) pauseBtn.textContent = rs === 'paused' ? '▶ Resume' : '⏸ Pause';

  const replayPill = document.getElementById('session-replay-pill');
  if (replayPill) replayPill.style.display = data.replay_mode ? 'inline' : 'none';

  const newReplayMode = !!data.replay_mode;
  if (newReplayMode !== replayMode) {
    replayMode = newReplayMode;
  }
  _syncDelayBar(isReplay, data);

  const color = data.flag_color || '#444';
  const status = (data.track_status || 'unknown').replace(/_/g, ' ').toUpperCase();
  const banner = document.getElementById('flag-banner');
  banner.style.borderLeftColor = color;
  banner.style.background = hexToRgba(color, 0.1);
  document.getElementById('flag-dot').style.background = color;
  document.getElementById('flag-label').textContent = status;
  const rcMsgs = data.race_control_messages || [];
  document.getElementById('flag-sub').textContent = rcMsgs.length ? rcMsgs[0].message : '';

  const s = data.session || {};
  document.getElementById('circuit-flag').textContent = s.country_flag || '';
  document.getElementById('circuit-name').textContent = s.name || '—';
  document.getElementById('circuit-venue').textContent = s.circuit || '';
  document.getElementById('session-type').textContent = s.session_type || '—';
  const _remaining = s.total_laps && s.current_lap ? s.total_laps - s.current_lap : null;
  document.getElementById('session-lap').textContent =
    _remaining !== null ? `${_remaining}/${s.total_laps} laps remaining` :
    s.current_lap ? `Lap ${s.current_lap}` : '';
  _setClock(s, data.server_time);

  const w = data.weather || {};
  document.getElementById('air-temp').textContent = w.air_temp != null ? `${w.air_temp}°C` : '—';
  document.getElementById('track-temp').textContent = w.track_temp != null ? `${w.track_temp}°C` : '—';
  document.getElementById('humidity').textContent = w.humidity != null ? `${w.humidity}%` : '—';
  document.getElementById('wind').textContent = w.wind_speed != null ? `${w.wind_speed} km/h` : '—';
  document.getElementById('wind-dir').textContent = w.wind_direction || '';
  document.getElementById('rain').textContent = w.rain ? 'Yes' : 'No';
  document.getElementById('rain').style.color = w.rain ? '#4fc3f7' : '#aaa';

  _setDemoMode(!!data.demo_mode);
  _syncLedModeFromState(data);

  const feedEl = document.getElementById('feed-status');
  if (feedEl) {
    const status = data.feed_connected ? 'Connected' : 'Disconnected';
    const color = data.feed_connected ? '#00C853' : '#FF5252';
    const ipHtml = data.local_ip ? `<span style="color:#999"> / ${data.local_ip}</span>` : '';
    feedEl.innerHTML = `<span style="color:${color}">${status}</span>${ipHtml}`;
  }

  renderPositions(data.driver_positions || []);
  renderRCMessages(rcMsgs);

  renderNextRace(data.next_race || {});

  renderDriverStandings(data.driver_standings || []);
  renderConstructorStandings(data.constructor_standings || []);
}

function renderPositions(positions) {
  const tbody = document.getElementById('positions-body');
  tbody.innerHTML = positions.map(p => `
    <div class="table-row positions-cols">
      <span class="pos-num ${posClass(p.position)}">${p.position}</span>
      <div class="team-bar" style="background:${p.team_color}"></div>
      <div class="driver-name">${p.code}<span class="driver-sub">${p.full_name}</span></div>
      <span class="gap-val">${p.gap || '—'}</span>
      <span class="lap-val">${p.last_lap_time || '—'}</span>
      <div class="tyre-badge tyre-${p.tyre || '?'}">${p.tyre || '?'}</div>
      <span class="pit-val">${p.pit_count}</span>
    </div>`).join('');
}

function renderRCMessages(messages) {
  const container = document.getElementById('rc-messages');
  container.innerHTML = messages.slice(0, 10).map(m => `
    <div class="rc-row">
      <span class="rc-time">${m.time}</span>
      <span class="rc-dot" style="background:${m.flag_color || '#555'}"></span>
      <span class="rc-text">${m.message}</span>
    </div>`).join('');
}

function renderDriverStandings(standings) {
  const el = document.getElementById('driver-standings-body');
  el.innerHTML = standings.map(s => `
    <div class="table-row drivers-cols">
      <span class="pos-num ${posClass(s.position)}">${s.position}</span>
      <div class="team-bar" style="background:${s.team_color}"></div>
      <div><div class="driver-name">${s.full_name}</div><div class="driver-team">${s.team}</div></div>
      <span class="pts-val">${s.points}</span>
    </div>`).join('');
}

function renderConstructorStandings(standings) {
  const el = document.getElementById('constructor-standings-body');
  el.innerHTML = standings.map(s => `
    <div class="table-row constructors-cols">
      <span class="pos-num ${posClass(s.position)}">${s.position}</span>
      <div style="display:flex;align-items:center;gap:8px">
        <div class="team-bar" style="background:${s.team_color}"></div>
        <span class="driver-name">${s.name}</span>
      </div>
      <span class="pts-val">${s.points}</span>
    </div>`).join('');
}

// ── Next Race card ──
// All times are shown in the viewing device's own time zone and 12/24-hour style.
function _nrTime(d) { return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }); }
function _nrWeekday(d) { return d.toLocaleDateString(undefined, { weekday: 'long' }); }
function _nrDate(d) { return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }); }

function renderNextRace(nr, now = new Date()) {
  document.getElementById('nr-flag').textContent = nr.country_flag || '';
  document.getElementById('nr-name').textContent = nr.name || (nr.awaiting_season
    ? `Season complete – ${nr.awaiting_season} calendar coming soon` : '—');
  document.getElementById('nr-meta').textContent = nr.circuit ? `${nr.circuit} · Round ${nr.round_number}` : '';
  const race = nr.race_datetime_utc ? new Date(nr.race_datetime_utc) : null;
  document.getElementById('nr-date').textContent = race
    ? `${_nrWeekday(race)} ${_nrDate(race)} · ${_nrTime(race)}` : (nr.race_date || '');
  updateCountdown(nr.race_datetime_utc || nr.race_date, now);
  renderSessions(nr.sessions || [], now);
}

function renderSessions(sessions, now) {
  const days = new Map();  // local day heading → rows
  let nextMarked = false;
  for (const s of sessions) {
    // Without a time, keep the calendar's date: parsed as local midnight, not UTC.
    const start = new Date(s.time ? `${s.date}T${s.time}` : `${s.date}T00:00:00`);
    let cls = '';
    if (s.time && start <= now) cls = ' done';
    else if (s.time && !nextMarked) { cls = ' next'; nextMarked = true; }
    const tag = cls === ' next' ? '<span class="nr-next-tag">NEXT</span>' : '';
    const day = `${_nrWeekday(start)} · ${_nrDate(start)}`;
    if (!days.has(day)) days.set(day, []);
    days.get(day).push(`<div class="nr-session${cls}"><span>${s.name}${tag}</span>`
      + `<span>${s.time ? _nrTime(start) : 'Time TBC'}</span></div>`);
  }
  const html = [...days].map(([day, rows]) =>
    `<div class="nr-day"><div class="nr-day-title">${day}</div>${rows.join('')}</div>`).join('');
  document.getElementById('nr-sessions').innerHTML =
    html && `${html}<div class="nr-tz-note">Times shown in your local time</div>`;
}

function updateCountdown(raceDateStr, now = new Date()) {
  if (!raceDateStr) { document.getElementById('nr-countdown').textContent = ''; return; }
  try {
    const raceDate = new Date(raceDateStr);
    const diff = raceDate - now;
    if (diff <= 0) { document.getElementById('nr-countdown').textContent = 'Race day!'; return; }
    const d = Math.floor(diff / 86400000);
    const h = Math.floor((diff % 86400000) / 3600000);
    const m = Math.floor((diff % 3600000) / 60000);
    document.getElementById('nr-countdown').textContent = `${d}D ${h}H ${m}M`;
  } catch (e) {}
}

function posClass(pos) {
  if (pos === 1) return 'gold';
  if (pos === 2) return 'silver';
  if (pos === 3) return 'bronze';
  return '';
}

function hexToRgba(hex, alpha) {
  const h = hex.replace('#', '');
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

document.getElementById('delay-slider').addEventListener('input', function () {
  document.getElementById('delay-value').textContent = this.value;
});
document.getElementById('delay-slider').addEventListener('change', async function () {
  const val = parseFloat(this.value);
  if (_barIsReplay) {
    await fetch('/api/replay/offset', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ seconds: val }),
    });
  } else {
    _savedDelay = val;
    await fetch('/api/config/delay', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ seconds: val }),
    });
  }
});

let _syncMsgTimer = null;

function _showSyncMessage(text, isError) {
  const el = document.getElementById('delay-sync-msg');
  el.textContent = text;
  el.classList.toggle('error', !!isError);
  el.hidden = false;
  clearTimeout(_syncMsgTimer);
  _syncMsgTimer = setTimeout(() => { el.hidden = true; }, 6000);
}

document.getElementById('btn-delay-sync').addEventListener('click', async function () {
  this.disabled = true;
  try {
    const resp = await fetch('/api/delay/sync', { method: 'POST' });
    const data = await resp.json().catch(() => ({}));
    if (resp.ok) {
      _savedDelay = data.delay_seconds;
      const slider = document.getElementById('delay-slider');
      slider.value = _savedDelay;
      document.getElementById('delay-value').textContent = _savedDelay;
      _showSyncMessage(`Delay set to ${_savedDelay} s`, false);
    } else {
      _showSyncMessage(data.detail || "Couldn't sync. Try again.", true);
    }
  } catch (e) {
    _showSyncMessage("Couldn't reach RaceFlag. Check the connection.", true);
  } finally {
    this.disabled = false;
  }
});

let _pendingView = null;

function _switchToView(view) {
  manualView = view;
  fetchState();
}

function _requestViewSwitch(view) {
  if (replayMode) {
    _pendingView = view;
    document.getElementById('confirm-replay-overlay').classList.add('open');
  } else {
    _switchToView(view);
  }
}

document.getElementById('btn-live').addEventListener('click', () => _requestViewSwitch('live'));
document.getElementById('btn-replay').addEventListener('click', async () => {
  manualView = 'replay';
  // Ask the unit, not the last poll: a replay started from another page, or before
  // this page was opened, must be shown, not reset.
  let active = replayMode;
  try {
    const resp = await fetch('/api/state');
    if (resp.ok) {
      const data = await resp.json();
      updateUI(data);
      active = !!data.replay_mode;
    }
  } catch (e) { /* fall back to the last poll */ }
  if (!active) _loadReplaySessions();
});
document.getElementById('btn-standings').addEventListener('click', () => _requestViewSwitch('standings'));

document.getElementById('btn-confirm-cancel').addEventListener('click', () => {
  document.getElementById('confirm-replay-overlay').classList.remove('open');
  _pendingView = null;
});

document.getElementById('btn-confirm-stop').addEventListener('click', async () => {
  document.getElementById('confirm-replay-overlay').classList.remove('open');
  const target = _pendingView || 'live';
  _pendingView = null;
  await fetch('/api/replay/stop', { method: 'POST' });
  _switchToView(target);
});

document.getElementById('btn-settings').addEventListener('click', () => {
  document.getElementById('settings-overlay').classList.add('open');
  loadSettings();
  _loadF1Account();
});
document.getElementById('btn-close-settings').addEventListener('click', () => {
  document.getElementById('settings-overlay').classList.remove('open');
});
document.getElementById('settings-overlay').addEventListener('click', function (e) {
  if (e.target === this) this.classList.remove('open');
});

function _applyVersionInfo(update) {
  const nav = document.getElementById('nav-version');
  if (nav) {
    nav.textContent = update.current ? `v${update.current}` : 'v—';
    if (update.update_available) {
      nav.textContent += ' · Update available';
      nav.style.color = '#FFD700';
    } else {
      nav.style.color = '';
    }
  }
  const cur = document.getElementById('update-current');
  if (cur) cur.textContent = update.current || '—';
}

async function loadNavVersion() {
  try {
    const resp = await fetch('/api/update/check');
    if (!resp.ok) return;
    _applyVersionInfo(await resp.json());
  } catch (e) {}
}

async function loadSettings() {
  try {
    const [updateResp, configResp] = await Promise.all([
      fetch('/api/update/check'),
      fetch('/api/config'),
    ]);
    const update = await updateResp.json();
    _applyVersionInfo(update);
    const btn = document.getElementById('btn-update');
    if (update.update_available) {
      btn.textContent = `Update to ${update.latest}`;
      btn.disabled = false;
    } else {
      btn.textContent = 'Up to date';
      btn.disabled = true;
    }
    const cfg = await configResp.json();
    _applyLedConfig(cfg);
    if (!_barIsReplay) {  // on the Replay page the slider is the Replay Offset
      const slider = document.getElementById('delay-slider');
      slider.value = cfg.delay_seconds ?? 0;
      document.getElementById('delay-value').textContent = slider.value;
    }
  } catch (e) {}
}

document.getElementById('btn-update').addEventListener('click', async () => {
  const btn = document.getElementById('btn-update');
  btn.textContent = 'Updating…';
  btn.disabled = true;
  _showMsg('update-msg', '', false);
  let result = null;
  let applyFailed = false;
  try {
    const resp = await fetch('/api/update/apply', { method: 'POST' });
    result = await resp.json().catch(() => null);
    if (!resp.ok || (result && result.success === false)) applyFailed = true;
  } catch (e) { /* the unit may restart before answering; keep polling below */ }
  if (applyFailed) {
    _showMsg('update-msg', (result && result.detail) || "The update didn't install. Nothing was changed.", true);
    loadSettings();  // puts the button back ("Update to vX" or "Up to date")
    return;
  }

  // The unit reboots after an update. On an unprotected unit the old process keeps answering
  // while pip and the SD card setup run, so first wait to SEE the box go away, then come back.
  _showMsg('update-msg', "Update installed. RaceFlag is restarting — this can take a few minutes. Don't unplug it.", false);
  const versionEl = document.getElementById('update-current');
  const deadline = Date.now() + 15 * 60 * 1000;
  let sawDown = false;
  while (Date.now() < deadline) {
    await new Promise(r => setTimeout(r, 5000));
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 4000);
    try {
      const resp = await fetch('/api/update/check', { signal: ctrl.signal });
      if (!resp.ok) { sawDown = true; continue; }
      const data = await resp.json();
      if (sawDown && !data.update_available) {
        versionEl.textContent = data.current || '—';
        btn.textContent = 'Up to date';
        btn.disabled = true;
        _showMsg('update-msg', `Updated to v${data.current}.`, false);
        return;
      }
    } catch (e) { sawDown = true; /* restarting */ } finally { clearTimeout(timer); }
  }
  _showMsg('update-msg', "RaceFlag hasn't come back yet. Wait a minute, then reload this page.", false);
});

document.querySelectorAll('[data-effect]').forEach(btn => {
  btn.addEventListener('click', async () => {
    await fetch('/api/test-effect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ flag_state: btn.dataset.effect }),
    });
  });
});

document.getElementById('btn-test-idle').addEventListener('click', async () => {
  await fetch('/api/test-idle', { method: 'POST' });
});

document.getElementById('btn-test-race-start').addEventListener('click', async () => {
  await fetch('/api/test-race-start', { method: 'POST' });
});

// ── Demo mode ──────────────────────────────────────────────────────────────
let _ledPollInterval = null;
let _ledPixels = [];
let _ledInitCount = 0;

function _initLedStrip(count, segmentBreaks) {
  const track = document.getElementById('led-track');
  if (!track || _ledInitCount === count) return;
  track.innerHTML = '';
  _ledPixels = [];
  _ledInitCount = count;
  const breaks = new Set(segmentBreaks || []);
  for (let i = 0; i < count; i++) {
    const el = document.createElement('div');
    el.className = 'led-pixel';
    track.appendChild(el);
    _ledPixels.push(el);
    if (breaks.has(i)) {
      const div = document.createElement('div');
      div.className = 'led-segment-divider';
      track.appendChild(div);
    }
  }
}

async function _pollLedState() {
  try {
    const resp = await fetch('/api/led-state');
    if (!resp.ok) return;
    const data = await resp.json();
    if (!data.available || !data.pixels.length) return;
    _initLedStrip(data.pixels.length, data.segment_breaks);
    for (let i = 0; i < _ledPixels.length; i++) {
      const [r, g, b] = data.pixels[i];
      _ledPixels[i].style.background = `rgb(${r},${g},${b})`;
      _ledPixels[i].style.boxShadow = (r + g + b > 30)
        ? `0 0 4px rgba(${r},${g},${b},0.5)` : 'none';
    }
  } catch (e) {}
}

function _setDemoMode(enabled) {
  const panel = document.getElementById('led-strip-panel');
  const input = document.getElementById('demo-mode-input');
  if (enabled) {
    panel.classList.add('visible');
    if (!_ledPollInterval) _ledPollInterval = setInterval(_pollLedState, 100);
    if (input) input.checked = true;
  } else {
    panel.classList.remove('visible');
    if (_ledPollInterval) { clearInterval(_ledPollInterval); _ledPollInterval = null; }
    if (input) input.checked = false;
  }
}

document.getElementById('demo-mode-input').addEventListener('change', async (e) => {
  await fetch('/api/config/demo-mode', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled: e.target.checked }),
  });
  await fetchState();
});

// ── LED mode, lamp & schedule (feature 014) ────────────────────────────────
const LAMP_PRESETS = [
  { name: 'Red', hex: '#FF0000' },
  { name: 'Yellow', hex: '#FFD700' },
  { name: 'Green', hex: '#00FF00' },
  { name: 'White', hex: '#FFFFFF' },
];
const PREVIEW_THROTTLE_MS = 150;
const PREVIEW_KEEPALIVE_MS = 20000;  // the Pi drops a preview after 60 s without updates

let _ledMode = 'on';
let _sessionLive = false;
let _ledCfg = {
  schedule_on: '08:00', schedule_off: '23:00',
  lamp_color: '#FFFFFF', lamp_brightness: 100, lamp_use_schedule: false,
};
let _lampDraft = null;  // { color, brightness } while the Lamp popup is open
let _previewTimer = null;
let _previewKeepalive = null;
let _previewLastSent = 0;

function _hhmmToMin(v) {
  const [h, m] = String(v).split(':').map(Number);
  return h * 60 + m;
}

function _fmtTime(v) {
  const m = _hhmmToMin(v);
  return new Date(2000, 0, 1, Math.floor(m / 60), m % 60)
    .toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function _lampName(hex) {
  const up = String(hex).toUpperCase();
  const p = LAMP_PRESETS.find(x => x.hex === up);
  return p ? p.name : up;
}

function _renderLedMode() {
  document.querySelectorAll('#led-mode-pill .mode-seg').forEach(btn => {
    const sel = btn.dataset.mode === _ledMode;
    btn.classList.toggle('selected', sel);
    btn.setAttribute('aria-pressed', sel ? 'true' : 'false');
  });
  const hints = {
    on: 'Chase animation, always on',
    auto: `On ${_fmtTime(_ledCfg.schedule_on)}, off ${_fmtTime(_ledCfg.schedule_off)}`,
    lamp: `${_lampName(_ledCfg.lamp_color)} · ${_ledCfg.lamp_brightness}%` +
      (_ledCfg.lamp_use_schedule
        ? ` · ${_fmtTime(_ledCfg.schedule_on)}–${_fmtTime(_ledCfg.schedule_off)}` : ''),
    off: 'Dark, even during live sessions',
  };
  document.getElementById('led-mode-hint').textContent = hints[_ledMode] || '';
  const gear = document.getElementById('btn-mode-gear');
  gear.hidden = !(_ledMode === 'auto' || _ledMode === 'lamp');
  gear.setAttribute('aria-label', _ledMode === 'auto' ? 'Edit schedule' : 'Edit lamp colour');
}

function _applyLedConfig(cfg) {
  for (const key of ['schedule_on', 'schedule_off', 'lamp_color', 'lamp_brightness', 'lamp_use_schedule']) {
    if (cfg[key] !== undefined) _ledCfg[key] = cfg[key];
  }
  _renderLedMode();
}

function _syncLedModeFromState(data) {
  if (data.led_mode && data.led_mode !== _ledMode) {
    _ledMode = data.led_mode;
    _renderLedMode();
  }
  _sessionLive = !!((data.session && data.session.is_active) || data.replay_mode);
  document.getElementById('lamp-live-notice').hidden = !_sessionLive;
}

function _openModePopup(mode) {
  if (mode === 'lamp') _openLamp();
  else if (mode === 'auto') _openSchedule();
}

document.querySelectorAll('#led-mode-pill .mode-seg').forEach(btn => {
  btn.addEventListener('click', async () => {
    const mode = btn.dataset.mode;
    _ledMode = mode;
    _renderLedMode();
    try {
      await fetch('/api/led/mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
    } catch (e) {}
    _openModePopup(mode);
  });
});

document.getElementById('btn-mode-gear').addEventListener('click', () => _openModePopup(_ledMode));

// ── Lamp popup ─────────────────────────────────────────────────────────────
function _renderLampDraft() {
  const d = _lampDraft;
  if (!d) return;
  document.getElementById('lamp-colour-name').textContent = _lampName(d.color);
  document.querySelectorAll('#lamp-swatches .swatch[data-hex]').forEach(sw => {
    sw.setAttribute('aria-pressed', sw.dataset.hex === d.color ? 'true' : 'false');
  });
  const isPreset = LAMP_PRESETS.some(p => p.hex === d.color);
  document.getElementById('lamp-custom').classList.toggle('selected', !isPreset);
  document.getElementById('lamp-custom-dot').style.background = d.color;
  document.getElementById('lamp-custom-input').value = d.color.toLowerCase();
  document.getElementById('lamp-bright').value = d.brightness;
  document.getElementById('lamp-bright-value').textContent = `${d.brightness}%`;
}

function _sendPreview(immediate) {
  // Trailing throttle: at most one request per PREVIEW_THROTTLE_MS, always the latest draft.
  if (!_lampDraft) return;
  const wait = immediate ? 0 : Math.max(0, PREVIEW_THROTTLE_MS - (Date.now() - _previewLastSent));
  clearTimeout(_previewTimer);
  _previewTimer = setTimeout(() => {
    if (!_lampDraft) return;
    _previewLastSent = Date.now();
    fetch('/api/led/lamp/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ color: _lampDraft.color, brightness: _lampDraft.brightness }),
    }).catch(() => {});
  }, wait);
}

function _updateLampDraft(changes) {
  Object.assign(_lampDraft, changes);
  _renderLampDraft();
  _sendPreview(false);
}

function _renderLampSchedule() {
  const use = document.getElementById('lamp-use-sched').checked;
  const on = document.getElementById('lamp-sched-on').value;
  const off = document.getElementById('lamp-sched-off').value;
  const valid = HHMM_RE.test(on) && HHMM_RE.test(off);
  document.getElementById('lamp-sched-times').hidden = !use;
  document.getElementById('lamp-sched-error').hidden = !(use && valid && on === off);
  document.getElementById('btn-lamp-save').disabled = use && (!valid || on === off);
}

function _openLamp() {
  _lampDraft = {
    color: String(_ledCfg.lamp_color).toUpperCase(),
    brightness: Number(_ledCfg.lamp_brightness),
  };
  _renderLampDraft();
  document.getElementById('lamp-use-sched').checked = !!_ledCfg.lamp_use_schedule;
  document.getElementById('lamp-sched-on').value = _ledCfg.schedule_on;
  document.getElementById('lamp-sched-off').value = _ledCfg.schedule_off;
  _renderLampSchedule();
  document.getElementById('lamp-live-notice').hidden = !_sessionLive;
  document.getElementById('lamp-overlay').classList.add('open');
  _sendPreview(true);
  clearInterval(_previewKeepalive);
  _previewKeepalive = setInterval(() => _sendPreview(true), PREVIEW_KEEPALIVE_MS);
}

function _closeLamp() {
  _lampDraft = null;
  clearTimeout(_previewTimer);
  clearInterval(_previewKeepalive);
  document.getElementById('lamp-overlay').classList.remove('open');
}

function _cancelLamp() {
  _closeLamp();
  fetch('/api/led/lamp/preview', { method: 'DELETE' }).catch(() => {});
}

document.querySelectorAll('#lamp-swatches .swatch[data-hex]').forEach(sw => {
  sw.addEventListener('click', () => _updateLampDraft({ color: sw.dataset.hex }));
});
document.getElementById('lamp-custom-input').addEventListener('input', e => {
  _updateLampDraft({ color: e.target.value.toUpperCase() });
});
document.getElementById('lamp-bright').addEventListener('input', e => {
  _updateLampDraft({ brightness: Number(e.target.value) });
});
for (const id of ['lamp-use-sched', 'lamp-sched-on', 'lamp-sched-off']) {
  document.getElementById(id).addEventListener('input', _renderLampSchedule);
}
document.getElementById('btn-lamp-cancel').addEventListener('click', _cancelLamp);
document.getElementById('lamp-overlay').addEventListener('click', function (e) {
  if (e.target === this) _cancelLamp();
});
document.getElementById('btn-lamp-save').addEventListener('click', async () => {
  const draft = _lampDraft;
  if (!draft) return;
  const useSchedule = document.getElementById('lamp-use-sched').checked;
  const on = document.getElementById('lamp-sched-on').value;
  const off = document.getElementById('lamp-sched-off').value;
  _closeLamp();
  try {
    // The schedule is shared with Auto mode; save it first so the lamp never runs on stale times.
    if (useSchedule && (on !== _ledCfg.schedule_on || off !== _ledCfg.schedule_off)) {
      const sresp = await fetch('/api/config/schedule', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ on, off }),
      });
      if (sresp.ok) _applyLedConfig(await sresp.json());
    }
    const resp = await fetch('/api/config/lamp', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ color: draft.color, brightness: draft.brightness, use_schedule: useSchedule }),
    });
    if (resp.ok) _applyLedConfig(await resp.json());
  } catch (e) {}
});

// ── Schedule popup ─────────────────────────────────────────────────────────
const HHMM_RE = /^\d{2}:\d{2}$/;

function _renderScheduleDraft() {
  const on = document.getElementById('sched-on').value;
  const off = document.getElementById('sched-off').value;
  const valid = HHMM_RE.test(on) && HHMM_RE.test(off);
  const same = valid && on === off;
  const err = document.getElementById('sched-error');
  err.textContent = "On and off times can't be the same.";
  err.hidden = !same;
  const span = document.getElementById('sched-span');
  span.hidden = !valid || same;
  if (valid && !same) {
    const mins = (_hhmmToMin(off) - _hhmmToMin(on) + 1440) % 1440;
    const h = Math.floor(mins / 60), m = mins % 60;
    span.textContent = `Lit for ${h} h${m ? ` ${m} min` : ''} a day` +
      (_hhmmToMin(off) < _hhmmToMin(on) ? ', crossing midnight' : '') + '.';
  }
  document.getElementById('btn-sched-save').disabled = !valid || same;
}

function _browserTimezone() {
  // Some browsers hide the zone name (privacy settings) or report UTC while the clock
  // isn't on UTC. Fall back to the current whole-hour offset as a fixed Etc/GMT zone.
  let tz = '';
  try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (e) {}
  const off = new Date().getTimezoneOffset();  // minutes behind UTC, e.g. 360 for UTC-6
  if (tz && !(tz === 'UTC' && off !== 0)) return tz;
  if (off === 0) return 'UTC';
  if (off % 60 === 0) return `Etc/GMT${off > 0 ? '+' : '-'}${Math.abs(off / 60)}`;
  return '';  // half-hour offsets have no Etc/GMT zone: the box keeps its saved timezone
}

function _tzLabel(tz) {
  // Etc/GMT signs are inverted: Etc/GMT+6 is UTC-6.
  const m = /^Etc\/GMT([+-])(\d+)$/.exec(tz);
  if (m) return `UTC${m[1] === '+' ? '−' : '+'}${m[2]}`;
  return tz.replace(/_/g, ' ');
}

async function _showBoxTime() {
  const el = document.getElementById('sched-boxtime');
  el.hidden = true;
  try {
    const resp = await fetch('/api/time');
    if (!resp.ok) return;
    const t = await resp.json();
    el.textContent = `Current time: ${_fmtTime(t.local_time)} (${_tzLabel(t.timezone)})`;
    el.hidden = false;
  } catch (e) {}
}

function _openSchedule() {
  document.getElementById('sched-on').value = _ledCfg.schedule_on;
  document.getElementById('sched-off').value = _ledCfg.schedule_off;
  _renderScheduleDraft();
  _showBoxTime();
  document.getElementById('schedule-overlay').classList.add('open');
}

function _closeSchedule() {
  document.getElementById('schedule-overlay').classList.remove('open');
}

document.getElementById('sched-on').addEventListener('input', _renderScheduleDraft);
document.getElementById('sched-off').addEventListener('input', _renderScheduleDraft);
document.getElementById('btn-sched-cancel').addEventListener('click', _closeSchedule);
document.getElementById('schedule-overlay').addEventListener('click', function (e) {
  if (e.target === this) _closeSchedule();
});
document.getElementById('btn-sched-save').addEventListener('click', async () => {
  const on = document.getElementById('sched-on').value;
  const off = document.getElementById('sched-off').value;
  try {
    const resp = await fetch('/api/config/schedule', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ on, off }),
    });
    if (!resp.ok) throw new Error(`schedule save failed: ${resp.status}`);
    _applyLedConfig(await resp.json());
    _closeSchedule();
  } catch (e) {
    const err = document.getElementById('sched-error');
    err.textContent = "Couldn't save the schedule. Try again.";
    err.hidden = false;
  }
});

// ── Shutdown ────────────────────────────────────────────────────────────────
document.getElementById('btn-shutdown').addEventListener('click', () => {
  document.getElementById('confirm-shutdown-overlay').classList.add('open');
});

document.getElementById('btn-shutdown-cancel').addEventListener('click', () => {
  document.getElementById('confirm-shutdown-overlay').classList.remove('open');
});

document.getElementById('btn-shutdown-confirm').addEventListener('click', async () => {
  document.getElementById('confirm-shutdown-overlay').classList.remove('open');
  const btn = document.getElementById('btn-shutdown');
  btn.textContent = 'Shutting down…';
  btn.disabled = true;
  try { await fetch('/api/shutdown', { method: 'POST' }); } catch (e) {}
});

document.getElementById('btn-send-logs').addEventListener('click', async () => {
  const btn = document.getElementById('btn-send-logs');
  btn.textContent = 'Sending…';
  btn.disabled = true;
  try {
    const resp = await fetch('/api/logs');
    if (!resp.ok) throw new Error('fetch failed');
    const data = await resp.json();
    const subject = encodeURIComponent(`RaceFlag Diagnostic Logs — ${data.timestamp}`);
    const MAX_CHARS = 2000;
    const raw = data.lines.length > MAX_CHARS
      ? `[logs truncated — showing last ${MAX_CHARS} chars]\n` + data.lines.slice(-MAX_CHARS)
      : data.lines;
    const body = encodeURIComponent(raw);
    window.location.href = `mailto:prometheusprinting.yyc@gmail.com?subject=${subject}&body=${body}`;
  } catch (e) {}
  btn.textContent = 'Send Logs';
  btn.disabled = false;
});

// ── F1 account (feature 017) ───────────────────────────────────────────────
const F1_BOOKMARK_CODE = "javascript:(()=>{const c=document.cookie.split('; ').find(x=>x.startsWith('login-session='));if(!c){alert('Sign in on F1 TV first, then tap Send to RaceFlag again.');return;}location.href='http://raceflag.local:8080/#f1login='+encodeURIComponent(c.slice(14));})()";
const F1_STATUS_TEXT = { signed_out: 'Not signed in', signed_in: 'Signed in', sign_in_again: 'Sign in again' };

function _renderF1Account(acct) {
  const status = F1_STATUS_TEXT[acct.status] ? acct.status : 'signed_out';
  document.getElementById('f1-account-status').dataset.status = status;
  document.getElementById('f1-account-status-text').textContent = F1_STATUS_TEXT[status];
  document.getElementById('btn-f1-setup').hidden = status === 'signed_in';
  document.getElementById('btn-f1-signout').hidden = status !== 'signed_in';
}

function _showMsg(id, text, isError) {
  const el = document.getElementById(id);
  el.textContent = text;
  el.classList.toggle('error', !!isError);
  el.hidden = !text;
}

async function _loadF1Account() {
  try {
    const resp = await fetch('/api/f1/account');
    if (resp.ok) _renderF1Account(await resp.json());
  } catch (e) {}
}

async function _saveF1Login(value, msgId) {
  try {
    const resp = await fetch('/api/f1/account', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ login: value }),
    });
    const data = await resp.json().catch(() => ({}));
    if (resp.ok) {
      _renderF1Account(data);
      _showMsg(msgId, 'Signed in. Replays will use this login.', false);
      // The race list was waiting for a login: fetch it now.
      if (_replayNeedsLogin()) _loadReplaySessions();
      return true;
    }
    _showMsg(msgId, data.detail || "Couldn't save that login.", true);
  } catch (e) {
    _showMsg(msgId, "Couldn't reach RaceFlag. Check the connection.", true);
  }
  return false;
}

function _openF1Setup() {
  document.getElementById('f1-bookmark-code').value = F1_BOOKMARK_CODE;
  document.getElementById('f1-bookmark-link').setAttribute('href', F1_BOOKMARK_CODE);
  _showMsg('f1-setup-msg', '', false);
  document.getElementById('f1-setup-overlay').classList.add('open');
}

function _closeF1Setup() {
  document.getElementById('f1-setup-overlay').classList.remove('open');
}

document.getElementById('btn-f1-setup').addEventListener('click', _openF1Setup);
document.getElementById('btn-f1-setup-close').addEventListener('click', _closeF1Setup);
document.getElementById('f1-setup-overlay').addEventListener('click', function (e) {
  if (e.target === this) _closeF1Setup();
});
document.getElementById('f1-bookmark-link').addEventListener('click', e => {
  e.preventDefault();  // the link is for dragging to the bookmarks bar, not for clicking here
  _showMsg('f1-setup-msg', 'Drag this link to your bookmarks bar.', false);
});

document.getElementById('btn-f1-copy').addEventListener('click', () => {
  // Plain http has no navigator.clipboard, so use the selection + execCommand route.
  const box = document.getElementById('f1-bookmark-code');
  box.focus();
  box.select();
  box.setSelectionRange(0, box.value.length);
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) {}
  _showMsg('f1-setup-msg', ok ? 'Copied. Now create the bookmark.' : 'Press and hold the code, then copy it.', !ok);
});

document.getElementById('btn-f1-login-save').addEventListener('click', async function () {
  const input = document.getElementById('f1-login-input');
  if (!input.value.trim()) return;
  this.disabled = true;
  if (await _saveF1Login(input.value, 'f1-setup-msg')) input.value = '';
  this.disabled = false;
});

document.getElementById('btn-f1-signout').addEventListener('click', async () => {
  try {
    const resp = await fetch('/api/f1/account', { method: 'DELETE' });
    if (resp.ok) {
      _renderF1Account(await resp.json());
      _showMsg('f1-account-msg', 'Signed out.', false);
    }
  } catch (e) {}
});

const REPLAY_LOGIN_NEEDED = 'F1 login needed';

// F1 refused the archive: say so in the session menu (Settings → F1 Account fixes it).
function _showReplayLoginNeeded() {
  _showReplayMessage(REPLAY_LOGIN_NEEDED);
}

// Nothing to choose: empty the Grand Prix menu, say why, and keep Load off.
function _showReplayMessage(message) {
  document.getElementById('replay-gp').innerHTML = '<option value="">—</option>';
  document.getElementById('replay-gp').disabled = true;
  document.getElementById('replay-dropdown').innerHTML = `<option value="">${message}</option>`;
  document.getElementById('btn-replay-load').disabled = true;
}

function _replayNeedsLogin() {
  const dropdown = document.getElementById('replay-dropdown');
  return dropdown.options.length === 1 && dropdown.options[0].textContent === REPLAY_LOGIN_NEEDED;
}

// ── Replay ──────────────────────────────────────────────────────────────────
let _replayLoadInFlight = false;  // this page pressed Load and is showing its progress
let _lastReplayStatus = null;

// Keeps the replay rows right for a load or replay this page didn't start (opened
// mid-replay, or started from another phone): race name on the ready row, the Load
// button following a load in progress, and the race list back when it ends.
function _syncReplayRows(isReplay, rs, name) {
  const prev = _lastReplayStatus;
  _lastReplayStatus = rs;
  if (_replayLoadInFlight) return;
  const chip = document.getElementById('replay-race-chip');
  if (chip && name && rs !== 'idle') chip.textContent = name;
  const btn = document.getElementById('btn-replay-load');
  if (!btn) return;
  if (rs === 'loading') {
    btn.disabled = true;
    if (!btn.textContent.startsWith('Loading')) btn.textContent = 'Loading…';
    fetch('/api/replay/progress')
      .then(r => r.json())
      .then(p => {
        if (!_replayLoadInFlight && p.status === 'loading') btn.textContent = `Loading ${p.percent}%`;
      })
      .catch(() => {});
  } else if (prev === 'loading') {
    btn.textContent = 'Load';
    btn.disabled = !document.getElementById('replay-dropdown').value;
  }
  // Opened mid-replay, the race list was never fetched: fetch it once the replay ends.
  if (rs === 'idle' && isReplay && !_replayListRequested) _loadReplaySessions();
}

let _replayListRequested = false;
let _replaySessions = [];     // the chosen season's finished sessions, newest first
let _replayListSerial = 0;    // only the latest request may fill the menus

// Fetches the season chosen in the menu. With fallback, an empty season moves on
// to the one before, so the picker opens on something that can be replayed.
async function _loadReplaySessions(fallback = true) {
  _replayListRequested = true;
  const serial = ++_replayListSerial;
  const season = document.getElementById('replay-season');
  _showReplayMessage('Loading sessions…');
  const loadBtn = document.getElementById('btn-replay-load');
  loadBtn.textContent = 'Load';
  // Never stops a replay: only called when none is loaded (or one was just stopped).
  await fetchState();
  try {
    const resp = await fetch(`/api/replay/sessions?year=${season.value}`);
    if (serial !== _replayListSerial) return;
    if (resp.status === 401) {
      _showReplayLoginNeeded();
      return;
    }
    if (!resp.ok) throw new Error('fetch failed');
    const sessions = await resp.json();
    if (serial !== _replayListSerial) return;
    if (!sessions.length) {
      const older = [...season.options].map(o => o.value).find(v => Number(v) < Number(season.value));
      if (fallback && older) {
        season.value = older;
        await _loadReplaySessions();
        return;
      }
      _showReplayMessage('No sessions yet');
      return;
    }
    _showReplaySessions(sessions);
  } catch (e) {
    if (serial === _replayListSerial) _showReplayMessage('Failed to load');
  }
}

function _showReplaySessions(sessions) {
  _replaySessions = sessions;
  const meetings = new Map(sessions.map(s => [s.meeting, s.round]));
  const gp = document.getElementById('replay-gp');
  gp.innerHTML = [...meetings].map(([name, round]) =>
    `<option value="${name}">${round ? `R${round} · ` : ''}${name}</option>`).join('');
  gp.disabled = false;
  _showMeetingSessions(gp.value);
}

function _showMeetingSessions(meeting) {
  const dropdown = document.getElementById('replay-dropdown');
  dropdown.innerHTML = _replaySessions.filter(s => s.meeting === meeting).map(s => {
    // Calendar date at the track: parsed as local midnight so it never shifts a day.
    const day = new Date(`${s.date}T00:00:00`)
      .toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
    return `<option value="${s.path}" data-name="${s.name}">${s.session} · ${day}</option>`;
  }).join('');
  document.getElementById('btn-replay-load').disabled = !dropdown.value;
}

document.getElementById('replay-season').addEventListener('change', () => _loadReplaySessions(false));
document.getElementById('replay-gp').addEventListener('change', function () {
  _showMeetingSessions(this.value);
});
document.getElementById('replay-dropdown').addEventListener('change', function () {
  document.getElementById('btn-replay-load').disabled = !this.value;
});

// ── Replay jump ─────────────────────────────────────────────────────────────
// Type what the recording shows (lap, or session time left), press Go, then start both.
let _jumpInfo = null;    // how this session is jumped through, from the unit
let _jumpKey = '';
let _jumpPart = null;    // qualifying part, 1-3
let _jumpStatus = '';
let _jumped = false;     // a jump is waiting for Play or Resume

// "4:30", "430", "1:00:00" → seconds; null if it isn't a time.
function _parseTimeLeft(text) {
  const pieces = String(text).trim().split(':');
  if (pieces.length > 3 || !pieces.every(p => /^\d+$/.test(p))) return null;
  if (pieces.length === 1 && pieces[0].length > 2) {
    pieces.splice(0, 1, pieces[0].slice(0, -2), pieces[0].slice(-2));
  }
  const nums = pieces.map(Number);
  if (nums.slice(1).some(n => n > 59) || (nums.length === 1 && nums[0] > 59)) return null;
  return nums.reduce((total, n) => total * 60 + n, 0);
}

function _jumpNote(text, kind = '') {
  const note = document.getElementById('replay-jump-note');
  note.textContent = text;
  note.className = `replay-jump-note ${kind}`;
}

function _jumpHint() {
  _jumpNote(_jumpInfo?.by === 'lap'
    ? 'Pause your recording where the lap counter changes.'
    : 'Type the time left that your recording shows.');
}

function _renderJumpParts() {
  document.getElementById('replay-jump-parts').innerHTML = (_jumpInfo?.parts || []).map((label, i) =>
    `<button type="button" class="btn-jump-part" data-part="${i + 1}" aria-pressed="${_jumpPart === i + 1}">${label}</button>`).join('');
}

function _syncReplayJump(isReplay, rs, data) {
  const info = (rs === 'idle' || rs === 'loading') ? null : data.replay_jump || null;
  const key = info ? `${data.replay_session_name}|${info.by}|${info.parts.join()}` : '';
  const justPaused = rs === 'paused' && (_jumpStatus !== 'paused' || key !== _jumpKey);
  _jumpStatus = rs;
  if (key !== _jumpKey) {
    _jumpKey = key;
    _jumpInfo = info;
    _jumpPart = null;
    _jumped = false;
    document.getElementById('replay-jump-input').value = '';
    document.getElementById('replay-jump-label').textContent = info?.by === 'time' ? 'Time left' : 'Lap';
    _renderJumpParts();
    _jumpHint();
  }
  if (rs === 'playing' && _jumped) {
    _jumped = false;
    _jumpHint();
  }
  if (info && justPaused) _fillJumpFromPause(info, data.session || {});
  document.getElementById('replay-jump').style.display =
    (isReplay && info && (rs === 'ready' || rs === 'paused')) ? 'block' : 'none';
}

// Start the box from where the replay was paused, not from the last jump.
function _fillJumpFromPause(info, session) {
  const input = document.getElementById('replay-jump-input');
  if (info.by === 'lap') {
    input.value = session.current_lap ? String(session.current_lap) : '';
  } else {
    const left = _parseTimeLeft(session.time_remaining || '');
    input.value = left === null ? '' : `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
    if (info.part) _jumpPart = info.part;
    _renderJumpParts();
  }
  _jumpHint();
}

async function _replayJump() {
  if (!_jumpInfo) return;
  const typed = document.getElementById('replay-jump-input').value.trim();
  const parts = _jumpInfo.parts;
  const byLap = _jumpInfo.by === 'lap';
  let body, where;
  if (byLap) {
    if (!/^\d+$/.test(typed) || Number(typed) < 1) return _jumpNote('Enter a lap number.', 'bad');
    body = { lap: Number(typed) };
    where = `lap ${body.lap}`;
  } else {
    if (parts.length && !_jumpPart) return _jumpNote(`Choose ${parts[0]}, ${parts[1]} or ${parts[2]}.`, 'bad');
    const left = _parseTimeLeft(typed);
    if (left === null) return _jumpNote('Enter the time left, like 4:30.', 'bad');
    body = { time_left: left };
    if (parts.length) body.part = _jumpPart;
    const clock = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
    where = `${parts.length ? `${parts[_jumpPart - 1]}, ` : ''}${clock} left`;
  }
  const go = document.getElementById('btn-replay-jump');
  go.disabled = true;
  try {
    const resp = await fetch('/api/replay/jump', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const detail = (await resp.json().catch(() => ({}))).detail;
      const again = resp.status === 404 ? ` Check the ${byLap ? 'lap number' : 'time'} and try again.` : '';
      _jumpNote(typeof detail === 'string' ? detail + again : 'Jump failed. Try again.', 'bad');
      return;
    }
    _jumped = true;
    _jumpNote(`At ${where}. Press ${_jumpStatus === 'paused' ? 'Resume' : 'Play'} as you play your recording.`, 'ok');
    await fetchState();
  } catch (e) {
    _jumpNote('Jump failed. Try again.', 'bad');
  } finally {
    go.disabled = false;
  }
}

document.getElementById('replay-jump-parts').addEventListener('click', e => {
  if (!e.target.dataset.part) return;
  _jumpPart = Number(e.target.dataset.part);
  _renderJumpParts();
});
// A phone's number pad has no colon, so it is filled in while typing: 430 → 4:30.
document.getElementById('replay-jump-input').addEventListener('input', function () {
  const digits = this.value.replace(/\D/g, '').slice(0, 4);
  this.value = (_jumpInfo?.by === 'time' && digits.length > 2)
    ? `${digits.slice(0, -2)}:${digits.slice(-2)}` : digits;
});
document.getElementById('replay-jump-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') _replayJump();
});
document.getElementById('btn-replay-jump').addEventListener('click', _replayJump);
// ── Replay jump end ─────────────────────────────────────────────────────────

document.getElementById('btn-replay-load').addEventListener('click', async () => {
  const dropdown = document.getElementById('replay-dropdown');
  const path = dropdown.value;
  const name = dropdown.options[dropdown.selectedIndex]?.dataset?.name || '';
  if (!path) return;
  const btn = document.getElementById('btn-replay-load');
  btn.textContent = 'Loading 0%';
  btn.disabled = true;
  _replayLoadInFlight = true;
  // The load request answers when the download is done; meanwhile show its progress.
  let loading = true;
  const progressPoll = setInterval(async () => {
    try {
      const p = await (await fetch('/api/replay/progress')).json();
      if (loading && p.status === 'loading') btn.textContent = `Loading ${p.percent}%`;
    } catch (e) { /* keep the last value */ }
  }, 500);
  try {
    const resp = await fetch('/api/replay/load', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_path: path, session_name: name }),
    }).finally(() => { loading = false; clearInterval(progressPoll); _replayLoadInFlight = false; });
    if (resp.status === 401) {
      _showReplayLoginNeeded();
      btn.textContent = 'Load';
      return;
    }
    if (!resp.ok) throw new Error(`load failed: ${resp.status}`);
    document.getElementById('replay-race-chip').textContent = name;
    // Transition immediately without waiting for the poll cycle
    document.getElementById('replay-idle-row').style.display = 'none';
    document.getElementById('replay-ready-row').style.display = 'flex';
    fetchState();
  } catch (e) {
    btn.textContent = 'Load';
    btn.disabled = false;
  }
});

document.getElementById('btn-replay-play').addEventListener('click', async () => {
  await fetch('/api/replay/play', { method: 'POST' });
  await fetchState();
});

document.getElementById('btn-replay-pause').addEventListener('click', async () => {
  const isPaused = document.getElementById('btn-replay-pause').textContent.includes('Resume');
  await fetch(isPaused ? '/api/replay/resume' : '/api/replay/pause', { method: 'POST' });
  await fetchState();
});

document.getElementById('btn-replay-stop').addEventListener('click', async () => {
  await fetch('/api/replay/stop', { method: 'POST' });
  await fetchState();
  _loadReplaySessions();
});

fetchState();
loadNavVersion();
// Keep the box's clock and timezone in step with this device (feature 014).
// Failures are ignored: the Pi falls back to NTP and UTC.
fetch('/api/time/sync', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ timezone: _browserTimezone(), epoch_ms: Date.now() }),
}).catch(() => {});
(async () => {
  try {
    const resp = await fetch('/api/config');
    if (!resp.ok) return;
    const cfg = await resp.json();
    _applyLedConfig(cfg);
    _savedDelay = cfg.delay_seconds ?? 0;
    const slider = document.getElementById('delay-slider');
    slider.value = _savedDelay;
    document.getElementById('delay-value').textContent = slider.value;
  } catch (e) {}
})();
_renderLedMode();
setInterval(fetchState, POLL_MS);
setInterval(_checkContact, 1000);
setInterval(_tickClock, 200);  // often, so each second changes on time

// "Send to RaceFlag" bookmark lands here as #f1login=<login-session cookie>.
(function _receiveF1Login() {
  const m = /^#f1login=(.*)$/.exec(location.hash);
  if (!m) return;
  history.replaceState(null, '', location.pathname + location.search);  // drop the login from the address bar
  let value;
  try { value = decodeURIComponent(m[1]); } catch (e) { return; }
  document.getElementById('settings-overlay').classList.add('open');
  loadSettings();
  _saveF1Login(value, 'f1-account-msg').then(saved => { if (!saved) _loadF1Account(); });
})();
