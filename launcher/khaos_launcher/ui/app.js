const UI_TOKEN =
  document.querySelector('meta[name="khaos-ui-token"]')?.getAttribute('content') || '';

const appState = {
  activeTab: 'dashboard',
  snapshot: null,
  voice: {
    phase: 'idle',
    detail: 'Başlatılıyor...',
    audio_level: 0,
    pending_confirmation: null,
    last_user_text: '',
    last_reply_text: '',
    last_error: '',
    events: [],
    errors: [],
  },
  smoothLevel: 0,
  cpuDisplay: 0,
  ramDisplay: 0,
  diskDisplay: 0,
  tokenRevealed: false,
  fullToken: '',
};

const PHASE_LABELS = {
  idle: { badge: 'DİNLEMEDE', color: '#06B6D4', core: 'KHAOS' },
  wake: { badge: '⚡ EFENDİM?', color: '#8B5CF6', core: 'EFENDİM?' },
  listening: { badge: '🎤 DİNLİYOR', color: '#22D3EE', core: 'DİNLİYOR' },
  thinking: { badge: '🧠 İŞLENİYOR', color: '#F59E0B', core: 'DÜŞÜNÜYOR' },
  speaking: { badge: '🔊 KONUŞUYOR', color: '#10B981', core: 'YANITLIYOR' },
  confirming: { badge: '⚠ ONAY BEKLENİYOR', color: '#F59E0B', core: 'ONAY?' },
  error: { badge: '✖ HATA', color: '#EF4444', core: 'HATA' },
  stopped: { badge: '🎮 OYUN MODU', color: '#6B7280', core: 'KAPALI' },
};

async function apiGet(path) {
  const res = await fetch(path, {
    headers: { 'X-UI-Token': UI_TOKEN },
    cache: 'no-store',
  });
  return await res.json();
}

async function apiPost(path, body = {}) {
  const res = await fetch(path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-UI-Token': UI_TOKEN,
    },
    body: JSON.stringify(body),
  });
  return { status: res.status, data: await res.json() };
}

function showToast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add('hidden'), 3200);
}

function switchTab(tab) {
  appState.activeTab = tab;
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tab);
  });
  document.querySelectorAll('.tab-view').forEach((sec) => {
    sec.classList.toggle('active', sec.id === `tab-${tab}`);
  });
  if (tab === 'logs') refreshLogs();
  if (tab === 'devices') refreshConfigAndDevices();
}

function formatTime(epochSec) {
  if (!epochSec) return '';
  const d = new Date(epochSec * 1000);
  return d.toLocaleTimeString('tr-TR', { hour12: false });
}

function renderVoiceState() {
  const v = appState.voice || {};
  const phase = appState.snapshot?.service_state === 'stopped' ? 'stopped' : (v.phase || 'idle');
  const meta = PHASE_LABELS[phase] || PHASE_LABELS.idle;

  const pill = document.getElementById('phase-pill');
  pill.textContent = meta.badge;
  pill.className = `phase-pill ${phase}`;

  const aPill = document.getElementById('assistant-phase-pill');
  aPill.textContent = meta.badge;
  aPill.className = `phase-pill ${phase}`;

  document.getElementById('phase-detail').textContent = v.detail || 'Hazır';
  document.getElementById('rail-phase-text').textContent = meta.badge;

  const confirmBar = document.getElementById('confirm-bar');
  if (v.pending_confirmation) {
    document.getElementById('confirm-text').textContent = v.pending_confirmation;
    confirmBar.classList.remove('hidden');
  } else {
    confirmBar.classList.add('hidden');
  }

  const events = Array.isArray(v.events) ? v.events : [];
  const dashTurns = document.getElementById('dashboard-live-turns');
  const tail = events.slice(-4);
  if (tail.length > 0) {
    dashTurns.innerHTML = '';
    for (const ev of tail) {
      const div = document.createElement('div');
      div.className = `turn-line ${ev.kind || 'muted'}`;
      const prefix = ev.kind === 'user' ? '🎤 Sen: ' : ev.kind === 'bot' ? '🤖 KhaOS: ' : ev.kind === 'wake' ? '⚡ ' : '';
      div.textContent = `${prefix}${ev.text}`;
      dashTurns.appendChild(div);
    }
    dashTurns.scrollTop = dashTurns.scrollHeight;
  }

  const feed = document.getElementById('assistant-feed');
  if (events.length > 0) {
    const atBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40;
    feed.innerHTML = '';
    for (const ev of events) {
      const div = document.createElement('div');
      div.className = `feed-item ${ev.kind || ''}`;
      const ts = document.createElement('span');
      ts.className = 'feed-ts';
      ts.textContent = `[${formatTime(ev.ts)}]`;
      div.appendChild(ts);
      const prefix = ev.kind === 'user' ? '🎤 Sen: ' : ev.kind === 'bot' ? '🤖 KhaOS: ' : ev.kind === 'wake' ? '⚡ ' : '';
      div.appendChild(document.createTextNode(`${prefix}${ev.text}`));
      feed.appendChild(div);
    }
    if (atBottom) feed.scrollTop = feed.scrollHeight;
  }

  if (v.last_error) {
    document.getElementById('assistant-last-error').textContent = v.last_error;
  }
}

function renderSnapshot(snap) {
  appState.snapshot = snap;
  if (snap.voice) {
    appState.voice = snap.voice;
    renderVoiceState();
  }

  const hw = snap.hardware || {};
  const gpu = hw.gpu || {};
  const svc = snap.services || {};
  const net = snap.network || {};

  // Header & Mode Pills
  const dot = document.getElementById('header-dot');
  dot.className = `brand-dot ${snap.service_state}`;
  document.getElementById('btn-mode-active').classList.toggle('active-amber', snap.service_state === 'running');
  document.getElementById('btn-mode-game').classList.toggle('active-cyan', snap.service_state === 'stopped');

  const gpuTitle = gpu.available ? gpu.name : 'Dahili Grafik';
  document.getElementById('hw-subtitle').textContent = `${hw.cpu_name || 'CPU'}  •  ${gpuTitle}`;
  document.getElementById('rail-ip-text').textContent = `LAN: ${net.lan_ip || '--'}`;

  // Mini GPU / VRAM / Battery
  document.getElementById('gpu-mini-val').textContent = gpu.available
    ? `${gpu.util_percent}% • ${gpu.temp_c}°C • ${gpu.clock_mhz} MHz`
    : 'Algılanmadı';
  document.getElementById('vram-mini-val').textContent = gpu.available
    ? `${gpu.vram_used_mb} / ${gpu.vram_total_mb} MB`
    : '--';
  document.getElementById('battery-mini-val').textContent =
    hw.battery_percent != null ? `${hw.battery_percent}%${hw.battery_plugged ? ' ⚡' : ''}` : 'AC';

  // Linear Hardware Bars
  document.getElementById('bar-cpu-label').textContent = `${hw.cpu_percent ?? 0}% • ${hw.cpu_freq_mhz ?? 0} MHz`;
  document.getElementById('bar-cpu-fill').style.width = `${Math.min(100, hw.cpu_percent || 0)}%`;

  document.getElementById('bar-gpu-label').textContent = gpu.available
    ? `${gpu.util_percent}% • ${gpu.clock_mhz} MHz`
    : 'Yok';
  document.getElementById('bar-gpu-fill').style.width = `${Math.min(100, gpu.util_percent || 0)}%`;

  document.getElementById('bar-ram-label').textContent = `${hw.ram_percent ?? 0}% • ${hw.ram_used_gb ?? 0} / ${hw.ram_total_gb ?? 0} GB`;
  document.getElementById('bar-ram-fill').style.width = `${Math.min(100, hw.ram_percent || 0)}%`;

  // 4 Connection Cards
  const coreBadge = document.getElementById('badge-core');
  coreBadge.textContent = svc.core_online ? 'AKTİF' : 'KAPALI';
  coreBadge.className = `conn-badge ${svc.core_online ? 'online' : ''}`;
  document.getElementById('core-primary').textContent = `WS :${net.core_port} / UDP :${net.udp_port}`;
  document.getElementById('core-meta').textContent = `${svc.core_actions || 0} aksiyon • ${svc.core_contacts || 0} kişi`;

  const brainBadge = document.getElementById('badge-brain');
  brainBadge.textContent = svc.brain_online ? 'AKTİF' : 'KAPALI';
  brainBadge.className = `conn-badge ${svc.brain_online ? 'online' : ''}`;
  document.getElementById('brain-primary').textContent = `HTTP :${net.brain_port}`;
  document.getElementById('brain-meta').textContent = `STT: ${snap.voice?.stt_device || '--'} • Core: ${svc.brain_connected ? 'Bağlı' : 'Bekliyor'}`;

  const phoneBadge = document.getElementById('badge-phone');
  phoneBadge.textContent = svc.phone_connected ? 'BAĞLI' : 'BAĞLI DEĞİL';
  phoneBadge.className = `conn-badge ${svc.phone_connected ? 'online' : ''}`;
  document.getElementById('phone-primary').textContent = svc.phone_connected
    ? `IP: ${svc.phone_ip || 'LAN'}`
    : `PC IP: ${net.lan_ip || '--'}`;
  document.getElementById('phone-meta').textContent = svc.phone_connected
    ? 'KhaOS Pulse (Android) aktif'
    : 'Telefon bağlandığında burada görünür';

  const ollamaBadge = document.getElementById('badge-ollama');
  ollamaBadge.textContent = svc.ollama_online ? (svc.ollama_vram_loaded ? 'VRAM YÜKLÜ' : 'HAZIR') : 'KAPALI';
  ollamaBadge.className = `conn-badge ${svc.ollama_online ? (svc.ollama_vram_loaded ? 'online' : 'warn') : ''}`;
  document.getElementById('ollama-primary').textContent = svc.ollama_model || 'qwen2.5:7b';
  document.getElementById('ollama-meta').textContent = svc.ollama_vram_loaded
    ? 'GPU belleğinde aktif'
    : 'İstek gelince veya Oyun Modunda boş';

  // Error badge
  const errCount = snap.log_error_count || 0;
  const errBadge = document.getElementById('nav-error-badge');
  errBadge.textContent = String(errCount);
  errBadge.classList.toggle('hidden', errCount === 0);
}

async function pollSnapshot() {
  try {
    const snap = await apiGet('/api/snapshot');
    renderSnapshot(snap);
  } catch (err) {
    // Silent retry on transient shutdown
  }
}

async function pollVoiceFast() {
  try {
    const v = await apiGet('/api/voice');
    appState.voice = v;
    if (appState.snapshot) {
      appState.snapshot.service_state = v.service_state || appState.snapshot.service_state;
    }
    renderVoiceState();
  } catch (_) {}
}

async function sendServiceAction(action) {
  const labels = {
    start: 'KhaOS servisleri başlatılıyor...',
    stop: 'Oyun Modu: GPU belleği boşaltılıyor...',
    restart: 'KhaOS yeniden başlatılıyor...',
  };
  showToast(labels[action] || 'İşlem başlatıldı');
  await apiPost(`/api/action/${action}`);
  setTimeout(pollSnapshot, 700);
}

async function submitTextCommand(text) {
  const clean = (text || '').trim();
  if (!clean) return;
  showToast(`Gönderildi: ${clean}`);
  const { status, data } = await apiPost('/api/action/ask', { text: clean });
  if (status >= 400 || data.ok === false) {
    showToast(data.error || 'Brain kapalı veya erişilemiyor.');
  }
  await pollVoiceFast();
}

function handleAskSubmit(event, inputId) {
  event.preventDefault();
  const input = document.getElementById(inputId);
  const text = input.value.trim();
  if (!text) return false;
  input.value = '';
  submitTextCommand(text);
  return false;
}

async function refreshLogs() {
  const source = document.getElementById('log-source-filter').value;
  const level = document.getElementById('log-level-filter').value;
  const data = await apiGet(`/api/logs?source=${encodeURIComponent(source)}&level=${encodeURIComponent(level)}`);

  document.getElementById('error-summary-count').textContent = String(data.error_count || 0);
  const errList = document.getElementById('errors-list');
  errList.innerHTML = '';
  const errors = (data.errors || []).slice(-25).reverse();
  if (errors.length === 0) {
    errList.innerHTML = '<div style="color:#9ca3af">Kayıtlı hata yok.</div>';
  } else {
    for (const err of errors) {
      const div = document.createElement('div');
      div.textContent = `[${err.source}] ${err.text}`;
      errList.appendChild(div);
    }
  }

  const term = document.getElementById('log-terminal');
  const atBottom = term.scrollHeight - term.scrollTop - term.clientHeight < 50;
  term.innerHTML = '';
  for (const entry of data.entries || []) {
    const div = document.createElement('div');
    div.className = `log-line ${entry.level}`;
    div.textContent = `[${entry.source}] ${entry.text}`;
    term.appendChild(div);
  }
  if (atBottom) term.scrollTop = term.scrollHeight;
}

async function openLogsFolder() {
  await apiPost('/api/action/open_logs');
}

async function clearErrorLog() {
  await apiPost('/api/action/clear_errors');
  showToast('errors.log temizlendi');
  refreshLogs();
  pollSnapshot();
}

async function refreshConfigAndDevices() {
  const [cfg, snap] = await Promise.all([apiGet('/api/config'), apiGet('/api/snapshot')]);
  renderSnapshot(snap);

  appState.fullToken = cfg.token || '';
  document.getElementById('cfg-lan-ip').textContent = snap.network?.lan_ip || '--';
  document.getElementById('cfg-ports').textContent = `${cfg.ws_port} / ${cfg.udp_port}`;
  document.getElementById('cfg-brain-port').textContent = String(cfg.brain_port);
  document.getElementById('chk-startup').checked = Boolean(cfg.startup_enabled);
  updateTokenDisplay();

  const clientsBox = document.getElementById('connected-clients-list');
  const clients = snap.services?.clients || [];
  clientsBox.innerHTML = '';
  if (clients.length === 0) {
    clientsBox.innerHTML = '<div class="client-row"><span>Aktif WebSocket istemcisi yok.</span></div>';
  } else {
    for (const c of clients) {
      const row = document.createElement('div');
      row.className = 'client-row';
      row.innerHTML = `<strong>${c.client}</strong><span>${c.ip || '127.0.0.1'} • v${c.version || '?'}</span>`;
      clientsBox.appendChild(row);
    }
  }

  const contacts = cfg.contacts || [];
  document.getElementById('contacts-count').textContent = String(contacts.length);
  const contactsList = document.getElementById('contacts-list');
  contactsList.innerHTML = '';
  if (contacts.length === 0) {
    contactsList.innerHTML = '<div class="contact-row"><span>Henüz rehber kişisi yok.</span></div>';
  } else {
    for (const c of contacts) {
      const row = document.createElement('div');
      row.className = 'contact-row';
      const nameSpan = document.createElement('strong');
      nameSpan.textContent = c.name;
      const phoneSpan = document.createElement('span');
      phoneSpan.textContent = c.phone;
      row.append(nameSpan, phoneSpan);
      contactsList.appendChild(row);
    }
  }

  const aliases = cfg.app_aliases || [];
  document.getElementById('aliases-count').textContent = String(aliases.length);
  const aliasesWrap = document.getElementById('aliases-wrap');
  aliasesWrap.innerHTML = '';
  for (const name of aliases) {
    const pill = document.createElement('span');
    pill.className = 'alias-pill';
    pill.textContent = name;
    aliasesWrap.appendChild(pill);
  }
}

function updateTokenDisplay() {
  const el = document.getElementById('cfg-token-display');
  if (!appState.fullToken) {
    el.textContent = 'Yok';
    return;
  }
  el.textContent = appState.tokenRevealed
    ? appState.fullToken
    : `${appState.fullToken.slice(0, 4)}••••••••${appState.fullToken.slice(-4)}`;
}

function toggleTokenReveal() {
  appState.tokenRevealed = !appState.tokenRevealed;
  updateTokenDisplay();
}

async function copyAuthToken() {
  if (!appState.fullToken) return;
  try {
    await navigator.clipboard.writeText(appState.fullToken);
    showToast('Auth token kopyalandı');
  } catch (_) {}
}

async function toggleStartup(enabled) {
  await apiPost('/api/action/startup', { enabled });
  showToast(enabled ? 'Windows başlangıcına eklendi' : 'Windows başlangıcından kaldırıldı');
}

async function handleSaveContact(event) {
  event.preventDefault();
  const nameEl = document.getElementById('contact-name');
  const phoneEl = document.getElementById('contact-phone');
  const { status, data } = await apiPost('/api/action/save_contact', {
    name: nameEl.value.trim(),
    phone: phoneEl.value.trim(),
  });
  if (status === 200 && data.ok) {
    showToast(`Kişi kaydedildi: ${nameEl.value.trim()}`);
    nameEl.value = '';
    phoneEl.value = '';
    refreshConfigAndDevices();
  } else {
    showToast(data.error?.message || data.error || 'Core kapalı olduğu için kaydedilemedi.');
  }
  return false;
}

/* ============================================================================
   Topographic Contour Background + 60 FPS Control Center HUD Canvas
   ============================================================================ */

function drawBackgroundContours() {
  const canvas = document.getElementById('bg-contours');
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  canvas.width = window.innerWidth * dpr;
  canvas.height = window.innerHeight * dpr;
  ctx.scale(dpr, dpr);

  ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);
  ctx.lineWidth = 1;
  const cx = window.innerWidth * 0.56;
  const cy = window.innerHeight * 0.44;
  for (let i = 0; i < 42; i++) {
    ctx.beginPath();
    ctx.strokeStyle = `rgba(255, 255, 255, ${i % 5 === 0 ? 0.045 : 0.02})`;
    const rx = 180 + i * 26;
    const ry = 120 + i * 19;
    ctx.ellipse(cx + Math.sin(i * 0.4) * 14, cy + Math.cos(i * 0.3) * 10, rx, ry, -0.25, 0, Math.PI * 2);
    ctx.stroke();
  }
}

function drawHudFrame(nowMs) {
  const canvas = document.getElementById('hud-canvas');
  if (canvas && appState.activeTab === 'dashboard') {
    const ctx = canvas.getContext('2d');
    const W = canvas.width;
    const H = canvas.height;
    ctx.clearRect(0, 0, W, H);

    const t = nowMs * 0.001;
    const hw = appState.snapshot?.hardware || {};
    const svcState = appState.snapshot?.service_state || 'starting';
    const v = appState.voice || {};
    const phase = svcState === 'stopped' ? 'stopped' : (v.phase || 'idle');
    const meta = PHASE_LABELS[phase] || PHASE_LABELS.idle;

    appState.cpuDisplay += ((hw.cpu_percent || 0) - appState.cpuDisplay) * 0.12;
    appState.ramDisplay += ((hw.ram_percent || 0) - appState.ramDisplay) * 0.12;
    appState.diskDisplay += ((hw.disk_percent || 0) - appState.diskDisplay) * 0.12;
    const targetLevel =
      phase === 'wake' ? Math.max(0.55, v.audio_level || 0) :
      phase === 'speaking' ? (0.45 + 0.35 * Math.abs(Math.sin(t * 7))) :
      phase === 'thinking' ? 0.35 :
      phase === 'listening' ? Math.max(0.28, v.audio_level || 0) :
      (v.audio_level || 0);
    appState.smoothLevel += (targetLevel - appState.smoothLevel) * 0.2;

    const leftX = 210;
    const rightX = 730;
    const centerX = W / 2;
    const cy = H / 2 + 4;

    // 1) Left CPU Sweep Gauge (Cyan -> Blue -> Violet -> Pink like screenshot)
    const cpuR = 114;
    const startA = Math.PI * 0.72;
    const endA = Math.PI * 1.48;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(leftX, cy, cpuR, startA, endA);
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 10;
    ctx.stroke();

    for (let i = 0; i <= 24; i++) {
      const frac = i / 24;
      const a = startA + frac * (endA - startA);
      ctx.beginPath();
      ctx.moveTo(leftX + Math.cos(a) * (cpuR - 18), cy + Math.sin(a) * (cpuR - 18));
      ctx.lineTo(leftX + Math.cos(a) * (cpuR - 10), cy + Math.sin(a) * (cpuR - 10));
      ctx.strokeStyle = i % 4 === 0 ? 'rgba(255,255,255,0.45)' : 'rgba(255,255,255,0.16)';
      ctx.lineWidth = i % 4 === 0 ? 1.8 : 1;
      ctx.stroke();
    }

    const cpuFrac = Math.max(0.03, Math.min(1, appState.cpuDisplay / 100));
    const grad = ctx.createLinearGradient(leftX - cpuR, cy + cpuR, leftX, cy - cpuR);
    grad.addColorStop(0, '#06B6D4');
    grad.addColorStop(0.45, '#3B82F6');
    grad.addColorStop(0.75, '#8B5CF6');
    grad.addColorStop(1, '#EC4899');
    ctx.beginPath();
    ctx.arc(leftX, cy, cpuR, startA, startA + cpuFrac * (endA - startA));
    ctx.strokeStyle = grad;
    ctx.lineWidth = 11;
    ctx.stroke();

    ctx.fillStyle = '#9CA3AF';
    ctx.font = '600 11px Segoe UI';
    ctx.textAlign = 'center';
    ctx.fillText('İŞLEMCİ HIZI', leftX - 18, cy - 42);
    ctx.fillStyle = '#F9FAFB';
    ctx.font = '700 28px Segoe UI';
    ctx.fillText(`${hw.cpu_freq_mhz || 0}`, leftX - 18, cy - 10);
    ctx.fillStyle = '#6B7280';
    ctx.font = '600 11px Segoe UI';
    ctx.fillText(`MHz  •  ${Math.round(appState.cpuDisplay)}%`, leftX - 18, cy + 12);

    // 2) Right Storage & RAM Amber Curved Arc (inspired by screenshot right arc)
    const rightR = 114;
    const rStart = -Math.PI * 0.45;
    const rEnd = Math.PI * 0.45;
    ctx.beginPath();
    ctx.arc(rightX, cy, rightR, rStart, rEnd);
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 9;
    ctx.stroke();

    const ramFrac = Math.max(0.03, Math.min(1, appState.ramDisplay / 100));
    const amberGrad = ctx.createLinearGradient(rightX, cy - rightR, rightX, cy + rightR);
    amberGrad.addColorStop(0, '#FBBF24');
    amberGrad.addColorStop(0.5, '#F59E0B');
    amberGrad.addColorStop(1, '#D97706');
    ctx.beginPath();
    ctx.arc(rightX, cy, rightR, rStart, rStart + ramFrac * (rEnd - rStart));
    ctx.strokeStyle = amberGrad;
    ctx.lineWidth = 9;
    ctx.stroke();

    ctx.fillStyle = '#9CA3AF';
    ctx.font = '600 11px Segoe UI';
    ctx.fillText(`DEPOLAMA ${hw.disk_total_gb || 0} GB`, rightX + 8, cy - 46);
    ctx.fillStyle = '#F9FAFB';
    ctx.font = '700 22px Segoe UI';
    ctx.fillText(`${Math.round(appState.diskDisplay)}%`, rightX + 8, cy - 22);

    ctx.fillStyle = '#9CA3AF';
    ctx.font = '600 11px Segoe UI';
    ctx.fillText(`HAFIZA (${hw.ram_total_gb || 0} GB)`, rightX + 8, cy + 20);
    ctx.fillStyle = '#FDE68A';
    ctx.font = '700 22px Segoe UI';
    ctx.fillText(`${Math.round(appState.ramDisplay)}%`, rightX + 8, cy + 44);

    // 3) Center Interactive AI Voice Core Orb
    const orbBaseR = 76;
    const pulseBoost = phase === 'wake' ? 10 : phase === 'listening' ? 8 : phase === 'speaking' ? 7 : 3;
    const orbR = orbBaseR + Math.sin(t * 3.1) * pulseBoost + appState.smoothLevel * 12;

    // Outer ambient glow
    const glow = ctx.createRadialGradient(centerX, cy, 12, centerX, cy, orbR + 48);
    glow.addColorStop(0, `${meta.color}44`);
    glow.addColorStop(0.6, `${meta.color}16`);
    glow.addColorStop(1, 'transparent');
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(centerX, cy, orbR + 48, 0, Math.PI * 2);
    ctx.fill();

    // Expanding shockwave ring during wake / listening / speaking
    if (phase === 'wake' || phase === 'listening' || phase === 'speaking') {
      for (let w = 0; w < 2; w++) {
        const waveProg = ((t * 0.9 + w * 0.5) % 1);
        ctx.beginPath();
        ctx.arc(centerX, cy, orbBaseR + waveProg * 46, 0, Math.PI * 2);
        ctx.strokeStyle = `${meta.color}${Math.round((1 - waveProg) * 140).toString(16).padStart(2, '0')}`;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }

    // Radial frequency equalizer bars around orb
    const barCount = 56;
    for (let i = 0; i < barCount; i++) {
      const ang = (i / barCount) * Math.PI * 2 + (phase === 'thinking' ? t * 2.4 : t * 0.25);
      const wave = 0.5 + 0.5 * Math.sin(i * 0.75 - t * 6.5);
      const barLen = 5 + appState.smoothLevel * 28 * wave + (phase === 'wake' ? 10 * wave : 0);
      const r1 = orbBaseR + 10;
      const r2 = r1 + barLen;
      ctx.beginPath();
      ctx.moveTo(centerX + Math.cos(ang) * r1, cy + Math.sin(ang) * r1);
      ctx.lineTo(centerX + Math.cos(ang) * r2, cy + Math.sin(ang) * r2);
      ctx.strokeStyle = i % 2 === 0 ? meta.color : '#8B5CF6';
      ctx.lineWidth = 2.2;
      ctx.stroke();
    }

    // Inner orbital spinning arcs
    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 6, t * 1.1, t * 1.1 + Math.PI * 1.25);
    ctx.strokeStyle = meta.color;
    ctx.lineWidth = 2.5;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 14, -t * 1.4, -t * 1.4 + Math.PI * 0.9);
    ctx.strokeStyle = 'rgba(255,255,255,0.28)';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    // Dark center core disc + label
    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 19, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(6, 8, 14, 0.92)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.fillStyle = '#F9FAFB';
    ctx.font = '700 17px Segoe UI';
    ctx.textAlign = 'center';
    ctx.fillText(meta.core, centerX, cy + 2);
    ctx.fillStyle = meta.color;
    ctx.font = '600 10px Segoe UI';
    ctx.fillText(v.stt_device ? `STT: ${String(v.stt_device).toUpperCase()}` : 'VOICE CORE', centerX, cy + 22);
  }

  requestAnimationFrame(drawHudFrame);
}

window.addEventListener('resize', drawBackgroundContours);
drawBackgroundContours();
requestAnimationFrame(drawHudFrame);

pollSnapshot();
setInterval(pollSnapshot, 1800);
setInterval(pollVoiceFast, 220);
setInterval(() => {
  if (appState.activeTab === 'logs') refreshLogs();
}, 2500);
