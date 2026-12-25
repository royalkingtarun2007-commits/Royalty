/* app.js - Complete frontend controller for ROYALTY Personal AI Agent */

let state = null;
let currentConvId = null;
let currentConv = null;
let currentView = 'chat';
let activeMemTab = 'profile';
let activeHistTab = 'convs';
let activeActFilter = 'all';
let marketDataCache = null;
let portfolioDataCache = null;
let dashSummaryCache = null;
let laptopStatusCache = null;
let startupStatusCache = null;
let desktopWindowsCache = null;

const DESKTOP_TOOL_LABELS = {
  see_screen: 'Inspecting screen...',
  mouse_action: 'Moving cursor / clicking...',
  keyboard_action: 'Typing / keystroke...',
  window_action: 'Managing windows...',
  browser_action: 'Controlling browser...',
  run_desktop_workflow: 'Running workflow...',
  open_app_or_url: 'Opening app / URL...',
  send_whatsapp: 'Sending WhatsApp...',
};
let btcExpanded = false;
let aurora = null;
let currentAudio = null;
let ttsSeq = 0;
let ttsAbortCtrl = null;
let pendingUnlockCleanup = null;
let activeOrderTimer = null;
let isSendingChat = false;
let isSpeaking = false;
let chatAbortCtrl = null;

// Mic & Live Talk state
let isRecording = false;
let spaceHeld = false;
let micStream = null, audioCtx = null, procNode = null, analyser = null, pcmChunks = [], recTimer = null, recStart = 0;
let liveActive = false;
let liveMuted = false;
let livePhase = 'idle'; // idle | listening | thinking | speaking
let liveStream = null, liveCtx = null, liveProc = null, liveSrcRef = null;
let livePreChunks = [], liveUtteranceChunks = [];
let liveSpeechStarted = false, liveSilenceMs = 0, liveNoiseFloor = 0.008;
let liveSpeakCallback = null;
let liveAudioQueue = [], liveStreamEnded = true, liveQueueGen = 0;
let liveGreetBlobUrl = null, liveGreetFetching = false;
let geminiWs = null, geminiMode = false, geminiLiveReady = false, geminiPendingFrames = [];
let geminiPlayCtx = null, geminiPlayNode = null, geminiNextTime = 0, geminiActiveNodes = [];
let geminiSpeakingActive = false, geminiSpeakingTailUntil = 0, geminiBargeHits = 0;
let geminiUserRow = null, geminiAsstRow = null, geminiLastUserText = '';

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtInr = n => n == null ? '—' : '₹' + Number(n).toLocaleString('en-IN', {maximumFractionDigits: 2});

// ---------------- Initialization ----------------
async function init() {
  aurora = new RoyaltyGraphics.AuroraEngine(document.getElementById('auroraCanvas'));
  const wasAwakenedOnly = window.location.search.includes('awakened=1');
  const wasAwakenedCmd = window.location.search.includes('awakened=cmd');
  if ((wasAwakenedOnly || wasAwakenedCmd) && window.history?.replaceState) {
    window.history.replaceState({}, document.title, '/');
  }
  window.addEventListener('online', updateOfflineBanner);
  window.addEventListener('offline', updateOfflineBanner);
  updateOfflineBanner();

  const res = await fetch('/api/state');
  state = await res.json();
  applySettingsToDOM(state.settings);

  RoyaltyGraphics.playTitleSplash(
    state.settings.app_name || 'ROYALTY',
    Boolean(state.settings.low_motion || wasAwakenedCmd),
    () => {
      aurora.ensureLoop();
      if (wasAwakenedOnly) {
        speakText('At your command, Your Majesty! I am right here with you.');
      } else {
        runProactiveCheck(true);
      }
    },
  );

  const urlParams = new URLSearchParams(window.location.search || '');
  const reqCid = urlParams.get('cid');
  if (reqCid && (state.conversations || []).some(c => c.id === reqCid)) {
    await openConversation(reqCid);
  } else if (state.conversations?.length) {
    await openConversation(state.conversations[0].id);
  } else {
    renderChatMessages([]);
  }
  renderAllPanels();

  // Preload Live greeting audio & warm up ROYALTY Live + STT connections immediately on boot
  prefetchLiveGreeting();
  fetch('/api/live/warmup', { method: 'POST' }).catch(() => {});
  refreshTelemetry(false);
  setInterval(() => { if (!document.hidden) refreshTelemetry(false); }, 45000);
  setInterval(() => { if (!document.hidden) runProactiveCheck(false); }, 180000);
  setInterval(() => { if (!document.hidden) pollWakeSync(); }, 2500);
}

async function pollWakeSync() {
  if (isSendingChat || isRecording || isSpeaking || liveActive) return;
  try {
    const r = await fetch('/api/conversations');
    if (!r.ok) return;
    const data = await r.json();
    const list = data.conversations || [];
    if (!list.length || !state) return;
    const prevTop = state.conversations?.[0];
    const nextTop = list[0];
    const changed = !prevTop || prevTop.id !== nextTop.id || prevTop.updated_at !== nextTop.updated_at || prevTop.count !== nextTop.count;
    if (changed) {
      state.conversations = list;
      const sr = await fetch('/api/state');
      if (sr.ok) state = await sr.json();
      if (nextTop.id === currentConvId || !currentConvId) {
        await openConversation(nextTop.id);
      }
      renderAllPanels();
    }
  } catch (_) {}
}

async function runProactiveCheck(isStartup = false) {
  if (!state?.settings?.proactive_alerts) return;
  if (isRecording || currentAudio || isSpeaking) return;
  try {
    const res = await fetch(`/api/proactive?startup=${isStartup ? 1 : 0}`);
    if (!res.ok) return;
    const data = await res.json();
    if (!data.has_updates || !data.message) return;

    // Show a clean ROYALTY proactive briefing card in chat
    const emptyEl = document.querySelector('.empty-chat');
    if (emptyEl && data.alerts?.length) emptyEl.remove();
    if (data.alerts?.length || isStartup) {
      const box = document.getElementById('chatMessages');
      if (box && (!emptyEl || data.alerts?.length)) {
        const card = document.createElement('div');
        card.className = 'msg-row assistant';
        card.innerHTML = `<div class="msg-agent-body" style="border-color:var(--accent-border);">
          <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:4px;">
            <span style="font-size:11px; text-transform:uppercase; letter-spacing:0.08em; color:var(--accent); font-weight:700;">ROYALTY · Proactive Brief</span>
            <button class="btn btn-sm">Speak</button>
          </div>
          <p>${esc(data.message)}</p>
        </div>`;
        card.querySelector('button').onclick = () => speakText(data.speak_text || data.message);
        box.appendChild(card);
        scrollChat();
      }
      document.getElementById('voiceHint').textContent = data.alerts?.length ? data.alerts[0].text : '';
    }

    if (!liveActive && !isSpeaking && !isSendingChat && state.settings.speak_replies && data.speak_text) {
      speakText(data.speak_text);
    }
  } catch (_) {}
}

function updateOfflineBanner() {
  document.getElementById('offlineBanner').classList.toggle('show', !navigator.onLine);
}

function _normBackdrop(b) {
  const s = String(b || 'cosmic').toLowerCase();
  if (s === 'aurora' || s === 'dots' || s === 'lines' || s === 'plain') return 'cosmic';
  return ['cosmic', 'nature', 'ocean', 'royal'].includes(s) ? s : 'cosmic';
}

function applySettingsToDOM(cfg) {
  if (!cfg) return;
  const bd = _normBackdrop(cfg.backdrop);
  const fnt = ['sovereign', 'modern', 'editorial', 'cyber'].includes(cfg.font_style) ? cfg.font_style : 'sovereign';
  document.documentElement.setAttribute('data-theme', cfg.theme || 'dark');
  document.documentElement.setAttribute('data-text-size', cfg.text_size || 'normal');
  document.body.setAttribute('data-backdrop', bd);
  document.body.setAttribute('data-font', fnt);
  document.body.classList.toggle('low-motion', !!cfg.low_motion);
  document.body.classList.toggle('recording-mode', !!cfg.recording_mode);
  document.body.classList.toggle('privacy-on', !!cfg.privacy_mode);
  document.getElementById('demoBanner').classList.toggle('show', !!cfg.demo_mode);
  document.getElementById('brandAppName').textContent = cfg.app_name || 'ROYALTY';
  document.getElementById('appShell').classList.toggle('today-hidden', !cfg.today_panel_open);

  document.getElementById('speakToggleBtn').classList.toggle('on', !!cfg.speak_replies);
  document.getElementById('privacyBtn').classList.toggle('on', !!cfg.privacy_mode);
  const deskBtn = document.getElementById('desktopToggleBtn');
  if (deskBtn) {
    const deskOn = cfg.desktop_control_enabled !== false;
    deskBtn.classList.toggle('on', deskOn);
    deskBtn.title = deskOn
      ? 'Desktop Control ON (Cursor/Keyboard/Vision · Move cursor to 0,0 top-left failsafe to abort)'
      : 'Desktop Control OFF (Click to enable cursor, keyboard & screen automation)';
  }

  const modeSel = document.getElementById('modeSelect');
  if (modeSel && !modeSel.dataset.touched) modeSel.value = cfg.default_mode || 'fast';
  updateBestOptionLabel();

  if (aurora) {
    aurora.configure({
      staticMode: !!(cfg.low_motion || cfg.recording_mode),
      light: cfg.theme === 'light',
      privacy: !!cfg.privacy_mode,
      backdrop: bd,
    });
  }
}

function updateBestOptionLabel() {
  const nv = state?.usage?.pools?.nvidia;
  const opt = document.getElementById('bestOpt');
  if (opt && nv) opt.textContent = `Best (${nv.left} NVIDIA left)`;
}

function renderAllPanels() {
  renderSidebarConvs();
  renderFirstRunChecklist();
  renderTodayPanel();
  if (currentView === 'home') renderHomeDashboard();
  if (currentView === 'history') renderHistoryView();
  if (currentView === 'memory') renderMemoryView();
  if (currentView === 'brains') {
    if (activeBrainsTab === 'evolution') renderEvolutionView();
    else renderBrainsView();
  }
  if (currentView === 'automations') {
    if (activeAutoTab === 'outreach') renderOutreachView();
    else if (activeAutoTab === 'jobs') renderJobsView();
    else renderAttendanceView();
  }
  if (currentView === 'settings') renderSettingsView();
}

// ---------------- Navigation & Shell ----------------
let activeAutoTab = 'outreach';
let activeBrainsTab = 'providers';

function switchAutoTab(tab) {
  activeAutoTab = ['outreach', 'jobs', 'attendance'].includes(tab) ? tab : 'outreach';
  document.getElementById('autoTabOutreach')?.classList.toggle('active', activeAutoTab === 'outreach');
  document.getElementById('autoTabJobs')?.classList.toggle('active', activeAutoTab === 'jobs');
  document.getElementById('autoTabAttendance')?.classList.toggle('active', activeAutoTab === 'attendance');
  document.getElementById('view-outreach')?.classList.toggle('active', activeAutoTab === 'outreach');
  document.getElementById('view-jobs')?.classList.toggle('active', activeAutoTab === 'jobs');
  document.getElementById('view-attendance')?.classList.toggle('active', activeAutoTab === 'attendance');
  if (activeAutoTab === 'outreach') renderOutreachView();
  else if (activeAutoTab === 'jobs') renderJobsView();
  else renderAttendanceView();
}

function switchBrainsTab(tab) {
  activeBrainsTab = tab === 'evolution' ? 'evolution' : 'providers';
  document.getElementById('brainsTabProviders')?.classList.toggle('active', activeBrainsTab === 'providers');
  document.getElementById('brainsTabEvolution')?.classList.toggle('active', activeBrainsTab === 'evolution');
  document.getElementById('view-brains-providers')?.classList.toggle('active', activeBrainsTab === 'providers');
  document.getElementById('view-evolution')?.classList.toggle('active', activeBrainsTab === 'evolution');
  if (activeBrainsTab === 'evolution') renderEvolutionView();
  else refreshBrains();
}

function switchView(view) {
  closeConvMenu();
  if (view === 'outreach' || view === 'jobs' || view === 'attendance') {
    activeAutoTab = view;
    view = 'automations';
  } else if (view === 'evolution') {
    activeBrainsTab = 'evolution';
    view = 'brains';
  }
  currentView = view;
  document.querySelectorAll('.nav-item[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + view));
  document.getElementById('appShell').classList.remove('mobile-nav-open');

  if (view === 'home') {
    refreshDashboard();
    renderHomeDashboard();
  } else if (view === 'automations') {
    switchAutoTab(activeAutoTab);
  } else if (view === 'history') {
    renderHistoryView();
  } else if (view === 'memory') {
    renderMemoryView();
  } else if (view === 'brains') {
    switchBrainsTab(activeBrainsTab);
  } else if (view === 'settings') {
    refreshStartupStatus();
    renderSettingsView();
  }
}

function toggleSidebar() {
  document.getElementById('appShell').classList.toggle('sidebar-collapsed');
}

function toggleTodayPanel() {
  const shell = document.getElementById('appShell');
  if (window.innerWidth <= 1180) {
    shell.classList.toggle('today-drawer-open');
  } else {
    toggleSetting('today_panel_open');
  }
}

async function toggleSetting(key) {
  const next = !state.settings[key];
  await updateSettings({ [key]: next });
}

function toggleTheme() {
  updateSettings({ theme: state.settings.theme === 'dark' ? 'light' : 'dark' });
}

function toggleSpeakReplies() {
  const next = !state.settings.speak_replies;
  if (!next) stopSpeaking();
  updateSettings({ speak_replies: next });
}

function toggleDesktopControl() {
  const next = !(state.settings.desktop_control_enabled !== false);
  updateSettings({ desktop_control_enabled: next });
}

function setActionStatusPill(toolName, active) {
  const pill = document.getElementById('actionStatusPill');
  const txt = document.getElementById('actionStatusText');
  if (!pill || !txt) return;
  if (!active || !toolName) {
    pill.style.display = 'none';
    return;
  }
  txt.textContent = DESKTOP_TOOL_LABELS[toolName] || `Running ${toolName}...`;
  pill.style.display = 'inline-flex';
}

async function desktopWindowAction(action, target = '') {
  try {
    setActionStatusPill('window_action', true);
    const res = await fetch('/api/desktop/window_action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, target }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.status === 'ok') {
      await refreshDashboard();
    } else if (data.error) {
      await showDialogModal({ title: 'Desktop Control', message: data.error, confirmText: 'OK', showCancel: false });
    }
  } finally {
    setActionStatusPill('', false);
  }
}

async function updateSettings(patch) {
  const merged = { ...state.settings, ...patch };
  const res = await fetch('/api/settings', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ settings: merged }),
  });
  const data = await res.json();
  state.settings = data.settings;
  applySettingsToDOM(state.settings);
  if ('voice_name' in patch || 'voice_speed' in patch) prefetchLiveGreeting(true);
  if ('demo_mode' in patch) {
    const s = await (await fetch('/api/state')).json();
    state = s;
    if (state.conversations.length) await openConversation(state.conversations[0].id);
    await refreshDashboard();
  }
  renderAllPanels();
}

// ---------------- Conversations ----------------
function dayBucket(iso) {
  if (!iso) return 'Older';
  const d = iso.slice(0, 10);
  const now = new Date();
  const today = now.toISOString().slice(0, 10);
  const yest = new Date(now - 86400000).toISOString().slice(0, 10);
  const weekAgo = new Date(now - 7 * 86400000).toISOString().slice(0, 10);
  if (d === today) return 'Today';
  if (d === yest) return 'Yesterday';
  if (d >= weekAgo) return 'Last 7 days';
  return 'Older';
}

let _openMenuConvId = null;

function renderSidebarConvs() {
  const box = document.getElementById('sidebarConvs');
  const convs = state?.conversations || [];
  if (!convs.length) {
    box.innerHTML = '<div style="font-size:12px; color:var(--muted); padding:6px;">No saved chats yet.</div>';
    return;
  }
  const buckets = { Pinned: [] };
  const dayBuckets = { Today: [], Yesterday: [], 'Last 7 days': [], Older: [] };
  for (const c of convs) {
    const grp = (c.group || '').trim();
    if (c.pinned) {
      buckets.Pinned.push(c);
    } else if (grp) {
      (buckets[grp] = buckets[grp] || []).push(c);
    } else {
      dayBuckets[dayBucket(c.updated_at)].push(c);
    }
  }
  const sections = { ...buckets, ...dayBuckets };
  let html = '';
  for (const [label, items] of Object.entries(sections)) {
    if (!items.length) continue;
    html += `<div class="conv-group-lbl">${esc(label)}</div>`;
    for (const c of items.slice(0, 14)) {
      const isMenuOpen = _openMenuConvId === c.id;
      html += `<div class="conv-item ${c.id === currentConvId ? 'active' : ''} ${isMenuOpen ? 'menu-open' : ''}" data-cid="${esc(c.id)}" onclick="openConversation('${esc(c.id)}')">
        <span class="conv-item-title">${esc(c.title)}</span>
        <button class="conv-more-btn" title="Modify chat" aria-label="Chat options" onclick="toggleConvMenu(event, '${esc(c.id)}')">&#8943;</button>
      </div>`;
    }
  }
  box.innerHTML = html;
}

function closeConvMenu() {
  _openMenuConvId = null;
  const menu = document.getElementById('convCtxMenu');
  if (menu) menu.classList.remove('show');
  document.querySelectorAll('.conv-item.menu-open').forEach(el => el.classList.remove('menu-open'));
}

function toggleConvMenu(ev, cid) {
  ev.stopPropagation();
  if (_openMenuConvId === cid) {
    closeConvMenu();
    return;
  }
  const conv = (state?.conversations || []).find(c => c.id === cid);
  if (!conv) return;
  _openMenuConvId = cid;
  renderSidebarConvs();

  const menu = document.getElementById('convCtxMenu');
  if (!menu) return;
  menu.innerHTML = `
    <button class="conv-ctx-item" onclick="closeConvMenu(); openConvNewWindow('${esc(cid)}')"><span>Open in new window</span><span class="conv-ctx-kbd">O</span></button>
    <button class="conv-ctx-item" onclick="closeConvMenu(); pinConv('${esc(cid)}', ${!conv.pinned})"><span>${conv.pinned ? 'Unpin' : 'Pin'}</span><span class="conv-ctx-kbd">P</span></button>
    <button class="conv-ctx-item" onclick="closeConvMenu(); renameConv('${esc(cid)}', '${esc(conv.title)}')"><span>Rename</span><span class="conv-ctx-kbd">R</span></button>
    <button class="conv-ctx-item" onclick="closeConvMenu(); copyConvLink('${esc(cid)}')"><span>Copy link</span><span class="conv-ctx-kbd">C</span></button>
    <div class="conv-ctx-sep"></div>
    <button class="conv-ctx-item" onclick="closeConvMenu(); moveConvToGroup('${esc(cid)}')"><span>Move to group</span><span class="conv-ctx-kbd">&rsaquo;</span></button>
    <button class="conv-ctx-item" onclick="closeConvMenu(); window.open('/api/conversations/${encodeURIComponent(cid)}/export?fmt=md','_blank')"><span>Export Markdown</span><span class="conv-ctx-kbd">E</span></button>
    <div class="conv-ctx-sep"></div>
    <button class="conv-ctx-item danger" onclick="closeConvMenu(); deleteConv('${esc(cid)}')"><span>Delete</span><span class="conv-ctx-kbd">Backspace</span></button>
  `;

  const rect = ev.currentTarget.getBoundingClientRect();
  const left = Math.min(window.innerWidth - 228, rect.right + 8);
  const top = Math.min(window.innerHeight - 280, Math.max(8, rect.top - 4));
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  menu.classList.add('show');
}

function openConvNewWindow(cid) {
  window.open(`${window.location.origin}/?cid=${encodeURIComponent(cid)}`, '_blank', 'width=1180,height=780');
}

async function copyConvLink(cid) {
  const url = `${window.location.origin}/?cid=${encodeURIComponent(cid)}`;
  try {
    await navigator.clipboard.writeText(url);
    const hint = document.getElementById('voiceHint');
    if (hint) hint.textContent = 'Copied conversation link to clipboard.';
  } catch (_) {}
}

async function moveConvToGroup(cid) {
  const conv = (state?.conversations || []).find(c => c.id === cid);
  const group = await showDialogModal({
    title: 'Move chat to group',
    message: 'Enter a group or project name (leave empty to remove from group):',
    inputValue: conv?.group || '',
    inputPlaceholder: 'e.g. Lead Router, Jobs, Work',
    confirmLabel: 'Save group',
  });
  if (group === null || group === undefined) return;
  await fetch(`/api/conversations/${encodeURIComponent(cid)}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ group }),
  });
  state.conversations = (await (await fetch('/api/conversations')).json()).conversations;
  renderAllPanels();
}

window.addEventListener('click', ev => {
  if (_openMenuConvId && !ev.target.closest?.('#convCtxMenu') && !ev.target.closest?.('.conv-more-btn')) {
    closeConvMenu();
  }
});

async function startNewChat() {
  if (liveActive) await stopLiveConversation();
  currentConvId = null;
  currentConv = null;
  document.getElementById('topConvTitle').textContent = 'New conversation';
  switchView('chat');
  renderSidebarConvs();
  renderChatMessages([]);
  const inp = document.getElementById('chatInput');
  if (inp) inp.focus();
}

async function openConversation(cid) {
  const res = await fetch(`/api/conversations/${encodeURIComponent(cid)}`);
  if (!res.ok) return;
  const data = await res.json();
  currentConvId = cid;
  currentConv = data.conversation;
  document.getElementById('topConvTitle').textContent = currentConv.title || 'Conversation';
  switchView('chat');
  renderSidebarConvs();
  renderChatMessages(currentConv.messages || []);
}

// ---------------- Safe Markdown ----------------
function renderMarkdown(md) {
  let text = esc(md || '');
  text = text.replace(/```([\s\S]*?)```/g, (_, code) => `<pre><code>${code.trim()}</code></pre>`);
  text = text.replace(/`([^`\n]+)`/g, '<code>$1</code>');
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, lbl, u) => `<a href="${u}" target="_blank" rel="noopener noreferrer">${lbl}</a>`);
  text = text.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, (_, pre, u) => `${pre}<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);
  text = text.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  text = text.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');

  const lines = text.split('\n');
  let html = '', inUl = false, inOl = false;
  for (const raw of lines) {
    const line = raw.trim();
    if (/^[-*]\s+/.test(line)) {
      if (inOl) { html += '</ol>'; inOl = false; }
      if (!inUl) { html += '<ul>'; inUl = true; }
      html += `<li>${line.replace(/^[-*]\s+/, '')}</li>`;
    } else if (/^\d+\.\s+/.test(line)) {
      if (inUl) { html += '</ul>'; inUl = false; }
      if (!inOl) { html += '<ol>'; inOl = true; }
      html += `<li>${line.replace(/^\d+\.\s+/, '')}</li>`;
    } else {
      if (inUl) { html += '</ul>'; inUl = false; }
      if (inOl) { html += '</ol>'; inOl = false; }
      if (line.startsWith('### ')) html += `<p><strong>${line.slice(4)}</strong></p>`;
      else if (line.startsWith('## ')) html += `<p><strong>${line.slice(3)}</strong></p>`;
      else if (line) html += `<p>${line}</p>`;
    }
  }
  if (inUl) html += '</ul>';
  if (inOl) html += '</ol>';
  return html || '<p></p>';
}

// ---------------- Chat Rendering & Action Cards ----------------
function renderFirstRunChecklist() {
  const card = document.getElementById('firstRunCard');
  const chk = state?.checklist;
  const micTested = localStorage.getItem('royalty_mic_tested') === '1';
  if (!chk || chk.dismissed || (chk.keys_ready && chk.profile_ready && micTested && chk.tried_question)) {
    card.style.display = 'none';
    return;
  }
  card.style.display = 'block';
  card.innerHTML = `<div style="display:flex; justify-content:space-between; align-items:center;">
    <strong>Getting started</strong>
    <button class="btn btn-sm" onclick="updateSettings({checklist_dismissed:true})">Dismiss</button>
  </div>
  <div class="check-grid">
    <div class="check-step ${chk.keys_ready ? 'done' : ''}" onclick="switchView('brains')" style="cursor:pointer;">${chk.keys_ready ? '&#10003;' : '&#9675;'} AI brain keys</div>
    <div class="check-step ${chk.profile_ready ? 'done' : ''}" onclick="switchView('memory')" style="cursor:pointer;">${chk.profile_ready ? '&#10003;' : '&#9675;'} Fill your profile</div>
    <div class="check-step ${micTested ? 'done' : ''}">${micTested ? '&#10003;' : '&#9675;'} Test microphone</div>
    <div class="check-step ${chk.tried_question ? 'done' : ''}">${chk.tried_question ? '&#10003;' : '&#9675;'} Try a question</div>
  </div>`;
}

function renderChatMessages(msgs) {
  const box = document.getElementById('chatMessages');
  box.innerHTML = '';
  if (!msgs || !msgs.length) {
    const hr = new Date().getHours();
    const tod = hr < 12 ? 'Good Morning' : (hr < 17 ? 'Good Afternoon' : 'Good Evening');
    const rawName = (state?.memory?.profile?.name || 'Tarun').trim();
    const firstName = rawName.split(/\s+/)[0] || 'Tarun';
    box.innerHTML = `<div class="empty-chat">
      <div class="hero-eyebrow">WELCOME BACK</div>
      <h2 class="hero-greeting">${tod}, <span class="hero-name">${esc(firstName)}</span></h2>
      <div class="hero-sub">YOUR COMMAND CENTER IS READY</div>
      <div class="hero-action-grid">
        <button class="hero-action-card" onclick="sendMessage('Summarize my unread mails and tell me what needs a reply', {allowSpeak:false})">
          <div class="hero-card-ico"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg></div>
          <div class="hero-card-text"><div class="hero-card-title">Summarize</div><div class="hero-card-desc">Inbox &amp; urgent brief</div></div>
          <span class="hero-card-arr">&rarr;</span>
        </button>
        <button class="hero-action-card" onclick="sendMessage('What tasks are due today and help me plan my day?', {allowSpeak:false})">
          <div class="hero-card-ico"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg></div>
          <div class="hero-card-text"><div class="hero-card-title">Plan my day</div><div class="hero-card-desc">Tasks &amp; schedule</div></div>
          <span class="hero-card-arr">&rarr;</span>
        </button>
        <button class="hero-action-card" onclick="sendMessage('Check my unread mails and tell me what needs a reply', {allowSpeak:false})">
          <div class="hero-card-ico"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M22 6l-10 7L2 6"/></svg></div>
          <div class="hero-card-text"><div class="hero-card-title">Check mail</div><div class="hero-card-desc">Stay updated</div></div>
          <span class="hero-card-arr">&rarr;</span>
        </button>
        <button class="hero-action-card" onclick="sendMessage('Check my laptop battery, CPU, RAM and disk', {allowSpeak:false})">
          <div class="hero-card-ico"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg></div>
          <div class="hero-card-text"><div class="hero-card-title">Open apps</div><div class="hero-card-desc">System &amp; quick launch</div></div>
          <span class="hero-card-arr">&rarr;</span>
        </button>
      </div>
      <div class="hero-divider">AI &middot; POWERED BY ROYALTY</div>
      <p class="hero-hint">Type <strong>qwertyuiop</strong> anywhere on your laptop to open the Wake HUD and say <strong>Arise</strong>, or hold Space / Mic below.</p>
      <div class="quick-chips">
        <button class="quick-chip" onclick="sendMessage('Look at my screen right now and tell me what is open', {allowSpeak:false})">See my screen</button>
        <button class="quick-chip" onclick="sendMessage('Open YouTube in the browser', {allowSpeak:false})">Open YouTube</button>
        <button class="quick-chip" onclick="sendMessage('List all open windows on my laptop', {allowSpeak:false})">Window list</button>
        <button class="quick-chip" onclick="sendMessage('How is Bitcoin looking right now?', {allowSpeak:false})">BTC update</button>
        <button class="quick-chip" onclick="switchView('memory'); activeMemTab='contacts'; renderMemoryView()">WhatsApp contacts</button>
        <button class="quick-chip" onclick="switchView('home')">Command home</button>
      </div>
    </div>`;
    return;
  }

  msgs.forEach((m, idx) => {
    const prevUser = idx > 0 && msgs[idx - 1].role === 'user' ? msgs[idx - 1].content : '';
    appendMessageDOM(m, prevUser);
  });
  if (state?.pending_order) appendOrderCardDOM(state.pending_order);
  scrollChat();
}

function appendMessageDOM(m, prevUserPrompt = '') {
  const box = document.getElementById('chatMessages');
  const row = document.createElement('div');
  row.className = `msg-row ${m.role}`;

  if (m.role === 'user') {
    const b = document.createElement('div');
    b.className = 'msg-user-bubble';
    b.textContent = m.content;
    row.appendChild(b);
    box.appendChild(row);
    return row;
  }

  const body = document.createElement('div');
  body.className = 'msg-agent-body';
  body.innerHTML = renderMarkdown(m.content);
  row.appendChild(body);

  // M3 RSI gauge next to market report answers
  if (m.market_data && m.market_data.rsi14 != null) {
    const gCard = document.createElement('div');
    gCard.className = 'card';
    gCard.style.padding = '10px 14px';
    gCard.innerHTML = RoyaltyGraphics.renderRSIGauge(m.market_data.rsi14, state?.settings?.privacy_mode);
    row.appendChild(gCard);
  }

  // Chips row: brain + elapsed + clickable tool chips + actions
  const chipBar = document.createElement('div');
  chipBar.className = 'chip-bar';
  const provLabel = m.provider === 'gemini-live' ? 'royalty-live' : m.provider;
  if (provLabel) chipBar.innerHTML += `<span class="pill accent">${esc(provLabel)}</span>`;
  if (m.elapsed_s != null) chipBar.innerHTML += `<span class="pill mono">${m.elapsed_s}s</span>`;

  const toolDrawer = document.createElement('div');
  toolDrawer.className = 'tool-detail';
  toolDrawer.style.display = 'none';

  for (const t of (m.tools || [])) {
    const tc = document.createElement('button');
    tc.className = 'tool-chip';
    tc.textContent = `${t.name} (${t.status || 'ok'})`;
    tc.onclick = () => {
      if (toolDrawer.style.display === 'none' || toolDrawer.dataset.tool !== t.name) {
        toolDrawer.dataset.tool = t.name;
        toolDrawer.textContent = `INPUT:\n${JSON.stringify(t.args, null, 2)}\n\nRESULT:\n${JSON.stringify(t.result, null, 2)}`;
        toolDrawer.style.display = 'block';
      } else {
        toolDrawer.style.display = 'none';
      }
    };
    chipBar.appendChild(tc);
  }

  const actDiv = document.createElement('div');
  actDiv.className = 'msg-actions';
  const copyB = document.createElement('button');
  copyB.className = 'btn btn-sm'; copyB.textContent = 'Copy';
  copyB.onclick = () => { navigator.clipboard.writeText(m.content || ''); copyB.textContent = 'Copied'; setTimeout(() => copyB.textContent = 'Copy', 1200); };
  const spkB = document.createElement('button');
  spkB.className = 'btn btn-sm'; spkB.textContent = 'Speak';
  spkB.onclick = () => speakText(m.content || '');
  actDiv.appendChild(copyB);
  actDiv.appendChild(spkB);
  if (prevUserPrompt) {
    const retB = document.createElement('button');
    retB.className = 'btn btn-sm'; retB.textContent = 'Retry stronger';
    retB.onclick = () => sendMessage(prevUserPrompt, { retry_stronger: true });
    actDiv.appendChild(retB);
  }
  chipBar.appendChild(actDiv);
  row.appendChild(chipBar);
  row.appendChild(toolDrawer);

  // Second-opinion note
  if (m.review) {
    appendReviewNode(row, m.review);
  }

  // Tidy Sources list
  if (m.sources && m.sources.length) {
    const sBox = document.createElement('div');
    sBox.className = 'sources-box';
    sBox.innerHTML = `<div style="font-weight:600; font-size:11.5px; color:var(--muted); margin-bottom:4px;">Sources</div>` +
      m.sources.map(s => `<div style="margin-bottom:3px;"><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a> ${s.meta ? `<span style="color:var(--muted); font-size:11px;">· ${esc(s.meta)}</span>` : ''}</div>`).join('');
    row.appendChild(sBox);
  }

  // Mail Draft Preview Card (Section 10)
  if (m.draft_preview) {
    const dp = m.draft_preview;
    const mc = document.createElement('div');
    mc.className = 'mail-card';
    mc.innerHTML = `<div style="font-weight:700; margin-bottom:6px;">Mail Draft Preview</div>
      <div style="font-size:12.5px; margin-bottom:4px;"><span style="color:var(--muted);">To:</span> <span class="${state?.settings?.privacy_mode ? 'privacy-sensitive' : ''}">${esc(dp.to)}</span></div>
      <div style="font-size:12.5px; margin-bottom:8px;"><span style="color:var(--muted);">Subject:</span> <span class="${state?.settings?.privacy_mode ? 'privacy-sensitive' : ''}">${esc(dp.subject)}</span></div>
      <textarea class="draft-body" rows="4" style="width:100%; margin-bottom:8px;">${esc(dp.body)}</textarea>
      <div style="display:flex; gap:8px;">
        <button class="btn btn-primary btn-sm">Send</button>
        <button class="btn btn-sm">Discard</button>
      </div>`;
    const [sendDraftBtn, discBtn] = mc.querySelectorAll('button');
    sendDraftBtn.onclick = async () => {
      const bodyTxt = mc.querySelector('.draft-body').value;
      const r = await fetch('/api/mail/send', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ to: dp.to, subject: dp.subject, body: bodyTxt, reply_to_id: dp.reply_to_id }),
      });
      const out = await r.json();
      if (r.ok) {
        mc.classList.add('sent');
        mc.innerHTML = `<div style="font-weight:700; color:var(--success);">Mail Sent${out.simulated ? ' (Simulated)' : ''}</div>
          <div style="font-size:12.5px;">To: ${esc(dp.to)} · Subject: ${esc(dp.subject)}</div>
          <a href="https://mail.google.com/mail/u/0/#sent" target="_blank" rel="noopener noreferrer" style="font-size:12px;">Open in Gmail</a>`;
      } else {
        await showDialogModal({ title: 'Mail error', message: out.error || 'Failed to send.', confirmLabel: 'OK', hideCancel: true });
      }
    };
    discBtn.onclick = () => mc.remove();
    row.appendChild(mc);
  }

  // Sent Mail Receipt Card
  if (m.sent_receipt) {
    const sr = m.sent_receipt;
    const rc = document.createElement('div');
    rc.className = 'mail-card sent';
    rc.innerHTML = `<div style="font-weight:700; color:var(--success);">Mail Sent · ${esc(sr.time)}</div>
      <div style="font-size:12.5px; margin-top:4px;"><span class="${state?.settings?.privacy_mode ? 'privacy-sensitive' : ''}">To: ${esc(sr.to)} · ${esc(sr.subject)}</span></div>
      <a href="https://mail.google.com/mail/u/0/#sent" target="_blank" rel="noopener noreferrer" style="font-size:12px; color:var(--accent);">Open in Gmail</a>`;
    row.appendChild(rc);
  }

  box.appendChild(row);
  return row;
}

function appendReviewNode(parentRow, rv) {
  if (!rv || rv.status !== 'ok') return;
  const line = document.createElement('div');
  line.className = `review-line ${rv.ok ? 'ok' : 'warn'}`;
  line.innerHTML = rv.ok
    ? `&#10003; Checked by ${esc(rv.reviewer)}: no problems found`
    : `&#9888; Second opinion (${esc(rv.reviewer)}): ${rv.issues.length} issue(s) — click to view`;
  parentRow.appendChild(line);
  if (!rv.ok && rv.issues?.length) {
    const box = document.createElement('div');
    box.className = 'review-issues';
    box.style.display = 'none';
    box.innerHTML = `<ul>${rv.issues.map(i => `<li>${esc(i)}</li>`).join('')}</ul>`;
    line.onclick = () => { box.style.display = box.style.display === 'none' ? 'block' : 'none'; };
    parentRow.appendChild(box);
  }
}

// O1 Countdown Ring Order / Laptop Gate Card
function appendOrderCardDOM(pending) {
  if (!pending) return;
  if (activeOrderTimer) { clearInterval(activeOrderTimer); activeOrderTimer = null; }
  const box = document.getElementById('chatMessages');
  const card = document.createElement('div');
  card.className = 'order-card';
  const isLaptop = pending.kind === 'laptop';
  const simPrefix = pending.simulated ? 'Simulated · ' : '';
  const totalSec = pending.expires_in || 120;
  let rem = totalSec;
  const C = 2 * Math.PI * 16;

  card.innerHTML = `<div class="order-top">
    <div>
      <span class="pill warn">${isLaptop ? 'Laptop command — confirmation required' : simPrefix + 'Not placed yet'}</span>
      <div style="font-weight:700; margin-top:6px;">${esc(pending.summary)}</div>
      <div style="font-size:12px; color:var(--muted); margin-top:2px;">${isLaptop ? 'Destructive or elevated system command gate — type YES to execute' : simPrefix + 'Per-order cap: ₹' + esc(pending.cap_inr)}</div>
    </div>
    <div style="text-align:center; flex-shrink:0;">
      <svg width="42" height="42" viewBox="0 0 40 40">
        <circle cx="20" cy="20" r="16" fill="none" stroke="var(--border)" stroke-width="3"/>
        <circle class="o1-ring" cx="20" cy="20" r="16" fill="none" stroke="var(--warning)" stroke-width="3"
          stroke-dasharray="${C.toFixed(1)}" stroke-dashoffset="0" transform="rotate(-90 20 20)"/>
      </svg>
      <div class="mono o1-sec" style="font-size:11px; color:var(--warning);">${rem}s</div>
    </div>
  </div>
  <div style="display:flex; gap:8px; margin-top:10px; align-items:center; flex-wrap:wrap;">
    <input class="o1-input" placeholder="Type YES to confirm" style="width:165px;" />
    <button class="btn btn-warn o1-place" disabled>${isLaptop ? 'Run command' : 'Place order'}</button>
    <button class="btn btn-sm o1-cancel">Cancel</button>
  </div>`;

  const inp = card.querySelector('.o1-input');
  const placeBtn = card.querySelector('.o1-place');
  const cancelBtn = card.querySelector('.o1-cancel');
  const ring = card.querySelector('.o1-ring');
  const secLbl = card.querySelector('.o1-sec');

  inp.oninput = () => { placeBtn.disabled = inp.value.trim() !== 'YES'; };

  activeOrderTimer = setInterval(() => {
    rem -= 1;
    if (rem <= 0) {
      clearInterval(activeOrderTimer); activeOrderTimer = null;
      card.classList.add('expired');
      placeBtn.disabled = true; inp.disabled = true;
      secLbl.textContent = 'Expired';
      ring.style.strokeDashoffset = C.toFixed(1);
      card.querySelector('.pill').textContent = 'Expired — cannot be used';
      return;
    }
    secLbl.textContent = `${rem}s`;
    ring.style.strokeDashoffset = (C * (1 - rem / totalSec)).toFixed(1);
  }, 1000);

  placeBtn.onclick = async () => {
    clearInterval(activeOrderTimer); activeOrderTimer = null;
    const res = await fetch('/api/order/confirm', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: pending.token, confirmation: inp.value.trim(), cancel: false }),
    });
    const out = await res.json();
    if (res.ok && out.status === 'executed') {
      const r = out.result || {};
      const ok = isLaptop ? r.status === 'ok' : r.status === 'placed';
      card.classList.add(ok ? 'placed' : 'expired');
      const title = isLaptop
        ? (ok ? 'Laptop Command Executed' : 'Laptop Command Error')
        : `${r.simulated ? 'Simulated · ' : ''}${ok ? 'Order Placed' : 'Order Error / Unknown'}`;
      card.innerHTML = `<div style="font-weight:700; color:${ok ? 'var(--success)' : 'var(--danger)'};">${title}</div>
      <div class="mono" style="font-size:12px; margin-top:4px;">${esc(JSON.stringify(r))}</div>`;
    } else {
      card.innerHTML = `<div style="color:var(--danger); font-weight:700;">${esc(out.error || (isLaptop ? 'Could not execute laptop command.' : 'Could not place order. Check the CoinDCX app.'))}</div>`;
    }
  };

  cancelBtn.onclick = async () => {
    clearInterval(activeOrderTimer); activeOrderTimer = null;
    await fetch('/api/order/confirm', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: pending.token, cancel: true }),
    });
    card.classList.add('expired');
    card.innerHTML = `<div style="color:var(--muted);">${isLaptop ? 'Laptop command cancelled.' : 'Order cancelled.'}</div>`;
  };

  box.appendChild(card);
}

// ---------------- Gemini Composer Controls (Send / Stop / Direct Voice / Live Talk) ----------------
function updateComposerActionButton() {
  const sendBtn = document.getElementById('sendBtn');
  const arrow = document.getElementById('sendIconArrow');
  const stopSq = document.getElementById('sendIconStop');
  if (!sendBtn || !arrow || !stopSq) return;
  const busy = isSendingChat || isSpeaking;
  arrow.style.display = busy ? 'none' : 'block';
  stopSq.style.display = busy ? 'block' : 'none';
  sendBtn.classList.toggle('stopping', busy);
  sendBtn.disabled = false;
  sendBtn.title = busy ? 'Stop response & voice' : 'Send message';
}

function onSendOrStopClick() {
  if (isSendingChat || isSpeaking) {
    stopAllOutput();
  } else {
    sendFromInput();
  }
}

function stopAllOutput() {
  if (chatAbortCtrl) {
    try { chatAbortCtrl.abort(); } catch (_) {}
    chatAbortCtrl = null;
  }
  isSendingChat = false;
  _flushGeminiPlayback();
  if (geminiWs && geminiWs.readyState === WebSocket.OPEN) {
    try { geminiWs.send(JSON.stringify({ type: 'audio_stream_end' })); } catch (_) {}
  }
  stopSpeaking();
  const slot = document.getElementById('liveTrackerSlot');
  if (slot) slot.innerHTML = '';
  document.getElementById('voiceHint').textContent = 'Stopped.';
  updateComposerActionButton();
  if (liveActive) {
    setTimeout(() => {
      if (liveActive && !isSendingChat && !isSpeaking) {
        setLivePhase('listening', 'ROYALTY Live · Listening...');
      }
    }, 70);
  }
}

// ---------------- Chat Image Attachment + SSE Streaming Chat ----------------
let pendingChatImage = null;

function setChatImageAttachment(file) {
  if (!file) return;
  pendingChatImage = file;
  const prev = document.getElementById('chatAttachPreview');
  if (!prev) return;
  const url = URL.createObjectURL(file);
  prev.innerHTML = `<img src="${url}" alt="Attached" />
    <div style="flex:1; min-width:0;">
      <div style="font-size:12px; font-weight:600; color:#f8efd4; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${esc(file.name || 'image.png')}</div>
      <div style="font-size:11px; color:var(--muted);">Ready to send (attendance sheets auto-format cleanly)</div>
    </div>
    <button class="btn btn-sm" onclick="clearChatImageAttachment()">Remove</button>`;
  prev.style.display = 'flex';
}

function onChatImageSelected(ev) {
  const f = ev?.target?.files?.[0];
  if (f) setChatImageAttachment(f);
}

function clearChatImageAttachment() {
  pendingChatImage = null;
  const inp = document.getElementById('chatImageInput');
  if (inp) inp.value = '';
  const prev = document.getElementById('chatAttachPreview');
  if (prev) { prev.style.display = 'none'; prev.innerHTML = ''; }
}

async function sendFromInput() {
  const inp = document.getElementById('chatInput');
  let txt = inp.value.trim();
  if (txt === '/usage') { inp.value = ''; switchView('brains'); return; }
  if (txt === '/memory') { inp.value = ''; switchView('memory'); return; }
  if (txt === '/attendance') { inp.value = ''; switchView('attendance'); return; }

  const attached = pendingChatImage;
  if (!txt && !attached) return;

  inp.value = ''; inp.style.height = 'auto';
  document.getElementById('slashPopup').classList.remove('show');

  if (attached) {
    document.getElementById('voiceHint').textContent = 'Uploading image...';
    try {
      const fd = new FormData();
      fd.append('image', attached, attached.name || 'upload.png');
      const r = await fetch('/api/chat/upload_image', { method: 'POST', body: fd });
      const data = await r.json();
      clearChatImageAttachment();
      if (!r.ok || !data.image_path) {
        document.getElementById('voiceHint').textContent = data.error || 'Image upload failed.';
        return;
      }
      const promptPart = txt || 'Extract and format attendance from this image cleanly, then ask/send as needed.';
      txt = `${promptPart}\n[Attached image file: ${data.image_path}]`;
      document.getElementById('voiceHint').textContent = '';
    } catch (e) {
      document.getElementById('voiceHint').textContent = `Upload failed: ${e.message}`;
      return;
    }
  }
  await sendMessage(txt, { allowSpeak: false });
}

function _createLiveStreamRow() {
  const box = document.getElementById('chatMessages');
  const row = document.createElement('div');
  row.className = 'msg-row assistant';
  const body = document.createElement('div');
  body.className = 'msg-agent-body';
  body.innerHTML = '<p>…</p>';
  row.appendChild(body);
  box.appendChild(row);
  return { row, body, acc: '' };
}

async function _consumeSseResponse(res, handlers) {
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const parts = buf.split('\n\n');
    buf = parts.pop();
    for (const chunk of parts) {
      const line = chunk.trim();
      if (!line.startsWith('data: ')) continue;
      let ev = null;
      try { ev = JSON.parse(line.slice(6)); } catch (_) { continue; }
      if (handlers.onEvent) handlers.onEvent(ev);
    }
  }
}

async function sendMessage(text, opts = {}) {
  if (chatAbortCtrl) { try { chatAbortCtrl.abort(); } catch (_) {} }
  chatAbortCtrl = new AbortController();
  isSendingChat = true;
  updateComposerActionButton();

  const emptyEl = document.querySelector('.empty-chat');
  if (emptyEl) emptyEl.remove();

  if (!opts.retry_stronger) {
    appendMessageDOM({ role: 'user', content: text });
  }
  scrollChat();

  const slot = document.getElementById('liveTrackerSlot');
  const showTicker = !!state?.settings?.terminal_ticker;
  slot.innerHTML = `<div class="live-status-wrap" role="status" aria-live="polite">
    <div class="t1-steps">
      <span class="t1-step active" id="st-thinking">Thinking</span>
      <span class="t1-step" id="st-tool">Tools</span>
      <span class="t1-step" id="st-writing">Writing</span>
      <span class="t1-step" id="st-review">Second opinion</span>
    </div>
    <div class="failover-note" id="failoverNote" style="display:none;"></div>
    ${showTicker ? '<div class="t2-ticker blink-cursor" id="t2Ticker"></div>' : ''}
  </div>`;
  scrollChat();

  aurora.setState('thinking');
  const mode = document.getElementById('modeSelect').value;

  const logTick = msg => {
    const tk = document.getElementById('t2Ticker');
    if (tk) { tk.innerHTML += `<div>&gt; ${esc(msg)}</div>`; tk.scrollTop = tk.scrollHeight; }
  };

  let streamState = null;
  let lastAsstRow = null;
  let spokeAnswer = false;
  try {
    const res = await fetch('/api/chat/stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      signal: chatAbortCtrl.signal,
      body: JSON.stringify({
        message: text, mode,
        conversation_id: currentConvId,
        retry_stronger: !!opts.retry_stronger,
        live_voice: !!opts.liveVoice,
      }),
    });

    await _consumeSseResponse(res, {
      onEvent(ev) {
        if (ev.type === 'conv') {
          currentConvId = ev.conversation_id;
        } else if (ev.type === 'status') {
          logTick(ev.text);
          if (ev.step === 'tool') {
            if (streamState) { streamState.row.remove(); streamState = null; }
            document.getElementById('st-thinking').className = 't1-step done';
            const tl = document.getElementById('st-tool');
            tl.className = 't1-step active';
            tl.textContent = `Using ${ev.tool}`;
            setActionStatusPill(ev.tool, true);
            if (opts.liveVoice) setLivePhase('thinking', `Live Talk · Running ${ev.tool}...`);
          } else if (ev.step === 'writing') {
            document.getElementById('st-thinking').className = 't1-step done';
            document.getElementById('st-tool').className = 't1-step done';
            document.getElementById('st-writing').className = 't1-step active';
            setActionStatusPill('', false);
          } else if (ev.step === 'review') {
            document.getElementById('st-writing').className = 't1-step done';
            document.getElementById('st-review').className = 't1-step active';
          }
        } else if (ev.type === 'failover') {
          const fn = document.getElementById('failoverNote');
          if (fn) { fn.style.display = 'block'; fn.textContent = ev.text; }
          logTick(ev.text);
        } else if (ev.type === 'tool_end') {
          logTick(`${ev.name} -> ${ev.status}`);
          setActionStatusPill('', false);
        } else if (ev.type === 'text_delta') {
          if (!streamState) streamState = _createLiveStreamRow();
          streamState.acc += ev.delta || '';
          streamState.body.innerHTML = renderMarkdown(streamState.acc);
          scrollChat();
        } else if (ev.type === 'answer') {
          if (streamState) { streamState.row.remove(); streamState = null; }
          document.getElementById('st-writing').className = 't1-step done';
          if (ev.conversation_title) document.getElementById('topConvTitle').textContent = ev.conversation_title;
          lastAsstRow = appendMessageDOM(ev, text);
          if (ev.pending_order) appendOrderCardDOM(ev.pending_order);
          if (ev.memory) state.memory = ev.memory;
          if (ev.usage) state.usage = ev.usage;
          updateBestOptionLabel();
          renderTodayPanel();
          fetch('/api/conversations').then(r => r.json()).then(d => { state.conversations = d.conversations; renderSidebarConvs(); });
          if ((opts.liveVoice || (opts.allowSpeak !== false && state.settings.speak_replies)) && ev.content) {
            spokeAnswer = true;
            if (opts.liveVoice) setLivePhase('speaking', 'Live Talk · Speaking...');
            speakText(ev.content, { onDone: opts.liveVoice ? resumeLiveAfterSpeech : null });
          }
          scrollChat();
        } else if (ev.type === 'review') {
          document.getElementById('st-review').className = 't1-step done';
          if (lastAsstRow) appendReviewNode(lastAsstRow, ev.review);
          scrollChat();
        } else if (ev.type === 'error') {
          if (streamState) { streamState.row.remove(); streamState = null; }
          aurora.triggerError();
          appendMessageDOM({
            role: 'assistant',
            content: `All brains unavailable right now: ${ev.error}\n\nOpen the Brains page to check provider status or keys, then retry.`,
          });
        }
      },
    });
  } catch (e) {
    if (streamState) { streamState.row.remove(); streamState = null; }
    if (e && e.name === 'AbortError') {
      appendMessageDOM({ role: 'assistant', content: '*(Stopped.)*' });
    } else {
      aurora.triggerError();
      appendMessageDOM({ role: 'assistant', content: `Connection problem: ${e.message}` });
    }
  } finally {
    chatAbortCtrl = null;
    isSendingChat = false;
    setActionStatusPill('', false);
    slot.innerHTML = '';
    updateComposerActionButton();
    if (!isRecording && !currentAudio && !isSpeaking) aurora.setState(liveActive ? 'listening' : 'idle');
    if (opts.liveVoice && !spokeAnswer) resumeLiveAfterSpeech();
    renderFirstRunChecklist();
  }
}

function scrollChat() {
  const sc = document.getElementById('chatScroll');
  sc.scrollTop = sc.scrollHeight;
}

// ---------------- Voice Input & Direct Record-Send (Section 9, V1/V2/V3) ----------------
async function toggleMic() {
  if (isRecording) { stopMicAndTranscribe(false); return; }
  if (liveActive) await stopLiveConversation();
  stopSpeaking();
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') await audioCtx.resume();
    const src = audioCtx.createMediaStreamSource(micStream);
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 64;
    procNode = audioCtx.createScriptProcessor(4096, 1, 1);
    const muteGain = audioCtx.createGain();
    muteGain.gain.value = 0;
    pcmChunks = [];
    procNode.onaudioprocess = e => {
      if (isRecording) pcmChunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    };
    src.connect(analyser);
    analyser.connect(procNode);
    procNode.connect(muteGain);
    muteGain.connect(audioCtx.destination);

    isRecording = true;
    recStart = performance.now();
    document.getElementById('micBtn').classList.add('recording');
    document.getElementById('recControls').classList.add('show');
    const sb = document.getElementById('sendBtn');
    if (sb) sb.style.display = 'none';
    document.getElementById('recClock').textContent = '0:00';
    aurora.setState('listening');

    const bars = document.querySelectorAll('#waveBars .wave-bar');
    const dataArr = new Uint8Array(analyser.frequencyBinCount);
    recTimer = setInterval(() => {
      const totalSec = Math.floor((performance.now() - recStart) / 1000);
      const mins = Math.floor(totalSec / 60);
      const secs = String(totalSec % 60).padStart(2, '0');
      document.getElementById('recClock').textContent = `${mins}:${secs}`;
      document.getElementById('voiceHint').textContent = `Recording ${mins}:${secs} — tap Send voice to send directly, or Mic to edit`;
      analyser.getByteFrequencyData(dataArr);
      let sum = 0;
      for (let i = 0; i < dataArr.length; i++) sum += dataArr[i];
      const lvl = Math.min(1, (sum / dataArr.length) / 60);
      aurora.setVoiceLevel(lvl);
      bars.forEach((b, idx) => {
        const v = dataArr[(idx * 3) % dataArr.length] || 0;
        b.style.height = Math.max(4, Math.min(22, 4 + (v / 255) * 18)) + 'px';
      });
    }, 60);
  } catch (e) {
    aurora.triggerError();
    document.getElementById('voiceHint').textContent = `Mic error: ${e.message}`;
  }
}

async function _teardownManualMic() {
  isRecording = false;
  clearInterval(recTimer);
  document.getElementById('micBtn').classList.remove('recording');
  document.getElementById('recControls').classList.remove('show');
  const sb = document.getElementById('sendBtn');
  if (sb) sb.style.display = 'grid';
  aurora.setVoiceLevel(0);
  if (procNode) { try { procNode.disconnect(); } catch (_) {} procNode = null; }
  if (micStream) { micStream.getTracks().forEach(t => t.stop()); micStream = null; }
  if (audioCtx) { try { await audioCtx.close(); } catch (_) {} audioCtx = null; }
}

async function cancelMicRecording() {
  pcmChunks = [];
  await _teardownManualMic();
  document.getElementById('voiceHint').textContent = 'Recording discarded.';
  if (!currentAudio && !isSpeaking) aurora.setState('idle');
}

async function stopMicAndTranscribe(directSend = false) {
  const rate = audioCtx ? audioCtx.sampleRate : 16000;
  const captured = pcmChunks.slice();
  pcmChunks = [];
  await _teardownManualMic();

  document.getElementById('micBtn').classList.add('transcribing');
  aurora.setState('thinking');
  document.getElementById('voiceHint').textContent = 'Transcribing...';

  const wavBlob = encodeWav16k(captured, rate);
  const fd = new FormData();
  fd.append('audio', wavBlob, 'speech.wav');
  try {
    const res = await fetch('/api/stt', { method: 'POST', body: fd });
    const data = await res.json();
    if (!res.ok) {
      document.getElementById('voiceHint').textContent = data.error || 'Could not hear audio.';
      aurora.setState('idle');
      return;
    }
    localStorage.setItem('royalty_mic_tested', '1');
    renderFirstRunChecklist();
    const transcript = (data.text || '').trim();
    const soundsLikeTrade = /\b(buy|sell|order|trade)\b/i.test(transcript);
    const inp = document.getElementById('chatInput');
    if ((directSend || state.settings.auto_send_voice) && !soundsLikeTrade && transcript) {
      document.getElementById('voiceHint').textContent = `Sent (${data.backend}): "${transcript}"`;
      sendMessage(transcript);
    } else {
      inp.value = transcript;
      inp.style.height = 'auto';
      inp.style.height = Math.min(150, inp.scrollHeight) + 'px';
      inp.focus();
      document.getElementById('voiceHint').textContent = soundsLikeTrade
        ? 'Transcript shown for review before sending (trade words detected).'
        : 'Transcript ready — press Enter or Send.';
    }
  } catch (e) {
    aurora.triggerError();
    document.getElementById('voiceHint').textContent = `STT error: ${e.message}`;
  } finally {
    document.getElementById('micBtn').classList.remove('transcribing');
    if (!currentAudio && !isSendingChat) aurora.setState('idle');
  }
}

// ---------------- Live Hands-Free Two-Way Voice Mode (VAD + Streaming Pipelined TTS) ----------------
let liveCalFrames = 0;
let liveSpeechHits = 0;
let liveSpeechFrames = 0;

const _LIVE_WORKLET_CODE = `
class RoyaltyMicTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = [];
    this._len = 0;
    this._win = (typeof sampleRate === 'number' && sampleRate <= 24000) ? 512 : 1024;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch && ch.length) {
      const c = new Float32Array(ch);
      this._buf.push(c);
      this._len += c.length;
      if (this._len >= this._win) {
        const out = new Float32Array(this._len);
        let off = 0;
        for (const b of this._buf) { out.set(b, off); off += b.length; }
        this._buf = [];
        this._len = 0;
        this.port.postMessage(out, [out.buffer]);
      }
    }
    return true;
  }
}
registerProcessor('royalty-mic-tap', RoyaltyMicTap);
`;

const _PLAY_WORKLET_CODE = `
class RoyaltyPcmPlayer extends AudioWorkletProcessor {
  constructor() {
    super();
    this.cap = 24000 * 12;
    this.ring = new Float32Array(this.cap);
    this.rIdx = 0;
    this.wIdx = 0;
    this.count = 0;
    this.frac = 0;
    this.primed = false;
    this.prebuffer = 1440; // 60ms @ 24kHz jitter cushion
    this.step = 24000 / Math.max(8000, typeof sampleRate === 'number' ? sampleRate : 24000);
    this.port.onmessage = ev => {
      const m = ev.data;
      if (m && m.type === 'flush') {
        this.rIdx = 0;
        this.wIdx = 0;
        this.count = 0;
        this.frac = 0;
        this.primed = false;
        return;
      }
      if (m instanceof Float32Array) {
        const len = m.length;
        for (let i = 0; i < len; i++) {
          if (this.count >= this.cap) {
            this.rIdx = (this.rIdx + 1) % this.cap;
            this.count--;
          }
          this.ring[this.wIdx] = m[i];
          this.wIdx = (this.wIdx + 1) % this.cap;
          this.count++;
        }
      }
    };
  }
  process(_inputs, outputs) {
    const out = outputs[0] && outputs[0][0];
    if (!out) return true;
    const n = out.length;
    if (!this.primed) {
      if (this.count < this.prebuffer) {
        out.fill(0);
        return true;
      }
      this.primed = true;
    }
    if (this.count < 2) {
      out.fill(0);
      if (this.primed) {
        this.primed = false;
        this.count = 0;
        this.frac = 0;
        this.port.postMessage({ type: 'drained' });
      }
      return true;
    }
    const step = this.step;
    let i = 0;
    while (i < n && this.count >= 2) {
      const s0 = this.ring[this.rIdx];
      const s1 = this.ring[(this.rIdx + 1) % this.cap];
      out[i++] = s0 + (s1 - s0) * this.frac;
      this.frac += step;
      while (this.frac >= 1.0 && this.count > 0) {
        this.frac -= 1.0;
        this.rIdx = (this.rIdx + 1) % this.cap;
        this.count--;
      }
    }
    if (i < n) {
      const last = i > 0 ? out[i - 1] : 0;
      const rem = n - i;
      for (let j = 0; j < rem; j++) {
        out[i + j] = last * Math.max(0, 1 - (j + 1) / rem) * 0.4;
      }
      this.primed = false;
      this.count = 0;
      this.frac = 0;
      this.port.postMessage({ type: 'drained' });
    }
    return true;
  }
}
registerProcessor('royalty-pcm-player', RoyaltyPcmPlayer);
`;

function prefetchLiveGreeting(force = false) {
  if (liveGreetFetching && !force) return;
  if (liveGreetBlobUrl && !force) return;
  liveGreetFetching = true;
  fetch('/api/live/greeting')
    .then(r => (r.status === 200 ? r.blob() : null))
    .then(blob => {
      if (blob && blob.size > 500) {
        if (liveGreetBlobUrl) { try { URL.revokeObjectURL(liveGreetBlobUrl); } catch (_) {} }
        liveGreetBlobUrl = URL.createObjectURL(blob);
      }
    })
    .catch(() => {})
    .finally(() => { liveGreetFetching = false; });
}

function _playLiveGreeting(onDone) {
  const greetText = 'I am at your command, my king. What can I do for you?';
  const myGen = ++liveQueueGen;
  liveStreamEnded = true;
  liveSpeakCallback = onDone;

  const srcUrl = liveGreetBlobUrl || '/api/live/greeting';
  const audio = new Audio(srcUrl);
  audio.preload = 'auto';
  currentAudio = audio;
  isSpeaking = true;
  document.getElementById('micBtn').classList.add('speaking');
  document.getElementById('stopSpeakBtn').style.display = 'inline-flex';
  setLivePhase('speaking', 'Live Talk · "I am at your command, my king..."');
  updateComposerActionButton();

  const finishGreet = () => {
    if (currentAudio === audio) {
      currentAudio = null;
      if (myGen === liveQueueGen) stopSpeaking();
    }
  };
  const fallbackGreet = () => {
    if (currentAudio === audio) currentAudio = null;
    if (!liveActive || myGen !== liveQueueGen) return;
    liveSpeakCallback = null;
    speakText(greetText, { onDone });
  };
  audio.onended = finishGreet;
  audio.onerror = fallbackGreet;
  audio.play().catch(fallbackGreet);
}

function _applyLiveMuteUI() {
  const bar = document.getElementById('liveVoiceBar');
  const btn = document.getElementById('liveMuteBtn');
  const meter = document.getElementById('liveMeterFill');
  if (bar) bar.classList.toggle('muted', !!(liveActive && liveMuted));
  if (btn) {
    btn.classList.toggle('muted', !!(liveActive && liveMuted));
    btn.textContent = liveMuted ? 'Unmute' : 'Mute';
    btn.title = liveMuted ? 'Unmute microphone (M)' : 'Mute microphone in Live (M)';
  }
  if (liveMuted && meter) meter.style.width = '4%';
}

function setLiveMuted(muted) {
  liveMuted = !!muted;
  if (liveStream) {
    liveStream.getAudioTracks().forEach(t => { t.enabled = !liveMuted; });
  }
  if (liveMuted) {
    liveSpeechStarted = false;
    livePreChunks = [];
    liveUtteranceChunks = [];
    liveSpeechHits = 0;
    liveSpeechFrames = 0;
    if (geminiWs && geminiWs.readyState === WebSocket.OPEN) {
      try { geminiWs.send(JSON.stringify({ type: 'audio_stream_end' })); } catch (_) {}
    }
    aurora.setVoiceLevel(0);
    if (liveActive && livePhase === 'listening') {
      setLivePhase('listening', 'ROYALTY Live · Muted (tap Unmute to speak)');
    }
    if (liveActive) {
      document.getElementById('voiceHint').textContent = 'Microphone muted — tap Unmute (or press M) when you want ROYALTY to listen.';
    }
  } else {
    liveCalFrames = 0;
    if (liveActive && livePhase === 'listening') {
      setLivePhase('listening', 'ROYALTY Live · Listening...');
    }
    if (liveActive) {
      document.getElementById('voiceHint').textContent = 'Microphone active — ROYALTY is listening.';
    }
  }
  _applyLiveMuteUI();
}

function toggleLiveMute() {
  if (!liveActive) return;
  setLiveMuted(!liveMuted);
}

function setLivePhase(phase, labelText) {
  livePhase = phase;
  const bar = document.getElementById('liveVoiceBar');
  const lbl = document.getElementById('liveLabel');
  const intBtn = document.getElementById('liveInterruptBtn');
  if (bar) bar.style.display = liveActive ? 'flex' : 'none';
  if (lbl) {
    if (liveMuted && phase === 'listening') {
      lbl.textContent = 'ROYALTY Live · Muted (tap Unmute to speak)';
    } else if (labelText) {
      lbl.textContent = labelText;
    }
  }
  if (intBtn) intBtn.style.display = (liveActive && (phase === 'thinking' || phase === 'speaking')) ? 'inline-flex' : 'none';
  _applyLiveMuteUI();
  if (liveActive) {
    if (phase === 'listening') aurora.setState(liveMuted ? 'idle' : 'listening');
    else if (phase === 'thinking') aurora.setState('thinking');
    else if (phase === 'speaking') aurora.setState('speaking');
  }
}

function toggleLiveConversation() {
  if (liveActive) stopLiveConversation();
  else startLiveConversation();
}

function _floatToPcm16Buffer(raw, srcRate, muted = false, gain = 1.0) {
  const targetRate = 16000;
  const native16k = Math.abs(srcRate - targetRate) < 100;
  const outLen = native16k ? raw.length : Math.max(1, Math.floor((raw.length * targetRate) / srcRate));
  const buf = new ArrayBuffer(outLen * 2);
  if (muted) return buf;
  const view = new Int16Array(buf);
  const g = Math.max(0.5, Math.min(3.0, gain || 1.0));
  if (native16k) {
    for (let i = 0; i < outLen; i++) {
      const s = Math.max(-1, Math.min(1, (raw[i] || 0) * g));
      view[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
    }
  } else {
    const ratio = srcRate / targetRate;
    for (let i = 0; i < outLen; i++) {
      const exact = i * ratio;
      const idx = Math.min(raw.length - 1, Math.floor(exact));
      const nxt = Math.min(raw.length - 1, idx + 1);
      const frac = exact - idx;
      const val = ((raw[idx] || 0) * (1 - frac) + (raw[nxt] || 0) * frac) * g;
      const s = Math.max(-1, Math.min(1, val));
      view[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
    }
  }
  return buf;
}

function _highPassFilterChunk(raw, hpState, sampleRate) {
  const alpha = 1 / (1 + (2 * Math.PI * 95) / Math.max(8000, sampleRate || 16000));
  const out = new Float32Array(raw.length);
  let prevX = hpState.px || 0;
  let prevY = hpState.py || 0;
  let sumSq = 0;
  for (let i = 0; i < raw.length; i++) {
    const x = raw[i];
    const y = alpha * (prevY + x - prevX);
    out[i] = y;
    sumSq += y * y;
    prevX = x;
    prevY = y;
  }
  hpState.px = prevX;
  hpState.py = prevY;
  return { filtered: out, rms: Math.sqrt(sumSq / Math.max(1, out.length)) };
}

function _flushGeminiPlayback() {
  if (geminiPlayNode) {
    try { geminiPlayNode.port.postMessage({ type: 'flush' }); } catch (_) {}
  }
  while (geminiActiveNodes.length) {
    const n = geminiActiveNodes.pop();
    try { n.onended = null; n.stop(); n.disconnect(); } catch (_) {}
  }
  geminiNextTime = 0;
  geminiSpeakingActive = false;
  geminiSpeakingTailUntil = performance.now() + 180;
  isSpeaking = false;
  document.getElementById('micBtn')?.classList.remove('speaking');
  const stopBtn = document.getElementById('stopSpeakBtn');
  if (stopBtn) stopBtn.style.display = 'none';
  updateComposerActionButton();
}

function _isEndLivePhrase(txt) {
  return /\b(?:end|stop|exit|close|quit|kill|disable|turn\s+off|shut\s+down|terminate)\s+(?:the\s+|this\s+)?(?:royalty\s+)?(?:live(?:\s+(?:session|mode|chat|talk|voice|call))?|listening|voice\s+(?:mode|chat))\b|\b(?:bye|goodbye)\s+(?:royalty|nani)\b|^(?:end|stop|exit|close|quit)\s+live\.?$/i.test((txt || '').trim());
}

function _playGeminiPcmChunk(buf) {
  if (!liveActive || !geminiPlayCtx || !(buf instanceof ArrayBuffer)) return;
  if (currentAudio || (window.speechSynthesis && window.speechSynthesis.speaking)) {
    stopSpeaking();
  }
  if (geminiPlayCtx.state === 'suspended') geminiPlayCtx.resume().catch(() => {});
  const sampleCount = Math.floor(buf.byteLength / 2);
  if (!sampleCount) return;
  const i16 = new Int16Array(buf, 0, sampleCount);
  const f32 = new Float32Array(sampleCount);
  for (let i = 0; i < sampleCount; i++) f32[i] = i16[i] / 32768.0;

  geminiSpeakingActive = true;
  isSpeaking = true;
  document.getElementById('micBtn')?.classList.add('speaking');
  const stopBtn = document.getElementById('stopSpeakBtn');
  if (stopBtn) stopBtn.style.display = 'inline-flex';
  if (livePhase !== 'speaking') setLivePhase('speaking', 'ROYALTY Live · Speaking...');
  updateComposerActionButton();

  if (geminiPlayNode) {
    geminiPlayNode.port.postMessage(f32, [f32.buffer]);
    return;
  }

  const audioBuf = geminiPlayCtx.createBuffer(1, sampleCount, 24000);
  audioBuf.copyToChannel(f32, 0);
  const src = geminiPlayCtx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(geminiPlayCtx.destination);
  const now = geminiPlayCtx.currentTime;
  const startAt = Math.max(now + 0.02, geminiNextTime);
  geminiNextTime = startAt + audioBuf.duration;
  geminiActiveNodes.push(src);
  src.onended = () => {
    const idx = geminiActiveNodes.indexOf(src);
    if (idx >= 0) geminiActiveNodes.splice(idx, 1);
    if (!geminiActiveNodes.length && geminiPlayCtx && geminiPlayCtx.currentTime >= geminiNextTime - 0.04) {
      geminiSpeakingActive = false;
      geminiSpeakingTailUntil = performance.now() + 200;
      isSpeaking = false;
      document.getElementById('micBtn')?.classList.remove('speaking');
      if (stopBtn) stopBtn.style.display = 'none';
      updateComposerActionButton();
      if (liveActive && livePhase === 'speaking') setLivePhase('listening', 'ROYALTY Live · Listening...');
    }
  };
  src.start(startAt);
}

async function startLiveConversation() {
  if (liveActive) return;
  if (isRecording) await cancelMicRecording();
  liveSpeakCallback = null;
  _flushGeminiPlayback();
  stopSpeaking();

  livePreChunks = [];
  liveUtteranceChunks = [];
  liveSpeechStarted = false;
  liveSilenceMs = 0;
  liveNoiseFloor = 0.003;
  liveCalFrames = 0;
  liveSpeechHits = 0;
  liveSpeechFrames = 0;
  geminiBargeHits = 0;
  geminiUserRow = null;
  geminiAsstRow = null;
  geminiLastUserText = '';
  geminiLiveReady = false;
  geminiPendingFrames = [];
  geminiMode = (state?.settings?.live_engine === 'ws') && Boolean(state?.env_keys?.GEMINI_API_KEY);
  liveMuted = false;
  liveActive = true;

  const btn = document.getElementById('liveBtn');
  if (btn) btn.classList.add('active');
  setLivePhase('speaking', geminiMode ? 'ROYALTY Live · Connecting...' : 'ROYALTY Live · Arming microphone...');
  document.getElementById('voiceHint').textContent = geminiMode
    ? 'ROYALTY Live connecting — speak anytime, mute mic whenever needed.'
    : 'ROYALTY Live active — speak naturally after the greeting.';

  if (!geminiMode) {
    fetch('/api/live/warmup', { method: 'POST' }).catch(() => {});
  }

  try {
    liveStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    if (!liveActive) {
      liveStream.getTracks().forEach(t => t.stop());
      liveStream = null;
      return;
    }
    const AudioCtxCtor = window.AudioContext || window.webkitAudioContext;
    try {
      liveCtx = new AudioCtxCtor({ sampleRate: 16000 });
    } catch (_) {
      liveCtx = new AudioCtxCtor();
    }
    if (liveCtx.state === 'suspended') await liveCtx.resume();
    liveSrcRef = liveCtx.createMediaStreamSource(liveStream);

    if (geminiMode) {
      try {
        geminiPlayCtx = new AudioCtxCtor({ sampleRate: 24000 });
      } catch (_) {
        geminiPlayCtx = new AudioCtxCtor();
      }
      if (geminiPlayCtx.state === 'suspended') await geminiPlayCtx.resume();
      geminiPlayNode = null;
      if (geminiPlayCtx.audioWorklet) {
        try {
          const pBlob = new Blob([_PLAY_WORKLET_CODE], { type: 'application/javascript' });
          const pUrl = URL.createObjectURL(pBlob);
          try {
            await geminiPlayCtx.audioWorklet.addModule(pUrl);
          } finally {
            URL.revokeObjectURL(pUrl);
          }
          if (liveActive && geminiPlayCtx) {
            const pNode = new AudioWorkletNode(geminiPlayCtx, 'royalty-pcm-player');
            const comp = geminiPlayCtx.createDynamicsCompressor();
            comp.threshold.setValueAtTime(-14, geminiPlayCtx.currentTime);
            comp.ratio.setValueAtTime(3, geminiPlayCtx.currentTime);
            comp.attack.setValueAtTime(0.003, geminiPlayCtx.currentTime);
            comp.release.setValueAtTime(0.15, geminiPlayCtx.currentTime);
            pNode.connect(comp);
            comp.connect(geminiPlayCtx.destination);
            pNode.port.onmessage = ev => {
              if (ev.data && ev.data.type === 'drained') {
                geminiSpeakingActive = false;
                geminiSpeakingTailUntil = performance.now() + 180;
                isSpeaking = false;
                document.getElementById('micBtn')?.classList.remove('speaking');
                const sb = document.getElementById('stopSpeakBtn');
                if (sb) sb.style.display = 'none';
                updateComposerActionButton();
                if (liveActive && livePhase === 'speaking') setLivePhase('listening', 'ROYALTY Live · Listening...');
              }
            };
            geminiPlayNode = pNode;
          }
        } catch (_) {
          geminiPlayNode = null;
        }
      }
    }

    const winSamples = liveCtx.sampleRate <= 24000 ? 512 : 1024;
    const frameMs = (winSamples / Math.max(8000, liveCtx.sampleRate)) * 1000;
    const maxPreChunks = Math.max(4, Math.ceil(320 / frameMs));
    const maxSpeechChunks = Math.ceil(12000 / frameMs);
    const hpState = { px: 0, py: 0 };
    let geminiGateOpen = false;
    let geminiGateHangMs = 0;
    let geminiSoftGain = 1.6;

    const handlePcmFrame = raw => {
      if (!liveActive) return;
      if (liveMuted) {
        const meter = document.getElementById('liveMeterFill');
        if (meter) meter.style.width = '4%';
        if (livePhase === 'listening') aurora.setVoiceLevel(0);
        geminiGateOpen = false;
        geminiGateHangMs = 0;
        liveSpeechStarted = false;
        liveSpeechHits = 0;
        livePreChunks = [];
        liveUtteranceChunks = [];
        return;
      }
      const { filtered, rms } = _highPassFilterChunk(raw, hpState, liveCtx.sampleRate);

      const meter = document.getElementById('liveMeterFill');
      const netRms = Math.max(0, rms - liveNoiseFloor * 0.85);
      if (meter) meter.style.width = `${Math.min(100, Math.max(4, netRms * 2600))}%`;

      if (geminiMode) {
        const speakerActive = geminiSpeakingActive || (currentAudio && !currentAudio.paused) || performance.now() < geminiSpeakingTailUntil;
        if (!geminiLiveReady || !geminiWs || geminiWs.readyState !== WebSocket.OPEN) {
          // Buffer up to ~3.5s of user speech while WS finishes handshaking (unless local greeting is playing)
          if (!speakerActive && rms >= Math.max(0.008, liveNoiseFloor * 2.2)) {
            geminiPendingFrames.push(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, false, 1.0));
            if (geminiPendingFrames.length > 110) geminiPendingFrames.shift();
          }
          return;
        }
        if (liveCalFrames < 6) {
          liveCalFrames += 1;
          liveNoiseFloor = Math.max(0.002, Math.min(0.025, liveCalFrames === 1 ? rms : (liveNoiseFloor * 0.65 + rms * 0.35)));
          geminiWs.send(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, false, 1.0));
          return;
        }

        if (speakerActive) {
          const bargeThresh = Math.max(0.055, liveNoiseFloor * 4.2);
          if (rms >= bargeThresh) {
            geminiBargeHits += 1;
            if (geminiBargeHits >= 2) {
              _flushGeminiPlayback();
              stopSpeaking();
              geminiSpeakingTailUntil = 0;
              setLivePhase('listening', 'ROYALTY Live · Hearing you...');
              aurora.setVoiceLevel(Math.min(1, netRms * 22));
              geminiWs.send(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, false, 1.0));
            } else {
              geminiWs.send(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, true));
            }
          } else {
            geminiBargeHits = 0;
            geminiWs.send(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, true));
          }
          return;
        }

        geminiBargeHits = 0;
        if (rms < Math.max(0.007, liveNoiseFloor * 2.1)) {
          liveNoiseFloor = Math.max(0.002, Math.min(0.025, liveNoiseFloor * 0.94 + rms * 0.06));
          if (livePhase === 'listening') aurora.setVoiceLevel(0);
        } else if (livePhase === 'listening') {
          aurora.setVoiceLevel(Math.min(1, netRms * 22));
        }
        geminiWs.send(_floatToPcm16Buffer(filtered, liveCtx.sampleRate, false, 1.0));
        return;
      }

      // Legacy chunked fallback VAD (using 95Hz HPF audio)
      if (livePhase === 'listening') aurora.setVoiceLevel(Math.min(1, netRms * 22));

      if (livePhase !== 'listening') {
        liveSpeechStarted = false;
        liveSilenceMs = 0;
        liveSpeechHits = 0;
        liveSpeechFrames = 0;
        return;
      }

      const chunk = filtered;
      if (liveCalFrames < 8) {
        liveCalFrames += 1;
        liveNoiseFloor = Math.max(0.002, Math.min(0.025, liveCalFrames === 1 ? rms : (liveNoiseFloor * 0.65 + rms * 0.35)));
        livePreChunks.push(chunk);
        if (livePreChunks.length > maxPreChunks) livePreChunks.shift();
        return;
      }

      const startThresh = Math.max(0.0065, Math.min(0.04, liveNoiseFloor * 2.35));
      const holdThresh = startThresh * 0.68;

      if (!liveSpeechStarted) {
        livePreChunks.push(chunk);
        if (livePreChunks.length > maxPreChunks) livePreChunks.shift();
        if (rms < startThresh) {
          liveNoiseFloor = Math.max(0.002, Math.min(0.025, liveNoiseFloor * 0.94 + rms * 0.06));
          liveSpeechHits = 0;
        } else {
          liveSpeechHits += 1;
          if (liveSpeechHits >= 2) {
            liveSpeechStarted = true;
            liveSilenceMs = 0;
            liveSpeechFrames = liveSpeechHits;
            liveUtteranceChunks = [...livePreChunks];
            livePreChunks = [];
            setLivePhase('listening', 'ROYALTY Live · Hearing you...');
            fetch('/api/live/warmup', { method: 'POST' }).catch(() => {});
          }
        }
      } else {
        liveUtteranceChunks.push(chunk);
        if (rms >= holdThresh) {
          liveSilenceMs = 0;
          liveSpeechFrames += 1;
        } else {
          liveSilenceMs += frameMs;
        }
        if (liveSilenceMs >= 520 || liveUtteranceChunks.length >= maxSpeechChunks) {
          const captured = liveUtteranceChunks.slice();
          const hadEnoughVoice = liveSpeechFrames >= 5;
          liveUtteranceChunks = [];
          livePreChunks = [];
          liveSpeechStarted = false;
          liveSilenceMs = 0;
          liveSpeechHits = 0;
          liveSpeechFrames = 0;
          if (hadEnoughVoice) {
            _processLiveUtterance(captured, liveCtx.sampleRate);
          } else {
            setLivePhase('listening', 'Live Talk · Listening for you...');
          }
        }
      }
    };

    let workletAttached = false;
    if (liveCtx.audioWorklet) {
      try {
        const wBlob = new Blob([_LIVE_WORKLET_CODE], { type: 'application/javascript' });
        const wUrl = URL.createObjectURL(wBlob);
        try {
          await liveCtx.audioWorklet.addModule(wUrl);
        } finally {
          URL.revokeObjectURL(wUrl);
        }
        if (!liveActive) return;
        const node = new AudioWorkletNode(liveCtx, 'royalty-mic-tap');
        node.port.onmessage = ev => handlePcmFrame(ev.data);
        liveSrcRef.connect(node);
        // Intentionally never connected to liveCtx.destination so zero mic/speaker noise leaks out
        liveProc = node;
        workletAttached = true;
      } catch (_) {}
    }

    if (!workletAttached) {
      const sp = liveCtx.createScriptProcessor(1024, 1, 1);
      const muteGain = liveCtx.createGain();
      muteGain.gain.setValueAtTime(0, 0);
      sp.onaudioprocess = e => handlePcmFrame(e.inputBuffer.getChannelData(0));
      liveSrcRef.connect(sp);
      sp.connect(muteGain);
      muteGain.connect(liveCtx.destination);
      liveProc = sp;
    }

    if (geminiMode) {
      // Connect WS immediately while playing cached crystal-clear greeting in parallel (<150ms startup!)
      _connectGeminiLiveWs();
      _playLiveGreeting(() => {
        if (liveActive) setLivePhase('listening', 'ROYALTY Live · Listening...');
      });
    } else {
      await new Promise(r => setTimeout(r, 80));
      if (!liveActive) return;
      _playLiveGreeting(resumeLiveAfterSpeech);
    }
  } catch (e) {
    liveSpeakCallback = null;
    stopLiveConversation();
    aurora.triggerError();
    document.getElementById('voiceHint').textContent = `Could not start Live Talk: ${e.message}`;
  }
}

function _fallbackFromGeminiToLegacy(reason) {
  if (!liveActive) return;
  geminiMode = false;
  geminiLiveReady = false;
  geminiPendingFrames = [];
  _flushGeminiPlayback();
  if (geminiWs) { try { geminiWs.close(); } catch (_) {} geminiWs = null; }
  document.getElementById('voiceHint').textContent = reason
    ? `Switched to ROYALTY Fast Live (${reason.slice(0, 70)})`
    : 'ROYALTY Live active — speak naturally after the greeting.';
  fetch('/api/live/warmup', { method: 'POST' }).catch(() => {});
  _playLiveGreeting(resumeLiveAfterSpeech);
}

function _connectGeminiLiveWs() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws/gemini_live`);
  ws.binaryType = 'arraybuffer';
  geminiWs = ws;

  ws.onopen = () => {
    if (!liveActive || geminiWs !== ws) return;
    ws.send(JSON.stringify({
      type: 'init',
      conversation_id: currentConvId || '',
      skip_remote_greeting: true,
    }));
  };

  ws.onmessage = ev => {
    if (!liveActive || geminiWs !== ws) return;
    if (ev.data instanceof ArrayBuffer) {
      _playGeminiPcmChunk(ev.data);
      return;
    }
    let msg = null;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }

    if (msg.type === 'fallback') {
      _fallbackFromGeminiToLegacy(msg.reason || 'fallback');
      return;
    }
    if (msg.type === 'conv') {
      currentConvId = msg.conversation_id;
    } else if (msg.type === 'ready') {
      geminiLiveReady = true;
      if (geminiPendingFrames.length && geminiWs && geminiWs.readyState === WebSocket.OPEN) {
        while (geminiPendingFrames.length) {
          geminiWs.send(geminiPendingFrames.shift());
        }
      }
      if (!isSpeaking) {
        setLivePhase('listening', 'ROYALTY Live · Listening...');
      }
      document.getElementById('voiceHint').textContent = 'ROYALTY Live ready — speak anytime or tap Mute.';
    } else if (msg.type === 'greeting_done') {
      if (!geminiSpeakingActive && liveActive) {
        setLivePhase('listening', 'ROYALTY Live · Listening...');
      }
    } else if (msg.type === 'user_delta') {
      const txt = msg.text || '';
      if (_isEndLivePhrase(txt)) {
        stopLiveConversation();
        document.getElementById('voiceHint').textContent = 'Live session ended.';
        return;
      }
      if (!geminiUserRow) {
        document.querySelector('.empty-chat')?.remove();
        geminiUserRow = appendMessageDOM({ role: 'user', content: txt || '...' });
      } else {
        const b = geminiUserRow.querySelector('.msg-user-bubble');
        if (b) b.textContent = txt;
      }
      setLivePhase('listening', `ROYALTY Live · "${txt.slice(0, 44)}"`);
      scrollChat();
    } else if (msg.type === 'user_commit') {
      const txt = (msg.text || '').trim();
      if (txt) {
        if (_isEndLivePhrase(txt)) {
          stopLiveConversation();
          document.getElementById('voiceHint').textContent = 'Live session ended.';
          return;
        }
        if (!geminiUserRow) {
          document.querySelector('.empty-chat')?.remove();
          geminiUserRow = appendMessageDOM({ role: 'user', content: txt });
        } else {
          const b = geminiUserRow.querySelector('.msg-user-bubble');
          if (b) b.textContent = txt;
        }
        geminiLastUserText = txt;
        geminiUserRow = null;
        setLivePhase('thinking', `ROYALTY Live · "${txt.slice(0, 44)}"`);
        scrollChat();
      }
    } else if (msg.type === 'control' && msg.action === 'stop_live') {
      stopLiveConversation();
      document.getElementById('voiceHint').textContent = 'Live Talk ended.';
    } else if (msg.type === 'status') {
      if (msg.step === 'tool') {
        setActionStatusPill(msg.tool, true);
        setLivePhase('thinking', `ROYALTY Live · Running ${msg.tool}...`);
      }
    } else if (msg.type === 'tool_start') {
      setActionStatusPill(msg.name || msg.tool, true);
    } else if (msg.type === 'tool_end') {
      setActionStatusPill('', false);
    } else if (msg.type === 'interrupted') {
      setActionStatusPill('', false);
      _flushGeminiPlayback();
      if (geminiAsstRow) { geminiAsstRow.row.remove(); geminiAsstRow = null; }
      setLivePhase('listening', 'ROYALTY Live · Listening...');
    } else if (msg.type === 'text_replace') {
      if (!geminiAsstRow) geminiAsstRow = _createLiveStreamRow();
      geminiAsstRow.acc = msg.text || '';
      geminiAsstRow.body.innerHTML = renderMarkdown(geminiAsstRow.acc);
      scrollChat();
    } else if (msg.type === 'answer') {
      setActionStatusPill('', false);
      if (geminiAsstRow) { geminiAsstRow.row.remove(); geminiAsstRow = null; }
      if (geminiUserRow) { geminiUserRow.remove(); geminiUserRow = null; }
      if (msg.conversation_title) document.getElementById('topConvTitle').textContent = msg.conversation_title;
      appendMessageDOM(msg, msg.user_text || geminiLastUserText);
      if (msg.pending_order) appendOrderCardDOM(msg.pending_order);
      if (msg.memory) state.memory = msg.memory;
      if (msg.usage) state.usage = msg.usage;
      updateBestOptionLabel();
      renderTodayPanel();
      fetch('/api/conversations').then(r => r.json()).then(d => { state.conversations = d.conversations; renderSidebarConvs(); });
      scrollChat();
    } else if (msg.type === 'turn_done') {
      setActionStatusPill('', false);
      if (!geminiSpeakingActive && liveActive) {
        setLivePhase('listening', 'ROYALTY Live · Listening...');
      }
    } else if (msg.type === 'error') {
      setActionStatusPill('', false);
      if (geminiAsstRow) { geminiAsstRow.row.remove(); geminiAsstRow = null; }
      aurora.triggerError();
      document.getElementById('voiceHint').textContent = `ROYALTY Live error: ${msg.error}`;
    }
  };

  ws.onerror = () => {
    setActionStatusPill('', false);
    if (liveActive && geminiMode && !geminiLiveReady && geminiWs === ws) {
      _fallbackFromGeminiToLegacy('WebSocket unavailable');
    }
  };

  ws.onclose = () => {
    setActionStatusPill('', false);
    if (geminiWs === ws) geminiWs = null;
    if (liveActive && geminiMode && !geminiLiveReady) {
      _fallbackFromGeminiToLegacy('connection closed');
    }
  };
}

async function _fallbackLegacyLiveTurn(wavBlob) {
  const fd = new FormData();
  fd.append('audio', wavBlob, 'live.wav');
  const sttRes = await fetch('/api/stt', { method: 'POST', body: fd });
  const data = await sttRes.json().catch(() => ({}));
  if (!sttRes.ok) {
    document.getElementById('voiceHint').textContent = data.error || `Mic check failed (${sttRes.status})`;
    if (liveActive) resumeLiveAfterSpeech();
    return;
  }
  const transcript = (data.text || '').trim();
  if (!transcript || transcript.length < 2) {
    if (liveActive) resumeLiveAfterSpeech();
    return;
  }
  if (_isEndLivePhrase(transcript)) {
    stopLiveConversation();
    document.getElementById('voiceHint').textContent = 'Live Talk ended.';
    return;
  }
  if (/\b(buy|sell|order|trade)\b/i.test(transcript)) {
    const inp = document.getElementById('chatInput');
    if (inp) inp.value = transcript;
    stopLiveConversation();
    document.getElementById('voiceHint').textContent = 'Trade words detected — review and confirm manually.';
    return;
  }
  setLivePhase('thinking', `Live · "${transcript.slice(0, 44)}"`);
  await sendMessage(transcript, { liveVoice: true });
}

function _b64ToAudioUrl(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return URL.createObjectURL(new Blob([bytes], { type: 'audio/mpeg' }));
}

function _enqueueLiveAudioUrl(url, gen) {
  if (!liveActive || gen !== liveQueueGen || !url) return;
  const audio = new Audio(url);
  audio.preload = 'auto';
  liveAudioQueue.push({ url, audio });
  _pumpLiveAudio(gen);
}

function _enqueueLiveAudio(b64, gen) {
  if (!liveActive || gen !== liveQueueGen) return;
  const url = _b64ToAudioUrl(b64);
  _enqueueLiveAudioUrl(url, gen);
}

function _revokeIfBlob(url) {
  if (url && url.startsWith('blob:')) {
    try { URL.revokeObjectURL(url); } catch (_) {}
  }
}

function _pumpLiveAudio(gen) {
  if (gen !== liveQueueGen) return;
  if (currentAudio) return;
  if (!liveAudioQueue.length) {
    if (liveStreamEnded) {
      stopSpeaking();
    }
    return;
  }
  const { url, audio } = liveAudioQueue.shift();
  currentAudio = audio;
  isSpeaking = true;
  document.getElementById('micBtn').classList.add('speaking');
  document.getElementById('stopSpeakBtn').style.display = 'inline-flex';
  if (liveActive) setLivePhase('speaking', 'Live Talk · Speaking...');
  else aurora.setState('speaking');
  updateComposerActionButton();

  audio.onended = () => {
    _revokeIfBlob(url);
    if (currentAudio === audio) {
      currentAudio = null;
      _pumpLiveAudio(gen);
    }
  };
  audio.onerror = () => {
    _revokeIfBlob(url);
    if (currentAudio === audio) {
      currentAudio = null;
      _pumpLiveAudio(gen);
    }
  };
  audio.play().catch(playErr => {
    _revokeIfBlob(url);
    if (currentAudio === audio) currentAudio = null;
    if (playErr && playErr.name === 'NotAllowedError') {
      document.getElementById('voiceHint').textContent = 'Browser blocked audio autoplay — tap anywhere to allow sound.';
    }
    stopSpeaking();
  });
}

async function _processLiveUtterance(chunks, rate) {
  if (!liveActive || !chunks.length) return;
  liveSpeakCallback = null;
  stopSpeaking();
  if (chatAbortCtrl) { try { chatAbortCtrl.abort(); } catch (_) {} }
  chatAbortCtrl = new AbortController();
  isSendingChat = true;
  updateComposerActionButton();
  setLivePhase('thinking', 'Live Talk · Listening processed...');
  aurora.setVoiceLevel(0);

  const myGen = ++liveQueueGen;
  liveAudioQueue = [];
  liveStreamEnded = false;
  liveSpeakCallback = resumeLiveAfterSpeech;

  const wavBlob = encodeWav16k(chunks, rate);
  const fd = new FormData();
  fd.append('audio', wavBlob, 'live.wav');
  fd.append('conversation_id', currentConvId || '');
  fd.append('mode', document.getElementById('modeSelect')?.value || 'fast');

  let streamState = null;
  let userText = '';
  let lastAsstRow = null;
  let receivedAudio = false;
  let skippedOrControl = false;

  try {
    const res = await fetch('/api/live_turn', {
      method: 'POST',
      body: fd,
      signal: chatAbortCtrl.signal,
    });
    if (!liveActive) return;
    if (res.status === 404) {
      document.getElementById('voiceHint').textContent = 'Running compatibility Live mode (restart launch_royalty.vbs for fastest <3s reply).';
      await _fallbackLegacyLiveTurn(wavBlob);
      return;
    }
    if (!res.ok || !res.body) {
      const errTxt = await res.text().catch(() => '');
      document.getElementById('voiceHint').textContent = `Live voice error (${res.status}): ${errTxt.slice(0, 90) || 'retrying listening'}`;
      setLivePhase('listening', 'Live Talk · Listening for you...');
      return;
    }

    await _consumeSseResponse(res, {
      onEvent(ev) {
        if (!liveActive || myGen !== liveQueueGen) return;
        if (ev.type === 'skipped') {
          skippedOrControl = true;
          liveStreamEnded = true;
        } else if (ev.type === 'conv') {
          currentConvId = ev.conversation_id;
        } else if (ev.type === 'transcript') {
          userText = (ev.text || '').trim();
          const emptyEl = document.querySelector('.empty-chat');
          if (emptyEl) emptyEl.remove();
          appendMessageDOM({ role: 'user', content: userText });
          scrollChat();
          setLivePhase('thinking', `Live · "${userText.slice(0, 44)}"`);
        } else if (ev.type === 'control') {
          skippedOrControl = true;
          liveStreamEnded = true;
          if (ev.action === 'stop_live') {
            stopLiveConversation();
            document.getElementById('voiceHint').textContent = 'Live Talk ended.';
          } else if (ev.action === 'trade_guard') {
            const inp = document.getElementById('chatInput');
            if (inp) inp.value = ev.text || '';
            stopLiveConversation();
            document.getElementById('voiceHint').textContent = 'Trade words detected — review and confirm manually.';
          }
        } else if (ev.type === 'status') {
          if (ev.step === 'tool') {
            if (streamState) { streamState.row.remove(); streamState = null; }
            setLivePhase('thinking', `Live Talk · Running ${ev.tool}...`);
          }
        } else if (ev.type === 'text_delta') {
          if (!streamState) streamState = _createLiveStreamRow();
          streamState.acc += ev.delta || '';
          streamState.body.innerHTML = renderMarkdown(streamState.acc);
          scrollChat();
        } else if (ev.type === 'audio_stream' && ev.url) {
          receivedAudio = true;
          _enqueueLiveAudioUrl(ev.url, myGen);
        } else if (ev.type === 'audio' && ev.b64) {
          receivedAudio = true;
          _enqueueLiveAudio(ev.b64, myGen);
        } else if (ev.type === 'answer') {
          if (streamState) { streamState.row.remove(); streamState = null; }
          if (ev.conversation_title) document.getElementById('topConvTitle').textContent = ev.conversation_title;
          lastAsstRow = appendMessageDOM(ev, userText);
          if (ev.pending_order) appendOrderCardDOM(ev.pending_order);
          if (ev.memory) state.memory = ev.memory;
          if (ev.usage) state.usage = ev.usage;
          updateBestOptionLabel();
          renderTodayPanel();
          fetch('/api/conversations').then(r => r.json()).then(d => { state.conversations = d.conversations; renderSidebarConvs(); });
          scrollChat();
          if (!receivedAudio && ev.content && ev.provider !== 'demo') {
            liveSpeakCallback = null;
            speakText(ev.content, { onDone: resumeLiveAfterSpeech });
          }
        } else if (ev.type === 'error') {
          if (streamState) { streamState.row.remove(); streamState = null; }
          aurora.triggerError();
          appendMessageDOM({ role: 'assistant', content: `Voice error: ${ev.error}` });
        } else if (ev.type === 'done') {
          liveStreamEnded = true;
          if (!currentAudio && !liveAudioQueue.length && !receivedAudio) {
            if (skippedOrControl && liveActive) resumeLiveAfterSpeech();
            else if (!isSpeaking && liveActive) resumeLiveAfterSpeech();
          } else if (!currentAudio && !liveAudioQueue.length) {
            stopSpeaking();
          }
        }
      },
    });
  } catch (e) {
    if (streamState) { streamState.row.remove(); streamState = null; }
    if (liveActive && (!e || e.name !== 'AbortError')) {
      setLivePhase('listening', 'Live Talk · Listening for you...');
    }
  } finally {
    chatAbortCtrl = null;
    isSendingChat = false;
    liveStreamEnded = true;
    updateComposerActionButton();
    if (!currentAudio && !liveAudioQueue.length && !isSpeaking && liveActive) {
      resumeLiveAfterSpeech();
    }
  }
}

function resumeLiveAfterSpeech() {
  if (!liveActive) return;
  setTimeout(() => {
    if (liveActive && !isSendingChat && !isSpeaking) {
      livePreChunks = [];
      liveUtteranceChunks = [];
      liveSpeechStarted = false;
      liveSilenceMs = 0;
      liveCalFrames = 0;
      liveSpeechHits = 0;
      liveSpeechFrames = 0;
      setLivePhase('listening', 'ROYALTY Live · Listening...');
    }
  }, 180);
}

async function stopLiveConversation() {
  liveActive = false;
  liveQueueGen += 1;
  liveAudioQueue = [];
  liveStreamEnded = true;
  if (chatAbortCtrl) { try { chatAbortCtrl.abort(); } catch (_) {} chatAbortCtrl = null; }
  isSendingChat = false;
  liveMuted = false;
  livePhase = 'idle';
  _applyLiveMuteUI();
  geminiMode = false;
  geminiLiveReady = false;
  geminiPendingFrames = [];
  geminiUserRow = null;
  geminiAsstRow = null;
  liveSpeechStarted = false;
  livePreChunks = [];
  liveUtteranceChunks = [];
  liveSpeakCallback = null;
  _flushGeminiPlayback();
  if (geminiWs) {
    try { geminiWs.send(JSON.stringify({ type: 'stop' })); } catch (_) {}
    try { geminiWs.close(); } catch (_) {}
    geminiWs = null;
  }
  if (geminiPlayNode) { try { geminiPlayNode.port.onmessage = null; geminiPlayNode.disconnect(); } catch (_) {} geminiPlayNode = null; }
  if (geminiPlayCtx) { try { await geminiPlayCtx.close(); } catch (_) {} geminiPlayCtx = null; }
  stopSpeaking();
  const btn = document.getElementById('liveBtn');
  if (btn) btn.classList.remove('active');
  const bar = document.getElementById('liveVoiceBar');
  if (bar) bar.style.display = 'none';
  aurora.setVoiceLevel(0);
  if (liveProc) { try { if (liveProc.port) liveProc.port.onmessage = null; liveProc.disconnect(); } catch (_) {} liveProc = null; }
  if (liveSrcRef) { try { liveSrcRef.disconnect(); } catch (_) {} liveSrcRef = null; }
  if (liveStream) { liveStream.getTracks().forEach(t => t.stop()); liveStream = null; }
  if (liveCtx) { try { await liveCtx.close(); } catch (_) {} liveCtx = null; }
  if (!isRecording && !isSendingChat && !isSpeaking) aurora.setState('idle');
}

function encodeWav16k(chunks, srcRate) {
  const totalLen = chunks.reduce((a, c) => a + c.length, 0);
  const merged = new Float32Array(totalLen);
  let off = 0, dcSum = 0;
  for (const c of chunks) {
    merged.set(c, off);
    for (let i = 0; i < c.length; i++) dcSum += c[i];
    off += c.length;
  }
  const dc = totalLen ? (dcSum / totalLen) : 0;
  if (Math.abs(dc) > 1e-4) {
    for (let i = 0; i < totalLen; i++) merged[i] -= dc;
  }
  const targetRate = 16000;
  const native16k = Math.abs(srcRate - targetRate) < 100;
  const ratio = native16k ? 1 : (srcRate / targetRate);
  const outLen = native16k ? Math.max(1, totalLen) : Math.max(1, Math.floor(totalLen / ratio));
  const buffer = new ArrayBuffer(44 + outLen * 2);
  const view = new DataView(buffer);
  const ws = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
  ws(0, 'RIFF'); view.setUint32(4, 36 + outLen * 2, true); ws(8, 'WAVE');
  ws(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, targetRate, true);
  view.setUint32(28, targetRate * 2, true); view.setUint16(32, 2, true);
  view.setUint16(34, 16, true); ws(36, 'data'); view.setUint32(40, outLen * 2, true);
  let pos = 44;
  if (native16k) {
    for (let i = 0; i < outLen; i++) {
      const s = Math.max(-1, Math.min(1, merged[i] || 0));
      view.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
      pos += 2;
    }
  } else {
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(totalLen, Math.max(start + 1, Math.floor((i + 1) * ratio)));
      let sum = 0;
      for (let j = start; j < end; j++) sum += merged[j] || 0;
      const avg = Math.max(-1, Math.min(1, sum / (end - start)));
      view.setInt16(pos, avg < 0 ? avg * 0x8000 : avg * 0x7FFF, true);
      pos += 2;
    }
  }
  return new Blob([view], { type: 'audio/wav' });
}

async function speakText(text, opts = {}) {
  stopSpeaking();
  const mySeq = ++ttsSeq;
  ttsAbortCtrl = new AbortController();
  liveSpeakCallback = opts && typeof opts.onDone === 'function' ? opts.onDone : null;
  isSpeaking = true;
  document.getElementById('micBtn').classList.add('speaking');
  document.getElementById('stopSpeakBtn').style.display = 'inline-flex';
  aurora.setState('speaking');
  updateComposerActionButton();
  try {
    const res = await fetch('/api/tts', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
      signal: ttsAbortCtrl.signal,
    });
    if (mySeq !== ttsSeq) return;
    if (res.status === 200) {
      const blob = await res.blob();
      if (mySeq !== ttsSeq) return;
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      currentAudio = audio;
      audio.onended = () => { URL.revokeObjectURL(url); if (currentAudio === audio) stopSpeaking(); };
      audio.onerror = () => { URL.revokeObjectURL(url); if (currentAudio === audio) stopSpeaking(); };
      try {
        await audio.play();
        return;
      } catch (playErr) {
        if (mySeq !== ttsSeq) { URL.revokeObjectURL(url); return; }
        if (playErr && playErr.name === 'NotAllowedError') {
          currentAudio = null;
          isSpeaking = false;
          document.getElementById('micBtn').classList.remove('speaking');
          document.getElementById('stopSpeakBtn').style.display = 'none';
          updateComposerActionButton();
          if (!isRecording) aurora.setState('idle');
          document.getElementById('voiceHint').textContent = 'ROYALTY brief ready — click Speak to hear it.';
          const cleanup = () => {
            window.removeEventListener('pointerdown', unlock);
            window.removeEventListener('keydown', unlock);
            URL.revokeObjectURL(url);
            pendingUnlockCleanup = null;
          };
          const unlock = () => {
            if (mySeq !== ttsSeq) { cleanup(); return; }
            window.removeEventListener('pointerdown', unlock);
            window.removeEventListener('keydown', unlock);
            pendingUnlockCleanup = null;
            currentAudio = audio;
            isSpeaking = true;
            document.getElementById('micBtn').classList.add('speaking');
            document.getElementById('stopSpeakBtn').style.display = 'inline-flex';
            aurora.setState('speaking');
            updateComposerActionButton();
            audio.play().catch(() => stopSpeaking());
          };
          pendingUnlockCleanup = cleanup;
          window.addEventListener('pointerdown', unlock, { once: true });
          window.addEventListener('keydown', unlock, { once: true });
          return;
        }
        URL.revokeObjectURL(url);
        currentAudio = null;
      }
    }
  } catch (err) {
    if (err && err.name === 'AbortError') return;
  }

  if (mySeq !== ttsSeq) return;
  if ('speechSynthesis' in window) {
    const cleanTxt = text
      .replace(/\[([^\]]+)\]\(https?:\/\/[^)]+\)/g, '$1')
      .replace(/https?:\/\/\S+/g, '')
      .replace(/[*#`_>|~]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 1400);
    if (!cleanTxt) { stopSpeaking(); return; }
    const u = new SpeechSynthesisUtterance(cleanTxt);
    u.onend = () => { if (mySeq === ttsSeq) stopSpeaking(); };
    u.onerror = () => { if (mySeq === ttsSeq) stopSpeaking(); };
    window.speechSynthesis.speak(u);
  } else {
    stopSpeaking();
  }
}

function stopSpeaking() {
  ttsSeq += 1;
  liveQueueGen += 1;
  liveStreamEnded = true;
  while (liveAudioQueue.length) {
    const it = liveAudioQueue.shift();
    try { URL.revokeObjectURL(it.url); } catch (_) {}
  }
  isSpeaking = false;
  if (ttsAbortCtrl) { try { ttsAbortCtrl.abort(); } catch (_) {} ttsAbortCtrl = null; }
  if (pendingUnlockCleanup) { try { pendingUnlockCleanup(); } catch (_) {} pendingUnlockCleanup = null; }
  if (currentAudio) { currentAudio.pause(); currentAudio = null; }
  if ('speechSynthesis' in window) window.speechSynthesis.cancel();
  document.getElementById('micBtn').classList.remove('speaking');
  document.getElementById('stopSpeakBtn').style.display = 'none';
  if (!isRecording && !isSendingChat) aurora.setState(liveActive ? 'listening' : 'idle');
  updateComposerActionButton();
  const cb = liveSpeakCallback;
  liveSpeakCallback = null;
  if (cb) {
    try { cb(); } catch (_) {}
  }
}

// ---------------- Today Panel & Home Dashboard ----------------
let marketRange = '1D';

async function refreshTelemetry(updateUi = true) {
  const [m, l] = await Promise.all([
    fetch('/api/dashboard/market').then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('/api/laptop/status').then(r => r.ok ? r.json() : null).catch(() => null),
  ]);
  if (m) {
    marketDataCache = m;
    aurora.setMarketMood(m.change_24h_pct || 0);
  }
  if (l) laptopStatusCache = l;
  if (updateUi) renderAllPanels();
  else renderTodayPanel();
}

async function refreshMarket(updateUi = true) {
  return refreshTelemetry(updateUi);
}

async function refreshStartupStatus() {
  try {
    const r = await fetch('/api/startup');
    if (r.ok) {
      startupStatusCache = await r.json();
      if (currentView === 'settings') renderSettingsView();
    }
  } catch (_) {}
}

async function toggleWindowsStartup(enable) {
  try {
    const r = await fetch('/api/startup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: enable ? 'install' : 'uninstall' }),
    });
    if (r.ok) {
      startupStatusCache = await r.json();
      if (currentView === 'settings') renderSettingsView();
    }
  } catch (_) {}
}

async function refreshDashboard() {
  const [m, p, s, l, dw] = await Promise.all([
    fetch('/api/dashboard/market').then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('/api/dashboard/portfolio').then(r => r.ok ? r.json() : { status: 'error', error: 'Unavailable' }).catch(() => null),
    fetch('/api/dashboard/summary').then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('/api/laptop/status').then(r => r.ok ? r.json() : null).catch(() => null),
    fetch('/api/desktop/windows').then(r => r.ok ? r.json() : null).catch(() => null),
  ]);
  if (m) { marketDataCache = m; aurora.setMarketMood(m.change_24h_pct || 0); }
  if (p) portfolioDataCache = p;
  if (s) dashSummaryCache = s;
  if (l) laptopStatusCache = l;
  if (dw) desktopWindowsCache = dw;
  renderAllPanels();
}

function renderTodayPanel() {
  const panel = document.getElementById('todayPanel');
  const todayStr = new Date().toISOString().slice(0, 10);
  const tasks = (state?.memory?.tasks || []).filter(t => !t.done);
  const due = tasks.filter(t => t.due_date && t.due_date <= todayStr);
  const m = marketDataCache;
  const lp = laptopStatusCache;
  const priv = !!state?.settings?.privacy_mode;
  const provs = (state?.usage?.providers || []).filter(p => p.key_present).slice(0, 4);
  const readyCount = provs.filter(p => p.status === 'ready').length;
  const acts = (state?.memory?.recent_history || []).slice(0, 4);

  const arrow = m ? ((m.change_24h_pct || 0) >= 0 ? '▲ +' : '▼ ') : '';
  const chgCol = m ? ((m.change_24h_pct || 0) >= 0 ? 'var(--success)' : 'var(--danger)') : 'var(--muted)';
  const sliceMap = { '1D': 16, '1W': 24, '1M': 36, '3M': 48, '1Y': 60 };
  const candleSlice = (m?.candles || []).slice(-(sliceMap[marketRange] || 24));

  panel.innerHTML = `
  <div class="telem-card">
    <div class="telem-head">
      <span class="telem-head-title">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>
        System Status
      </span>
      <span class="telem-badge-ok"><span class="dot-sm"></span> ${lp ? 'All Systems Online' : 'Syncing...'}</span>
    </div>
    ${RoyaltyGraphics.renderSystemRings(lp)}
  </div>

  <div class="telem-card">
    <div class="telem-head">
      <span class="telem-head-title">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        Market Overview
      </span>
      <button class="telem-link" onclick="switchView('home')">View More &rarr;</button>
    </div>
    ${m ? `<div class="market-hero-row">
        ${RoyaltyGraphics.renderBitcoinMedallion()}
        <div style="min-width:0; flex:1;">
          <div style="font-size:10.5px; letter-spacing:0.10em; color:var(--muted);">BTCINR</div>
          <div class="mono ${priv ? 'privacy-sensitive' : ''}" style="font-size:18px; font-weight:700; color:#FFF2CC; line-height:1.2;">${fmtInr(m.last_price)}</div>
          <div class="mono" style="font-size:11.5px; color:${chgCol}; font-weight:700;">${arrow}${Number(m.change_24h_pct || 0).toFixed(2)}%</div>
        </div>
      </div>
      ${RoyaltyGraphics.renderSparkline(candleSlice.length >= 2 ? candleSlice : m.candles, m.change_24h_pct, priv)}
      <div class="telem-range-row">
        ${['1D', '1W', '1M', '3M', '1Y'].map(r => `<button class="telem-range-pill ${marketRange === r ? 'active' : ''}" onclick="marketRange='${r}'; renderTodayPanel()">${r}</button>`).join('')}
      </div>`
      : '<div style="font-size:12px; color:var(--muted);">Loading BTCINR pulse...</div>'}
  </div>

  <div class="telem-card">
    <div class="telem-head">
      <span class="telem-head-title">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        Brain Health
      </span>
      <span class="telem-badge-ok" style="cursor:pointer;" onclick="switchView('brains')"><span class="dot-sm"></span> ${readyCount > 0 ? 'Optimal' : 'Standby'}</span>
    </div>
    <div class="brain-health-grid">
      <div onclick="switchView('brains')" title="Open AI Brains">${RoyaltyGraphics.renderBrainRing(readyCount, provs.length)}</div>
      <div class="brain-health-list">
        ${provs.length ? provs.map(p => {
          const ok = p.status === 'ready';
          const warn = p.status.startsWith('cooling');
          const c = ok ? 'var(--success)' : (warn ? 'var(--warning)' : 'var(--danger)');
          return `<div class="brain-health-row">
            <span class="brain-health-name"><span class="dot-sm" style="color:${c};"></span>${esc(p.name)}</span>
            <span class="mono" style="font-size:10.5px; color:var(--muted);">${p.today || 0} req</span>
          </div>`;
        }).join('') : '<div style="font-size:11.5px; color:var(--muted);">No API keys detected.</div>'}
      </div>
    </div>
  </div>

  <div class="telem-card">
    <div class="telem-head">
      <span class="telem-head-title">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
        Recent Actions
      </span>
      <button class="telem-link" onclick="switchView('history'); switchHistoryTab('activity')">View All &rarr;</button>
    </div>
    <div class="timeline-list">
      ${acts.length ? acts.map(a => `<div class="timeline-row">
        <span class="timeline-name mono">${esc(a.tool)}</span>
        <span class="timeline-time">${esc((a.time || '').slice(11, 16) || a.status)}</span>
      </div>`).join('') : '<div style="font-size:11.5px; color:var(--muted);">No actions recorded yet.</div>'}
    </div>
  </div>

  <div class="telem-card">
    <div class="telem-head">
      <span class="telem-head-title">Tasks Due</span>
      <span class="pill accent">${due.length}</span>
    </div>
    ${due.length ? due.map(t => `<div style="display:flex; justify-content:space-between; align-items:center; padding:3px 0; font-size:12px;">
      <span>#${t.id} ${esc(t.title)}</span>
      <button class="btn btn-sm" onclick="quickTaskAction('complete', ${t.id})">&#10003;</button>
    </div>`).join('') : '<div style="font-size:11.5px; color:var(--muted);">Nothing due today.</div>'}
    <div style="display:flex; gap:6px; margin-top:8px;">
      <input id="todayTaskInp" placeholder="Quick capture task..." style="flex:1; padding:5px 8px; font-size:11.5px;" />
      <button class="btn btn-sm btn-primary" onclick="addQuickTask('todayTaskInp')">Add</button>
    </div>
  </div>`;
}

function renderHomeDashboard() {
  const grid = document.getElementById('homeGrid');
  const priv = !!state?.settings?.privacy_mode;
  const m = marketDataCache;
  const p = portfolioDataCache;
  const s = dashSummaryCache;
  const lp = laptopStatusCache;
  const name = state?.memory?.profile?.name;
  const due = (s?.today?.due_or_overdue) || [];
  const provs = (state?.usage?.providers || []).filter(pr => pr.key_present);
  const readyProvs = provs.filter(pr => pr.status === 'ready').length;
  const acts = (s?.activity || state?.memory?.recent_history || []).slice(0, 5);

  const chg = m ? (m.change_24h_pct || 0) : 0;
  const arrow = chg >= 0 ? '▲ +' : '▼ ';
  const col = chg >= 0 ? 'var(--success)' : 'var(--danger)';
  const sliceMap = { '1D': 16, '1W': 24, '1M': 36, '3M': 48, '1Y': 60 };
  const candleSlice = (m?.candles || []).slice(-(sliceMap[marketRange] || 24));

  grid.innerHTML = `
  <div class="card kg-card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><circle cx="4" cy="6" r="2"/><circle cx="20" cy="6" r="2"/><circle cx="4" cy="18" r="2"/><circle cx="20" cy="18" r="2"/><line x1="6" y1="7" x2="10" y2="10"/><line x1="18" y1="7" x2="14" y2="10"/><line x1="6" y1="17" x2="10" y2="14"/><line x1="18" y1="17" x2="14" y2="14"/></svg>
        Knowledge Constellation
      </span>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm" onclick="switchView('memory'); activeMemTab='graph'; renderMemoryView()">Explore Graph</button>
        <button class="btn btn-sm btn-primary" onclick="refreshDashboard()">Sync Telemetry</button>
      </div>
    </div>
    <div style="font-size:12px; color:var(--muted); margin-bottom:8px;">Click any star node to jump directly to your local projects, skills, tasks, watchlist, or WhatsApp contacts.</div>
    ${RoyaltyGraphics.renderKnowledgeGraph(state?.memory, state?._waContacts)}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>
        System Status
      </span>
      <div style="display:flex; align-items:center; gap:8px;">
        <span class="telem-badge-ok"><span class="dot-sm"></span> ${lp ? 'Online' : 'Syncing'}</span>
        <button class="btn btn-sm" onclick="refreshDashboard()">Refresh</button>
        <button class="btn btn-sm btn-primary" onclick="askFromDash('Check my laptop battery, CPU, RAM and disk')">Diagnose</button>
      </div>
    </div>
    ${RoyaltyGraphics.renderSystemRings(lp)}
    ${lp ? `<div class="mini-subgrid">
      <div class="mini-stat"><span style="color:var(--muted);">Free Disk</span><strong class="mono">${esc(lp.disk_free_gb)} GB</strong></div>
      <div class="mini-stat"><span style="color:var(--muted);">Power</span><strong class="mono">${lp.power_plugged ? 'AC Plugged' : 'On Battery'}</strong></div>
    </div>` : ''}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        Market Overview ${m?.simulated ? '<span class="pill warn">Simulated</span>' : ''}
      </span>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm" onclick="btcExpanded=!btcExpanded; renderHomeDashboard()">${btcExpanded ? 'Simple' : 'Candles'}</button>
        <button class="btn btn-sm" onclick="refreshDashboard()">Refresh</button>
        <button class="btn btn-sm btn-primary" onclick="askFromDash('Give me a full BTC market report')">Ask</button>
      </div>
    </div>
    ${m ? `<div class="market-hero-row">
      ${RoyaltyGraphics.renderBitcoinMedallion()}
      <div style="flex:1; min-width:0;">
        <div style="font-size:10.5px; letter-spacing:0.10em; color:var(--muted);">BTCINR</div>
        <div class="mono ${priv ? 'privacy-sensitive' : ''}" style="font-size:21px; font-weight:700; color:#FFF2CC; line-height:1.2;">${fmtInr(m.last_price)}</div>
        <div class="mono" style="color:${col}; font-size:12px; font-weight:700;">${arrow}${Number(chg).toFixed(2)}%</div>
      </div>
      ${RoyaltyGraphics.renderRSIGauge(m.rsi14, priv)}
    </div>
    ${btcExpanded ? RoyaltyGraphics.renderCandlesticks(m.candles) : RoyaltyGraphics.renderSparkline(candleSlice.length >= 2 ? candleSlice : m.candles, chg, priv)}
    <div class="telem-range-row">
      ${['1D', '1W', '1M', '3M', '1Y'].map(r => `<button class="telem-range-pill ${marketRange === r ? 'active' : ''}" onclick="marketRange='${r}'; renderHomeDashboard()">${r}</button>`).join('')}
    </div>` : '<div class="muted">Click Refresh to load BTC market data.</div>'}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
        Portfolio Vault ${p?.simulated ? '<span class="pill warn">Simulated</span>' : ''}
      </span>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm" onclick="refreshDashboard()">Refresh</button>
        <button class="btn btn-sm btn-primary" onclick="askFromDash('Show my CoinDCX portfolio')">Ask</button>
      </div>
    </div>
    ${p?.status === 'ok' ? `<div class="mono ${priv ? 'privacy-sensitive' : ''}" style="font-size:22px; font-weight:700; color:#FFF2CC;">${fmtInr(p.total_value_inr)}</div>
      <div class="mini-subgrid" style="margin-bottom:10px;">
        <div class="mini-stat ${priv ? 'privacy-sensitive' : ''}"><span style="color:var(--muted);">Available</span><strong class="mono">${fmtInr(p.available_inr)}</strong></div>
        <div class="mini-stat ${priv ? 'privacy-sensitive' : ''}"><span style="color:var(--muted);">Locked</span><strong class="mono">${fmtInr(p.locked_inr)}</strong></div>
      </div>
      ${(p.holdings || []).slice(0, 4).map(h => `<div style="display:flex; justify-content:space-between; font-size:12.5px; padding:4px 0; border-bottom:1px solid rgba(255,255,255,0.05);" class="${priv ? 'privacy-sensitive' : ''}">
        <span class="mono">${esc(h.currency)} (${h.amount})</span><span class="mono" style="color:#FFF2CC;">${fmtInr(h.value_inr)}</span>
      </div>`).join('')}` : `<div style="display:flex; align-items:center; justify-content:space-between; gap:10px; padding:10px 0;">
        <div>
          <div style="font-size:13px; color:var(--text); font-weight:600;">${esc(p?.error === 'Unavailable' ? 'Exchange keys not connected' : (p?.error || 'Click Refresh to sync'))}</div>
          <div style="font-size:11.5px; color:var(--muted); margin-top:2px;">Add CoinDCX keys or enable Demo Mode in Settings to inspect live holdings.</div>
        </div>
        <button class="btn btn-sm" onclick="switchView('settings')">Configure</button>
      </div>`}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
        Today &middot; ${new Date().toLocaleDateString()}
      </span>
      <button class="btn btn-sm btn-primary" onclick="askFromDash('What tasks are due today?')">Ask</button>
    </div>
    <div style="margin-bottom:10px; font-size:13px;">Hello${name ? ' <strong style="color:#FFF2CC;">' + esc(name) + '</strong>' : ''}. You have <strong>${due.length}</strong> task(s) due or overdue.</div>
    ${due.length ? `<div class="timeline-list" style="margin-bottom:10px;">
      ${due.slice(0, 3).map(t => `<div class="timeline-row"><span class="timeline-name">#${t.id} ${esc(t.title)}</span><button class="btn btn-sm" onclick="quickTaskAction('complete', ${t.id})">&#10003;</button></div>`).join('')}
    </div>` : ''}
    <div style="display:flex; gap:6px;">
      <input id="homeTaskInp" placeholder="Quick capture task..." style="flex:1;" />
      <button class="btn btn-primary btn-sm" onclick="addQuickTask('homeTaskInp')">Add</button>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/></svg>
        Job Matches
      </span>
      <button class="btn btn-sm btn-primary" onclick="askFromDash('Find AI Engineer jobs that fit my profile')">Find jobs</button>
    </div>
    ${(s?.jobs || []).length ? `<div class="timeline-list">
      ${s.jobs.map(j => `<div class="timeline-row" style="align-items:flex-start;">
        <div style="flex:1; min-width:0;">
          <div style="font-size:12.5px;"><strong>${esc(j.title)}</strong> <span style="color:var(--muted);">@ ${esc(j.company || 'Company')}</span></div>
          <div style="font-size:11px; color:var(--muted);">${esc((j.match_reasons || []).join(', '))} &middot; <a href="${esc(j.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent);">Open &rarr;</a></div>
        </div>
      </div>`).join('')}
    </div>` : '<div style="font-size:12.5px; color:var(--muted);">No cached job search yet. Click Find jobs to run a ranked search.</div>'}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M22 6l-10 7L2 6"/></svg>
        Inbox Brief
      </span>
      <button class="btn btn-sm btn-primary" onclick="askFromDash('Check my unread mails and tell me what needs a reply')">Check mail</button>
    </div>
    ${s?.mail?.needs_reply ? `<div style="margin-bottom:8px; font-size:12.5px;">Unread: <strong style="color:#FFF2CC;">${s.mail.unread_count}</strong></div><div class="timeline-list">` + s.mail.needs_reply.map(m => `<div class="timeline-row" style="align-items:flex-start;"><div style="flex:1; min-width:0;"><strong class="${priv ? 'privacy-sensitive' : ''}">${esc(m.subject)}</strong><div style="color:var(--muted); font-size:11.5px;">${esc(m.summary)}</div></div></div>`).join('') + '</div>'
      : (s?.mail?.recent?.length ? `<div class="timeline-list">` + s.mail.recent.slice(0, 3).map(m => `<div class="timeline-row"><span class="timeline-name ${priv ? 'privacy-sensitive' : ''}">${esc(m.subject)}</span></div>`).join('') + '</div>' : '<div style="font-size:12.5px; color:var(--muted);">Click Check mail to summarize unread mail.</div>')}
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
        Brain Health &amp; Recent Actions
      </span>
      <div style="display:flex; align-items:center; gap:8px;">
        <span class="telem-badge-ok"><span class="dot-sm"></span> ${readyProvs > 0 ? 'Optimal' : 'Standby'}</span>
        <button class="btn btn-sm" onclick="switchView('brains')">Brains</button>
      </div>
    </div>
    <div class="brain-health-grid" style="margin-bottom:12px;">
      <div onclick="switchView('brains')" title="Open AI Brains">${RoyaltyGraphics.renderBrainRing(readyProvs, provs.length)}</div>
      <div class="brain-health-list">
        ${provs.slice(0, 4).map(pr => {
          const ok = pr.status === 'ready';
          const c = ok ? 'var(--success)' : 'var(--warning)';
          return `<div class="brain-health-row">
            <span class="brain-health-name"><span class="dot-sm" style="color:${c};"></span>${esc(pr.name)}</span>
            <span class="mono" style="font-size:11px; color:var(--muted);">${pr.today || 0} req</span>
          </div>`;
        }).join('')}
      </div>
    </div>
    <div class="timeline-list">
      ${acts.length ? acts.map(a => `<div class="timeline-row">
        <span class="timeline-name mono">${esc(a.tool)}</span>
        <span class="timeline-time">${esc((a.time || '').slice(11, 16) || a.status)}</span>
      </div>`).join('') : '<div style="font-size:11.5px; color:var(--muted);">No recent actions.</div>'}
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <span class="card-title">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 4l7.07 17 2.51-7.39L21 11.07z"/></svg>
        Desktop &amp; Window Operator
      </span>
      <div style="display:flex; align-items:center; gap:6px;">
        <span class="pill ${state?.settings?.desktop_control_enabled !== false ? 'ok' : 'warn'}">${state?.settings?.desktop_control_enabled !== false ? 'Armed' : 'Paused'}</span>
        <button class="btn btn-sm" onclick="refreshDashboard()">Sync</button>
      </div>
    </div>
    <div style="font-size:11.5px; color:var(--muted); margin-bottom:8px;">Active: <strong style="color:#FFF2CC;">${esc(desktopWindowsCache?.data?.active_window || 'Syncing...')}</strong> &middot; Failsafe: move cursor to <code>(0,0)</code></div>
    ${desktopWindowsCache?.data?.desktop_session && desktopWindowsCache.data.desktop_session.interactive === false ? `<div style="font-size:11.5px; color:var(--warning); background:var(--warning-soft); border:1px solid rgba(242,184,75,0.35); border-radius:10px; padding:8px 10px; margin-bottom:10px;">Running in isolated desktop <code>${esc(desktopWindowsCache.data.desktop_session.desktop)}</code>. Run <code>stop_royalty.vbs</code> then double-click <code>launch_royalty.vbs</code> on your desktop so ROYALTY controls your live screen, tabs, apps &amp; WhatsApp.</div>` : ''}
    <div class="desktop-quick-grid">
      <button class="btn btn-sm btn-primary" onclick="askFromDash('Look at my current screen and summarize what is open')">See Screen</button>
      <button class="btn btn-sm" onclick="askFromDash('Open YouTube in the browser')">YouTube</button>
      <button class="btn btn-sm" onclick="desktopWindowAction('minimize_all', '')">Show Desktop</button>
      <button class="btn btn-sm" onclick="desktopWindowAction('snap_left', '')">Snap Left</button>
      <button class="btn btn-sm" onclick="desktopWindowAction('snap_right', '')">Snap Right</button>
      <button class="btn btn-sm" onclick="askFromDash('Take a screenshot and save it for me')">Screenshot</button>
    </div>
    <div class="win-list">
      ${((desktopWindowsCache?.data?.windows) || []).slice(0, 8).map(w => {
        const safeT = encodeURIComponent(w.title || '').replace(/'/g, '%27');
        return `<div class="win-row">
        <div class="win-row-info">
          <div class="win-row-title" title="${esc(w.title)}">${esc(w.title)}</div>
          <div class="win-row-sub mono">${esc(w.process || '')}${w.minimized ? ' · minimized' : ''}</div>
        </div>
        <div style="display:flex; gap:4px; flex-shrink:0;">
          <button class="btn btn-sm" onclick="desktopWindowAction('focus', decodeURIComponent('${safeT}'))">Focus</button>
          <button class="btn btn-sm" onclick="desktopWindowAction('minimize', decodeURIComponent('${safeT}'))">Min</button>
          <button class="btn btn-sm btn-danger" onclick="desktopWindowAction('close', decodeURIComponent('${safeT}'))">&times;</button>
        </div>
      </div>`;
      }).join('') || '<div style="font-size:11.5px; color:var(--muted);">No windows listed yet. Click Sync to inspect open apps.</div>'}
    </div>
  </div>`;
}

function askFromDash(q) {
  switchView('chat');
  sendMessage(q);
}

// ---------------- History Page & Ctrl+K ----------------
function switchHistoryTab(tab) {
  activeHistTab = tab;
  document.getElementById('histTabConvs').classList.toggle('active', tab === 'convs');
  document.getElementById('histTabAct').classList.toggle('active', tab === 'activity');
  renderHistoryView();
}

async function renderHistoryView() {
  const body = document.getElementById('historyBody');
  if (activeHistTab === 'convs') {
    const convs = state?.conversations || [];
    const emptyCount = convs.filter(c => !(c.count || 0)).length;
    const cleanBar = emptyCount > 0
      ? `<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; gap:8px;">
           <span style="font-size:12.5px; color:var(--muted);">${emptyCount} empty conversation${emptyCount === 1 ? '' : 's'} with 0 messages</span>
           <button class="btn btn-sm btn-danger" onclick="clearEmptyConvs()">Clear empty (${emptyCount})</button>
         </div>`
      : '';
    body.innerHTML = convs.length ? `${cleanBar}<div class="card"><table class="data-table">
      <thead><tr><th>Conversation</th><th>Updated</th><th>Msgs</th><th>Actions</th></tr></thead>
      <tbody>${convs.map(c => `<tr>
        <td><a href="#" onclick="openConversation('${esc(c.id)}'); return false;" style="color:var(--text); font-weight:600; text-decoration:none;">${c.pinned ? '📌 ' : ''}${esc(c.title)}</a></td>
        <td class="mono" style="font-size:11.5px; color:var(--muted);">${esc((c.updated_at || '').replace('T', ' '))}</td>
        <td class="mono">${c.count || 0}</td>
        <td style="display:flex; gap:5px; flex-wrap:wrap;">
          <button class="btn btn-sm" onclick="pinConv('${esc(c.id)}', ${!c.pinned})">${c.pinned ? 'Unpin' : 'Pin'}</button>
          <button class="btn btn-sm" onclick="renameConv('${esc(c.id)}', '${esc(c.title)}')">Rename</button>
          <a class="btn btn-sm" href="/api/conversations/${esc(c.id)}/export?fmt=md" download>Export</a>
          <button class="btn btn-sm btn-danger" onclick="deleteConv('${esc(c.id)}')">Delete</button>
        </td>
      </tr>`).join('')}</tbody>
    </table></div>` : '<div class="card">No saved conversations yet.</div>';
    return;
  }

  const res = await fetch(`/api/activity?filter=${encodeURIComponent(activeActFilter)}`);
  const data = await res.json();
  const filters = ['all', 'mail', 'orders', 'research', 'errors'];
  body.innerHTML = `<div style="display:flex; gap:6px; margin-bottom:10px; flex-wrap:wrap;">
    ${filters.map(f => `<button class="subtab ${activeActFilter === f ? 'active' : ''}" onclick="activeActFilter='${f}'; renderHistoryView()">${f[0].toUpperCase() + f.slice(1)}</button>`).join('')}
  </div>
  <div class="card"><table class="data-table">
    <thead><tr><th>Time</th><th>Tool</th><th>Summary</th><th>Result</th></tr></thead>
    <tbody>${(data.entries || []).map(e => `<tr style="cursor:${e.conversation_id ? 'pointer' : 'default'};" onclick="${e.conversation_id ? `openConversation('${esc(e.conversation_id)}')` : ''}">
      <td class="mono" style="font-size:11.5px; color:var(--muted);">${esc((e.time || '').replace('T', ' '))}</td>
      <td class="mono">${esc(e.tool)}</td>
      <td class="${state?.settings?.privacy_mode ? 'privacy-sensitive' : ''}">${esc(e.summary)}</td>
      <td><span class="pill ${e.status === 'error' ? 'err' : 'ok'}">${esc(e.status)}</span></td>
    </tr>`).join('')}</tbody>
  </table></div>`;
}

async function pinConv(cid, pinned) {
  await fetch(`/api/conversations/${encodeURIComponent(cid)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ pinned }) });
  state.conversations = (await (await fetch('/api/conversations')).json()).conversations;
  renderAllPanels();
}

let _dialogResolve = null;

function showDialogModal({
  title = 'Confirm',
  message = '',
  confirmLabel = 'Confirm',
  danger = false,
  hideCancel = false,
  inputValue = undefined,
  inputPlaceholder = '',
  requiredText = '',
} = {}) {
  if (_dialogResolve) closeDialogModal(null);
  const modal = document.getElementById('dialogModal');
  const titleEl = document.getElementById('dialogTitle');
  const msgEl = document.getElementById('dialogMessage');
  const inpEl = document.getElementById('dialogInput');
  const cancelBtn = document.getElementById('dialogCancelBtn');
  const confirmBtn = document.getElementById('dialogConfirmBtn');
  const hasInput = inputValue !== undefined || Boolean(inputPlaceholder) || Boolean(requiredText);

  titleEl.textContent = title;
  msgEl.textContent = message;
  cancelBtn.style.display = hideCancel ? 'none' : '';
  confirmBtn.textContent = confirmLabel;
  confirmBtn.className = danger ? 'btn btn-danger' : 'btn btn-primary';

  if (hasInput) {
    inpEl.style.display = 'block';
    inpEl.value = inputValue != null ? String(inputValue) : '';
    inpEl.placeholder = inputPlaceholder || '';
  } else {
    inpEl.style.display = 'none';
    inpEl.value = '';
  }

  const syncConfirmEnabled = () => {
    confirmBtn.disabled = Boolean(requiredText) && inpEl.value.trim() !== requiredText;
  };
  syncConfirmEnabled();

  return new Promise(resolve => {
    _dialogResolve = resolve;
    inpEl.oninput = syncConfirmEnabled;
    inpEl.onkeydown = e => {
      if (e.key === 'Enter' && !confirmBtn.disabled) {
        e.preventDefault();
        closeDialogModal(hasInput ? inpEl.value.trim() : true);
      }
    };
    confirmBtn.onclick = () => closeDialogModal(hasInput ? inpEl.value.trim() : true);
    modal.classList.add('show');
    setTimeout(() => {
      if (hasInput) { inpEl.focus(); inpEl.select(); }
      else confirmBtn.focus();
    }, 20);
  });
}

function closeDialogModal(val) {
  const modal = document.getElementById('dialogModal');
  if (modal) modal.classList.remove('show');
  const res = _dialogResolve;
  _dialogResolve = null;
  if (res) res(val);
}

async function renameConv(cid, cur) {
  const title = await showDialogModal({
    title: 'Rename conversation',
    message: 'Enter a new title for this conversation:',
    inputValue: cur || '',
    inputPlaceholder: 'Conversation title',
    confirmLabel: 'Save',
  });
  if (!title) return;
  await fetch(`/api/conversations/${encodeURIComponent(cid)}`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title }) });
  state.conversations = (await (await fetch('/api/conversations')).json()).conversations;
  if (cid === currentConvId) document.getElementById('topConvTitle').textContent = title;
  renderAllPanels();
}

async function deleteConv(cid) {
  const found = (state?.conversations || []).find(c => c.id === cid);
  const label = found?.title || 'this conversation';
  const ok = await showDialogModal({
    title: 'Delete conversation',
    message: `Delete "${label}"? This action cannot be undone.`,
    confirmLabel: 'Delete',
    danger: true,
  });
  if (!ok) return;
  await fetch(`/api/conversations/${encodeURIComponent(cid)}`, { method: 'DELETE' });
  state.conversations = (await (await fetch('/api/conversations')).json()).conversations;
  if (cid === currentConvId) {
    currentConvId = null;
    currentConv = null;
    document.getElementById('topConvTitle').textContent = 'New conversation';
    renderChatMessages([]);
  }
  renderAllPanels();
}

async function clearEmptyConvs() {
  const empties = (state?.conversations || []).filter(c => !(c.count || 0));
  if (!empties.length) return;
  const ok = await showDialogModal({
    title: 'Clear empty chats',
    message: `Remove ${empties.length} empty conversation${empties.length === 1 ? '' : 's'} with 0 messages?`,
    confirmLabel: 'Clear empty',
    danger: true,
  });
  if (!ok) return;
  await Promise.all(empties.map(c => fetch(`/api/conversations/${encodeURIComponent(c.id)}`, { method: 'DELETE' })));
  state.conversations = (await (await fetch('/api/conversations')).json()).conversations;
  if (currentConvId && empties.some(c => c.id === currentConvId)) {
    currentConvId = null;
    currentConv = null;
    document.getElementById('topConvTitle').textContent = 'New conversation';
    renderChatMessages([]);
  }
  renderAllPanels();
}

function openSearchModal() {
  document.getElementById('searchModal').classList.add('show');
  const inp = document.getElementById('globalSearchInput');
  inp.value = ''; inp.focus();
  runGlobalSearch();
}
function closeSearchModal() { document.getElementById('searchModal').classList.remove('show'); }

async function runGlobalSearch() {
  const q = document.getElementById('globalSearchInput').value.trim();
  const data = await (await fetch(`/api/conversations?q=${encodeURIComponent(q)}`)).json();
  const box = document.getElementById('globalSearchResults');
  const hl = txt => {
    const safe = esc(txt);
    if (!q) return safe;
    return safe.replace(new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), m => `<mark style="background:var(--accent-soft); color:var(--accent);">${m}</mark>`);
  };
  box.innerHTML = (data.conversations || []).map(c => `<div style="padding:8px; border-bottom:1px solid var(--border); cursor:pointer;" onclick="closeSearchModal(); openConversation('${esc(c.id)}')">
    <div style="font-weight:600;">${hl(c.title)}</div>
    ${c.match_snippet ? `<div style="font-size:12px; color:var(--muted);">${hl(c.match_snippet)}</div>` : ''}
  </div>`).join('') || '<div style="padding:12px; color:var(--muted);">No matching conversations.</div>';
}

// ---------------- Memory Page (Section 11) ----------------
const MEM_TABS = [
  ['profile', 'Profile'], ['graph', 'Knowledge Graph'], ['contacts', 'WhatsApp Contacts'], ['job_search', 'Job search'], ['trading', 'Trading'],
  ['personal', 'Personal'], ['mail_preferences', 'Mail style'],
  ['watchlist', 'Watchlist'], ['notes', 'Notes'], ['tasks', 'Tasks'],
];
const LIST_FIELDS = new Set(['skills', 'preferred_roles', 'roles_to_avoid', 'education', 'certifications', 'projects', 'other_links', 'target_companies', 'coins', 'preferences']);
let waContactFilter = '';

function renderMemoryView() {
  document.getElementById('memTabs').innerHTML = MEM_TABS.map(([k, lbl]) =>
    `<button class="subtab ${activeMemTab === k ? 'active' : ''}" onclick="activeMemTab='${k}'; renderMemoryView()">${lbl}</button>`
  ).join('');

  const body = document.getElementById('memBody');
  const mem = state?.memory || {};

  if (activeMemTab === 'graph') {
    body.innerHTML = `<div class="card kg-card">
      <div class="card-head">
        <span class="card-title">Local Knowledge Constellation</span>
        <span class="pill accent">Interactive Map</span>
      </div>
      <div style="font-size:12.5px; color:var(--muted); margin-bottom:12px;">
        Your projects, technical stack, due tasks, watchlist, and WhatsApp hub connected inside local Obsidian storage. Click any node to open its tab.
      </div>
      ${RoyaltyGraphics.renderKnowledgeGraph(mem, state?._waContacts)}
    </div>`;
    return;
  }

  if (activeMemTab === 'contacts') {
    if (state && !state._waLoaded && !state._waLoading) {
      refreshWhatsAppContacts(true);
    }
    const list = state?._waContacts || [];
    const scanned = state?._waScanned || [];
    const statusMsg = state?._waStatus || '';
    const isErr = Boolean(state?._waStatusErr);
    body.innerHTML = `<div class="card">
      <div class="card-head" style="flex-wrap:wrap; gap:8px;">
        <span class="card-title">WhatsApp Contacts (${list.length})</span>
        <div style="display:flex; gap:6px; flex-wrap:wrap;">
          <button class="btn btn-sm" onclick="syncGoogleContactsUI()">Sync Google Contacts</button>
          <button class="btn btn-sm" onclick="scanWhatsAppChatsUI()">Scan WhatsApp Chats</button>
          <button class="btn btn-sm" onclick="document.getElementById('waImportFile').click()">Import .vcf / .csv</button>
          <input id="waImportFile" type="file" accept=".vcf,.csv" style="display:none;" onchange="importWhatsAppContactsFileUI(event)" />
          <button class="btn btn-sm" onclick="refreshWhatsAppContacts(true)">Refresh</button>
        </div>
      </div>
      <div style="font-size:12.5px; color:var(--muted); margin-bottom:10px;">
        Say or ask in voice/Live/chat: <em>"WhatsApp Mom I'm reaching in 10 minutes"</em>. Add nicknames so voice transcripts match cleanly.
      </div>
      ${statusMsg ? `<div style="padding:8px 10px; margin-bottom:10px; border-radius:8px; font-size:12.5px; border:1px solid ${isErr ? 'var(--danger)' : 'var(--accent-border)'}; color:${isErr ? 'var(--danger)' : 'var(--text)'};">${esc(statusMsg)}</div>` : ''}
      <div style="display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap;">
        <input id="waName" placeholder="Name (e.g. Mom, Rahul Sharma)" style="flex:1; min-width:150px;" />
        <input id="waPhone" placeholder="Phone (+9198... or 10 digits)" style="width:185px;" />
        <input id="waAliases" placeholder="Nicknames (comma separated)" style="flex:1; min-width:160px;" />
        <button class="btn btn-primary" onclick="saveWhatsAppContactUI()">Save</button>
      </div>
      <div style="margin-bottom:10px;">
        <input id="waSearchInput" placeholder="Filter saved contacts by name, nickname, or phone..." value="${esc(waContactFilter)}" oninput="waContactFilter=this.value; renderWhatsAppContactsRows()" style="width:100%;" />
      </div>
      <div id="waContactsRows"></div>
      ${scanned.length ? `<div style="margin-top:14px; padding-top:10px; border-top:1px solid var(--border);">
        <div style="font-size:12px; color:var(--muted); margin-bottom:6px;">Visible chats in WhatsApp Desktop (tap to fill phone/nickname if needed):</div>
        <div style="display:flex; gap:6px; flex-wrap:wrap;">
          ${scanned.map(n => `<button class="btn btn-sm" onclick="prefillWhatsAppContact(${esc(JSON.stringify(n))})">${esc(n)}</button>`).join('')}
        </div>
      </div>` : ''}
    </div>`;
    renderWhatsAppContactsRows();
    return;
  }

  if (activeMemTab === 'tasks') {
    const tasks = mem.tasks || [];
    body.innerHTML = `<div class="card">
      <div class="card-head"><span class="card-title">Tasks</span></div>
      <div style="display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap;">
        <input id="memTaskTitle" placeholder="Task title..." style="flex:1; min-width:180px;" />
        <input id="memTaskDue" placeholder="Due (today, tomorrow, YYYY-MM-DD)" style="width:210px;" />
        <button class="btn btn-primary" onclick="addQuickTask('memTaskTitle', 'memTaskDue')">Add</button>
      </div>
      ${tasks.map(t => `<div style="display:flex; justify-content:space-between; align-items:center; padding:8px 0; border-bottom:1px solid var(--border);">
        <div><span style="${t.done ? 'text-decoration:line-through; color:var(--muted);' : 'font-weight:600;'}">#${t.id} ${esc(t.title)}</span>
          <span style="font-size:11.5px; color:var(--muted); margin-left:8px;">${esc(t.due_date || 'no due date')}</span></div>
        <div style="display:flex; gap:6px;">
          ${!t.done ? `<button class="btn btn-sm" onclick="quickTaskAction('complete', ${t.id})">Done</button>` : ''}
          <button class="btn btn-sm btn-danger" onclick="quickTaskAction('delete', ${t.id})">Forget</button>
        </div>
      </div>`).join('') || '<div style="color:var(--muted);">No tasks saved.</div>'}
    </div>`;
    return;
  }

  if (activeMemTab === 'watchlist') {
    const wl = mem.watchlist || [];
    body.innerHTML = `<div class="card">
      <div class="card-head"><span class="card-title">Watchlist</span>
        <button class="btn btn-sm btn-danger" onclick="clearMemorySection('watchlist')">Clear section</button></div>
      <div style="display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap;">
        <input id="wlSym" placeholder="Symbol (e.g. BTC)" style="width:120px;" />
        <input id="wlLow" placeholder="Target below" type="number" style="width:130px;" />
        <input id="wlHigh" placeholder="Target above" type="number" style="width:130px;" />
        <button class="btn btn-primary" onclick="saveWatchlistItem()">Save</button>
      </div>
      ${wl.map(w => `<div style="display:flex; justify-content:space-between; padding:8px 0; border-bottom:1px solid var(--border);">
        <span class="mono"><strong>${esc(w.symbol)}</strong> · below ${w.target_below ?? '—'} · above ${w.target_above ?? '—'}</span>
        <button class="btn btn-sm btn-danger" onclick="forgetWatchlist('${esc(w.symbol)}')">Forget</button>
      </div>`).join('') || '<div style="color:var(--muted);">Watchlist empty.</div>'}
    </div>`;
    return;
  }

  if (activeMemTab === 'notes') {
    const notes = mem.notes || [];
    body.innerHTML = `<div class="card">
      <div class="card-head"><span class="card-title">Notes</span>
        <button class="btn btn-sm btn-danger" onclick="clearMemorySection('notes')">Clear section</button></div>
      <div style="display:flex; gap:8px; margin-bottom:12px;">
        <input id="newNoteInp" placeholder="Add a note to remember..." style="flex:1;" />
        <button class="btn btn-primary" onclick="addNoteItem()">Save</button>
      </div>
      ${notes.map(n => `<div style="display:flex; justify-content:space-between; padding:8px 0; border-bottom:1px solid var(--border);">
        <span>${esc(n)}</span>
        <button class="btn btn-sm btn-danger" onclick="forgetNote(${esc(JSON.stringify(n))})">Forget</button>
      </div>`).join('') || '<div style="color:var(--muted);">No notes saved.</div>'}
    </div>`;
    return;
  }

  // Dict sections (profile, job_search, trading, personal, mail_preferences)
  const secObj = mem[activeMemTab] || {};
  body.innerHTML = `<div class="card">
    <div class="card-head">
      <span class="card-title">${esc(activeMemTab.replace('_', ' '))}</span>
      <button class="btn btn-sm btn-danger" onclick="clearMemorySection('${esc(activeMemTab)}')">Clear section</button>
    </div>
    <div style="display:grid; gap:12px;">
      ${Object.entries(secObj).map(([k, v]) => {
        if (LIST_FIELDS.has(k)) {
          const arr = Array.isArray(v) ? v : [];
          return `<div>
            <div style="font-size:12px; color:var(--muted); margin-bottom:4px;">${esc(k)}</div>
            <div style="display:flex; flex-wrap:wrap; gap:6px; margin-bottom:6px;">
              ${arr.map(item => `<span class="pill">${esc(item)} <button style="border:none; background:none; color:var(--danger); cursor:pointer; padding:0 2px;" onclick="removeListFieldItem('${esc(activeMemTab)}','${esc(k)}',${esc(JSON.stringify(item))})">&times;</button></span>`).join('')}
            </div>
            <div style="display:flex; gap:6px;">
              <input id="add-${k}" placeholder="Add ${esc(k)}..." style="flex:1;" />
              <button class="btn btn-sm" onclick="addListFieldItem('${esc(activeMemTab)}','${esc(k)}')">Add</button>
            </div>
          </div>`;
        }
        return `<div style="display:grid; gap:4px;">
          <label style="font-size:12px; color:var(--muted);">${esc(k)}</label>
          <div style="display:flex; gap:6px;">
            <input class="mem-scalar" data-key="${esc(k)}" value="${esc(v || '')}" style="flex:1;" />
            <button class="btn btn-sm btn-danger" onclick="forgetScalarField('${esc(activeMemTab)}','${esc(k)}')">Forget</button>
          </div>
        </div>`;
      }).join('')}
    </div>
    <div style="margin-top:14px; display:flex; justify-content:flex-end;">
      <button class="btn btn-primary" onclick="saveScalarSection('${esc(activeMemTab)}')">Save changes</button>
    </div>
  </div>`;
}

async function addListFieldItem(sec, key) {
  const inp = document.getElementById('add-' + key);
  const val = inp.value.trim(); if (!val) return;
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sec, data: { [key]: val }, mode: 'merge' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function removeListFieldItem(sec, key, item) {
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sec, data: { [key]: item }, mode: 'remove' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function forgetScalarField(sec, key) {
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sec, data: { [key]: '' }, mode: 'remove' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function saveScalarSection(sec) {
  const data = {};
  document.querySelectorAll('.mem-scalar').forEach(el => { data[el.dataset.key] = el.value; });
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sec, data, mode: 'merge' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function clearMemorySection(sec) {
  const ok = await showDialogModal({
    title: 'Clear memory section',
    message: `Clear all items in "${sec}"? This cannot be undone.`,
    confirmLabel: 'Clear',
    danger: true,
  });
  if (!ok) return;
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: sec, mode: 'clear' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function saveWatchlistItem() {
  const sym = document.getElementById('wlSym').value.trim(); if (!sym) return;
  const entry = { symbol: sym, target_below: document.getElementById('wlLow').value, target_above: document.getElementById('wlHigh').value };
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: 'watchlist', data: entry, mode: 'merge' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function forgetWatchlist(sym) {
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: 'watchlist', data: { symbol: sym }, mode: 'remove' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function addNoteItem() {
  const val = document.getElementById('newNoteInp').value.trim(); if (!val) return;
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: 'notes', data: val, mode: 'merge' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function forgetNote(text) {
  const r = await (await fetch('/api/memory', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section: 'notes', data: text, mode: 'remove' }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}
async function importMemoryFile(ev) {
  const f = ev.target.files[0]; if (!f) return;
  const obj = JSON.parse(await f.text());
  const r = await (await fetch('/api/memory/import', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data: obj }) })).json();
  if (r.memory) { state.memory = r.memory; renderAllPanels(); }
}

async function addQuickTask(titleId, dueId = null) {
  const inp = document.getElementById(titleId);
  const title = inp.value.trim(); if (!title) return;
  const due = dueId ? document.getElementById(dueId).value.trim() : 'today';
  const res = await fetch('/api/tasks', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: 'add', title, due_date: due }) });
  const data = await res.json();
  if (res.ok) { inp.value = ''; state.memory = data.memory; renderAllPanels(); }
}
async function quickTaskAction(action, taskId) {
  const res = await fetch('/api/tasks', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, task_id: taskId }) });
  const data = await res.json();
  if (res.ok) { state.memory = data.memory; renderAllPanels(); }
}

function renderWhatsAppContactsRows() {
  const host = document.getElementById('waContactsRows');
  if (!host || !state) return;
  const list = state._waContacts || [];
  const q = (waContactFilter || '').trim().toLowerCase();
  const filtered = q ? list.filter(c => {
    const hay = [c.name, c.phone, ...(c.aliases || [])].join(' ').toLowerCase();
    return hay.includes(q);
  }) : list;
  host.innerHTML = filtered.map(c => {
    const aliases = (c.aliases || []).filter(Boolean);
    return `<div style="display:flex; justify-content:space-between; align-items:center; gap:8px; padding:8px 0; border-bottom:1px solid var(--border); flex-wrap:wrap;">
      <div>
        <strong>${esc(c.name)}</strong>
        <span class="mono" style="margin-left:8px; font-size:12px; color:var(--muted);">${esc(c.phone)}</span>
        ${aliases.length ? `<span style="margin-left:8px; font-size:11.5px; color:var(--accent);">[${esc(aliases.join(', '))}]</span>` : ''}
        <span style="margin-left:6px; font-size:10.5px; color:var(--muted);">${esc(c.source || '')}</span>
      </div>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm" onclick="prefillWhatsAppContact(${esc(JSON.stringify(c.name))}, ${esc(JSON.stringify(c.phone))}, ${esc(JSON.stringify(aliases.join(', ')))})">Edit</button>
        <button class="btn btn-sm btn-danger" onclick="deleteWhatsAppContactUI(${esc(JSON.stringify(c.phone || c.name))})">Forget</button>
      </div>
    </div>`;
  }).join('') || `<div style="color:var(--muted); padding:6px 0;">${list.length ? 'No matching contacts.' : 'No contacts saved yet. Sync Google Contacts, import a .vcf/.csv export, or add manually above.'}</div>`;
}

function prefillWhatsAppContact(name, phone = '', aliases = '') {
  const nEl = document.getElementById('waName');
  const pEl = document.getElementById('waPhone');
  const aEl = document.getElementById('waAliases');
  if (nEl) nEl.value = name || '';
  if (pEl) pEl.value = phone || '';
  if (aEl) aEl.value = aliases || '';
  (phone ? nEl : pEl)?.focus();
}

async function refreshWhatsAppContacts(renderAfter = true) {
  if (!state) return;
  state._waLoading = true;
  try {
    const res = await fetch('/api/whatsapp/contacts');
    const data = await res.json();
    if (res.ok) {
      state._waContacts = data.contacts || [];
      state._waLoaded = true;
    }
  } finally {
    state._waLoading = false;
    if (renderAfter && activeMemTab === 'contacts') renderMemoryView();
  }
}

async function saveWhatsAppContactUI() {
  const name = (document.getElementById('waName')?.value || '').trim();
  const phone = (document.getElementById('waPhone')?.value || '').trim();
  const aliases = (document.getElementById('waAliases')?.value || '').trim();
  const res = await fetch('/api/whatsapp/contacts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'save', name, phone, aliases }),
  });
  const data = await res.json();
  if (res.ok) {
    state._waContacts = data.contacts || [];
    state._waStatus = `Saved ${name} (${phone}).`;
    state._waStatusErr = false;
  } else {
    state._waStatus = data.error || 'Could not save contact.';
    state._waStatusErr = true;
  }
  renderMemoryView();
}

async function deleteWhatsAppContactUI(query) {
  const res = await fetch('/api/whatsapp/contacts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'delete', query }),
  });
  const data = await res.json();
  if (res.ok) {
    state._waContacts = data.contacts || [];
    state._waStatus = `Removed contact '${query}'.`;
    state._waStatusErr = false;
  } else {
    state._waStatus = data.error || 'Could not remove contact.';
    state._waStatusErr = true;
  }
  renderMemoryView();
}

async function syncGoogleContactsUI() {
  state._waStatus = 'Syncing Google Contacts (check browser if OAuth consent window opens)...';
  state._waStatusErr = false;
  renderMemoryView();
  const res = await fetch('/api/whatsapp/contacts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'sync_google' }),
  });
  const data = await res.json();
  if (res.ok) {
    state._waContacts = data.contacts || [];
    const imp = data.result?.imported ?? 0;
    state._waStatus = `Google Contacts sync complete: ${imp} contacts imported (${state._waContacts.length} total).`;
    state._waStatusErr = false;
  } else {
    state._waStatus = data.error || 'Google Contacts sync failed.';
    state._waStatusErr = true;
  }
  renderMemoryView();
}

async function scanWhatsAppChatsUI() {
  state._waStatus = 'Scanning open WhatsApp Desktop window for visible chats...';
  state._waStatusErr = false;
  renderMemoryView();
  const res = await fetch('/api/whatsapp/contacts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'scan_whatsapp' }),
  });
  const data = await res.json();
  if (res.ok) {
    state._waScanned = data.result?.visible_chats || [];
    state._waStatus = `Found ${state._waScanned.length} visible WhatsApp chats.`;
    state._waStatusErr = false;
  } else {
    state._waStatus = data.error || 'Could not scan WhatsApp Desktop.';
    state._waStatusErr = true;
  }
  renderMemoryView();
}

async function importWhatsAppContactsFileUI(ev) {
  const f = ev.target.files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append('file', f);
  const res = await fetch('/api/whatsapp/import', { method: 'POST', body: fd });
  const data = await res.json();
  if (res.ok) {
    state._waContacts = data.contacts || [];
    const imp = data.result?.imported ?? 0;
    state._waStatus = `Imported ${imp} contacts from ${f.name} (${state._waContacts.length} total).`;
    state._waStatusErr = false;
  } else {
    state._waStatus = data.error || 'Import failed.';
    state._waStatusErr = true;
  }
  ev.target.value = '';
  renderMemoryView();
}

// ---------------- Brains Page (Section 11, B1, B2) ----------------
async function refreshBrains() {
  state.usage = await (await fetch('/api/brains')).json();
  updateBestOptionLabel();
  renderBrainsView();
}

async function benchmarkBrains() {
  const btn = document.getElementById('benchBrainsBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Testing speeds...'; }
  try {
    const r = await (await fetch('/api/brains/test', { method: 'POST' })).json();
    if (r.usage) state.usage = r.usage;
    updateBestOptionLabel();
    renderBrainsView();
  } catch (e) {
    if (btn) { btn.disabled = false; btn.textContent = 'Benchmark Speeds'; }
  }
}

function renderBrainsView() {
  const u = state?.usage || {};
  const nv = (u.pools || {}).nvidia || { used: 0, total: 1000, left: 1000, reserve: 100 };
  const usedPct = Math.min(100, (nv.used / Math.max(1, nv.total)) * 100);
  const resPct = Math.min(100 - usedPct, (nv.reserve / Math.max(1, nv.total)) * 100);
  const availPct = Math.max(0, 100 - usedPct - resPct);
  const pref = state?.settings?.preferred_fast_brain || u.preferred_fast_brain || '';
  const readyOpts = (u.providers || []).filter(p => p.key_present && !p.pool);

  document.getElementById('brainsBody').innerHTML = `
  <div class="card" style="margin-bottom:16px;">
    <div class="card-head">
      <span class="card-title">Brain Network &amp; Latency</span>
      <div style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
        <select style="padding:4px 10px; font-size:12px;" onchange="updateSettings({preferred_fast_brain:this.value}).then(()=>refreshBrains())" title="Preferred Fast Brain">
          <option value="" ${!pref ? 'selected' : ''}>Fast Brain: Auto Priority</option>
          ${readyOpts.map(p => `<option value="${esc(p.name)}" ${pref === p.name ? 'selected' : ''}>Pin Fast: ${esc(p.name)}</option>`).join('')}
        </select>
        <button class="btn btn-sm" onclick="toggleSetting('cross_check')">Second-opinion: ${state?.settings?.cross_check ? 'ON' : 'OFF'}</button>
        <button class="btn btn-sm btn-primary" id="benchBrainsBtn" onclick="benchmarkBrains()">Benchmark Speeds</button>
        <button class="btn btn-sm" onclick="refreshBrains()">Refresh</button>
      </div>
    </div>
    ${RoyaltyGraphics.renderBrainNetwork(u.providers || [])}
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="card-head"><span class="card-title">NVIDIA Free Credit Pool</span><span class="mono" style="font-size:12px;">${nv.used} / ${nv.total} used · ${nv.reserve} reserved for Best</span></div>
    <div class="seg-bar">
      <div class="seg-used" style="width:${usedPct.toFixed(1)}%"></div>
      <div class="seg-avail" style="width:${availPct.toFixed(1)}%"></div>
      <div class="seg-reserve" style="width:${resPct.toFixed(1)}%"></div>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="card-head"><span class="card-title">All Configured Providers (Key values are never shown)</span></div>
    <div style="overflow-x:auto;">
    <table class="data-table">
      <thead><tr><th>Provider</th><th>Family</th><th>Model</th><th>Key</th><th>Status</th><th>Speed</th><th>Today</th><th>Limit</th></tr></thead>
      <tbody>${(u.providers || []).map(p => {
        const ms = p.last_latency_ms;
        const speedPill = ms != null
          ? `<span class="pill ${ms < 1200 ? 'ok' : (ms < 3000 ? 'accent' : 'warn')}">${ms} ms</span>`
          : `<span style="color:var(--muted);">—</span>`;
        return `<tr>
          <td><strong>${esc(p.name)}</strong>${pref === p.name ? ' <span class="pill accent">pinned</span>' : ''}</td>
          <td style="color:var(--muted);">${esc(p.family)}</td>
          <td class="mono" style="font-size:11.5px;">${esc(p.model)}</td>
          <td><span class="pill ${p.key_present ? 'ok' : ''}">${p.key_present ? 'present' : 'missing'}</span></td>
          <td><span class="pill ${p.status === 'ready' ? 'ok' : (p.status.startsWith('cooling') ? 'warn' : 'err')}">${esc(p.status)}</span></td>
          <td class="mono">${speedPill}</td>
          <td class="mono">${p.today}</td>
          <td class="mono">${p.daily_limit || '—'}</td>
        </tr>`;
      }).join('')}</tbody>
    </table>
    </div>
  </div>

  <div class="card">
    <div class="card-head"><span class="card-title">Recent Router Notices</span></div>
    ${(u.recent_errors || []).length ? u.recent_errors.map(e => `<div style="font-size:12.5px; padding:4px 0; border-bottom:1px solid var(--border);"><span class="mono" style="color:var(--muted);">${esc(e.time)}</span> · ${esc(e.message)}</div>`).join('') : '<div style="color:var(--muted); font-size:12.5px;">No recent errors.</div>'}
  </div>`;
}

// ---------------- Settings Page (Section 11) ----------------
function renderSettingsView() {
  const c = state?.settings || {};
  const st = startupStatusCache;
  const setRow = (label, ctrl) => `<div style="display:flex; justify-content:space-between; align-items:center; gap:12px; padding:8px 0; border-bottom:1px solid var(--border);"><span>${label}</span>${ctrl}</div>`;
  document.getElementById('settingsBody').innerHTML = `
  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">System Service, Key-Sequence Wake &amp; Silent Background Arming</span></div>
    ${setRow('Secret typed trigger (anywhere on PC)', `<span class="mono" style="color:var(--accent);">qwertyuiop</span> <span style="color:var(--muted); font-size:12px;">&#8594; opens Wake HUD</span>`)}
    ${setRow('Voice wake keyword (launches Full Screen)', `<span class="mono" style="color:var(--accent);">"Arise"</span>`)}
    ${setRow('Backup global hotkeys', `<span class="mono">Ctrl+Alt+Space <span style="color:var(--muted);">or</span> Ctrl+Shift+R</span>`)}
    ${setRow('Silent background listener at Windows login (no window opens on boot)', st
      ? `<div style="display:flex; align-items:center; gap:8px;">
           <span class="pill ${st.installed ? 'ok' : ''}">${st.installed ? 'Armed' : 'Disabled'}</span>
           <button class="btn btn-sm ${st.installed ? '' : 'btn-primary'}" onclick="toggleWindowsStartup(${!st.installed})">${st.installed ? 'Disarm Startup' : 'Arm Startup'}</button>
         </div>`
      : `<button class="btn btn-sm" onclick="refreshStartupStatus()">Check status</button>`)}
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Voice</span></div>
    ${setRow('ROYALTY Live engine', `<select onchange="updateSettings({live_engine:this.value})">
      <option value="fast" ${(c.live_engine || 'fast') === 'fast' ? 'selected' : ''}>Studio Fast Live — 1 Clear Voice & Full Tools (Recommended)</option>
      <option value="ws" ${c.live_engine === 'ws' ? 'selected' : ''}>Duplex Audio WebSocket (Experimental)</option>
    </select>`)}
    ${setRow('Live studio voice (Duplex WS)', `<select onchange="updateSettings({live_voice_name:this.value})">
      <option value="Charon" ${!c.live_voice_name || c.live_voice_name === 'Charon' ? 'selected' : ''}>Charon — Deep Authoritative Baritone (Recommended)</option>
      <option value="Orus" ${c.live_voice_name === 'Orus' ? 'selected' : ''}>Orus — Firm Sovereign Counsel</option>
      <option value="Fenrir" ${c.live_voice_name === 'Fenrir' ? 'selected' : ''}>Fenrir — Strong Bold Tone</option>
      <option value="Puck" ${c.live_voice_name === 'Puck' ? 'selected' : ''}>Puck — Warm & Conversational</option>
      <option value="Aoede" ${c.live_voice_name === 'Aoede' ? 'selected' : ''}>Aoede — Calm Expressive Voice</option>
      <option value="Kore" ${c.live_voice_name === 'Kore' ? 'selected' : ''}>Kore — Crisp Bright Tone</option>
    </select>`)}
    ${setRow('Fallback / Read-aloud voice', `<select onchange="updateSettings({voice_name:this.value})">
      <option value="en-US-BrianNeural" ${c.voice_name === 'en-US-BrianNeural' ? 'selected' : ''}>Brian — Crystal-Clear Baritone (Fast & Natural)</option>
      <option value="en-US-AndrewNeural" ${c.voice_name === 'en-US-AndrewNeural' ? 'selected' : ''}>Andrew — Warm Natural Confidant (Fast)</option>
      <option value="en-GB-RyanNeural" ${c.voice_name === 'en-GB-RyanNeural' ? 'selected' : ''}>Ryan — Deep British Counsel (Expressive)</option>
      <option value="en-US-ChristopherNeural" ${c.voice_name === 'en-US-ChristopherNeural' ? 'selected' : ''}>Christopher — Deep Sovereign Bass</option>
      <option value="en-US-BrianMultilingualNeural" ${c.voice_name === 'en-US-BrianMultilingualNeural' ? 'selected' : ''}>Brian Multilingual — Warm Loyal Baritone</option>
      <option value="en-IN-PrabhatNeural" ${c.voice_name === 'en-IN-PrabhatNeural' ? 'selected' : ''}>Prabhat — Deep Indian English</option>
      <option value="en-IN-NeerjaExpressiveNeural" ${c.voice_name === 'en-IN-NeerjaExpressiveNeural' ? 'selected' : ''}>Neerja Expressive — Warm Indian English</option>
      <option value="en-US-AvaMultilingualNeural" ${c.voice_name === 'en-US-AvaMultilingualNeural' ? 'selected' : ''}>Ava — Expressive Conversational</option>
      <option value="en-IN-NeerjaNeural" ${c.voice_name === 'en-IN-NeerjaNeural' ? 'selected' : ''}>Neerja — Indian English</option>
    </select>`)}
    ${setRow('Speech speed', `<select onchange="updateSettings({voice_speed:this.value})">
      <option value="+0%" ${c.voice_speed === '+0%' ? 'selected' : ''}>Measured (1.0x)</option>
      <option value="+2%" ${c.voice_speed === '+2%' ? 'selected' : ''}>Natural Warm (1.02x)</option>
      <option value="+4%" ${c.voice_speed === '+4%' ? 'selected' : ''}>Expressive Natural (1.04x)</option>
      <option value="+10%" ${c.voice_speed === '+10%' ? 'selected' : ''}>Crisp (1.10x)</option>
      <option value="+20%" ${c.voice_speed === '+20%' ? 'selected' : ''}>Fast (1.20x)</option>
    </select>`)}
    ${setRow('Speak manual voice replies (typed text stays quiet)', `<input type="checkbox" ${c.speak_replies ? 'checked' : ''} onchange="updateSettings({speak_replies:this.checked})" />`)}
    ${setRow('Proactive briefings & auto-talk alerts', `<input type="checkbox" ${c.proactive_alerts !== false ? 'checked' : ''} onchange="updateSettings({proactive_alerts:this.checked})" />`)}
    ${setRow('Auto-send voice transcript (trades always wait)', `<input type="checkbox" ${c.auto_send_voice ? 'checked' : ''} onchange="updateSettings({auto_send_voice:this.checked})" />`)}
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Behaviour & Safety</span></div>
    ${setRow('Second-opinion fact check', `<input type="checkbox" ${c.cross_check ? 'checked' : ''} onchange="updateSettings({cross_check:this.checked})" />`)}
    ${setRow('Self-learning & adaptive fastest-brain routing', `<input type="checkbox" ${c.self_learning_enabled !== false ? 'checked' : ''} onchange="updateSettings({self_learning_enabled:this.checked})" />`)}
    ${setRow('Auto code evolution (synthesize & hot-load verified tools)', `<input type="checkbox" ${c.auto_code_evolution !== false ? 'checked' : ''} onchange="updateSettings({auto_code_evolution:this.checked})" />`)}
    ${setRow('Default brain mode', `<select onchange="updateSettings({default_mode:this.value})">
      <option value="fast" ${c.default_mode === 'fast' ? 'selected' : ''}>Fast</option>
      <option value="deep" ${c.default_mode === 'deep' ? 'selected' : ''}>Deep</option>
      <option value="best" ${c.default_mode === 'best' ? 'selected' : ''}>Best</option>
    </select>`)}
    ${setRow('Terminal ticker (T2 developer log)', `<input type="checkbox" ${c.terminal_ticker ? 'checked' : ''} onchange="updateSettings({terminal_ticker:this.checked})" />`)}
    ${setRow('Desktop freedom (cursor glide, click, typing & screen vision · move cursor to 0,0 failsafe to abort)', `<input type="checkbox" ${c.desktop_control_enabled !== false ? 'checked' : ''} onchange="updateSettings({desktop_control_enabled:this.checked})" />`)}
    ${setRow('Enable live spot trading (off by default)', `<input type="checkbox" ${c.trading_enabled ? 'checked' : ''} onchange="updateSettings({trading_enabled:this.checked})" />`)}
    ${setRow('Per-order cap (read-only from .env)', `<span class="mono">INR ${esc(state?.order_cap_inr)}</span>`)}
    ${setRow('Confirm before sending mail (saves as draft)', `<input type="checkbox" ${c.confirm_before_send_mail ? 'checked' : ''} onchange="updateSettings({confirm_before_send_mail:this.checked})" />`)}
    <div style="font-size:12px; color:var(--muted); margin-top:8px;">Reminder: Market reports are analysis only, not financial advice.</div>
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Appearance, Motion & Recording</span></div>
    ${setRow('App name (splash title)', `<input value="${esc(c.app_name || 'ROYALTY')}" style="width:160px;" onchange="updateSettings({app_name:this.value})" />`)}
    ${setRow('Theme', `<select onchange="updateSettings({theme:this.value})"><option value="dark" ${c.theme === 'dark' ? 'selected' : ''}>Dark</option><option value="light" ${c.theme === 'light' ? 'selected' : ''}>Light</option></select>`)}
    ${setRow('Text size', `<select onchange="updateSettings({text_size:this.value})"><option value="normal" ${c.text_size === 'normal' ? 'selected' : ''}>Normal</option><option value="large" ${c.text_size === 'large' ? 'selected' : ''}>Large</option></select>`)}
    ${setRow('Living scene theme', `<select onchange="updateSettings({backdrop:this.value})">
      <option value="cosmic" ${_normBackdrop(c.backdrop) === 'cosmic' ? 'selected' : ''}>Cosmic Nebula — Deep Space & Mountains</option>
      <option value="nature" ${_normBackdrop(c.backdrop) === 'nature' ? 'selected' : ''}>Emerald Canopy — Nature Forest & Sunbeams</option>
      <option value="ocean" ${_normBackdrop(c.backdrop) === 'ocean' ? 'selected' : ''}>Abyssal Tide — Biotic Ocean & Waves</option>
      <option value="royal" ${_normBackdrop(c.backdrop) === 'royal' ? 'selected' : ''}>Imperial Obsidian — Sovereign Silk & Gold</option>
    </select>`)}
    ${setRow('Typography style (4 curated fonts)', `<select onchange="updateSettings({font_style:this.value})">
      <option value="sovereign" ${(c.font_style || 'sovereign') === 'sovereign' ? 'selected' : ''}>Sovereign Heritage — Cinzel + Lora</option>
      <option value="modern" ${c.font_style === 'modern' ? 'selected' : ''}>Clean Precision — Plus Jakarta Sans + Inter</option>
      <option value="editorial" ${c.font_style === 'editorial' ? 'selected' : ''}>Editorial Couture — Playfair Display + Source Serif</option>
      <option value="cyber" ${c.font_style === 'cyber' ? 'selected' : ''}>Command Tech — Space Grotesk + Outfit</option>
    </select>`)}
    ${setRow('Low motion', `<input type="checkbox" ${c.low_motion ? 'checked' : ''} onchange="updateSettings({low_motion:this.checked})" />`)}
    ${setRow('Recording mode (sharp static screen recordings)', `<input type="checkbox" ${c.recording_mode ? 'checked' : ''} onchange="updateSettings({recording_mode:this.checked})" />`)}
    ${setRow('Privacy mode (blur balances & email subjects)', `<input type="checkbox" ${c.privacy_mode ? 'checked' : ''} onchange="updateSettings({privacy_mode:this.checked})" />`)}
    ${setRow('Demo mode (simulated mail, portfolio, orders)', `<input type="checkbox" ${c.demo_mode ? 'checked' : ''} onchange="updateSettings({demo_mode:this.checked})" />`)}
  </div>

  <div class="card">
    <div class="card-head"><span class="card-title">Data</span></div>
    <div style="display:flex; gap:8px; flex-wrap:wrap;">
      <a class="btn" href="/api/export/all" download>Export all (secrets redacted)</a>
      <button class="btn btn-danger" onclick="clearAllData('history')">Delete all conversations</button>
      <button class="btn btn-danger" onclick="clearAllData('memory')">Delete all memory</button>
    </div>
  </div>`;
}

async function clearAllData(kind) {
  const ans = await showDialogModal({
    title: `Delete all ${kind}`,
    message: `Type DELETE below to confirm deleting all saved ${kind}.`,
    inputValue: '',
    inputPlaceholder: 'Type DELETE',
    requiredText: 'DELETE',
    confirmLabel: 'Delete all',
    danger: true,
  });
  if (ans !== 'DELETE') return;
  const url = kind === 'history' ? '/api/data/clear_history' : '/api/data/clear_memory';
  const r = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: 'DELETE' }) })).json();
  if (kind === 'history') { state.conversations = []; currentConvId = null; renderChatMessages([]); }
  if (r.memory) state.memory = r.memory;
  renderAllPanels();
}

// ---------------- Daily Attendance View ----------------
let _attState = null;

async function renderAttendanceView() {
  const body = document.getElementById('attendanceBody');
  if (!body) return;
  body.innerHTML = '<div class="card"><div class="card-title">Loading attendance workspace...</div></div>';
  try {
    const r = await fetch('/api/attendance/status');
    _attState = await r.json();
  } catch (e) {
    body.innerHTML = `<div class="card">Error loading attendance: ${esc(e.message)}</div>`;
    return;
  }

  const cfg = _attState.config || {};
  const contacts = Array.isArray(cfg.default_contacts) ? cfg.default_contacts : [];
  const savedContacts = Array.isArray(_attState.saved_contacts) ? _attState.saved_contacts : [];
  const hist = Array.isArray(cfg.history) ? cfg.history : [];
  const isSun = !!_attState.is_sunday;
  const sentInfo = _attState.sent_info;
  const badge = isSun
    ? '<span class="pill" style="background:rgba(245,158,11,.15); color:#fbbf24;">Sunday · Skipped</span>'
    : (sentInfo
        ? `<span class="pill ok">Sent ✓ (${esc(_attState.session)} at ${esc((sentInfo.at || '').slice(11, 16))})</span>`
        : `<span class="pill">${esc(_attState.date)} · ${esc(_attState.session)} Pending</span>`);

  const curMsg = document.getElementById('attMessageBox')?.value || '';

  body.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px; margin-bottom:14px;">
      <div>
        <h2 style="margin:0; font-size:18px;">Daily College Attendance</h2>
        <div style="font-size:12px; color:var(--muted);">Upload or paste a handwritten sheet (even rotated sideways) to format &amp; send via WhatsApp Mon–Sat.</div>
      </div>
      ${badge}
    </div>
    <div class="att-grid">
      <div class="card">
        <div class="card-head">
          <span class="card-title">1. Extract &amp; Preview</span>
          <div style="display:flex; gap:6px;">
            <select id="attSessionSel" style="padding:4px 8px; font-size:12px;">
              <option value="">Auto (${esc(_attState.session)})</option>
              <option value="FN">FN (Morning)</option>
              <option value="AN">AN (Afternoon)</option>
            </select>
            <button class="btn btn-sm" onclick="attParseClipboard()">Paste Clipboard</button>
          </div>
        </div>
        <div class="att-dropzone" id="attDropZone" onclick="document.getElementById('attFileInput').click()">
          <input type="file" id="attFileInput" accept="image/*" style="display:none;" onchange="attHandleFile(event.target.files[0])" />
          <div style="font-weight:600; color:var(--accent); margin-bottom:4px;">Drop Attendance Photo Here or Click to Upload</div>
          <div style="font-size:11.5px; color:var(--muted);">Supports sideways/rotated photos &middot; You can also press Ctrl+V on this page</div>
        </div>
        <div id="attParseStatus" style="font-size:12px; color:var(--muted); margin:8px 0;"></div>
        <textarea id="attMessageBox" class="att-preview-box" placeholder="Formatted preview will appear here:&#10;&#10;CSE- II C&#10;Date : 19.12.2026(AN)&#10;Absentees: 42&#10;&#10;C9, D1, ...">${esc(curMsg)}</textarea>
        <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px; margin-top:10px;">
          <label style="font-size:12px; color:var(--muted); display:${isSun ? 'inline-flex' : 'none'}; align-items:center; gap:6px;">
            <input type="checkbox" id="attAllowSundayChk" /> Send anyway on Sunday
          </label>
          <div style="display:flex; gap:8px; margin-left:auto;">
            <button class="btn btn-sm" onclick="attCopyMessage()">Copy Text</button>
            <button class="btn btn-primary btn-sm" onclick="attSendAll()">Send to WhatsApp Contacts</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <span class="card-title">2. Daily Contacts &amp; Schedule</span>
          <button class="btn btn-sm btn-primary" onclick="attSaveConfig()">Save Defaults</button>
        </div>
        <div style="margin-bottom:10px;">
          <label style="font-size:11.5px; color:var(--muted); display:block; margin-bottom:4px;">Class Header</label>
          <input id="attClassInp" value="${esc(cfg.class_name || 'CSE- II C')}" style="width:100%;" />
        </div>
        <div style="margin-bottom:10px;">
          <label style="font-size:12px; display:flex; align-items:center; gap:8px; cursor:pointer;">
            <input type="checkbox" id="attSkipSunChk" ${cfg.skip_sundays !== false ? 'checked' : ''} />
            <span>Automatically skip Sundays (Mon–Sat only)</span>
          </label>
        </div>
        <label style="font-size:11.5px; color:var(--muted); display:block;">Saved WhatsApp Recipients</label>
        <div class="att-chip-row" id="attChipsRow">
          ${contacts.length ? contacts.map((c, idx) => `<span class="att-chip">${esc(c)}<button onclick="attRemoveContact(${idx})" title="Remove">&times;</button></span>`).join('') : '<span style="font-size:12px; color:var(--muted);">No default contacts saved yet.</span>'}
        </div>
        <div style="display:flex; gap:6px; margin-bottom:12px;">
          <input id="attNewContactInp" list="attSavedContactsList" placeholder="Add WhatsApp contact or phone..." style="flex:1;" onkeydown="if(event.key==='Enter'){event.preventDefault(); attAddContact();}" />
          <datalist id="attSavedContactsList">
            ${savedContacts.map(c => `<option value="${esc(c.name || '')}">${esc(c.phone || '')}</option>`).join('')}
          </datalist>
          <button class="btn btn-sm" onclick="attAddContact()">Add</button>
        </div>
        <div class="card-head" style="margin-top:8px;"><span class="card-title">Recent Dispatches</span></div>
        <div class="timeline-list">
          ${hist.length ? hist.slice(0, 6).map(h => `<div class="timeline-row"><span class="timeline-name">${esc(h.date)} (${esc(h.session)}) &middot; ${esc(h.count ?? '?')} abs</span><span class="timeline-time">${esc((h.contacts || []).join(', '))}</span></div>`).join('') : '<div style="font-size:12px; color:var(--muted);">No attendance sent yet.</div>'}
        </div>
      </div>
    </div>
  `;

  const dz = document.getElementById('attDropZone');
  if (dz) {
    dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', e => {
      e.preventDefault();
      dz.classList.remove('dragover');
      const f = e.dataTransfer?.files?.[0];
      if (f) attHandleFile(f);
    });
  }
}

async function attHandleFile(file) {
  if (!file) return;
  const stEl = document.getElementById('attParseStatus');
  if (stEl) stEl.textContent = 'Reading handwritten roll numbers...';
  const fd = new FormData();
  fd.append('image', file, file.name || 'attendance.jpg');
  fd.append('class_name', document.getElementById('attClassInp')?.value || 'CSE- II C');
  fd.append('session', document.getElementById('attSessionSel')?.value || '');
  try {
    const r = await fetch('/api/attendance/parse', { method: 'POST', body: fd });
    const data = await r.json();
    if (!r.ok || data.status !== 'ok') {
      if (stEl) stEl.textContent = `Error: ${data.error || 'Could not extract attendance.'}`;
      return;
    }
    const box = document.getElementById('attMessageBox');
    if (box) box.value = data.message;
    if (stEl) stEl.textContent = `Extracted ${data.absentees_count} absentees (${data.regular?.length || 0} regular, ${data.le?.length || 0} LE) via ${data.vision_model}. Review and click Send.`;
  } catch (e) {
    if (stEl) stEl.textContent = `Upload error: ${e.message}`;
  }
}

async function attParseClipboard() {
  const stEl = document.getElementById('attParseStatus');
  if (stEl) stEl.textContent = 'Reading clipboard image...';
  const fd = new FormData();
  fd.append('source', 'clipboard');
  fd.append('class_name', document.getElementById('attClassInp')?.value || 'CSE- II C');
  fd.append('session', document.getElementById('attSessionSel')?.value || '');
  try {
    const r = await fetch('/api/attendance/parse', { method: 'POST', body: fd });
    const data = await r.json();
    if (!r.ok || data.status !== 'ok') {
      if (stEl) stEl.textContent = `Error: ${data.error || 'No image in clipboard.'}`;
      return;
    }
    const box = document.getElementById('attMessageBox');
    if (box) box.value = data.message;
    if (stEl) stEl.textContent = `Extracted ${data.absentees_count} absentees from clipboard.`;
  } catch (e) {
    if (stEl) stEl.textContent = `Clipboard error: ${e.message}`;
  }
}

function attAddContact() {
  const inp = document.getElementById('attNewContactInp');
  const val = (inp?.value || '').trim();
  if (!val || !_attState) return;
  const list = _attState.config.default_contacts || [];
  if (!list.some(c => c.toLowerCase() === val.toLowerCase())) list.push(val);
  _attState.config.default_contacts = list;
  inp.value = '';
  attSaveConfig();
}

function attRemoveContact(idx) {
  if (!_attState) return;
  const list = _attState.config.default_contacts || [];
  list.splice(idx, 1);
  _attState.config.default_contacts = list;
  attSaveConfig();
}

async function attSaveConfig() {
  if (!_attState) return;
  const payload = {
    class_name: document.getElementById('attClassInp')?.value || _attState.config.class_name || 'CSE- II C',
    default_contacts: _attState.config.default_contacts || [],
    skip_sundays: !!document.getElementById('attSkipSunChk')?.checked,
  };
  await fetch('/api/attendance/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  await renderAttendanceView();
}

function attCopyMessage() {
  const box = document.getElementById('attMessageBox');
  if (box && box.value) {
    navigator.clipboard?.writeText(box.value);
    const stEl = document.getElementById('attParseStatus');
    if (stEl) stEl.textContent = 'Copied attendance message to clipboard.';
  }
}

async function attSendAll() {
  const box = document.getElementById('attMessageBox');
  const msg = (box?.value || '').trim();
  const stEl = document.getElementById('attParseStatus');
  if (!msg) {
    if (stEl) stEl.textContent = 'Upload or extract an attendance sheet first.';
    return;
  }
  const contacts = _attState?.config?.default_contacts || [];
  if (!contacts.length) {
    if (stEl) stEl.textContent = 'Add at least one WhatsApp contact on the right first.';
    return;
  }
  if (stEl) stEl.textContent = `Sending to ${contacts.join(', ')} via WhatsApp...`;
  try {
    const r = await fetch('/api/attendance/send', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message: msg,
        recipients: contacts,
        class_name: document.getElementById('attClassInp')?.value || 'CSE- II C',
        session: document.getElementById('attSessionSel')?.value || '',
        allow_sunday: !!document.getElementById('attAllowSundayChk')?.checked,
      }),
    });
    const data = await r.json();
    if (!r.ok) {
      if (stEl) stEl.textContent = data.error || 'Could not send attendance.';
      return;
    }
    if (stEl) stEl.textContent = `Sent to: ${(data.sent_to || []).join(', ')}` + (data.failed?.length ? ` (Failed: ${data.failed.map(f => f.recipient).join(', ')})` : '');
    setTimeout(() => renderAttendanceView(), 700);
  } catch (e) {
    if (stEl) stEl.textContent = `Send error: ${e.message}`;
  }
}

let _jobsState = null;

async function renderJobsView() {
  const body = document.getElementById('jobsBody');
  if (!body) return;
  try {
    _jobsState = await (await fetch('/api/jobs/state')).json();
  } catch (e) {
    _jobsState = _jobsState || { jobs: [], applications: [] };
  }
  const jobs = _jobsState.jobs || [];
  const apps = _jobsState.applications || [];

  body.innerHTML = `
  <div class="card" style="margin-bottom:16px;">
    <div class="card-head">
      <span class="card-title">Autonomous Job Hunter, HR Email Finder &amp; Auto-Apply</span>
      <span class="mono" id="jobsStatusMsg" style="font-size:11.5px; color:var(--accent);">Ready</span>
    </div>
    <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
      <input id="jobsQueryInp" style="flex:2 1 200px; min-width:0;" placeholder="Role / stack (e.g. AI Engineer, Python FastAPI Intern)" value="${esc(_jobsState.last_query || '')}"/>
      <input id="jobsLocInp" style="flex:1 1 130px; min-width:0;" placeholder="Location (e.g. Hyderabad / Remote)" />
      <label style="display:inline-flex; align-items:center; gap:5px; font-size:12px; white-space:nowrap;"><input type="checkbox" id="jobsRemoteChk"/> Remote</label>
      <button class="btn btn-primary" style="white-space:nowrap;" onclick="jobsSearch()">Find Jobs</button>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="card-head"><span class="card-title">Custom Direct Application (Company / HR Email / Tailored Resume)</span></div>
    <div style="display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:8px; margin-bottom:8px;">
      <input id="custCompanyInp" placeholder="Company name"/>
      <input id="custRoleInp" placeholder="Target role"/>
      <input id="custEmailInp" placeholder="HR email (leave blank to search web/LinkedIn)"/>
    </div>
    <div style="display:flex; gap:8px; flex-wrap:wrap;">
      <input id="custUrlInp" style="flex:1; min-width:220px;" placeholder="Optional job posting URL"/>
      <button class="btn btn-sm" onclick="jobsFindEmails()">Find HR Emails</button>
      <button class="btn btn-sm" onclick="jobsTailorResume()">Tailor PDF Resume</button>
      <button class="btn btn-sm btn-primary" onclick="jobsApply(null, true)">Send Application</button>
      <button class="btn btn-sm" onclick="jobsApply(null, false)">Save Gmail Draft</button>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px;">
    <div class="card-head"><span class="card-title">Matched Opportunities (${jobs.length})</span></div>
    ${jobs.length ? jobs.map(j => {
      const emails = (j.discovered_emails || []).slice(0, 3);
      const leads = (j.linkedin_leads || []).slice(0, 2);
      const pdfName = j.resume_path ? j.resume_path.split(/[/\\]/).pop() : '';
      return `<div style="padding:12px 0; border-bottom:1px solid var(--border);">
        <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:10px; flex-wrap:wrap;">
          <div>
            <strong>#${j.index} ${esc(j.title)}</strong> <span style="color:var(--accent);">@ ${esc(j.company || 'Company')}</span>
            <div style="font-size:12px; color:var(--muted); margin-top:2px;">${esc(j.location || 'Unspecified')}${j.url ? ` · <a href="${esc(j.url)}" target="_blank" rel="noopener">Open Listing</a>` : ''}</div>
            ${j.matched_skills?.length ? `<div style="font-size:11.5px; color:var(--success); margin-top:3px;">Matched skills: ${esc(j.matched_skills.join(', '))}</div>` : ''}
            ${emails.length ? `<div style="font-size:12px; margin-top:4px;">Verified HR/Contacts: ${emails.map(e => `<span class="pill ok">${esc(e.email)}</span>`).join(' ')}</div>` : ''}
            ${leads.length ? `<div style="font-size:11.5px; margin-top:4px;">LinkedIn Leads: ${leads.map(l => `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.title || l.url)}</a>`).join(' · ')}</div>` : ''}
            ${pdfName ? `<div style="font-size:11.5px; margin-top:4px;">Tailored Resume: <a href="/api/jobs/resume/${encodeURIComponent(pdfName)}" target="_blank" rel="noopener">${esc(pdfName)}</a></div>` : ''}
            ${j.application_status ? `<div style="font-size:11.5px; margin-top:3px;"><span class="pill accent">${esc(j.application_status)}</span></div>` : ''}
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button class="btn btn-sm" onclick="jobsFindEmails(${j.index})">Find HR Email</button>
            <button class="btn btn-sm" onclick="jobsTailorResume(${j.index})">Tailor Resume</button>
            <button class="btn btn-sm" onclick="jobsApply(${j.index}, false)">Draft Mail</button>
            <button class="btn btn-sm btn-primary" onclick="jobsApply(${j.index}, true)">Auto-Apply</button>
          </div>
        </div>
      </div>`;
    }).join('') : '<div style="color:var(--muted); font-size:13px;">Search for roles above or ask ROYALTY in chat to search jobs for you.</div>'}
  </div>

  <div class="card">
    <div class="card-head"><span class="card-title">Recent Applications (${apps.length})</span></div>
    ${apps.length ? apps.slice(0, 8).map(a => `<div style="display:flex; justify-content:space-between; gap:8px; padding:6px 0; border-bottom:1px solid var(--border); font-size:12.5px;">
      <span><strong>${esc(a.role)}</strong> @ ${esc(a.company)} &#8594; <span class="mono">${esc(a.to_email)}</span></span>
      <span><span class="pill ${a.status === 'sent' ? 'ok' : 'accent'}">${esc(a.status)}</span> <span style="color:var(--muted);">${esc(a.timestamp)}</span></span>
    </div>`).join('') : '<div style="color:var(--muted); font-size:12.5px;">No applications drafted or sent yet.</div>'}
  </div>`;
}

function _setJobsStatus(txt) {
  const el = document.getElementById('jobsStatusMsg');
  if (el) el.textContent = txt;
}

function _customJobPayload(jobIndex) {
  if (jobIndex) return { job_index: jobIndex };
  return {
    company: document.getElementById('custCompanyInp')?.value || '',
    role: document.getElementById('custRoleInp')?.value || '',
    to_email: document.getElementById('custEmailInp')?.value || '',
    job_url: document.getElementById('custUrlInp')?.value || '',
  };
}

async function jobsSearch() {
  _setJobsStatus('Searching live boards...');
  const res = await (await fetch('/api/jobs/search', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      query: document.getElementById('jobsQueryInp')?.value || '',
      location: document.getElementById('jobsLocInp')?.value || '',
      remote_only: !!document.getElementById('jobsRemoteChk')?.checked,
      max_results: 6,
    }),
  })).json();
  await renderJobsView();
  _setJobsStatus(res.status === 'ok' ? `Found ${res.count} job(s)` : (res.error || 'Error'));
}

async function jobsFindEmails(jobIndex) {
  _setJobsStatus('Scanning company & LinkedIn pages...');
  const res = await (await fetch('/api/jobs/find_emails', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(_customJobPayload(jobIndex)),
  })).json();
  await renderJobsView();
  const n = (res.emails_found || []).length;
  if (!jobIndex && n > 0 && document.getElementById('custEmailInp')) {
    document.getElementById('custEmailInp').value = res.emails_found[0].email;
  }
  _setJobsStatus(res.truth_note || (n ? `Found ${n} email(s)` : 'No public email exposed'));
}

async function jobsTailorResume(jobIndex) {
  _setJobsStatus('Crafting ATS-tailored PDF resume...');
  const res = await (await fetch('/api/jobs/tailor_resume', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(_customJobPayload(jobIndex)),
  })).json();
  await renderJobsView();
  _setJobsStatus(res.status === 'ok' ? `Built ${res.pdf_filename}` : (res.error || 'Resume failed'));
}

async function jobsApply(jobIndex, sendNow) {
  _setJobsStatus(sendNow ? 'Preparing resume & sending application...' : 'Preparing resume & saving Gmail draft...');
  const payload = _customJobPayload(jobIndex);
  payload.send_now = !!sendNow;
  const res = await (await fetch('/api/jobs/apply', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })).json();
  await renderJobsView();
  if (res.status === 'needs_recipient') {
    _setJobsStatus('Resume ready — no public email found; enter HR email above or use LinkedIn/listing');
  } else if (res.status === 'sent' || res.status === 'draft_saved') {
    _setJobsStatus(`${res.status === 'sent' ? 'Sent' : 'Draft saved'} -> ${res.to_email} (${res.pdf_filename})`);
  } else {
    _setJobsStatus(res.error || 'Apply failed');
  }
}

// ---------------- Self-Learning & Evolution View ----------------
function _setEvoStatus(msg) {
  const el = document.getElementById('evoStatusMsg');
  if (el) el.textContent = msg || '';
}

async function renderEvolutionView() {
  const body = document.getElementById('evolutionBody');
  if (!body) return;
  let data = null;
  try {
    const r = await fetch('/api/evolution/status');
    data = await r.json();
  } catch (e) {
    body.innerHTML = `<div class="card"><div class="card-title">Failed to load evolution telemetry</div></div>`;
    return;
  }

  const epCount = data.episodes_total || 0;
  const provList = data.provider_scores || [];
  const lessons = data.lessons || [];
  const tools = data.dynamic_tools || [];
  const upgrades = (data.code_upgrades || []).slice().reverse();
  const recent = (data.recent_episodes || []).slice().reverse();

  const overallRate = epCount ? `${data.success_rate_pct ?? 100}%` : 'Warmup';

  body.innerHTML = `
  <div class="card" style="margin-bottom:14px;">
    <div class="card-head">
      <div>
        <div class="card-title">ROYALTY Self-Evolution &amp; Adaptive Training</div>
        <div style="font-size:12px; color:var(--muted); margin-top:2px;">Learns fastest brains, turns errors into durable rules, builds verified Python tools, and rolls back bad edits automatically.</div>
      </div>
      <div style="display:flex; gap:8px; align-items:center;">
        <span class="mono" id="evoStatusMsg" style="font-size:11.5px; color:var(--accent);"></span>
        <button class="btn btn-sm btn-primary" onclick="evoReflect()">Run Self-Reflection</button>
        <button class="btn btn-sm" onclick="renderEvolutionView()">Refresh</button>
      </div>
    </div>
    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; margin-top:6px;">
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:11px; color:var(--muted);">Episodes Recorded</div>
        <div class="mono" style="font-size:20px; font-weight:700; margin-top:2px;">${epCount}</div>
      </div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:11px; color:var(--muted);">Success Rate</div>
        <div class="mono" style="font-size:20px; font-weight:700; margin-top:2px; color:var(--ok, #4ade80);">${esc(overallRate)}</div>
      </div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:11px; color:var(--muted);">Learned Rules</div>
        <div class="mono" style="font-size:20px; font-weight:700; margin-top:2px;">${lessons.length}</div>
      </div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:11px; color:var(--muted);">Dynamic Tools</div>
        <div class="mono" style="font-size:20px; font-weight:700; margin-top:2px; color:var(--accent);">${tools.length}</div>
      </div>
    </div>
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Synthesize &amp; Hot-Load New Capability</span></div>
    <div style="display:flex; flex-wrap:wrap; gap:8px;">
      <input id="evoToolGoal" placeholder="Describe new tool (e.g. Track daily LeetCode streak and save summary notes)..." style="flex:2; min-width:240px;" />
      <input id="evoToolName" placeholder="Optional snake_case name" style="flex:1; min-width:150px;" />
      <button class="btn btn-sm btn-primary" onclick="evoBuildTool()">Build &amp; Verify Tool</button>
    </div>
    ${tools.length ? `<div style="margin-top:12px; display:flex; flex-direction:column; gap:8px;">
      ${tools.map(t => `<div style="display:flex; justify-content:space-between; align-items:center; gap:10px; padding:9px 12px; border:1px solid var(--border); border-radius:10px;">
        <div>
          <div class="mono" style="font-weight:600; font-size:13px;">${esc(t.name)} <span class="pill ${t.enabled ? 'ok' : ''}" style="margin-left:6px;">${t.enabled ? 'Loaded' : 'Paused'}</span></div>
          <div style="font-size:12px; color:var(--muted); margin-top:2px;">${esc(t.goal || '')}</div>
        </div>
        <div style="display:flex; gap:6px;">
          <button class="btn btn-sm" onclick="evoToggleTool('${esc(t.name)}', ${!t.enabled})">${t.enabled ? 'Pause' : 'Enable'}</button>
          <button class="btn btn-sm" onclick="evoDeleteTool('${esc(t.name)}')">Delete</button>
        </div>
      </div>`).join('')}
    </div>` : `<div style="font-size:12px; color:var(--muted); margin-top:10px;">No custom dynamic tools synthesized yet. Describe any capability above or ask ROYALTY in chat to build one.</div>`}
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Adaptive Brain Performance</span></div>
    ${provList.length ? `<table style="width:100%; border-collapse:collapse; font-size:12.5px;">
      <thead><tr style="text-align:left; color:var(--muted); border-bottom:1px solid var(--border);">
        <th style="padding:6px 4px;">Provider</th><th>Calls</th><th>Success</th><th>Avg Latency</th>
      </tr></thead>
      <tbody>
      ${provList.map(st => {
        const rate = st.calls ? Math.round(((st.ok || 0) / st.calls) * 100) + '%' : '-';
        return `<tr style="border-bottom:1px solid var(--border);">
          <td class="mono" style="padding:7px 4px; font-weight:600;">${esc(st.provider || '')} <span style="color:var(--muted); font-weight:400;">(${esc(st.task || '')})</span></td>
          <td class="mono">${st.calls || 0}</td>
          <td class="mono">${rate}</td>
          <td class="mono">${st.avg_s ?? 0}s</td>
        </tr>`;
      }).join('')}
      </tbody>
    </table>` : `<div style="font-size:12px; color:var(--muted);">No provider telemetry yet — run tasks in Chat or Live to train routing.</div>`}
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Learned Strategy Rules (${lessons.length})</span></div>
    <div style="display:flex; gap:8px; margin-bottom:10px;">
      <input id="evoLessonInp" placeholder="Teach ROYALTY a permanent strategy or behavior rule..." style="flex:1;" />
      <button class="btn btn-sm btn-primary" onclick="evoAddLesson()">Save Rule</button>
    </div>
    ${lessons.length ? lessons.map(l => `<div style="display:flex; justify-content:space-between; align-items:center; gap:10px; padding:7px 10px; border:1px solid var(--border); border-radius:8px; margin-bottom:6px;">
      <div style="font-size:12.5px;"><span class="pill" style="margin-right:6px;">${esc(l.category || 'rule')}</span>${esc(l.rule || '')}</div>
      <button class="btn btn-sm" onclick="evoDeleteLesson('${esc(l.id)}')">Remove</button>
    </div>`).join('') : `<div style="font-size:12px; color:var(--muted);">No learned rules yet. Click "Run Self-Reflection" after a few tasks.</div>`}
  </div>

  <div class="card" style="margin-bottom:14px;">
    <div class="card-head"><span class="card-title">Code Upgrades &amp; Rollback Snapshots (${upgrades.length})</span></div>
    ${upgrades.length ? upgrades.map(u => `<div style="display:flex; justify-content:space-between; align-items:center; gap:10px; padding:8px 10px; border:1px solid var(--border); border-radius:8px; margin-bottom:6px;">
      <div>
        <div class="mono" style="font-size:12.5px; font-weight:600;">${esc(u.file || '')} <span style="color:var(--muted); font-weight:400;">· ${esc(u.time || u.at || '')}</span></div>
        <div style="font-size:12px; color:var(--muted);">${esc(u.reason || u.backup || '')}</div>
      </div>
      ${u.backup ? `<button class="btn btn-sm" onclick="evoRollback('${esc(u.backup)}')">Rollback</button>` : ''}
    </div>`).join('') : `<div style="font-size:12px; color:var(--muted);">No self-modifications yet. Verified backups appear here automatically before any code upgrade.</div>`}
  </div>

  ${recent.length ? `<div class="card">
    <div class="card-head"><span class="card-title">Recent Task Episodes</span></div>
    ${recent.slice(0, 8).map(ep => `<div style="padding:6px 0; border-bottom:1px solid var(--border); font-size:12px;">
      <span class="pill ${ep.ok ? 'ok' : ''}" style="margin-right:6px;">${ep.ok ? 'OK' : 'FAIL'}</span>
      <span class="mono" style="color:var(--accent); margin-right:6px;">${esc(ep.provider || '-')} (${ep.elapsed_s || 0}s)</span>
      <span>${esc(ep.query || '')}</span>
    </div>`).join('')}
  </div>` : ''}`;
}

async function evoReflect() {
  _setEvoStatus('Reflecting on episodes...');
  const res = await (await fetch('/api/evolution/reflect', { method: 'POST' })).json();
  await renderEvolutionView();
  _setEvoStatus(res.status === 'ok' ? `Added ${res.added_count || 0} rule(s)` : (res.error || res.message || 'Done'));
}

async function evoAddLesson() {
  const inp = document.getElementById('evoLessonInp');
  const rule = (inp?.value || '').trim();
  if (!rule) return;
  _setEvoStatus('Saving rule...');
  const res = await (await fetch('/api/evolution/lesson', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rule, category: 'playbook', pinned: true }),
  })).json();
  if (inp) inp.value = '';
  await renderEvolutionView();
  _setEvoStatus(res.status === 'ok' ? 'Rule learned' : (res.error || 'Error'));
}

async function evoDeleteLesson(id) {
  await fetch(`/api/evolution/lesson/${encodeURIComponent(id)}`, { method: 'DELETE' });
  await renderEvolutionView();
  _setEvoStatus('Rule removed');
}

async function evoBuildTool() {
  const goal = (document.getElementById('evoToolGoal')?.value || '').trim();
  const toolName = (document.getElementById('evoToolName')?.value || '').trim();
  if (!goal) { _setEvoStatus('Describe the tool goal first.'); return; }
  _setEvoStatus('Synthesizing & verifying Python tool...');
  const res = await (await fetch('/api/evolution/build_tool', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ goal, tool_name: toolName }),
  })).json();
  await renderEvolutionView();
  _setEvoStatus(res.status === 'ok' ? `Loaded ${res.tool_name}` : (res.error || 'Build failed'));
}

async function evoToggleTool(toolName, enabled) {
  _setEvoStatus('Updating tool state...');
  await fetch('/api/evolution/tool/toggle', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tool_name: toolName, enabled: !!enabled }),
  });
  await renderEvolutionView();
}

async function evoDeleteTool(toolName) {
  await fetch(`/api/evolution/tool/${encodeURIComponent(toolName)}`, { method: 'DELETE' });
  await renderEvolutionView();
  _setEvoStatus(`Deleted ${toolName}`);
}

async function evoRollback(backupName) {
  _setEvoStatus('Rolling back...');
  const res = await (await fetch('/api/evolution/rollback', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ backup_name: backupName }),
  })).json();
  await renderEvolutionView();
  _setEvoStatus(res.status === 'ok' ? `Restored ${res.restored_file}` : (res.error || 'Rollback failed'));
}

// ---------------- Lead Router Outreach Pipeline ----------------
let _outreachTimer = null;
let _outreachTickTimer = null;
let _outreachPreviewCache = null;
let _outreachFilterTab = 'ready';
let _outreachLimitVal = 10;
let _outreachStageVal = 'cold';
let _outreachSearchVal = '';

function _setOutreachStatus(msg) {
  const el = document.getElementById('outreachStatusMsg');
  if (el) el.textContent = msg || '';
}

function outreachSetTab(tab) {
  _outreachFilterTab = tab || 'ready';
  renderOutreachView();
}

function outreachSetLimit(val) {
  _outreachLimitVal = Math.max(1, Math.min(20, parseInt(val || '10', 10) || 10));
  const inp = document.getElementById('outreachLimitInp');
  if (inp) inp.value = String(_outreachLimitVal);
}

function _formatTime12(hhmm) {
  const [hStr, mStr] = String(hhmm || '10:00').split(':');
  const h = parseInt(hStr || '10', 10);
  const ampm = h >= 12 ? 'PM' : 'AM';
  const h12 = (h % 12) || 12;
  return `${h12}:${String(mStr || '00').padStart(2, '0')} ${ampm}`;
}

async function renderOutreachView() {
  const body = document.getElementById('outreachBody');
  if (!body) return;
  if (_outreachTimer) { clearTimeout(_outreachTimer); _outreachTimer = null; }
  if (_outreachTickTimer) { clearInterval(_outreachTickTimer); _outreachTickTimer = null; }

  // Preserve live form selections across polls
  const curStageEl = document.getElementById('outreachStageSel');
  const curLimEl = document.getElementById('outreachLimitInp');
  const curFiltEl = document.getElementById('outreachFilterInp');
  if (curStageEl) _outreachStageVal = curStageEl.value || _outreachStageVal;
  if (curLimEl && curLimEl.value) _outreachLimitVal = parseInt(curLimEl.value, 10) || _outreachLimitVal;
  if (curFiltEl) _outreachSearchVal = curFiltEl.value || '';

  let data = null;
  try {
    const resp = await fetch('/api/outreach/status');
    data = await resp.json().catch(() => null);
    if (!resp.ok || !data || data.status !== 'ok') {
      const msg = resp.status === 404
        ? 'Restart ROYALTY tray service (stop_royalty.vbs -> launch_royalty.vbs) so the running server loads the Outreach API.'
        : (data?.detail || data?.error || `HTTP ${resp.status}`);
      body.innerHTML = `<div class="card"><div class="card-title">Outreach Backend Not Ready</div><p style="font-size:12.5px; color:var(--muted); margin-top:6px;">${esc(msg)}</p><button class="btn btn-sm" onclick="renderOutreachView()">Retry</button></div>`;
      return;
    }
  } catch (e) {
    body.innerHTML = `<div class="card"><div class="card-title">Failed to load outreach pipeline</div><p style="font-size:12px; color:var(--muted);">${esc(e.message)}</p></div>`;
    return;
  }

  const sm = data.summary || {};
  const camp = data.campaign || {};
  const sched = data.schedule || {};
  const rows = data.prospects || [];
  const hist = (data.history || []).slice(0, 4);
  let nextIn = camp.next_send_in_s || 0;
  const fmtMMSS = sec => `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;
  const inboxSafe = state?.settings?.inbox_safe_outreach !== false;

  if (camp.running && currentView === 'automations' && activeAutoTab === 'outreach') {
    _outreachTimer = setTimeout(() => {
      if (currentView === 'automations' && activeAutoTab === 'outreach') renderOutreachView();
    }, 4000);
    if (nextIn > 0) {
      _outreachTickTimer = setInterval(() => {
        if (nextIn <= 0) return;
        nextIn -= 1;
        const cd = document.getElementById('outreachCountdownTxt');
        if (cd) cd.textContent = fmtMMSS(nextIn);
      }, 1000);
    }
  }

  const isRowReady = r => r.has_email && !r.date_sent && !r.reply && !String(r.next_step || '').toLowerCase().startsWith('skipped:');
  const isRowSent = r => Boolean(r.date_sent);
  const readyRows = rows.filter(isRowReady);
  const sentRows = rows.filter(isRowSent);
  const liRows = rows.filter(r => !r.has_email);

  const qFilt = _outreachSearchVal.trim().toLowerCase();
  const baseRows = _outreachFilterTab === 'ready' ? readyRows
    : (_outreachFilterTab === 'sent' ? sentRows
      : (_outreachFilterTab === 'linkedin' ? liRows : rows));
  const shownRows = qFilt
    ? baseRows.filter(r => `${r.company} ${r.contact_name} ${r.email}`.toLowerCase().includes(qFilt))
    : baseRows;

  const sentPct = camp.target_count ? Math.min(100, Math.round(((camp.sent_count || 0) / camp.target_count) * 100)) : 0;

  body.innerHTML = `
  <div class="card" style="margin-bottom:14px;">
    <div class="card-head" style="align-items:flex-start; gap:10px;">
      <div>
        <div class="card-title">Automated Client Outreach · Lead Router</div>
        <div style="font-size:12px; color:var(--muted); margin-top:3px;">
          Sends strictly <strong>once per company</strong> with live site inspection, MX anti-bounce guard &amp; a <strong>2-minute gap</strong>. Click <strong>Send Now</strong> or set a <strong>Daily Time</strong> below.
        </div>
      </div>
      <div style="display:flex; gap:8px; align-items:center; flex-shrink:0;">
        <span class="mono" id="outreachStatusMsg" style="font-size:11.5px; color:var(--accent); max-width:280px; text-align:right;">${esc(camp.last_result || data.csv_error || '')}</span>
        <button class="btn btn-sm" onclick="renderOutreachView()">Refresh</button>
      </div>
    </div>
    ${!data.csv_exists || data.csv_error ? `<div style="padding:8px 10px; margin-bottom:10px; border-radius:8px; border:1px solid rgba(248,113,113,0.4); color:#fca5a5; font-size:12px;">CSV Warning: ${esc(data.csv_error || ('Missing ' + (data.csv_path || 'prospect-list.csv')))}</div>` : ''}

    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(135px, 1fr)); gap:10px; margin:10px 0 14px;">
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;"><div style="font-size:11px; color:var(--muted);">Ready to Send</div><div class="mono" style="font-size:20px; font-weight:700; color:var(--accent);">${readyRows.length}</div><div style="font-size:10.5px; color:var(--muted);">verified emails queued</div></div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;"><div style="font-size:11px; color:var(--muted);">Sent Today</div><div class="mono" style="font-size:20px; font-weight:700; color:var(--ok, #4ade80);">${sm.daily_sends_today || 0} <span style="font-size:12px; color:var(--muted);">/ ${sm.daily_cap || 20} cap</span></div><div style="font-size:10.5px; color:var(--muted);">protects Gmail inbox</div></div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;"><div style="font-size:11px; color:var(--muted);">Total Emailed</div><div class="mono" style="font-size:20px; font-weight:700;">${sentRows.length}</div><div style="font-size:10.5px; color:var(--muted);">of ${rows.length} total firms</div></div>
      <div style="padding:10px 12px; border:1px solid var(--border); border-radius:10px;"><div style="font-size:11px; color:var(--muted);">Found Today</div><div class="mono" style="font-size:20px; font-weight:700;">${sm.daily_discovered_today || 0} <span style="font-size:12px; color:var(--muted);">/ 10</span></div><div style="font-size:10.5px; color:var(--muted);">auto web scout</div></div>
    </div>

    ${camp.running ? `<div style="padding:12px 14px; margin-bottom:14px; border:1px solid var(--accent); border-radius:10px; background:rgba(212,175,55,0.06);">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
        <div>
          <div style="font-weight:600; font-size:13px; color:var(--accent);">
            ${camp.mode === 'draft' ? 'Staging Drafts' : 'Sending Live Emails'} · ${camp.sent_count || 0} of ${camp.target_count || 0} completed
            ${camp.skipped_count ? ` <span style="color:var(--muted); font-weight:400;">(${camp.skipped_count} already sent skipped)</span>` : ''}
          </div>
          <div class="mono" style="font-size:12px; color:var(--text); margin-top:3px;">
            ${nextIn > 0
              ? `Next (${esc(camp.next_company || 'next lead')}${camp.next_email ? ` · ${esc(camp.next_email)}` : ''}) sends in <strong id="outreachCountdownTxt" style="color:var(--accent);">${fmtMMSS(nextIn)}</strong>`
              : `Scanning & dispatching: <strong>${esc(camp.current_company || '')}</strong>...`}
          </div>
        </div>
        <button class="btn btn-sm btn-danger" onclick="outreachStop()">Pause / Stop</button>
      </div>
      <div style="height:5px; border-radius:99px; background:rgba(255,255,255,0.08); margin-top:9px; overflow:hidden;">
        <div style="height:100%; width:${sentPct}%; background:var(--accent); transition:width .4s ease;"></div>
      </div>
    </div>` : ''}

    <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(290px, 1fr)); gap:12px;">
      <div style="padding:12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:12px; font-weight:600; margin-bottom:8px; color:var(--accent);">Step 1 · Send a Batch Right Now (2m Gap)</div>
        <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:8px;">
          <select id="outreachStageSel" onchange="_outreachStageVal=this.value" style="padding:6px 10px;">
            <option value="cold" ${_outreachStageVal === 'cold' ? 'selected' : ''}>Cold Email #1 (New)</option>
            <option value="followup1" ${_outreachStageVal === 'followup1' ? 'selected' : ''}>Follow-Up #2 (3-4d)</option>
            <option value="due" ${_outreachStageVal === 'due' ? 'selected' : ''}>Due Follow-Ups Only</option>
            <option value="breakup" ${_outreachStageVal === 'breakup' ? 'selected' : ''}>Final Touch #3</option>
          </select>
          <button class="btn btn-sm" onclick="outreachSetLimit(10)" title="Send 10 emails">10</button>
          <button class="btn btn-sm" onclick="outreachSetLimit(20)" title="Send 20 emails">20</button>
          <input id="outreachLimitInp" type="number" min="1" max="20" value="${_outreachLimitVal}" onchange="_outreachLimitVal=this.value" style="width:62px;" title="Emails to send this run (max 20/day)" />
          <label style="display:inline-flex; align-items:center; gap:5px; font-size:11.5px; color:var(--muted); cursor:pointer;" title="Send 1 link in Cold #1 so emails stay in Gmail Primary Inbox">
            <input type="checkbox" id="outreachInboxSafeChk" ${inboxSafe ? 'checked' : ''} onchange="updateSettings({inbox_safe_outreach:this.checked})" /> Primary-Safe (1-link)
          </label>
        </div>
        <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
          ${camp.running
            ? `<button class="btn btn-sm btn-danger" onclick="outreachStop()">Stop Sending</button>`
            : `<button class="btn btn-sm btn-primary" onclick="outreachStart('send')">Send Emails Now</button>
               <button class="btn btn-sm" onclick="outreachStart('draft')">Save Drafts First</button>`}
          <button class="btn btn-sm" onclick="outreachDiscover()">Find 10 New Leads</button>
          <button class="btn btn-sm" onclick="outreachSyncSent()" title="Check Gmail Sent so previously contacted companies are skipped">Sync Sent</button>
          <button class="btn btn-sm" onclick="outreachEnrich()">Find Missing Emails</button>
        </div>
      </div>

      <div style="padding:12px; border:1px solid var(--border); border-radius:10px;">
        <div style="font-size:12px; font-weight:600; margin-bottom:8px; color:var(--accent);">Step 2 · Daily Automatic Schedule (2m Gap)</div>
        <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:8px;">
          <input id="outreachSchedTime" type="time" value="${esc(sched.time_hhmm || '10:00')}" style="padding:5px 8px;" />
          <select id="outreachSchedCount" style="padding:6px 8px;">
            <option value="10" ${Number(sched.count || 10) === 10 ? 'selected' : ''}>10 emails / day</option>
            <option value="20" ${Number(sched.count || 10) === 20 ? 'selected' : ''}>20 emails / day</option>
          </select>
          <label style="display:inline-flex; align-items:center; gap:5px; font-size:11.5px; color:var(--muted); cursor:pointer;">
            <input type="checkbox" id="outreachSchedSkipSun" ${sched.skip_sundays ? 'checked' : ''} /> Skip Sundays
          </label>
          <label style="display:inline-flex; align-items:center; gap:5px; font-size:11.5px; color:var(--text); cursor:pointer;">
            <input type="checkbox" id="outreachSchedOn" ${sched.enabled ? 'checked' : ''} /> Auto-Send ON
          </label>
          <button class="btn btn-sm btn-primary" onclick="outreachSaveSchedule()">Save Schedule</button>
        </div>
        <div style="font-size:11.5px; color:var(--muted);">
          ${sched.enabled
            ? `<span style="color:var(--ok, #4ade80); font-weight:600;">Active:</span> Sends <strong>${sched.count || 10}</strong> emails daily at <strong>${_formatTime12(sched.time_hhmm || '10:00')}</strong> (next: ${esc(sched.armed_date || 'today')}).`
            : `Currently Off — pick your daily time, choose 10 or 20 emails, tick <strong>Auto-Send ON</strong>, and click <strong>Save Schedule</strong>.`}
        </div>
      </div>
    </div>

    ${hist.length ? `<div style="margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:11.5px;">
      <span style="color:var(--muted); margin-right:8px;">Recent Gmail Activity:</span>
      ${hist.map(h => `<span class="pill" style="margin:2px 4px 2px 0;">${h.status === 'sent' ? 'Sent' : 'Draft'} · ${esc(h.company)} (${esc(String(h.time || '').slice(11, 16))})</span>`).join('')}
    </div>` : ''}
  </div>

  ${_outreachPreviewCache ? `<div class="card" style="margin-bottom:14px; border-color:var(--accent);">
    <div class="card-head">
      <div>
        <div class="card-title">Live Email Preview · ${esc(_outreachPreviewCache.company)} (${esc(_outreachPreviewCache.stage)}) ${_outreachPreviewCache.deliverability ? `<span class="pill ${_outreachPreviewCache.deliverability.score >= 85 ? 'ok' : ''}" style="margin-left:6px;">Inbox Score ${_outreachPreviewCache.deliverability.score}/100 · ${esc(_outreachPreviewCache.deliverability.verdict)}</span>` : ''}</div>
        <div class="mono" style="font-size:11.5px; color:var(--muted); margin-top:2px;">To: ${esc(_outreachPreviewCache.to || 'No email yet')} · Live scan: ${_outreachPreviewCache.live_signals?.live_checked ? 'Verified live' : 'CSV fallback'} (${esc(_outreachPreviewCache.live_signals?.form_type || '')} on ${esc(_outreachPreviewCache.live_signals?.contact_path || '')})</div>
      </div>
      <div style="display:flex; gap:6px;">
        <button class="btn btn-sm btn-primary" onclick="outreachSendOne('${esc(_outreachPreviewCache.company)}','send')">Send Now</button>
        <button class="btn btn-sm" onclick="outreachSendOne('${esc(_outreachPreviewCache.company)}','draft')">Save Draft</button>
        <button class="btn btn-sm" onclick="_outreachPreviewCache=null; renderOutreachView()">Close</button>
      </div>
    </div>
    <div class="mono" style="font-size:12.5px; font-weight:600; margin-bottom:8px;">Subject: ${esc(_outreachPreviewCache.subject)}</div>
    <pre style="white-space:pre-wrap; font-family:inherit; font-size:13px; line-height:1.55; margin:0; padding:10px 12px; border:1px solid var(--border); border-radius:10px;">${esc(_outreachPreviewCache.body)}</pre>
  </div>` : ''}

  <div class="card">
    <div class="card-head" style="flex-wrap:wrap; gap:8px;">
      <div style="display:flex; gap:6px; flex-wrap:wrap; align-items:center;">
        <span class="card-title" style="margin-right:6px;">Prospect Tracker</span>
        <button class="subtab ${_outreachFilterTab === 'ready' ? 'active' : ''}" onclick="outreachSetTab('ready')">Ready (${readyRows.length})</button>
        <button class="subtab ${_outreachFilterTab === 'sent' ? 'active' : ''}" onclick="outreachSetTab('sent')">Sent (${sentRows.length})</button>
        <button class="subtab ${_outreachFilterTab === 'linkedin' ? 'active' : ''}" onclick="outreachSetTab('linkedin')">LinkedIn (${liRows.length})</button>
        <button class="subtab ${_outreachFilterTab === 'all' ? 'active' : ''}" onclick="outreachSetTab('all')">All (${rows.length})</button>
      </div>
      <input id="outreachFilterInp" placeholder="Filter company or email..." value="${esc(_outreachSearchVal)}" oninput="_outreachSearchVal=this.value" onkeydown="if(event.key==='Enter')renderOutreachView()" style="width:200px;" />
    </div>
    <div style="overflow-x:auto;">
      <table style="width:100%; border-collapse:collapse; font-size:12px;">
        <thead><tr style="text-align:left; color:var(--muted); border-bottom:1px solid var(--border);">
          <th style="padding:8px 10px 8px 4px;">Company</th><th style="padding:8px 10px;">Contact</th><th style="padding:8px 10px;">Email / LinkedIn</th><th style="padding:8px 10px; white-space:nowrap;">Sent</th><th style="padding:8px 10px;">Status / Next Step</th><th style="padding:8px 4px 8px 10px;">Actions</th>
        </tr></thead>
        <tbody>
        ${shownRows.map(r => `<tr style="border-bottom:1px solid var(--border);">
          <td style="padding:8px 10px 8px 4px; font-weight:600;">${esc(r.company)}<div style="font-size:11px; color:var(--muted); font-weight:400;">${esc((r.personal_note || '').slice(0, 68))}</div></td>
          <td style="padding:8px 10px;">${esc(r.contact_name)}<div style="font-size:11px; color:var(--muted);">${esc(r.role)}</div></td>
          <td class="mono" style="padding:8px 10px; font-size:11.5px;">${r.has_email ? esc(r.email) : `<span style="color:var(--muted);">LinkedIn only</span>`}</td>
          <td class="mono" style="padding:8px 10px; white-space:nowrap;">${esc(r.date_sent || '-')}</td>
          <td style="padding:8px 10px;">${r.reply ? `<span class="pill ok">${esc(r.reply)}</span>` : esc(r.next_step || '-')}</td>
          <td style="padding:8px 4px 8px 10px; white-space:nowrap;">
            ${r.has_email ? `<button class="btn btn-sm" onclick="outreachPreview('${esc(r.company)}')">Preview</button>
            ${!r.date_sent && !String(r.next_step || '').toLowerCase().startsWith('skipped:') ? `<button class="btn btn-sm btn-primary" onclick="outreachSendOne('${esc(r.company)}','send')">Send</button>` : ''}` : ''}
            ${!r.reply && r.date_sent ? `<button class="btn btn-sm" onclick="outreachMarkReply('${esc(r.company)}')">Replied</button>` : ''}
          </td>
        </tr>`).join('') || `<tr><td colspan="6" style="padding:14px; text-align:center; color:var(--muted);">No companies in this filter.</td></tr>`}
        </tbody>
      </table>
    </div>
  </div>`;
}

async function outreachSaveSchedule() {
  const time_hhmm = document.getElementById('outreachSchedTime')?.value || '10:00';
  const count = parseInt(document.getElementById('outreachSchedCount')?.value || '10', 10) || 10;
  const skip_sundays = !!document.getElementById('outreachSchedSkipSun')?.checked;
  const enabled = !!document.getElementById('outreachSchedOn')?.checked;
  const inbox_safe = document.getElementById('outreachInboxSafeChk')?.checked !== false;
  const stage = document.getElementById('outreachStageSel')?.value || 'cold';
  _setOutreachStatus('Saving daily schedule...');
  const r = await fetch('/api/outreach/schedule', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled, time_hhmm, count, stage, inbox_safe, skip_sundays }),
  });
  const res = await r.json().catch(() => ({}));
  await renderOutreachView();
  _setOutreachStatus(res.status === 'ok' ? (res.schedule?.last_status || 'Schedule saved') : (res.error || 'Failed to save schedule'));
}

async function outreachSyncSent() {
  _setOutreachStatus('Syncing with Gmail Sent folder...');
  const r = await fetch('/api/outreach/sync_sent', { method: 'POST' });
  const res = await r.json().catch(() => ({}));
  await renderOutreachView();
  _setOutreachStatus(res.status === 'ok' ? `Synced Gmail Sent (${res.synced || 0} updated)` : (res.error || 'Sync failed'));
}

async function outreachPreview(company) {
  _setOutreachStatus(`Checking ${company} live & composing...`);
  const stage = document.getElementById('outreachStageSel')?.value || 'cold';
  const inbox_safe = !!document.getElementById('outreachInboxSafeChk')?.checked;
  const r = await fetch('/api/outreach/preview', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ company, stage, inbox_safe }),
  });
  const res = await r.json().catch(() => ({}));
  if (r.ok && res.status === 'ok') {
    _outreachPreviewCache = res;
  }
  await renderOutreachView();
  _setOutreachStatus(res.status === 'ok' ? `Preview ready for ${company}` : (res.detail || res.error || `Preview failed (${r.status})`));
}

async function outreachDiscover() {
  _setOutreachStatus('Searching the web & verifying 10 real in-need agencies...');
  const r = await fetch('/api/outreach/discover', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ target_count: 10 }),
  });
  const res = await r.json().catch(() => ({}));
  await renderOutreachView();
  _setOutreachStatus(res.status === 'ok' ? `Verified & added ${res.added} real company lead(s)` : (res.detail || res.error || 'Discovery failed'));
}

async function outreachStart(mode) {
  const stage = document.getElementById('outreachStageSel')?.value || 'cold';
  const limit = Math.max(1, Math.min(20, parseInt(document.getElementById('outreachLimitInp')?.value || '10', 10) || 10));
  const inbox_safe = document.getElementById('outreachInboxSafeChk')?.checked !== false;
  if (mode === 'send') {
    const ok = await showDialogModal({
      title: 'Confirm Live Company Outreach',
      message: `Send up to ${limit} real "${stage}" email(s) via Gmail to unsent verified companies (max once per firm, MX checked, 2+ min gap between each)?`,
      confirmLabel: 'Confirm & Send Live',
    });
    if (!ok) return;
  }
  _setOutreachStatus(`Starting ${limit} ${mode}(s) with 2-minute gap...`);
  const r = await fetch('/api/outreach/start', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stage, mode, limit, interval_sec: 120, company: '', inbox_safe }),
  });
  const res = await r.json().catch(() => ({}));
  await renderOutreachView();
  _setOutreachStatus(res.status === 'started' ? `Started ${res.queued} ${mode}(s) · 120s+ gap` : (res.detail || res.error || `Start failed (${r.status})`));
}

async function outreachStop() {
  await fetch('/api/outreach/stop', { method: 'POST' });
  await renderOutreachView();
  _setOutreachStatus('Outreach paused');
}

async function outreachSendOne(company, mode) {
  const stage = document.getElementById('outreachStageSel')?.value || 'cold';
  const inbox_safe = !!document.getElementById('outreachInboxSafeChk')?.checked;
  if (mode === 'send') {
    const ok = await showDialogModal({
      title: `Send email to ${company}`,
      message: `Send a real "${stage}" email via Gmail directly to ${company} right now?`,
      confirmLabel: 'Send Live Email',
    });
    if (!ok) return;
  }
  _setOutreachStatus(`${mode === 'draft' ? 'Staging draft' : 'Sending'} for ${company}...`);
  const r = await fetch('/api/outreach/send_one', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ company, stage, mode, inbox_safe }),
  });
  const res = await r.json().catch(() => ({}));
  await renderOutreachView();
  _setOutreachStatus(res.status === 'sent' || res.status === 'draft_saved' ? `${res.status}: ${company}` : (res.detail || res.error || `Failed (${r.status})`));
}

async function outreachEnrich() {
  _setOutreachStatus('Scanning LinkedIn-only sites for public emails...');
  const res = await (await fetch('/api/outreach/enrich', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ limit: 10 }),
  })).json();
  await renderOutreachView();
  _setOutreachStatus(res.status === 'ok' ? `Found ${res.updated} new email(s)` : (res.error || 'Done'));
}

async function outreachMarkReply(company) {
  await fetch('/api/outreach/mark_reply', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ company, reply_note: 'Replied' }),
  });
  await renderOutreachView();
  _setOutreachStatus(`Marked ${company} replied`);
}

// ---------------- Keyboard Shortcuts (Section 14) ----------------
const chatInp = document.getElementById('chatInput');
chatInp.addEventListener('paste', e => {
  const items = e.clipboardData?.items || [];
  for (const it of items) {
    if (it.type && it.type.startsWith('image/')) {
      const f = it.getAsFile();
      if (f) { e.preventDefault(); setChatImageAttachment(f); break; }
    }
  }
});
window.addEventListener('paste', e => {
  if (!(currentView === 'attendance' || (currentView === 'automations' && activeAutoTab === 'attendance'))) return;
  const items = e.clipboardData?.items || [];
  for (const it of items) {
    if (it.type && it.type.startsWith('image/')) {
      const f = it.getAsFile();
      if (f) { e.preventDefault(); attHandleFile(f); break; }
    }
  }
});
chatInp.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendFromInput(); }
});
chatInp.addEventListener('input', () => {
  chatInp.style.height = 'auto';
  chatInp.style.height = Math.min(140, chatInp.scrollHeight) + 'px';
  document.getElementById('slashPopup').classList.toggle('show', chatInp.value.startsWith('/') && !chatInp.value.includes(' '));
});
function pickSlash(cmd) {
  chatInp.value = cmd;
  document.getElementById('slashPopup').classList.remove('show');
  chatInp.focus();
}
function onModeChange() {
  document.getElementById('modeSelect').dataset.touched = '1';
}

window.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    openSearchModal();
  } else if (e.key === 'Escape') {
    if (_openMenuConvId) {
      closeConvMenu();
      return;
    }
    if (document.getElementById('dialogModal')?.classList.contains('show')) {
      closeDialogModal(null);
      return;
    }
    closeSearchModal();
    document.getElementById('slashPopup').classList.remove('show');
    document.getElementById('appShell').classList.remove('today-drawer-open', 'mobile-nav-open');
    if (isRecording) cancelMicRecording();
    else if (isSendingChat || isSpeaking) stopAllOutput();
  } else if (liveActive && !e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === 'm' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) {
    e.preventDefault();
    toggleLiveMute();
  } else if (e.code === 'Space' && !spaceHeld && document.activeElement !== chatInp && currentView === 'chat' && !chatInp.value.trim() && !document.getElementById('searchModal').classList.contains('show') && !document.getElementById('dialogModal')?.classList.contains('show')) {
    // Space bar hold push-to-talk when text box is empty (or focused outside inputs)
    if (!['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) {
      e.preventDefault();
      spaceHeld = true;
      if (!isRecording) toggleMic();
    }
  }
});

window.addEventListener('keyup', e => {
  if (e.code === 'Space' && spaceHeld) {
    spaceHeld = false;
    if (isRecording) stopMicAndTranscribe(true);
  }
});

init();
