/**
 * AI Exam & Office Guardian — Professional Dashboard Controller
 */

// ---------------------------------------------------------------------------
// Global Application State & Initial Session Resolution
// ---------------------------------------------------------------------------
function getInitialSession() {
  const urlParam = new URLSearchParams(window.location.search).get('session');
  if (urlParam && urlParam.trim()) {
    return urlParam.trim().toUpperCase();
  }
  const saved = localStorage.getItem('guardian_current_session');
  if (saved && saved.trim()) {
    return saved.trim().toUpperCase();
  }
  return 'DEMO_SESSION';
}

const App = {
  currentSession: getInitialSession(),
  activeTab: 'overview',
  pollIntervalMs: 800,
  pollTimer: null,
  isPolling: false,
  serverOnline: false,
  audioMuted: true,
  lastEventIdSeen: 0,
  stats: {},
  liveState: {},
  violations: [],
  evidenceItems: [],
  sessions: []
};

// ---------------------------------------------------------------------------
// DOM Utility Helpers
// ---------------------------------------------------------------------------
const $ = (id) => document.getElementById(id);
const $$ = (sel) => document.querySelectorAll(sel);

function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function formatTime(isoString) {
  if (!isoString) return '—';
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return isoString;
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch (e) {
    return isoString;
  }
}

function formatDate(isoString) {
  if (!isoString) return '—';
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return isoString;
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch (e) {
    return isoString;
  }
}

// ---------------------------------------------------------------------------
// Toast Notification Engine
// ---------------------------------------------------------------------------
function showToast(message, type = 'info', title = 'System Alert') {
  const container = $('toastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = `toast ${type === 'danger' ? 'alert' : type}`;
  toast.innerHTML = `
    <div style="font-weight: 700; margin-bottom: 2px;">${escapeHtml(title)}</div>
    <div style="color: var(--text-muted); font-size: 12px;">${escapeHtml(message)}</div>
  `;

  container.appendChild(toast);

  if (!App.audioMuted && type === 'danger') {
    playAlertTone();
  }

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(100%)';
    setTimeout(() => toast.remove(), 300);
  }, 4500);
}

function playAlertTone() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(587.33, ctx.currentTime); // D5
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.4);
  } catch (e) { }
}

// ---------------------------------------------------------------------------
// Navigation & Tab Management
// ---------------------------------------------------------------------------
function initNavigation() {
  $$('.nav-item').forEach(item => {
    item.addEventListener('click', (e) => {
      e.preventDefault();
      const tabTarget = item.dataset.tab;
      if (!tabTarget) return;

      // Update sidebar active classes
      $$('.nav-item').forEach(el => el.classList.remove('active'));
      item.classList.add('active');

      // Update Views
      $$('.tab-pane').forEach(pane => pane.classList.remove('active'));
      const activePane = $(`pane-${tabTarget}`);
      if (activePane) activePane.classList.add('active');

      App.activeTab = tabTarget;
      $('pageTitle').textContent = item.querySelector('.nav-label').textContent;

      // Close mobile sidebar if open
      $('sidebar').classList.remove('open');

      // Refresh data for the newly opened tab immediately
      refreshActiveView();
    });
  });

  // Mobile drawer toggle
  const menuToggle = $('menuToggle');
  if (menuToggle) {
    menuToggle.addEventListener('click', () => {
      $('sidebar').classList.toggle('open');
    });
  }
}

// ---------------------------------------------------------------------------
// Session Switcher & Selector (Bug 1 & 4 Fix)
// ---------------------------------------------------------------------------
async function loadSessionsList() {
  const container = $('sessionsListContainer');
  try {
    const res = await apiFetch('/api/sessions');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const sessions = await res.json();
    App.sessions = Array.isArray(sessions) ? sessions : [];

    // 1. Populate topbar select dropdown & analytics session filter
    const select = $('sessionSelect');
    const anSelect = $('analyticsSessionFilter');
    [select, anSelect].forEach(sel => {
      if (!sel) return;
      const currentVal = sel === select ? App.currentSession : (sel.value || App.currentSession);
      sel.innerHTML = '<option value="ALL">All Sessions (Global)</option>';
      let foundCurrent = false;

      App.sessions.forEach(s => {
        const opt = document.createElement('option');
        opt.value = s.session_id;
        const typeTag = s.session_type === 'OFFICE' ? 'OFFICE' : 'EXAM';
        opt.textContent = `${s.session_id} [${typeTag}] (${s.violation_count} events${s.is_active ? ' • LIVE' : ''})`;
        if (s.session_id === currentVal) {
          opt.selected = true;
          foundCurrent = true;
        }
        sel.appendChild(opt);
      });

      if (!foundCurrent && currentVal !== 'ALL') {
        const opt = document.createElement('option');
        opt.value = currentVal;
        opt.textContent = `${currentVal} (Selected)`;
        opt.selected = true;
        sel.appendChild(opt);
      }
    });

    // Update active session type badge
    const curSess = App.sessions.find(s => s.session_id === App.currentSession);
    if ($('liveSessionTypeBadge')) {
      const stype = curSess ? curSess.session_type : 'EXAM';
      $('liveSessionTypeBadge').textContent = `${stype} SESSION`;
      $('liveSessionTypeBadge').className = stype === 'OFFICE' ? 'status-pill alert' : 'status-pill online';
    }

    // 2. Render cards on Sessions tab
    renderSessionsView(App.sessions);

  } catch (e) {
    console.warn('Could not load sessions:', e);
    if (container) {
      container.innerHTML = `
        <div style="grid-column: 1 / -1; padding: 24px; text-align: center; color: var(--danger); background: var(--danger-bg); border-radius: var(--radius-sm); border: 1px solid var(--border-subtle);">
          Failed to load session history. <button class="btn btn-secondary btn-sm" onclick="loadSessionsList()" style="margin-left: 10px;">Retry</button>
        </div>
      `;
    }
  }
}

function renderSessionsView(sessions) {
  const container = $('sessionsListContainer');
  if (!container) return;

  if (!sessions || sessions.length === 0) {
    container.innerHTML = `
      <div style="grid-column: 1 / -1; text-align: center; padding: 40px; color: var(--text-dim);">
        <p style="font-size: 15px; margin-bottom: 8px;">No monitoring sessions found in database.</p>
        <span style="font-size: 12px;">Launch <code>python face_monitor.py --session DEMO_SESSION</code> to initiate monitoring.</span>
      </div>
    `;
    return;
  }

  container.innerHTML = sessions.map(s => {
    const isCurrent = (s.session_id === App.currentSession);
    const borderStyle = isCurrent ? 'border: 2px solid var(--accent-cyan); box-shadow: 0 0 16px rgba(0, 242, 254, 0.16);' : 'border: 1px solid var(--border-subtle);';
    const stype = s.session_type || 'EXAM';
    const statusLabel = s.status || (s.is_active ? 'ACTIVE' : 'COMPLETED');
    const statusPillClass = statusLabel === 'ACTIVE' ? 'online' : (statusLabel === 'PAUSED' ? 'alert' : '');

    return `
      <div style="position: relative; ${borderStyle} padding: 18px; border-radius: var(--radius-sm); background: var(--bg-surface); display: flex; flex-direction: column; justify-content: space-between;">
        <div>
          <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 10px;">
            <div>
              <div style="font-size: 15px; font-weight: 800; color: #fff; letter-spacing: 0.4px;">${escapeHtml(s.session_name || s.session_id)}</div>
              <div style="font-size: 11px; color: var(--text-dim); margin-top: 2px;">
                ID: <strong style="color:var(--accent-cyan);">${escapeHtml(s.session_id)}</strong> &bull;
                <span style="color:${stype === 'OFFICE' ? 'var(--warning)' : 'var(--accent-cyan)'}; font-weight:700;">${escapeHtml(stype)}</span> &bull;
                ${s.duration_minutes || 60}m
              </div>
            </div>
            <span class="status-pill ${statusPillClass}" style="font-size: 10px; padding: 3px 8px;">${escapeHtml(statusLabel)}</span>
          </div>

          <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 12px 0; padding: 10px; background: var(--bg-card); border-radius: var(--radius-sm); border: 1px solid var(--border-subtle);">
            <div>
              <div style="font-size: 10px; color: var(--text-dim); text-transform: uppercase;">Events</div>
              <div style="font-size: 16px; font-weight: 700; color: var(--accent-cyan); margin-top: 2px;">${s.violation_count}</div>
            </div>
            <div>
              <div style="font-size: 10px; color: var(--text-dim); text-transform: uppercase;">${escapeHtml(s.subject_label || 'Subjects')}</div>
              <div style="font-size: 16px; font-weight: 700; color: var(--text-main); margin-top: 2px;">${s.candidate_count ?? 0}</div>
            </div>
            <div>
              <div style="font-size: 10px; color: var(--text-dim); text-transform: uppercase;">Live</div>
              <div style="font-size: 16px; font-weight: 700; color: var(--success); margin-top: 2px;">${s.people_count > 0 ? s.people_count : '—'}</div>
            </div>
            <div style="grid-column: 1 / -1; border-top: 1px solid var(--border-subtle); padding-top: 6px; font-size: 11px; color: var(--text-dim);">
              Start: <strong style="color:var(--text-muted);">${formatDate(s.started_at || s.first_activity)}</strong>
              ${s.ended_at ? `<br>End: <strong style="color:var(--text-muted);">${formatDate(s.ended_at)}</strong>` : ''}
            </div>
          </div>
        </div>

        <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px;">
          ${isCurrent ? `
            <button class="btn btn-secondary btn-sm" style="flex: 1; pointer-events: none; opacity: 0.8;" disabled>✓ Active View</button>
          ` : `
            <button class="btn btn-primary btn-sm" style="flex: 1;" onclick="handleSessionChange('${escapeHtml(s.session_id)}'); showToast('Switched to ${escapeHtml(s.session_id)}', 'info');">Switch &amp; View</button>
          `}
          <button class="btn btn-secondary btn-sm" onclick="openSessionDetails('${escapeHtml(s.session_id)}')">Details</button>
          ${statusLabel === 'ACTIVE' ? `
            <button class="btn btn-secondary btn-sm" onclick="sessionLifecycleAction('${escapeHtml(s.session_id)}', 'pause')">Pause</button>
            <button class="btn btn-danger btn-sm" onclick="sessionLifecycleAction('${escapeHtml(s.session_id)}', 'complete')">Stop</button>
          ` : (statusLabel === 'PAUSED' ? `
            <button class="btn btn-success btn-sm" onclick="sessionLifecycleAction('${escapeHtml(s.session_id)}', 'resume')">Resume</button>
            <button class="btn btn-danger btn-sm" onclick="sessionLifecycleAction('${escapeHtml(s.session_id)}', 'complete')">Stop</button>
          ` : `
            <button class="btn btn-success btn-sm" onclick="sessionLifecycleAction('${escapeHtml(s.session_id)}', 'start')">Start</button>
          `)}
          <button class="btn btn-secondary btn-sm" title="Download Official PDF Audit Report" onclick="window.open(apiUrl('/api/report/${encodeURIComponent(s.session_id)}/pdf'), '_blank')">PDF</button>
        </div>
      </div>
    `;
  }).join('');
}

function toggleCreateSessionForm(forceState) {
  const panel = $('createSessionPanel');
  if (!panel) return;
  const show = (forceState !== undefined) ? forceState : (panel.style.display === 'none');
  panel.style.display = show ? 'block' : 'none';
}

function applySessionTypeDefaults(stype) {
  const isExam = (stype === 'EXAM');
  if ($('rulePhone')) $('rulePhone').checked = true;
  if ($('ruleBook')) $('ruleBook').checked = isExam;
  if ($('ruleHeadTurn')) $('ruleHeadTurn').checked = isExam;
  if ($('ruleHandEar')) $('ruleHandEar').checked = isExam;
  if ($('ruleMultiPerson')) $('ruleMultiPerson').checked = isExam;
  if ($('ruleBle')) $('ruleBle').checked = true;
}

async function submitCreateSession(startNow = true) {
  const name = ($('csName') ? $('csName').value : '').trim();
  if (!name) {
    showToast('Please enter a session name.', 'danger');
    return;
  }
  const payload = {
    session_name: name,
    session_id: ($('csId') ? $('csId').value : '').trim().toUpperCase(),
    session_type: $('csType') ? $('csType').value : 'EXAM',
    duration_minutes: parseInt($('csDuration') ? $('csDuration').value : '60', 10) || 60,
    start_now: startNow,
    rules: {
      detect_phone: $('rulePhone') ? $('rulePhone').checked : true,
      detect_book_notes: $('ruleBook') ? $('ruleBook').checked : true,
      detect_head_turn: $('ruleHeadTurn') ? $('ruleHeadTurn').checked : true,
      detect_hand_to_ear: $('ruleHandEar') ? $('ruleHandEar').checked : true,
      detect_multi_person: $('ruleMultiPerson') ? $('ruleMultiPerson').checked : true,
      detect_ble: $('ruleBle') ? $('ruleBle').checked : true
    }
  };
  try {
    const res = await apiFetch('/api/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      showToast(data.error || 'Could not create session.', 'danger');
      return;
    }
    showToast(`Session ${data.session_id} (${data.session_type}) created.`, 'success');
    if ($('csName')) $('csName').value = '';
    if ($('csId')) $('csId').value = '';
    toggleCreateSessionForm(false);
    handleSessionChange(data.session_id);
  } catch (e) {
    showToast('Network error creating session.', 'danger');
  }
}

async function sessionLifecycleAction(sid, action) {
  try {
    const res = await apiFetch(`/api/sessions/${encodeURIComponent(sid)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action })
    });
    const data = await res.json();
    if (res.ok && data.ok) {
      showToast(`Session ${sid} -> ${data.status}`, 'success');
      loadSessionsList();
      fetchDashboardData(true);
    } else {
      showToast(data.error || 'Failed to update session.', 'danger');
    }
  } catch (e) {
    showToast('Network error updating session.', 'danger');
  }
}

async function openSessionDetails(sid) {
  const modal = $('sessionDetailModal');
  const body = $('sdModalBody');
  if (!modal || !body) return;
  $('sdSessionId').textContent = sid;
  body.innerHTML = '<div style="color:var(--text-dim); padding:16px;">Loading session details...</div>';
  modal.classList.add('open');
  try {
    const res = await apiFetch(`/api/sessions/${encodeURIComponent(sid)}`);
    const d = await res.json();
    if (!res.ok || !d.ok) {
      body.innerHTML = `<div style="color:var(--danger);">Error: ${escapeHtml(d.error || 'Not found')}</div>`;
      return;
    }
    const activeRules = Object.entries(d.rules || {}).filter(([, v]) => v).map(([k]) => k).join(', ') || 'None';
    body.innerHTML = `
      <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap:12px; margin-bottom:16px;">
        <div style="background:var(--bg-card); padding:12px; border-radius:var(--radius-sm);">
          <div style="font-size:11px; color:var(--text-dim);">TYPE</div>
          <div style="font-weight:700; color:var(--accent-cyan);">${escapeHtml(d.session_type)}</div>
        </div>
        <div style="background:var(--bg-card); padding:12px; border-radius:var(--radius-sm);">
          <div style="font-size:11px; color:var(--text-dim);">STATUS</div>
          <div style="font-weight:700;">${escapeHtml(d.status)}</div>
        </div>
        <div style="background:var(--bg-card); padding:12px; border-radius:var(--radius-sm);">
          <div style="font-size:11px; color:var(--text-dim);">DURATION / EVENTS</div>
          <div style="font-weight:700;">${d.duration_minutes}m / ${d.violation_count} events</div>
        </div>
      </div>
      <div style="font-size:12px; color:var(--text-muted); margin-bottom:14px;">
        <strong>Active Rules:</strong> ${escapeHtml(activeRules)}<br>
        <strong>Started:</strong> ${formatDate(d.started_at)} &bull; <strong>Ended:</strong> ${formatDate(d.ended_at)}
      </div>
      <h4 style="font-size:12px; text-transform:uppercase; color:var(--text-dim); margin-bottom:8px;">Session History (Latest ${d.events.length})</h4>
      <div style="max-height:260px; overflow-y:auto; border:1px solid var(--border-subtle); border-radius:var(--radius-sm);">
        ${d.events.length === 0 ? '<div style="padding:16px; color:var(--text-dim);">No events recorded for this session.</div>' : d.events.map(ev => `
          <div style="display:flex; justify-content:space-between; padding:8px 12px; border-bottom:1px solid var(--border-subtle); font-size:12px;">
            <div><strong>#${ev.id}</strong> ${escapeHtml(ev.user_id)} &mdash; ${escapeHtml(ev.violation_type)}</div>
            <div style="color:var(--text-dim);">${ev.score}/100 &bull; ${formatDate(ev.timestamp)}</div>
          </div>
        `).join('')}
      </div>
    `;
  } catch (e) {
    body.innerHTML = '<div style="color:var(--danger);">Failed to fetch session details.</div>';
  }
}

function handleSessionChange(newSession) {
  const sanitized = (newSession || 'DEMO_SESSION').trim().toUpperCase();
  App.currentSession = sanitized || 'DEMO_SESSION';
  localStorage.setItem('guardian_current_session', App.currentSession);

  // Sync URL query param without reload
  try {
    const url = new URL(window.location);
    if (App.currentSession === 'DEMO_SESSION') {
      url.searchParams.delete('session');
    } else {
      url.searchParams.set('session', App.currentSession);
    }
    window.history.replaceState({}, '', url);
  } catch (e) { }

  // Sync select elements
  const sel = $('sessionSelect');
  if (sel && sel.value !== App.currentSession) {
    sel.value = App.currentSession;
  }
  const anSel = $('analyticsSessionFilter');
  if (anSel) {
    anSel.value = App.currentSession;
  }

  // Sync session displays across header and tabs
  if ($('currentSessionDisplay')) {
    $('currentSessionDisplay').textContent = App.currentSession;
  }
  if ($('analyticsSessionBadge')) {
    $('analyticsSessionBadge').textContent = `Scope: ${App.currentSession}`;
  }

  // Trigger comprehensive refresh across all sections
  fetchDashboardData(true);
  loadSessionsList();
  fetchAnalyticsReport();
}

// ---------------------------------------------------------------------------
// Core Data Fetching Loop
// ---------------------------------------------------------------------------
async function fetchDashboardData(forceRefreshAll = false) {
  if (App.isPolling) return;
  App.isPolling = true;

  const sid = encodeURIComponent(App.currentSession);

  const t0 = performance.now();
  try {
    const [healthRes, stateRes, statsRes] = await Promise.all([
      apiFetch('/health', { cache: 'no-store' }),
      apiFetch(`/api/state?session_id=${sid}`, { cache: 'no-store' }),
      apiFetch(`/api/stats?session_id=${sid}`, { cache: 'no-store' })
    ]);

    if (!healthRes.ok || !stateRes.ok || !statsRes.ok) {
      throw new Error('API response was not ok');
    }

    const health = await healthRes.json();
    const state = await stateRes.json();
    const stats = await statsRes.json();
    App.backendLatencyMs = Math.round(performance.now() - t0);

    const tRender = performance.now();
    setServerStatus(true);
    App.liveState = state;
    App.stats = stats;

    renderMetrics(stats, state, health);
    renderLivePeople(state);
    updateSystemHealthWidgets(health, state);
    App.dashboardLatencyMs = Math.round(performance.now() - tRender);

    // Refresh violations for overview and review events tabs
    if (forceRefreshAll || App.activeTab === 'events' || App.activeTab === 'overview' || App.activeTab === 'analytics') {
      fetchViolations();
    }
    // Refresh gallery if on evidence tab or forced
    if (forceRefreshAll || App.activeTab === 'evidence') {
      fetchEvidence();
    }
    // Refresh analytics if on analytics tab or forced
    if (forceRefreshAll || App.activeTab === 'analytics') {
      fetchAnalyticsReport();
    }

  } catch (err) {
    console.error('Polling error:', err);
    App.clientApiErrors = (App.clientApiErrors || 0) + 1;
    setServerStatus(false);
    if ($('healthStatusBanner')) {
      $('healthStatusBanner').innerHTML = `<span style="color:var(--danger);">Backend health probe failed: ${escapeHtml(err.message)}</span>`;
    }
  } finally {
    App.isPolling = false;
  }
}

function setServerStatus(online) {
  App.serverOnline = online;
  const pill = $('serverStatusPill');
  const dot = $('statusPulseDot');
  const text = $('serverStatusText');

  if (online) {
    pill.className = 'status-pill online';
    pill.title = 'Backend healthy and responding';
    text.textContent = 'ONLINE';
    if (dot) dot.style.backgroundColor = 'var(--success)';
  } else {
    pill.className = 'status-pill offline';
    pill.title = 'Backend unreachable - verify server.py is running';
    text.textContent = 'OFFLINE';
    if (dot) dot.style.backgroundColor = 'var(--danger)';
  }
}

// ---------------------------------------------------------------------------
// Browser MediaDevices Camera & AI Frame Streaming (Single-Link Mode)
// ---------------------------------------------------------------------------
const BrowserCam = {
  stream: null,
  active: false,
  inFlight: false,
  timer: null,
  captureCanvas: null,
  deviceId: '',
  facingMode: '',
  lastDetections: { people: [], objects: [], frame_w: 640, frame_h: 480 }
};

async function populateCameraDevices() {
  const sel = $('cameraDeviceSelect');
  if (!sel || !navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
  try {
    const devices = await navigator.mediaDevices.enumerateDevices();
    const cams = devices.filter(d => d.kind === 'videoinput');
    const prev = sel.value;
    sel.innerHTML = '<option value="">Default Camera (Auto)</option>' +
      '<option value="facing:user">Front Camera (User)</option>' +
      '<option value="facing:environment">Rear Camera (Environment)</option>';
    cams.forEach((cam, idx) => {
      const opt = document.createElement('option');
      opt.value = cam.deviceId;
      opt.textContent = cam.label || `Camera ${idx + 1}`;
      sel.appendChild(opt);
    });
    if (prev) sel.value = prev;
  } catch (e) { }
}

function switchBrowserCamera(val) {
  if (val && val.startsWith('facing:')) {
    BrowserCam.facingMode = val.split(':')[1];
    BrowserCam.deviceId = '';
  } else {
    BrowserCam.deviceId = val || '';
    BrowserCam.facingMode = '';
  }
  if (BrowserCam.active) {
    stopCameraMonitoring(true).then(() => startCameraMonitoring());
  }
}

function _attachStreamToVideo(stream) {
  ['overviewCameraVideo', 'liveCameraVideo'].forEach(vidId => {
    const v = $(vidId);
    if (v) {
      v.srcObject = stream;
      v.style.display = 'block';
      v.play().catch(() => { });
    }
  });
  ['overviewOverlayCanvas', 'liveOverlayCanvas'].forEach(cId => {
    const c = $(cId);
    if (c) c.style.display = 'block';
  });
  if ($('overviewVideoPlaceholder')) $('overviewVideoPlaceholder').style.display = 'none';
  if ($('liveVideoPlaceholder')) $('liveVideoPlaceholder').style.display = 'none';
}

function _detachStreamFromVideo() {
  ['overviewCameraVideo', 'liveCameraVideo'].forEach(vidId => {
    const v = $(vidId);
    if (v) {
      v.srcObject = null;
      v.style.display = 'none';
    }
  });
  ['overviewOverlayCanvas', 'liveOverlayCanvas'].forEach(cId => {
    const c = $(cId);
    if (c) {
      const ctx = c.getContext('2d');
      ctx && ctx.clearRect(0, 0, c.width, c.height);
      c.style.display = 'none';
    }
  });
  if ($('overviewVideoPlaceholder')) $('overviewVideoPlaceholder').style.display = 'block';
  if ($('liveVideoPlaceholder')) $('liveVideoPlaceholder').style.display = 'block';
}

function _drawDetectionsOverlay(det) {
  BrowserCam.lastDetections = det;
  const fw = det.frame_w || 640;
  const fh = det.frame_h || 480;
  ['overviewOverlayCanvas', 'liveOverlayCanvas'].forEach(cId => {
    const canvas = $(cId);
    if (!canvas || canvas.style.display === 'none') return;
    if (canvas.width !== fw || canvas.height !== fh) {
      canvas.width = fw;
      canvas.height = fh;
    }
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.clearRect(0, 0, fw, fh);

    (det.objects || []).forEach(obj => {
      const [x1, y1, x2, y2] = obj.box;
      ctx.strokeStyle = obj.color || '#00ff80';
      ctx.lineWidth = 2;
      ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
      ctx.fillStyle = obj.color || '#00ff80';
      ctx.font = 'bold 13px Inter, sans-serif';
      ctx.fillText(obj.label || '', x1, Math.max(14, y1 - 5));
    });

    (det.people || []).forEach(p => {
      const [x1, y1, x2, y2] = p.box;
      ctx.strokeStyle = p.color || '#10b981';
      ctx.lineWidth = 2.5;
      ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
      ctx.fillStyle = p.color || '#10b981';
      ctx.font = 'bold 13px Inter, sans-serif';
      ctx.fillText(`${p.user_id} | ${p.status} | ${p.score}/100`, x1, Math.max(16, y1 - 6));
    });
  });
}

async function _captureAndSendFrame() {
  if (!BrowserCam.active || BrowserCam.inFlight) return;
  const video = $('overviewCameraVideo') || $('liveCameraVideo');
  if (!video || video.readyState < 2 || video.videoWidth === 0) return;

  if (!BrowserCam.captureCanvas) {
    BrowserCam.captureCanvas = document.createElement('canvas');
  }
  const cw = 640;
  const ch = Math.round((video.videoHeight / video.videoWidth) * cw) || 480;
  BrowserCam.captureCanvas.width = cw;
  BrowserCam.captureCanvas.height = ch;

  const ctx = BrowserCam.captureCanvas.getContext('2d');
  ctx.drawImage(video, 0, 0, cw, ch);
  const b64Jpeg = BrowserCam.captureCanvas.toDataURL('image/jpeg', 0.72);
  const sid = App.currentSession === 'ALL' ? 'DEMO_SESSION' : App.currentSession;

  BrowserCam.inFlight = true;
  try {
    const res = await apiFetch('/api/stream/frame', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sid, image: b64Jpeg, display_fps: 4.0 })
    });
    if (res.ok) {
      const det = await res.json();
      if (det.ok) {
        _drawDetectionsOverlay(det);
        if (typeof pollDashboard === 'function' && !App.isPolling) {
          pollDashboard();
        }
        if (Array.isArray(det.events_triggered) && det.events_triggered.length > 0) {
          det.events_triggered.forEach(ev => {
            showToast(`${ev.violation_type} (${ev.user_id})`, 'danger', 'Review Signal Recorded');
          });
          fetchViolations();
        }
      }
    }
  } catch (e) {
    console.debug('Frame stream error:', e);
  } finally {
    BrowserCam.inFlight = false;
  }
}

async function startCameraMonitoring() {
  const sid = App.currentSession === 'ALL' ? 'DEMO_SESSION' : App.currentSession;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    const msg = 'Browser camera API (getUserMedia) requires HTTPS or localhost.';
    if ($('cameraPermissionMsg')) $('cameraPermissionMsg').textContent = msg;
    showToast(msg, 'danger');
    return;
  }

  const btn = $('startCameraBtn');
  if (btn) btn.disabled = true;

  try {
    const videoConstraints = { width: { ideal: 640 }, height: { ideal: 480 } };
    if (BrowserCam.deviceId) {
      videoConstraints.deviceId = { exact: BrowserCam.deviceId };
    } else if (BrowserCam.facingMode) {
      videoConstraints.facingMode = { ideal: BrowserCam.facingMode };
    }

    const stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraints, audio: false });
    BrowserCam.stream = stream;
    BrowserCam.active = true;

    const track = stream.getVideoTracks()[0];
    if (track) {
      track.onended = () => {
        showToast('Camera disconnected. Attempting cleanup...', 'danger');
        stopCameraMonitoring(false);
      };
    }

    _attachStreamToVideo(stream);
    await populateCameraDevices();

    if (BrowserCam.timer) clearInterval(BrowserCam.timer);
    BrowserCam.timer = setInterval(_captureAndSendFrame, 250);

    showToast(`Browser camera active for ${sid}`, 'success');
    fetchDashboardData(true);
  } catch (err) {
    let msg = `Camera error: ${err.message}`;
    if (err.name === 'NotAllowedError') {
      msg = 'Camera permission denied. Please allow camera access in your browser address bar and retry.';
    } else if (err.name === 'NotFoundError') {
      msg = 'No webcam found on this device.';
    } else if (err.name === 'NotReadableError') {
      msg = 'Webcam is currently in use by another application.';
    }
    if ($('cameraPermissionMsg')) $('cameraPermissionMsg').textContent = msg;
    showToast(msg, 'danger', 'Camera Unavailable');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function stopCameraMonitoring(silent = false) {
  BrowserCam.active = false;
  if (BrowserCam.timer) {
    clearInterval(BrowserCam.timer);
    BrowserCam.timer = null;
  }
  if (BrowserCam.stream) {
    BrowserCam.stream.getTracks().forEach(t => t.stop());
    BrowserCam.stream = null;
  }
  _detachStreamFromVideo();

  const sid = App.currentSession === 'ALL' ? 'DEMO_SESSION' : App.currentSession;
  try {
    await apiFetch('/api/stream/stop', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sid })
    });
  } catch (e) { }

  if (!silent) showToast('Camera monitoring stopped.', 'info');
  fetchDashboardData(true);
}

window.addEventListener('beforeunload', () => {
  if (BrowserCam.active && navigator.sendBeacon) {
    const sid = App.currentSession === 'ALL' ? 'DEMO_SESSION' : App.currentSession;
    navigator.sendBeacon(apiUrl('/api/stream/stop'), new Blob([JSON.stringify({ session_id: sid })], { type: 'application/json' }));
  }
});

function renderMetrics(stats, state, health) {
  $('metricPeopleCount').textContent = stats.people_currently_detected ?? 0;
  $('metricActiveSessions').textContent = stats.active_sessions_count ?? 1;
  $('metricTotalEvents').textContent = stats.total_review_events ?? 0;
  $('metricHighPriority').textContent = stats.high_priority_events ?? 0;
  if ($('metricBleCount')) {
    $('metricBleCount').textContent = stats.ble_devices_count ?? 0;
  }

  const pendingCount = stats.pending_review_count ?? 0;
  const pendingBadge = $('pendingReviewBadge');
  if (pendingBadge) {
    pendingBadge.textContent = pendingCount;
    pendingBadge.style.display = pendingCount > 0 ? 'inline-block' : 'none';
  }

  const camInfo = (health && health.camera) ? health.camera : {};
  const procRunning = Boolean(camInfo.running || BrowserCam.active);
  const hasLiveFeed = Boolean((state && state.camera_active) || camInfo.camera_active || BrowserCam.active);

  const cameraPill = $('cameraStatusPill');
  if (cameraPill) {
    if (hasLiveFeed) {
      cameraPill.className = 'status-pill online';
      const fpsVal = (state && state.inference_fps) || camInfo.display_fps || 0;
      cameraPill.innerHTML = `<span class="pulse-dot"></span> STREAM ACTIVE${fpsVal ? ' • ' + fpsVal + ' FPS' : ''}`;
    } else if (procRunning) {
      cameraPill.className = 'status-pill alert';
      cameraPill.textContent = 'INITIALIZING CAMERA...';
    } else {
      cameraPill.className = 'status-pill';
      cameraPill.textContent = camInfo.status === 'ERROR' ? 'CAMERA ERROR' : 'STANDBY';
    }
  }

  const startBtn = $('startCameraBtn');
  const stopBtn = $('stopCameraBtn');
  if (startBtn && stopBtn) {
    startBtn.style.display = procRunning ? 'none' : 'inline-flex';
    stopBtn.style.display = procRunning ? 'inline-flex' : 'none';
  }

  // Last update timestamp
  $('metricLastUpdate').textContent = state.timestamp ? formatTime(state.timestamp) : 'Waiting...';
}

// ---------------------------------------------------------------------------
// Render Live People & Monitor
// ---------------------------------------------------------------------------
function renderLivePeople(state) {
  const container = $('livePeopleList');
  if (!container) return;

  const people = Array.isArray(state.people) ? state.people : [];

  if (people.length === 0) {
    container.innerHTML = `
      <div style="text-align: center; padding: 24px 10px; color: var(--text-dim);">
        <p style="margin-bottom: 6px;">No persons currently tracked in this session.</p>
        <span style="font-size: 11px;">Launch <code>python face_monitor.py --session ${escapeHtml(App.currentSession)}</code> to stream live data.</span>
      </div>
    `;
    return;
  }

  container.innerHTML = people.map(p => {
    const isAlert = /PHONE OBSERVED|REVIEW/i.test(p.status || '');
    const isChecking = /CHECK|CANDIDATE/i.test(p.status || '');
    const cardClass = isAlert ? 'person-card alert' : 'person-card';
    const scoreVal = Math.min(100, Math.max(0, p.score || 0));

    return `
      <div class="${cardClass}">
        <div class="person-card-header">
          <div>
            <span class="person-name">${escapeHtml(p.user_id || 'Person')}</span>
            <span style="font-size: 11px; color: var(--text-dim); margin-left: 6px;">ID #${escapeHtml(p.track_id ?? '—')}</span>
          </div>
          <span class="status-pill ${isAlert ? 'offline' : (isChecking ? 'alert' : 'online')}" style="font-size: 11px;">
            ${escapeHtml(p.status || 'MONITORING')}
          </span>
        </div>
        <div style="display: flex; justify-content: space-between; font-size: 12px; color: var(--text-muted);">
          <span>Confidence: ${p.person_confidence ? (p.person_confidence * 100).toFixed(0) + '%' : '—'}</span>
          <span>Risk: <strong>${scoreVal}/100</strong></span>
        </div>
        <div class="risk-meter">
          <div class="risk-fill" style="width: ${scoreVal}%;"></div>
        </div>
      </div>
    `;
  }).join('');
}

// ---------------------------------------------------------------------------
// Violations & Review Events Panel (Bug 2 Fix)
// ---------------------------------------------------------------------------
async function fetchViolations() {
  const sid = encodeURIComponent(App.currentSession);
  const statusFilter = $('filterStatus') ? $('filterStatus').value : '';
  const categoryFilter = $('filterCategory') ? $('filterCategory').value : '';

  let url = `/api/violations?session_id=${sid}&limit=250`;
  if (statusFilter) url += `&status=${encodeURIComponent(statusFilter)}`;
  if (categoryFilter) url += `&category=${encodeURIComponent(categoryFilter)}`;

  try {
    const res = await apiFetch(url);
    if (!res.ok) return;
    const data = await res.json();
    App.violations = Array.isArray(data) ? data : [];

    // Trigger toast if a new high-priority violation appears
    if (App.violations.length > 0) {
      const latest = App.violations[0];
      if (latest.id > App.lastEventIdSeen) {
        if (App.lastEventIdSeen !== 0 && (latest.score >= 40 || latest.violation_type.includes('PHONE'))) {
          showToast(`New review signal: ${latest.violation_type} (${latest.user_id})`, 'danger', 'Attention Required');
        }
        App.lastEventIdSeen = latest.id;
      }
    }

    renderViolationsTable(App.violations);
  } catch (e) {
    console.error('Failed to fetch violations:', e);
  }
}

function renderViolationsTable(events) {
  const tbodyPrimary = $('eventsTableBody');           // Overview Tab
  const tbodySecondary = $('eventsTableBodySecondary'); // Review Events Tab

  const searchQuery = ($('searchEvents') ? $('searchEvents').value : '').toLowerCase().trim();

  const filtered = events.filter(e => {
    if (!searchQuery) return true;
    return (
      (e.user_id || '').toLowerCase().includes(searchQuery) ||
      (e.violation_type || '').toLowerCase().includes(searchQuery) ||
      String(e.id).includes(searchQuery) ||
      (e.session_id || '').toLowerCase().includes(searchQuery)
    );
  });

  const countBadge = $('eventsLogCount');
  if (countBadge) {
    countBadge.textContent = `(${filtered.length} of ${events.length} events • Session: ${App.currentSession})`;
  }

  const renderRow = (e) => {
    const isAlert = /PHONE/i.test(e.violation_type || '');
    const isHead = /HEAD/i.test(e.violation_type || '');
    const badgeClass = isAlert ? 'btn-danger' : (isHead ? 'btn-secondary' : 'btn-primary');
    const statusPillClass = e.status === 'REVIEWED' ? 'online' : (e.status === 'DISMISSED' ? '' : 'alert');

    return `
      <tr>
        <td style="font-weight: 700; color: var(--accent-cyan);">#${e.id}</td>
        <td>
          <div style="font-weight: 600;">${escapeHtml(e.user_id)}</div>
          <div style="font-size: 11px; color: var(--text-dim);">${escapeHtml(e.session_id)}</div>
        </td>
        <td>
          <span class="btn ${badgeClass} btn-sm" style="pointer-events: none; font-size: 11px; padding: 4px 8px;">
            ${escapeHtml(e.violation_type)}
          </span>
        </td>
        <td>
          <div style="display: flex; align-items: center; gap: 8px;">
            <div style="font-weight: 700; width: 28px;">${e.score}</div>
            <div class="risk-meter" style="width: 60px; margin-top: 0;">
              <div class="risk-fill" style="width: ${Math.min(100, e.score)}%;"></div>
            </div>
          </div>
        </td>
        <td style="color: var(--text-muted); font-size: 12px;">${formatDate(e.timestamp)}</td>
        <td>
          <span class="status-pill ${statusPillClass}" style="font-size: 11px;">
            ${escapeHtml(e.status || 'PENDING')}
          </span>
        </td>
        <td>
          <div style="display: flex; gap: 6px;">
            ${e.evidence_url ? `
              <button class="btn btn-secondary btn-sm" onclick="openLightbox('${apiUrl(e.evidence_url)}', '${escapeHtml(e.user_id)}', '${escapeHtml(e.violation_type)}', '${escapeHtml(e.timestamp)}', ${e.score}, ${e.id})">
                Preview
              </button>
            ` : '<span style="color: var(--text-dim); font-size: 11px;">No image</span>'}
            
            ${e.status === 'PENDING' ? `
              <button class="btn btn-success btn-sm" onclick="updateEventStatus(${e.id}, 'REVIEWED')">
                Verify
              </button>
              <button class="btn btn-secondary btn-sm" onclick="updateEventStatus(${e.id}, 'DISMISSED')">
                Dismiss
              </button>
            ` : ''}
          </div>
        </td>
      </tr>
    `;
  };

  const emptyRow = `<tr><td colspan="7" style="text-align: center; color: var(--text-dim); padding: 32px;">No review events recorded for session "${escapeHtml(App.currentSession)}" matching current filters.</td></tr>`;

  // 1. Render up to 10 latest on Overview tab
  if (tbodyPrimary) {
    const previewList = filtered.slice(0, 10);
    tbodyPrimary.innerHTML = previewList.length > 0 ? previewList.map(renderRow).join('') : emptyRow;
  }

  // 2. Render all matching on Review Events tab
  if (tbodySecondary) {
    tbodySecondary.innerHTML = filtered.length > 0 ? filtered.map(renderRow).join('') : emptyRow;
  }
}

async function updateEventStatus(id, newStatus) {
  try {
    const res = await apiFetch(`/api/violations/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: newStatus })
    });
    if (res.ok) {
      showToast(`Event #${id} marked as ${newStatus}`, 'success');
      fetchViolations();
    } else {
      showToast('Could not update event status.', 'danger');
    }
  } catch (e) {
    showToast('Network error while updating status', 'danger');
  }
}

// ---------------------------------------------------------------------------
// Evidence Gallery View (Bug 3 Fix)
// ---------------------------------------------------------------------------
async function fetchEvidence() {
  const sid = encodeURIComponent(App.currentSession);
  try {
    const res = await apiFetch(`/api/evidence_list?session_id=${sid}&limit=250`);
    if (!res.ok) return;
    const items = await res.json();
    App.evidenceItems = Array.isArray(items) ? items : [];

    const badge = $('evidenceCountBadge');
    if (badge) {
      badge.textContent = `(${App.evidenceItems.length} captures • Session: ${App.currentSession})`;
    }

    renderEvidenceGallery(App.evidenceItems);
  } catch (e) {
    console.error('Failed to load evidence items:', e);
  }
}

function renderEvidenceGallery(items) {
  const grid = $('evidenceGalleryGrid');
  if (!grid) return;

  if (items.length === 0) {
    grid.innerHTML = `
      <div style="grid-column: 1 / -1; text-align: center; padding: 48px; color: var(--text-dim);">
        <p style="font-size: 15px; margin-bottom: 8px;">No evidence captures found for session "${escapeHtml(App.currentSession)}".</p>
        <span style="font-size: 12px;">When candidates trigger review events, snapshots are saved here automatically.</span>
      </div>
    `;
    return;
  }

  grid.innerHTML = items.map(item => `
    <div class="gallery-card" onclick="openLightbox('${apiUrl(item.url)}', '${escapeHtml(item.user_id)}', '${escapeHtml(item.violation_type)}', '${escapeHtml(item.timestamp)}', ${item.score}, ${item.id})">
      <div class="gallery-thumb-wrap">
        <img class="gallery-thumb" src="${apiUrl(item.url)}" alt="Evidence #${item.id}" loading="lazy" onerror="this.src='data:image/svg+xml;utf8,<svg xmlns=\\'http://www.w3.org/2000/svg\\' width=\\'100\\' height=\\'100\\'><rect fill=\\'%23111827\\' width=\\'100\\' height=\\'100\\'/><text fill=\\'%236b7280\\' x=\\'50%\\' y=\\'50%\\' text-anchor=\\'middle\\'>Missing Image</text></svg>'">
      </div>
      <div class="gallery-info">
        <div class="gallery-title">
          <span>${escapeHtml(item.user_id)}</span>
          <span style="color: var(--accent-cyan); font-size: 12px;">${item.score}/100</span>
        </div>
        <div class="gallery-meta">
          <div>${escapeHtml(item.violation_type)}</div>
          <div style="margin-top: 4px; font-size: 11px;">${formatDate(item.timestamp)}</div>
        </div>
      </div>
    </div>
  `).join('');
}

// ---------------------------------------------------------------------------
// Lightbox Modal for Evidence Inspection
// ---------------------------------------------------------------------------
function openLightbox(url, userId, violationType, timestamp, score, eventId) {
  const modal = $('lightboxModal');
  if (!modal) return;

  $('lightboxImg').src = url;
  $('lightboxUserId').textContent = userId;
  $('lightboxType').textContent = violationType;
  $('lightboxTime').textContent = formatDate(timestamp);
  $('lightboxScore').textContent = `${score}/100`;
  $('lightboxId').textContent = `#${eventId}`;

  const downloadBtn = $('lightboxDownloadBtn');
  if (downloadBtn) {
    downloadBtn.href = url;
    downloadBtn.download = `evidence_${eventId}_${userId}.jpg`;
  }

  const reviewBtn = $('lightboxVerifyBtn');
  if (reviewBtn) {
    reviewBtn.onclick = () => {
      updateEventStatus(eventId, 'REVIEWED');
      closeLightbox();
    };
  }

  modal.classList.add('open');
}

function closeLightbox() {
  const modal = $('lightboxModal');
  if (modal) modal.classList.remove('open');
}

// ---------------------------------------------------------------------------
// Analytics & Reports Generator (Phase 3B - Real SQLite Filtered API)
// ---------------------------------------------------------------------------
async function fetchAnalyticsReport() {
  const sessEl = $('analyticsSessionFilter');
  const sid = (sessEl && sessEl.value) ? sessEl.value : App.currentSession;
  const startDate = $('analyticsStartDate') ? $('analyticsStartDate').value : '';
  const endDate = $('analyticsEndDate') ? $('analyticsEndDate').value : '';
  const evType = $('analyticsEventFilter') ? $('analyticsEventFilter').value : '';

  let url = `/api/analytics?session_id=${encodeURIComponent(sid)}`;
  if (startDate) url += `&start_date=${encodeURIComponent(startDate)}`;
  if (endDate) url += `&end_date=${encodeURIComponent(endDate)}`;
  if (evType) url += `&event_type=${encodeURIComponent(evType)}`;

  try {
    const res = await apiFetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || 'Analytics error');
    App.analyticsData = data;
    renderAnalytics(data);
  } catch (e) {
    console.error('Analytics fetch failed:', e);
    if ($('categoryBreakdownContainer')) {
      $('categoryBreakdownContainer').innerHTML = `<div style="color:var(--danger);">Failed to load analytics: ${escapeHtml(e.message)}</div>`;
    }
  }
}

function resetAnalyticsFilters() {
  if ($('analyticsSessionFilter')) $('analyticsSessionFilter').value = App.currentSession;
  if ($('analyticsStartDate')) $('analyticsStartDate').value = '';
  if ($('analyticsEndDate')) $('analyticsEndDate').value = '';
  if ($('analyticsEventFilter')) $('analyticsEventFilter').value = '';
  fetchAnalyticsReport();
}

function renderAnalytics(data) {
  const report = data || App.analyticsData;
  if (!report || !report.summary) return;
  const sum = report.summary;
  const categories = report.category_distribution || [];
  const scope = report.filters ? report.filters.session_id : App.currentSession;

  if ($('analyticsSessionBadge')) {
    $('analyticsSessionBadge').textContent = `Scope: ${scope}`;
  }
  if ($('anTotalSessions')) $('anTotalSessions').textContent = `${sum.total_sessions} / ${sum.completed_sessions}`;
  if ($('anAvgDuration')) $('anAvgDuration').textContent = `Avg Duration: ${sum.avg_duration_minutes}m`;
  if ($('anTotalCandidates')) $('anTotalCandidates').textContent = sum.total_candidates;
  if ($('anTotalEvents')) $('anTotalEvents').textContent = sum.total_events;

  const rd = report.risk_distribution || { high: 0, medium: 0, low: 0 };
  if ($('analyticsHighRiskDesc')) $('analyticsHighRiskDesc').textContent = `${rd.high} High Risk (>=40) • ${rd.medium} Medium`;
  if ($('analyticsEvidenceRetention')) $('analyticsEvidenceRetention').textContent = `${sum.evidence_retention_pct}%`;
  if ($('analyticsEvidenceDesc')) $('analyticsEvidenceDesc').textContent = `${sum.with_evidence} of ${sum.total_events} events have JPG evidence`;

  const revPct = sum.total_events > 0 ? Math.round((sum.reviewed_count / sum.total_events) * 100) : 0;
  if ($('analyticsReviewCoverage')) $('analyticsReviewCoverage').textContent = `${revPct}%`;
  if ($('analyticsReviewDesc')) $('analyticsReviewDesc').textContent = `${sum.reviewed_count} reviewed • ${sum.pending_count} pending`;

  // 1. Category Distribution
  const container = $('categoryBreakdownContainer');
  if (container) {
    if (categories.length === 0) {
      container.innerHTML = `<div style="color: var(--text-dim); padding: 12px 0;">No category records matching filters.</div>`;
    } else {
      const total = categories.reduce((s, c) => s + c.count, 0) || 1;
      container.innerHTML = categories.map(cat => {
        const pct = Math.round((cat.count / total) * 100);
        return `
          <div style="margin-bottom: 12px;">
            <div style="display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px;">
              <span>${escapeHtml(cat.type)}</span>
              <span style="font-weight: 700; color: var(--accent-cyan);">${cat.count} (${pct}%)</span>
            </div>
            <div class="risk-meter" style="height: 8px;"><div class="risk-fill" style="width: ${pct}%;"></div></div>
          </div>
        `;
      }).join('');
    }
  }

  // 2. Risk Distribution
  const riskBox = $('riskDistributionContainer');
  if (riskBox) {
    const totalR = (rd.high + rd.medium + rd.low) || 0;
    if (totalR === 0) {
      riskBox.innerHTML = `<div style="color: var(--text-dim); padding: 12px 0;">No risk score data matching filters.</div>`;
    } else {
      const tiers = [
        { label: 'High Risk (Score >= 40)', count: rd.high, color: 'var(--danger)' },
        { label: 'Medium Risk (Score 20-39)', count: rd.medium, color: 'var(--warning)' },
        { label: 'Low Risk (Score < 20)', count: rd.low, color: 'var(--success)' }
      ];
      riskBox.innerHTML = tiers.map(t => {
        const pct = Math.round((t.count / totalR) * 100);
        return `
          <div style="margin-bottom: 12px;">
            <div style="display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 4px;">
              <span>${t.label}</span>
              <span style="font-weight: 700; color: ${t.color};">${t.count} (${pct}%)</span>
            </div>
            <div class="risk-meter" style="height: 8px;"><div class="risk-fill" style="width: ${pct}%; background: ${t.color};"></div></div>
          </div>
        `;
      }).join('');
    }
  }

  // 3. Daily Activity Trends
  const dailyBox = $('analyticsDailyTrendContainer');
  if (dailyBox) {
    const days = report.daily_trends || [];
    if (days.length === 0) {
      dailyBox.innerHTML = `<div style="color: var(--text-dim); padding: 12px 0;">No daily activity recorded.</div>`;
    } else {
      const maxD = Math.max(...days.map(d => d.count), 1);
      dailyBox.innerHTML = days.map(d => {
        const pct = Math.round((d.count / maxD) * 100);
        return `
          <div style="margin-bottom: 10px;">
            <div style="display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 3px;">
              <span>${escapeHtml(d.day)}</span>
              <strong style="color:var(--accent-cyan);">${d.count} events</strong>
            </div>
            <div class="risk-meter" style="height: 6px;"><div class="risk-fill" style="width: ${pct}%; background: var(--accent-cyan);"></div></div>
          </div>
        `;
      }).join('');
    }
  }

  // 4. Event Timeline
  const timelineBox = $('analyticsTimelineContainer');
  if (timelineBox) {
    const recent = report.timeline || [];
    timelineBox.innerHTML = recent.length === 0
      ? `<div style="color: var(--text-dim);">No events matching current filters.</div>`
      : recent.map(ev => `
        <div style="display:flex; justify-content:space-between; align-items:center; padding:8px 0; border-bottom:1px solid var(--border-subtle); font-size:12px;">
          <div>
            <strong style="color:var(--accent-cyan);">#${ev.id}</strong>
            <span style="margin-left:6px;">${escapeHtml(ev.user_id)}</span>
            <div style="color:var(--text-muted); font-size:11px;">${escapeHtml(ev.violation_type)}</div>
          </div>
          <div style="text-align:right;">
            <div style="font-weight:700;">Score ${ev.score}</div>
            <div style="color:var(--text-dim); font-size:11px;">${formatDate(ev.timestamp)}</div>
          </div>
        </div>
      `).join('');
  }

  // 5. Session-Wise Stats
  const compBox = $('analyticsSessionComparisonContainer');
  if (compBox) {
    const sessStats = report.session_stats || [];
    compBox.innerHTML = sessStats.length === 0
      ? `<div style="color: var(--text-dim);">No session stats matching filters.</div>`
      : sessStats.map(s => `
        <div style="display:flex; justify-content:space-between; align-items:center; padding:8px 0; border-bottom:1px solid var(--border-subtle); font-size:12px;">
          <div>
            <strong style="color:#fff;">${escapeHtml(s.session_id)}</strong>
            <div style="color:var(--text-dim); font-size:11px;">Subjects: ${s.candidates} &bull; Max Risk: ${s.max_score}</div>
          </div>
          <span class="status-pill online" style="font-size:11px;">${s.count} events</span>
        </div>
      `).join('');
  }

  // 6. Candidate/Subject Breakdown
  const candBox = $('analyticsCandidateStatsContainer');
  if (candBox) {
    const cands = report.candidate_stats || [];
    candBox.innerHTML = cands.length === 0
      ? `<div style="color: var(--text-dim);">No subject stats matching filters.</div>`
      : cands.map(c => `
        <div style="display:flex; justify-content:space-between; align-items:center; padding:8px 0; border-bottom:1px solid var(--border-subtle); font-size:12px;">
          <div>
            <strong style="color:#fff;">${escapeHtml(c.user_id)}</strong>
            <div style="color:var(--text-dim); font-size:11px;">Reviewed: ${c.reviewed}/${c.events} &bull; Max Risk: ${c.max_score}</div>
          </div>
          <span class="status-pill" style="font-size:11px;">${c.events} events</span>
        </div>
      `).join('');
  }
}

function exportAnalyticsCSV() {
  const rows = App.violations || [];
  if (rows.length === 0) {
    showToast('No events available to export for this session.', 'info');
    return;
  }
  const headers = ['id', 'session_id', 'user_id', 'violation_type', 'score', 'status', 'timestamp', 'evidence_path'];
  const csvLines = [headers.join(',')];
  rows.forEach(r => {
    const vals = headers.map(h => `"${String(r[h] ?? '').replace(/"/g, '""')}"`);
    csvLines.push(vals.join(','));
  });
  const blob = new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `guardian_events_${App.currentSession}.csv`;
  link.click();
  showToast(`Exported ${rows.length} events to CSV.`, 'success');
}

// ---------------------------------------------------------------------------
// System Health Widgets (Phase 2)
// ---------------------------------------------------------------------------
function updateSystemHealthWidgets(health, state) {
  if (!health) return;
  const cam = health.camera || {};
  const models = health.models || {};
  const db = health.database || {};
  const ev = health.evidence_storage || {};
  const sys = health.system || {};

  if ($('healthStatusBanner')) {
    $('healthStatusBanner').innerHTML = `System Status: <strong style="color:var(--success);">${escapeHtml((health.status || 'healthy').toUpperCase())}</strong> &bull; Probed at ${formatTime(health.timestamp)}`;
  }

  if ($('shBackendStatus')) {
    $('shBackendStatus').textContent = health.ok ? 'Online (Flask/Waitress)' : 'Degraded';
    $('shBackendStatus').style.color = health.ok ? 'var(--success)' : 'var(--danger)';
  }
  if ($('shUptime')) {
    const up = health.uptime_seconds ?? 0;
    $('shUptime').textContent = up >= 60 ? `${Math.floor(up / 60)}m ${Math.round(up % 60)}s` : `${Math.round(up)}s`;
  }
  if ($('shApiErrors')) {
    $('shApiErrors').textContent = (health.api_errors_count || 0) + (App.clientApiErrors || 0);
  }

  if ($('shCameraStatus')) {
    if (cam.camera_active) {
      $('shCameraStatus').textContent = 'Streaming Active';
      $('shCameraStatus').style.color = 'var(--success)';
    } else if (cam.running) {
      $('shCameraStatus').textContent = `Process Running (${cam.status})`;
      $('shCameraStatus').style.color = 'var(--warning)';
    } else {
      $('shCameraStatus').textContent = cam.status || 'Stopped';
      $('shCameraStatus').style.color = cam.status === 'ERROR' ? 'var(--danger)' : 'var(--text-muted)';
    }
  }
  if ($('shCameraDetail')) {
    $('shCameraDetail').textContent = `PID: ${cam.pid ?? '—'} • Backend: ${cam.camera_backend || '—'} • Restarts: ${cam.restart_count ?? 0}`;
  }

  if ($('shYoloStatus')) {
    const det = models.detector || {};
    const pose = models.pose || {};
    $('shYoloStatus').textContent = det.loaded ? 'Loaded & Active' : (det.exists ? 'Ready on Disk' : 'Missing');
    $('shYoloStatus').style.color = det.loaded ? 'var(--success)' : (det.exists ? 'var(--accent-cyan)' : 'var(--danger)');
    if ($('shYoloDetail')) {
      $('shYoloDetail').textContent = `Detector: ${det.name || 'yolov8s.pt'} • Pose: ${pose.loaded ? 'Loaded' : (pose.exists ? 'Ready' : 'Missing')}`;
    }
  }

  if ($('shClassifierStatus')) {
    const cls = models.classifier || {};
    $('shClassifierStatus').textContent = cls.loaded ? 'Loaded & Active' : (cls.exists ? 'Ready on Disk' : 'Missing');
    $('shClassifierStatus').style.color = cls.loaded ? 'var(--success)' : (cls.exists ? 'var(--accent-cyan)' : 'var(--danger)');
    if ($('shClassifierDetail')) {
      $('shClassifierDetail').textContent = `${cls.name || 'guardian_classifier.pt'} • 6-Class Verifier`;
    }
  }

  if ($('shDbStatus')) {
    $('shDbStatus').textContent = db.connected ? `Connected (SQLite${db.wal_mode ? ' WAL' : ''})` : 'Error';
    $('shDbStatus').style.color = db.connected ? 'var(--success)' : 'var(--danger)';
  }
  if ($('shTotalViolations')) $('shTotalViolations').textContent = db.total_violations ?? '—';
  if ($('shDbSize')) $('shDbSize').textContent = db.size_kb != null ? `${db.size_kb} KB` : '—';

  if ($('shEvidenceDir')) {
    $('shEvidenceDir').textContent = ev.accessible ? 'Available & Writable' : 'Unavailable';
    $('shEvidenceDir').style.color = ev.accessible ? 'var(--success)' : 'var(--danger)';
  }
  if ($('shEvidenceDetail')) {
    $('shEvidenceDetail').textContent = `Files: ${ev.file_count ?? 0} JPGs • Size: ${ev.total_size_mb ?? 0} MB`;
  }

  if ($('shCpuRam')) {
    const cpuTxt = sys.cpu_percent != null ? `${sys.cpu_percent}% CPU` : 'N/A';
    const ramTxt = sys.ram_percent != null ? `${sys.ram_percent}% RAM` : 'N/A';
    $('shCpuRam').textContent = `${cpuTxt} / ${ramTxt}`;
  }
  if ($('shRamDetail')) {
    $('shRamDetail').textContent = sys.ram_used_mb != null ? `System Memory Used: ${sys.ram_used_mb} MB` : 'psutil telemetry';
  }

  if ($('shFpsLatency')) {
    const dfps = cam.display_fps || (state && state.display_fps) || 0;
    const ifps = cam.inference_fps || (state && state.inference_fps) || 0;
    const lat = cam.inference_latency_ms || (state && state.inference_latency_ms) || 0;
    $('shFpsLatency').textContent = dfps > 0 ? `${dfps} FPS / ${lat} ms` : 'Standby';
    if ($('shFpsDetail')) {
      $('shFpsDetail').textContent = `Preview: ${dfps} FPS • Inference: ${ifps} FPS (${lat} ms)`;
    }
  }

  if ($('shDiskStorage')) {
    $('shDiskStorage').textContent = sys.disk_free_gb != null ? `${sys.disk_free_gb} GB Free` : 'N/A';
  }
  if ($('shDiskDetail')) {
    $('shDiskDetail').textContent = sys.disk_total_gb != null ? `${sys.disk_used_percent}% used of ${sys.disk_total_gb} GB total` : 'Disk telemetry';
  }

  if ($('shApiLatency')) {
    const bLat = App.backendLatencyMs ?? '—';
    const dLat = App.dashboardLatencyMs ?? '—';
    const wsTag = App.socketConnected ? 'WS Live' : 'HTTP Poll';
    $('shApiLatency').textContent = `${bLat} ms / ${dLat} ms`;
    if ($('shApiLatencyDetail')) {
      $('shApiLatencyDetail').textContent = `Backend: ${bLat} ms • UI Render: ${dLat} ms (${wsTag})`;
    }
  }

  if ($('shStartupStages')) {
    const st = health.startup_stages || {};
    $('shStartupStages').textContent = `DB: ${st.database || 'READY'} • WS: ${st.realtime_ws || 'READY'}`;
    if ($('shStartupDetail')) {
      $('shStartupDetail').textContent = `Deps: ${st.dependencies || 'READY'} • Models: ${st.models || 'ON_DEMAND'} • Server: ${st.server || 'RUNNING'}`;
    }
  }

  if ($('shServerTimestamp')) {
    $('shServerTimestamp').textContent = formatTime(cam.last_heartbeat || health.timestamp);
  }
  if ($('shBleDevices') && App.stats) {
    $('shBleDevices').textContent = `${App.stats.ble_devices_count ?? 0} Detected`;
  }

  // Diagnostics & Troubleshooting box
  const diagBox = $('healthDiagnosticBox');
  if (diagBox) {
    const issues = [];
    if (!db.connected) issues.push('SQLite database connection failed. Check exam_guardian.db permissions.');
    if (!ev.accessible) issues.push('Evidence directory is inaccessible or not writable.');
    if (cam.last_error) issues.push(`Camera service error: ${cam.last_error}`);
    if (cam.is_black_screen) issues.push('Webcam sensor is delivering black frames (check privacy shutter or press C to switch camera).');
    if (cam.running && !cam.camera_active) issues.push('Camera process is running; waiting for webcam hardware initialization.');
    if (issues.length > 0) {
      diagBox.style.display = 'block';
      diagBox.innerHTML = `<strong>Diagnostics &amp; Troubleshooting:</strong><ul style="margin:6px 0 0 18px;">${issues.map(i => `<li>${escapeHtml(i)}</li>`).join('')}</ul>`;
    } else {
      diagBox.style.display = 'none';
    }
  }
}

// ---------------------------------------------------------------------------
// Initialization & Event Listeners
// ---------------------------------------------------------------------------
function refreshActiveView() {
  fetchDashboardData(true);
  if (App.activeTab === 'sessions') {
    loadSessionsList();
  }
}

function initSocketIO() {
  if (typeof io === 'undefined') return;
  try {
    const socket = io(apiUrl('/'), { transports: ['websocket', 'polling'], withCredentials: true });
    socket.on('connect', () => {
      App.socketConnected = true;
      if (App.pollTimer) {
        clearInterval(App.pollTimer);
        App.pollTimer = setInterval(() => fetchDashboardData(false), 8000);
      }
    });
    socket.on('disconnect', () => {
      App.socketConnected = false;
      if (App.pollTimer) {
        clearInterval(App.pollTimer);
        App.pollTimer = setInterval(() => fetchDashboardData(false), App.pollIntervalMs);
      }
    });
    socket.on('state_update', (state) => {
      if (!state || !state.session_id) return;
      if (App.currentSession !== 'ALL' && state.session_id !== App.currentSession) return;
      const t0 = performance.now();
      App.liveState = state;
      renderLivePeople(state);
      if ($('metricPeopleCount')) $('metricPeopleCount').textContent = state.people_count ?? 0;
      if ($('metricLastUpdate') && state.timestamp) $('metricLastUpdate').textContent = formatTime(state.timestamp);
      App.dashboardLatencyMs = Math.round(performance.now() - t0);
    });
    socket.on('violation_event', (ev) => {
      if (!ev || !ev.session_id) return;
      if (App.currentSession !== 'ALL' && ev.session_id !== App.currentSession) return;
      fetchViolations();
      fetchDashboardData(false);
    });
  } catch (e) {
    console.debug('SocketIO init skipped:', e);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  initNavigation();
  initSocketIO();
  loadSessionsList();

  // Session selector change
  const sessionSelect = $('sessionSelect');
  if (sessionSelect) {
    sessionSelect.addEventListener('change', (e) => {
      handleSessionChange(e.target.value);
    });
  }

  // Refresh now button
  const refreshBtn = $('refreshBtn');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => {
      fetchDashboardData(true);
      loadSessionsList();
      showToast(`Data refreshed for session ${App.currentSession}.`, 'info');
    });
  }

  // Audio alert toggle
  const audioToggle = $('audioToggleBtn');
  if (audioToggle) {
    audioToggle.addEventListener('click', () => {
      App.audioMuted = !App.audioMuted;
      audioToggle.title = App.audioMuted ? 'Unmute Audio Alerts' : 'Mute Audio Alerts';
      audioToggle.style.color = App.audioMuted ? 'var(--text-dim)' : 'var(--accent-cyan)';
      showToast(App.audioMuted ? 'Audio alerts muted' : 'Audio alerts enabled', 'info');
    });
  }

  // Filter handlers
  const filterStatus = $('filterStatus');
  if (filterStatus) filterStatus.addEventListener('change', fetchViolations);

  const filterCategory = $('filterCategory');
  if (filterCategory) filterCategory.addEventListener('change', fetchViolations);

  const searchEvents = $('searchEvents');
  if (searchEvents) {
    searchEvents.addEventListener('input', () => {
      renderViolationsTable(App.violations);
    });
  }

  // Modal lightbox close handlers
  const modalClose = $('lightboxClose');
  if (modalClose) modalClose.addEventListener('click', closeLightbox);

  const modalOverlay = $('lightboxModal');
  if (modalOverlay) {
    modalOverlay.addEventListener('click', (e) => {
      if (e.target === modalOverlay) closeLightbox();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeLightbox();
  });

  // Initial trigger
  fetchDashboardData(true);

  // Start polling
  App.pollTimer = setInterval(() => fetchDashboardData(false), App.pollIntervalMs);
});

function downloadCurrentSessionPDF() {
  const sid = encodeURIComponent(App.currentSession || 'DEMO_SESSION');
  showToast(`Generating audit PDF for session ${App.currentSession}...`, 'info');
  window.open(apiUrl(`/api/report/${sid}/pdf`), '_blank');
}
