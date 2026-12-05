const UI_TOKEN =
  document.querySelector('meta[name="khaos-ui-token"]')?.getAttribute('content') || '';

const appState = {
  view: 'home',
  activeTab: 'assistant',
  snapshot: null,
  weather: null,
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
  memoryKindFilter: '',
  selectedProvider: 'gemini',
  volumeMuted: false,
  lastVolumeSynced: false,
};

const PHASE_LABELS = {
  idle: { badge: 'DİNLEMEDE', color: '#06B6D4', core: 'KHAOS' },
  wake: { badge: 'EFENDİM?', color: '#8B5CF6', core: 'EFENDİM?' },
  listening: { badge: 'DİNLİYOR', color: '#22D3EE', core: 'DİNLİYOR' },
  thinking: { badge: 'İŞLENİYOR', color: '#F59E0B', core: 'DÜŞÜNÜYOR' },
  speaking: { badge: 'KONUŞUYOR', color: '#10B981', core: 'YANITLIYOR' },
  confirming: { badge: 'ONAY BEKLENİYOR', color: '#F59E0B', core: 'ONAY?' },
  error: { badge: 'HATA', color: '#F43F5E', core: 'HATA' },
  stopped: { badge: 'OYUN MODU', color: '#667085', core: 'KAPALI' },
};

const KIND_LABELS = {
  note: 'Not',
  task: 'Görev',
  fact: 'Bilgi',
  episode: 'Konuşma',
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

function setAppView(view) {
  appState.view = view === 'control' ? 'control' : 'home';
  const shell = document.getElementById('app-shell');
  if (shell) shell.dataset.view = appState.view;

  const homeEl = document.getElementById('view-home');
  const ctrlEl = document.getElementById('view-control');
  if (homeEl) {
    homeEl.classList.toggle('hidden', appState.view !== 'home');
    homeEl.classList.toggle('active', appState.view === 'home');
  }
  if (ctrlEl) {
    ctrlEl.classList.toggle('hidden', appState.view !== 'control');
    ctrlEl.classList.toggle('active', appState.view === 'control');
  }

  if (appState.view === 'control') {
    if (appState.activeTab === 'logs') refreshLogs();
    if (appState.activeTab === 'devices' || appState.activeTab === 'system') refreshConfigAndDevices();
    if (appState.activeTab === 'memory') refreshMemory();
    if (appState.activeTab === 'ai' || appState.activeTab === 'voice') refreshBrainSettings();
    if (appState.activeTab === 'integrations') {
      refreshBrainSettings();
      refreshConfigAndDevices();
    }
  }
}

function toggleHomeServiceMode() {
  const isStopped = appState.snapshot?.service_state === 'stopped';
  sendServiceAction(isStopped ? 'start' : 'stop');
}

function switchTab(tab) {
  appState.activeTab = tab;
  if (appState.view !== 'control') {
    setAppView('control');
  }
  document.querySelectorAll('.nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tab);
  });
  document.querySelectorAll('.tab-view').forEach((sec) => {
    sec.classList.toggle('active', sec.id === `tab-${tab}`);
  });
  if (tab === 'logs') refreshLogs();
  if (tab === 'devices' || tab === 'system') refreshConfigAndDevices();
  if (tab === 'memory') refreshMemory();
  if (tab === 'ai' || tab === 'voice') refreshBrainSettings();
  if (tab === 'integrations') {
    refreshBrainSettings();
    refreshConfigAndDevices();
  }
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

  const hPill = document.getElementById('home-phase-pill');
  if (hPill) {
    hPill.textContent = meta.badge;
    hPill.className = `phase-pill ${phase}`;
  }
  const hDetail = document.getElementById('home-voice-detail');
  if (hDetail) {
    hDetail.textContent = v.detail || '"Hey KhaOS" bekleniyor...';
  }

  const confirmBar = document.getElementById('confirm-bar');
  const hConfirmBar = document.getElementById('home-confirm-bar');
  if (v.pending_confirmation) {
    document.getElementById('confirm-text').textContent = v.pending_confirmation;
    confirmBar.classList.remove('hidden');
    if (hConfirmBar) {
      document.getElementById('home-confirm-text').textContent = v.pending_confirmation;
      hConfirmBar.classList.remove('hidden');
    }
  } else {
    confirmBar.classList.add('hidden');
    if (hConfirmBar) hConfirmBar.classList.add('hidden');
  }

  const hLastUser = document.getElementById('home-last-user');
  const hLastReply = document.getElementById('home-last-reply');
  if (hLastUser && v.last_user_text) hLastUser.textContent = v.last_user_text;
  if (hLastReply && v.last_reply_text) hLastReply.textContent = v.last_reply_text;

  const events = Array.isArray(v.events) ? v.events : [];
  const dashTurns = document.getElementById('dashboard-live-turns');
  const tail = events.slice(-4);
  if (dashTurns && tail.length > 0) {
    dashTurns.innerHTML = '';
    for (const ev of tail) {
      const div = document.createElement('div');
      div.className = `turn-line ${ev.kind || 'muted'}`;
      const prefix = ev.kind === 'user' ? 'Sen: ' : ev.kind === 'bot' ? 'KhaOS: ' : ev.kind === 'wake' ? 'Wake: ' : '';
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
      const prefix = ev.kind === 'user' ? 'Sen: ' : ev.kind === 'bot' ? 'KhaOS: ' : ev.kind === 'wake' ? 'Wake: ' : '';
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
  const hDot = document.getElementById('home-status-dot');
  if (hDot) hDot.className = `brand-dot ${snap.service_state}`;
  const hModeBtn = document.getElementById('home-btn-mode');
  const hModeLbl = document.getElementById('home-mode-label');
  if (hModeBtn && hModeLbl) {
    const isStopped = snap.service_state === 'stopped';
    hModeBtn.classList.toggle('game-mode', isStopped);
    hModeLbl.textContent = isStopped ? 'Oyun Modu' : 'Aktif Mod';
  }
  document.getElementById('btn-mode-active').classList.toggle('active-amber', snap.service_state === 'running');
  document.getElementById('btn-mode-game').classList.toggle('active-cyan', snap.service_state === 'stopped');

  const provider = (svc.llm_provider || 'ollama').toLowerCase();
  const modelName = svc.llm_model || svc.ollama_model || 'gemini-3.5-flash';
  const aiBadge = document.getElementById('ai-active-badge');
  if (aiBadge) {
    aiBadge.textContent =
      provider === 'groq'
        ? `Groq LPU • ${modelName}`
        : provider === 'gemini'
          ? `Gemini • ${modelName}`
          : `Ollama • ${modelName}`;
    aiBadge.className = `status-pill ${svc.brain_online ? 'ok' : ''}`;
  }

  const gpuTitle = gpu.available ? gpu.name : 'Dahili Grafik';
  const sysBanner = document.getElementById('sys-hw-banner');
  if (sysBanner) {
    sysBanner.textContent = `${hw.cpu_name || 'CPU'}  •  ${gpuTitle}`;
  }

  // Mini GPU / VRAM / Battery
  document.getElementById('gpu-mini-val').textContent = gpu.available
    ? `${gpu.util_percent}% • ${gpu.temp_c}°C • ${gpu.clock_mhz} MHz`
    : 'Algılanmadı';
  document.getElementById('vram-mini-val').textContent = gpu.available
    ? `${gpu.vram_used_mb} / ${gpu.vram_total_mb} MB`
    : '--';
  document.getElementById('battery-mini-val').textContent =
    hw.battery_percent != null ? `${hw.battery_percent}%${hw.battery_plugged ? ' Şarjda' : ''}` : 'AC';

  // Linear Hardware Bars
  document.getElementById('bar-cpu-label').textContent = `${hw.cpu_percent ?? 0}% • ${hw.cpu_freq_mhz ?? 0} MHz`;
  document.getElementById('bar-cpu-fill').style.width = `${Math.min(100, hw.cpu_percent || 0)}%`;

  document.getElementById('bar-gpu-label').textContent = gpu.available
    ? `${gpu.util_percent}% • ${gpu.clock_mhz} MHz`
    : 'Yok';
  document.getElementById('bar-gpu-fill').style.width = `${Math.min(100, gpu.util_percent || 0)}%`;

  document.getElementById('bar-ram-label').textContent = `${hw.ram_percent ?? 0}% • ${hw.ram_used_gb ?? 0} / ${hw.ram_total_gb ?? 0} GB`;
  document.getElementById('bar-ram-fill').style.width = `${Math.min(100, hw.ram_percent || 0)}%`;

  // 4 Service Cards
  const coreBadge = document.getElementById('badge-core');
  coreBadge.textContent = svc.core_online ? 'AKTİF' : 'KAPALI';
  coreBadge.className = `conn-badge ${svc.core_online ? 'online' : ''}`;
  document.getElementById('core-primary').textContent = `WS :${net.core_port} / UDP :${net.udp_port}`;
  document.getElementById('core-meta').textContent = `${svc.core_actions || 0} aksiyon • ${svc.core_contacts || 0} kişi`;

  const brainBadge = document.getElementById('badge-brain');
  brainBadge.textContent = svc.brain_online ? 'AKTİF' : 'KAPALI';
  brainBadge.className = `conn-badge ${svc.brain_online ? 'online' : ''}`;
  document.getElementById('brain-primary').textContent = `HTTP :${net.brain_port}`;
  document.getElementById('brain-meta').textContent =
    `STT: ${snap.voice?.stt_device || '--'} • ${svc.memory_count || 0} hafıza`;

  const phoneBadge = document.getElementById('badge-phone');
  phoneBadge.textContent = svc.phone_connected ? 'BAĞLI' : 'BAĞLI DEĞİL';
  phoneBadge.className = `conn-badge ${svc.phone_connected ? 'online' : ''}`;
  document.getElementById('phone-primary').textContent = svc.phone_connected
    ? `IP: ${svc.phone_ip || 'LAN'}`
    : `PC IP: ${net.lan_ip || '--'}`;
  document.getElementById('phone-meta').textContent = svc.phone_connected
    ? 'KhaOS Pulse (Android) aktif'
    : 'Telefon bağlandığında görünür';

  const llmBadge = document.getElementById('badge-llm');
  const llmTitle = document.getElementById('llm-card-title');
  const llmPrimary = document.getElementById('llm-primary');
  const llmMeta = document.getElementById('llm-meta');
  if (provider === 'groq') {
    llmTitle.textContent = 'Groq LPU (Katmanlı)';
    llmBadge.textContent = svc.brain_online ? 'KATMANLI AKTİF' : 'HAZIR';
    llmBadge.className = `conn-badge ${svc.brain_online ? 'online' : 'warn'}`;
    llmPrimary.textContent = modelName;
    llmMeta.textContent = 'Groq (Hızlı) + Gemini (Yedek/Görme)';
  } else if (provider === 'gemini') {
    llmTitle.textContent = 'Google Gemini Cloud';
    llmBadge.textContent = svc.brain_online ? 'BULUT AKTİF' : 'HAZIR';
    llmBadge.className = `conn-badge ${svc.brain_online ? 'online' : 'warn'}`;
    llmPrimary.textContent = modelName;
    llmMeta.textContent = 'GPU VRAM kullanmıyor (API)';
  } else {
    llmTitle.textContent = 'Ollama Yerel LLM';
    llmBadge.textContent = svc.ollama_online ? (svc.ollama_vram_loaded ? 'VRAM YÜKLÜ' : 'HAZIR') : 'KAPALI';
    llmBadge.className = `conn-badge ${svc.ollama_online ? (svc.ollama_vram_loaded ? 'online' : 'warn') : ''}`;
    llmPrimary.textContent = modelName;
    llmMeta.textContent = svc.ollama_vram_loaded
      ? 'GPU belleğinde aktif'
      : 'İstek gelince veya Oyun Modunda boş';
  }

  // Nav badges
  const memCount = svc.memory_count || 0;
  const memBadge = document.getElementById('nav-memory-badge');
  memBadge.textContent = String(memCount);
  memBadge.classList.toggle('hidden', memCount === 0);

  const errCount = snap.log_error_count || 0;
  const errBadge = document.getElementById('nav-error-badge');
  errBadge.textContent = String(errCount);
  errBadge.classList.toggle('hidden', errCount === 0);

  if (svc.core_online && !appState.lastVolumeSynced) {
    appState.lastVolumeSynced = true;
    syncCurrentVolume();
  }
}

async function pollSnapshot() {
  try {
    const snap = await apiGet('/api/snapshot');
    renderSnapshot(snap);
  } catch (_) {}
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

async function syncCurrentVolume() {
  try {
    const { status, data } = await apiPost('/api/action/core', { action: 'volume.get', params: {} });
    const level = data?.result?.level;
    if (status === 200 && typeof level === 'number') {
      document.getElementById('deck-volume-slider').value = String(level);
      document.getElementById('deck-volume-val').textContent = `${level}%`;
      appState.volumeMuted = Boolean(data?.result?.muted);
    }
  } catch (_) {}
}

function previewVolume(val) {
  document.getElementById('deck-volume-val').textContent = `${val}%`;
}

async function applyVolumeSlider(val) {
  const level = Math.max(0, Math.min(100, parseInt(val, 10) || 0));
  await runCoreAction('volume.set', { level }, `Ses seviyesi %${level} ayarlandı`);
}

async function toggleMuteAudio() {
  await runCoreAction('volume.mute', {}, 'Ses susturma değiştirildi');
}

async function runCoreAction(action, params = {}, toastMsg = '') {
  const { status, data } = await apiPost('/api/action/core', { action, params });
  if (status >= 400 || data?.ok === false) {
    showToast(data?.error?.message || data?.error || 'Core sunucu şu an kapalı');
    return;
  }
  if (toastMsg) {
    showToast(toastMsg);
  } else {
    const labels = {
      'media.play_pause': 'Oynat / Duraklat gönderildi',
      'media.next': 'Sonraki parçaya geçildi',
      'media.previous': 'Önceki parçaya dönüldü',
      'media.stop': 'Medya durduruldu',
      'system.screenshot': 'Ekran görüntüsü alındı',
      'apps.open': `${params.name || 'Uygulama'} açılıyor`,
    };
    showToast(labels[action] || 'İşlem tamamlandı');
  }
}

async function triggerVisionAnalyze() {
  showToast('Ekran yakalanıp analiz ediliyor...');
  await submitTextCommand('Şu an ekranımda ne olduğunu analiz et ve kısaca anlat');
}

function handleVisionSubmit(event) {
  event.preventDefault();
  const input = document.getElementById('vision-question-input');
  const q = input.value.trim() || 'Şu an ekranımda ne görüyorsun, kısaca açıkla';
  input.value = '';
  submitTextCommand(`Ekrana bak: ${q}`);
  return false;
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
  const hLastUser = document.getElementById('home-last-user');
  const hLastReply = document.getElementById('home-last-reply');
  if (hLastUser) hLastUser.textContent = clean;
  if (hLastReply) hLastReply.textContent = 'Düşünüyorum...';
  showToast(`Gönderildi: ${clean}`);
  const { status, data } = await apiPost('/api/action/ask', { text: clean });
  if (status >= 400 || data.ok === false) {
    const errTxt = data.error || 'Brain kapalı veya erişilemiyor.';
    if (hLastReply) hLastReply.textContent = errTxt;
    showToast(errTxt);
  } else if (data.reply && hLastReply) {
    hLastReply.textContent = data.reply;
  }
  await pollVoiceFast();
  if (appState.activeTab === 'memory') refreshMemory();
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

/* ============================================================================
   Memory & Notes Tab
   ============================================================================ */

let _memSearchTimer = null;
function debouncedRefreshMemory() {
  clearTimeout(_memSearchTimer);
  _memSearchTimer = setTimeout(refreshMemory, 220);
}

function setMemoryKindFilter(kind) {
  appState.memoryKindFilter = kind;
  document.querySelectorAll('#memory-kind-tabs .seg-tab').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.kind === kind);
  });
  refreshMemory();
}

async function refreshMemory() {
  const q = document.getElementById('memory-search-input').value.trim();
  const kind = appState.memoryKindFilter;
  const data = await apiGet(`/api/memory?q=${encodeURIComponent(q)}&kind=${encodeURIComponent(kind)}&limit=60`);
  const list = document.getElementById('memory-list');
  list.innerHTML = '';

  const items = data.items || [];
  if (items.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'mem-card';
    empty.textContent = q ? 'Aramayla eşleşen hafıza kaydı bulunamadı.' : 'Henüz kayıtlı not, görev veya konuşma yok.';
    list.appendChild(empty);
    return;
  }

  for (const item of items) {
    const card = document.createElement('div');
    card.className = 'mem-card';

    const body = document.createElement('div');
    body.className = 'mem-card-body';

    const meta = document.createElement('div');
    meta.className = 'mem-meta';

    const badge = document.createElement('span');
    badge.className = `mem-badge ${item.kind || 'note'}`;
    badge.textContent = KIND_LABELS[item.kind] || item.kind;
    meta.appendChild(badge);

    if (item.title) {
      const title = document.createElement('span');
      title.className = 'mem-title';
      title.textContent = item.title;
      meta.appendChild(title);
    }

    const dt = document.createElement('span');
    dt.className = 'mem-date';
    dt.textContent = (item.created_at || '').replace('T', ' ');
    meta.appendChild(dt);

    const content = document.createElement('div');
    content.className = 'mem-content';
    content.textContent = item.content || '';

    body.append(meta, content);

    const delBtn = document.createElement('button');
    delBtn.className = 'btn-del-mem';
    delBtn.textContent = 'Sil';
    delBtn.onclick = () => deleteMemoryItem(item.id);

    card.append(body, delBtn);
    list.appendChild(card);
  }
}

async function handleAddMemory(event) {
  event.preventDefault();
  const kind = document.getElementById('mem-add-kind').value;
  const titleEl = document.getElementById('mem-add-title');
  const contentEl = document.getElementById('mem-add-content');
  const content = contentEl.value.trim();
  if (!content) return false;
  const { status, data } = await apiPost('/api/memory/save', {
    kind,
    title: titleEl.value.trim(),
    content,
  });
  if (status === 200 && data.ok) {
    titleEl.value = '';
    contentEl.value = '';
    showToast('Hafızaya kaydedildi');
    refreshMemory();
    pollSnapshot();
  } else {
    showToast(data.error || 'Hafıza kaydedilemedi');
  }
  return false;
}

async function deleteMemoryItem(id) {
  const { status } = await apiPost('/api/memory/delete', { id });
  if (status === 200) {
    showToast('Kayıt silindi');
    refreshMemory();
    pollSnapshot();
  }
}

/* ============================================================================
   AI, Voice & Integrations Settings Tab
   ============================================================================ */

function selectProvider(prov) {
  appState.selectedProvider = prov;
  document.querySelectorAll('#provider-toggle .seg-tab').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.provider === prov);
  });
}

async function refreshBrainSettings() {
  const s = await apiGet('/api/brain_settings');
  const activeProv = ['groq', 'gemini', 'ollama'].includes(s.provider) ? s.provider : 'gemini';
  selectProvider(activeProv);

  document.getElementById('set-groq-model').value = s.groq_model || 'qwen/qwen3.8-27b';
  document.getElementById('set-gemini-model').value = s.gemini_model || 'gemini-3.5-flash-lite';
  document.getElementById('set-gemini-hybrid').checked = Boolean(s.gemini_hybrid_routing ?? true);
  document.getElementById('set-ollama-model').value = s.ollama_model || 'qwen2.5:7b';
  document.getElementById('set-ollama-url').value = s.ollama_url || 'http://127.0.0.1:11434';
  document.getElementById('set-wake-ack').value = s.wake_ack_phrase || 'Efendim?';
  document.getElementById('set-tts-engine').value = s.tts_engine || 'edge';
  document.getElementById('set-tts-voice').value = s.tts_voice || 'tr-TR-EmelNeural';
  const pitchEl = document.getElementById('set-tts-pitch');
  if (pitchEl) pitchEl.value = String(parseInt(String(s.tts_pitch || '0'), 10) || 0);
  const rateEl = document.getElementById('set-tts-rate');
  if (rateEl) rateEl.value = String(parseInt(String(s.tts_rate || '0'), 10) || 0);
  updateToneReadout();
  document.getElementById('set-language').value = s.language || 'tr';
  document.getElementById('set-stt-model').value = s.stt_model || 'large-v3-turbo';
  document.getElementById('set-silence-ms').value = String(s.silence_ms || 850);
  const wCityEl = document.getElementById('set-weather-city');
  if (wCityEl) wCityEl.value = s.weather_city || 'İstanbul';
  document.getElementById('set-memory-enabled').checked = Boolean(s.memory_enabled);

  const keyBadge = document.getElementById('settings-key-badge');
  const gText = s.gemini_key_configured ? 'Gemini ✓' : 'Gemini ✗';
  const qText = s.groq_key_configured ? 'Groq ✓' : 'Groq ✗';
  keyBadge.textContent = `${qText} • ${gText}`;
  keyBadge.className = `status-pill ${(s.gemini_key_configured || s.groq_key_configured) ? 'ok' : 'warn'}`;

  const credsBadge = document.getElementById('google-creds-badge');
  credsBadge.textContent = s.google_credentials_present ? 'Credentials: Hazır' : 'Credentials: Yok';
  credsBadge.className = `status-pill ${s.google_credentials_present ? 'ok' : 'warn'}`;

  const tokenBadge = document.getElementById('google-token-badge');
  tokenBadge.textContent = s.google_token_present ? 'Oturum: Bağlı' : 'Oturum: Bağlı Değil';
  tokenBadge.className = `status-pill ${s.google_token_present ? 'ok' : ''}`;
}

async function saveBrainSettings(restartAfter) {
  const newKey = document.getElementById('set-gemini-key').value.trim();
  const newGroqKey = document.getElementById('set-groq-key').value.trim();
  const payload = {
    provider: appState.selectedProvider,
    groq_model: document.getElementById('set-groq-model').value,
    gemini_model: document.getElementById('set-gemini-model').value,
    gemini_hybrid_routing: document.getElementById('set-gemini-hybrid').checked,
    ollama_model: document.getElementById('set-ollama-model').value.trim() || 'qwen2.5:7b',
    ollama_url: document.getElementById('set-ollama-url').value.trim() || 'http://127.0.0.1:11434',
    wake_ack_phrase: document.getElementById('set-wake-ack').value.trim() || 'Efendim?',
    tts_engine: document.getElementById('set-tts-engine').value,
    tts_voice: document.getElementById('set-tts-voice').value,
    tts_pitch: formatSignedHz(document.getElementById('set-tts-pitch')?.value || 0),
    tts_rate: formatSignedPct(document.getElementById('set-tts-rate')?.value || 0),
    language: document.getElementById('set-language').value,
    stt_model: document.getElementById('set-stt-model').value,
    silence_ms: parseInt(document.getElementById('set-silence-ms').value, 10) || 850,
    weather_city: (document.getElementById('set-weather-city')?.value || '').trim() || 'İstanbul',
    memory_enabled: document.getElementById('set-memory-enabled').checked,
    restart: Boolean(restartAfter),
  };
  if (newKey) {
    payload.gemini_api_key = newKey;
  }
  if (newGroqKey) {
    payload.groq_api_key = newGroqKey;
  }

  const { status, data } = await apiPost('/api/brain_settings', payload);
  if (status === 200 && data.ok) {
    document.getElementById('set-gemini-key').value = '';
    document.getElementById('set-groq-key').value = '';
    showToast(
      restartAfter
        ? 'Ayarlar kaydedildi, servisler yeniden başlatılıyor...'
        : 'Ayarlar brain.json dosyasına kaydedildi'
    );
    refreshBrainSettings();
    refreshWeather(true);
    setTimeout(pollSnapshot, 900);
  } else {
    showToast(data.error || 'Ayarlar kaydedilemedi');
  }
}

async function connectGoogleWorkspace() {
  const { status, data } = await apiPost('/api/action/connect_google');
  showToast(data.message || data.error || 'Google bağlantı işlemi başlatıldı');
  if (status === 200) {
    setTimeout(refreshBrainSettings, 4000);
  }
}

function formatSignedHz(val) {
  const n = Math.max(-25, Math.min(25, parseInt(String(val), 10) || 0));
  return `${n >= 0 ? '+' : ''}${n}Hz`;
}

function formatSignedPct(val) {
  const n = Math.max(-25, Math.min(25, parseInt(String(val), 10) || 0));
  return `${n >= 0 ? '+' : ''}${n}%`;
}

function updateToneReadout() {
  const pEl = document.getElementById('set-tts-pitch');
  const rEl = document.getElementById('set-tts-rate');
  const pOut = document.getElementById('tts-pitch-val');
  const rOut = document.getElementById('tts-rate-val');
  if (pEl && pOut) {
    const p = parseInt(pEl.value, 10) || 0;
    const tag = p <= -10 ? 'Çok Kalın / Ultron' : p <= -4 ? 'Tok' : p >= 6 ? 'İnce' : 'Doğal';
    pOut.textContent = `${p > 0 ? '+' : ''}${p} Hz (${tag})`;
  }
  if (rEl && rOut) {
    const r = parseInt(rEl.value, 10) || 0;
    const tag = r <= -5 ? 'Ağır / Dramatik' : r >= 8 ? 'Hızlı' : 'Normal';
    rOut.textContent = `${r > 0 ? '+' : ''}${r}% (${tag})`;
  }
}

function applyTonePreset(pitchHz, ratePct) {
  const pEl = document.getElementById('set-tts-pitch');
  const rEl = document.getElementById('set-tts-rate');
  if (pEl) pEl.value = String(pitchHz);
  if (rEl) rEl.value = String(ratePct);
  updateToneReadout();
}

async function previewSelectedVoice() {
  const voice = document.getElementById('set-tts-voice').value;
  if (!voice) return;
  const pitch = formatSignedHz(document.getElementById('set-tts-pitch')?.value || 0);
  const rate = formatSignedPct(document.getElementById('set-tts-rate')?.value || 0);
  showToast('Ses örneği oynatılıyor...');
  const { status, data } = await apiPost('/api/action/preview_voice', { voice, pitch, rate });
  if (status >= 400 || data?.ok === false) {
    showToast(data?.error || 'Ses önizlenemedi');
  }
}

/* ============================================================================
   Logs & Devices Tabs
   ============================================================================ */

async function refreshLogs() {
  const source = document.getElementById('log-source-filter').value;
  const level = document.getElementById('log-level-filter').value;
  const data = await apiGet(`/api/logs?source=${encodeURIComponent(source)}&level=${encodeURIComponent(level)}`);

  document.getElementById('error-summary-count').textContent = String(data.error_count || 0);
  const errList = document.getElementById('errors-list');
  errList.innerHTML = '';
  const errors = (data.errors || []).slice(-25).reverse();
  if (errors.length === 0) {
    errList.innerHTML = '<div style="color:#98a2b3">Kayıtlı hata yok.</div>';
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
      const strong = document.createElement('strong');
      strong.textContent = c.client;
      const meta = document.createElement('span');
      meta.textContent = `${c.ip || '127.0.0.1'} • v${c.version || '?'}`;
      row.append(strong, meta);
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
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'alias-pill';
    btn.textContent = name;
    btn.title = `${name} uygulamasını başlat`;
    btn.onclick = () => runCoreAction('apps.open', { name });
    aliasesWrap.appendChild(btn);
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
    ctx.strokeStyle = `rgba(255, 255, 255, ${i % 5 === 0 ? 0.04 : 0.018})`;
    const rx = 180 + i * 26;
    const ry = 120 + i * 19;
    ctx.ellipse(cx + Math.sin(i * 0.4) * 14, cy + Math.cos(i * 0.3) * 10, rx, ry, -0.25, 0, Math.PI * 2);
    ctx.stroke();
  }
}

/* ============================================================================
   Live Clock, Real-Time Weather Widget & 60 FPS JARVIS Home Orb
   ============================================================================ */

const _TR_MONTHS = [
  'Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran',
  'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık',
];
const _TR_DAYS = [
  'Pazar', 'Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi',
];

function updateHomeClock() {
  const now = new Date();
  const h = now.getHours();
  const greeting =
    h >= 5 && h < 12 ? 'Günaydın' :
    h >= 12 && h < 18 ? 'İyi günler' :
    h >= 18 && h < 23 ? 'İyi akşamlar' :
    'İyi geceler';

  const gEl = document.getElementById('home-greeting');
  const cEl = document.getElementById('home-clock');
  const dEl = document.getElementById('home-date');
  if (gEl) gEl.textContent = greeting;
  if (cEl) {
    const hh = String(h).padStart(2, '0');
    const mm = String(now.getMinutes()).padStart(2, '0');
    cEl.textContent = `${hh}:${mm}`;
  }
  if (dEl) {
    dEl.textContent = `${now.getDate()} ${_TR_MONTHS[now.getMonth()]} ${_TR_DAYS[now.getDay()]}`;
  }
}

function weatherIconSvg(iconKey) {
  switch (iconKey) {
    case 'sun':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>';
    case 'moon':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#c4b5fd" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>';
    case 'partly':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#7dd3fc" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2v2M4.93 4.93l1.41 1.41M20 12h2M19.07 4.93l-1.41 1.41M15.95 11.65a4 4 0 0 0-5.9-3.65"/><path d="M13 22H7a5 5 0 1 1 4.9-6H13a3 3 0 0 1 0 6Z"/></svg>';
    case 'rain':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="M8 19v2M12 19v2M16 19v2"/></svg>';
    case 'snow':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#e0f2fe" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14.9A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 2.5 8.2"/><path d="M8 19h.01M12 19h.01M16 19h.01M10 21h.01M14 21h.01"/></svg>';
    case 'storm':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path stroke="#94a3b8" d="M6 16.3A7 7 0 1 1 15.7 8h1.8a4.5 4.5 0 0 1 .5 8.9"/><path d="M13 12l-3 5h4l-2 5"/></svg>';
    case 'fog':
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 14h16M4 18h12M6 10a6 6 0 0 1 11.7-1.7"/></svg>';
    default:
      return '<svg viewBox="0 0 24 24" fill="none" stroke="#cbd5e1" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19H9a7 7 0 1 1 6.7-9h1.8a4.5 4.5 0 1 1 0 9Z"/></svg>';
  }
}

function renderWeather(data) {
  appState.weather = data;
  const cityEl = document.getElementById('weather-city-label');
  const tempEl = document.getElementById('weather-temp');
  const condEl = document.getElementById('weather-cond');
  const iconBox = document.getElementById('weather-icon-box');
  const feelsEl = document.getElementById('weather-feels');
  const humEl = document.getElementById('weather-humidity');
  const windEl = document.getElementById('weather-wind');
  const precipEl = document.getElementById('weather-precip');
  const fRow = document.getElementById('weather-forecast-row');

  if (!data || !data.ok) {
    if (cityEl && data?.city) cityEl.textContent = data.city;
    if (condEl) condEl.textContent = data?.error || 'Bağlantı bekleniyor...';
    if (iconBox) iconBox.innerHTML = weatherIconSvg('cloud');
    return;
  }

  const cur = data.current || {};
  const daily = Array.isArray(data.daily) ? data.daily : [];
  if (cityEl) cityEl.textContent = data.city || 'İstanbul';
  if (tempEl) tempEl.textContent = `${Math.round(cur.temp_c ?? 0)}°`;
  if (condEl) condEl.textContent = cur.condition || '';
  if (iconBox) iconBox.innerHTML = weatherIconSvg(cur.icon || 'cloud');

  if (feelsEl) feelsEl.textContent = `Hissedilen ${Math.round(cur.feels_like_c ?? cur.temp_c ?? 0)}°`;
  if (humEl) humEl.textContent = `Nem %${cur.humidity ?? 0}`;
  if (windEl) windEl.textContent = `Rüzgar ${cur.wind_kmh ?? 0} km/s`;
  const todayRain = daily[0]?.precip_prob ?? 0;
  if (precipEl) precipEl.textContent = `Yağış %${todayRain}`;

  if (fRow && daily.length > 0) {
    fRow.innerHTML = '';
    for (const day of daily.slice(0, 3)) {
      const cell = document.createElement('div');
      cell.className = 'forecast-item';

      const dLbl = document.createElement('span');
      dLbl.className = 'f-day';
      dLbl.textContent = day.day_label || '';

      const ico = document.createElement('span');
      ico.className = 'f-ico';
      ico.innerHTML = weatherIconSvg(day.icon || 'cloud');

      const tVal = document.createElement('span');
      tVal.className = 'f-val';
      const mn = day.temp_min_c != null ? Math.round(day.temp_min_c) : '--';
      const mx = day.temp_max_c != null ? Math.round(day.temp_max_c) : '--';
      tVal.textContent = `${mn}° / ${mx}°`;

      const rVal = document.createElement('span');
      rVal.className = 'f-rain';
      rVal.textContent = `%${day.precip_prob ?? 0} yağış`;

      cell.append(dLbl, ico, tVal, rVal);
      fRow.appendChild(cell);
    }
  }
}

async function refreshWeather(forceRefresh = false) {
  try {
    const url = forceRefresh ? '/api/weather?refresh=1' : '/api/weather';
    const data = await apiGet(url);
    renderWeather(data);
  } catch (_) {}
}

function toggleCityEditor() {
  const form = document.getElementById('weather-city-form');
  const inp = document.getElementById('weather-city-input');
  if (!form) return;
  const opening = form.classList.contains('hidden');
  form.classList.toggle('hidden');
  if (opening && inp) {
    inp.value = appState.weather?.city || document.getElementById('weather-city-label')?.textContent || '';
    inp.focus();
    inp.select();
  }
}

async function submitWeatherCity(event) {
  event.preventDefault();
  const inp = document.getElementById('weather-city-input');
  const city = (inp?.value || '').trim();
  if (!city) return false;
  await _applyWeatherCity(city);
  document.getElementById('weather-city-form')?.classList.add('hidden');
  return false;
}

async function saveWeatherCityFromSettings(event) {
  event.preventDefault();
  const inp = document.getElementById('set-weather-city');
  const city = (inp?.value || '').trim();
  if (!city) return false;
  await _applyWeatherCity(city);
  return false;
}

async function _applyWeatherCity(city) {
  const { status, data } = await apiPost('/api/weather/city', { city });
  if (status === 200 && data.ok) {
    if (data.weather) renderWeather(data.weather);
    const setCity = document.getElementById('set-weather-city');
    if (setCity) setCity.value = data.city;
    showToast(`Hava durumu şehri güncellendi: ${data.city}`);
  } else {
    showToast(data?.error || 'Şehir güncellenemedi');
  }
}

function drawHomeOrb(nowMs) {
  const canvas = document.getElementById('home-orb-canvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const cssSize = canvas.clientWidth || 310;
  const targetPx = Math.round(cssSize * dpr);
  if (canvas.width !== targetPx || canvas.height !== targetPx) {
    canvas.width = targetPx;
    canvas.height = targetPx;
  }

  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, cssSize, cssSize);

  const cx = cssSize / 2;
  const cy = cssSize / 2;
  const t = nowMs * 0.001;
  const svcState = appState.snapshot?.service_state || 'starting';
  const v = appState.voice || {};
  const phase = svcState === 'stopped' ? 'stopped' : (v.phase || 'idle');
  const meta = PHASE_LABELS[phase] || PHASE_LABELS.idle;

  const targetLevel =
    phase === 'wake' ? Math.max(0.62, v.audio_level || 0) :
    phase === 'speaking' ? (0.48 + 0.34 * Math.abs(Math.sin(t * 7.2))) :
    phase === 'thinking' ? 0.38 :
    phase === 'listening' ? Math.max(0.32, v.audio_level || 0) :
    (v.audio_level || 0.04);
  appState.smoothLevel += (targetLevel - appState.smoothLevel) * 0.18;

  const coreR = cssSize * 0.24;
  const glowR = coreR + 58 + appState.smoothLevel * 18;
  const halo = ctx.createRadialGradient(cx, cy, coreR * 0.3, cx, cy, glowR);
  halo.addColorStop(0, `${meta.color}48`);
  halo.addColorStop(0.55, `${meta.color}16`);
  halo.addColorStop(1, 'transparent');
  ctx.fillStyle = halo;
  ctx.beginPath();
  ctx.arc(cx, cy, glowR, 0, Math.PI * 2);
  ctx.fill();

  // Outer fine tick dial (JARVIS HUD aesthetic)
  const dialR = coreR + 40;
  for (let i = 0; i < 60; i++) {
    const a = (i / 60) * Math.PI * 2 + t * 0.06;
    const major = i % 5 === 0;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * (dialR - (major ? 6 : 3)), cy + Math.sin(a) * (dialR - (major ? 6 : 3)));
    ctx.lineTo(cx + Math.cos(a) * dialR, cy + Math.sin(a) * dialR);
    ctx.strokeStyle = major ? 'rgba(186, 230, 253, 0.36)' : 'rgba(255, 255, 255, 0.12)';
    ctx.lineWidth = major ? 1.5 : 1;
    ctx.stroke();
  }

  // Audio-reactive radial spectrum rays
  const bars = 64;
  for (let i = 0; i < bars; i++) {
    const ang = (i / bars) * Math.PI * 2 + (phase === 'thinking' ? t * 2.1 : t * 0.22);
    const wv = 0.5 + 0.5 * Math.sin(i * 0.65 - t * 6.0);
    const len = 3 + appState.smoothLevel * 22 * wv + Math.sin(t * 2.2 + i * 0.3) * 2;
    const r1 = coreR + 10;
    const r2 = r1 + len;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(ang) * r1, cy + Math.sin(ang) * r1);
    ctx.lineTo(cx + Math.cos(ang) * r2, cy + Math.sin(ang) * r2);
    ctx.strokeStyle = i % 3 === 0 ? '#6366F1' : meta.color;
    ctx.lineWidth = 2;
    ctx.stroke();
  }

  // Concentric segmented Arc-Reactor rings
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(cx, cy, coreR - 2, t * 0.9, t * 0.9 + Math.PI * 1.15);
  ctx.strokeStyle = meta.color;
  ctx.lineWidth = 2.6;
  ctx.stroke();

  ctx.beginPath();
  ctx.arc(cx, cy, coreR - 10, -t * 1.35, -t * 1.35 + Math.PI * 0.95);
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.34)';
  ctx.lineWidth = 1.4;
  ctx.stroke();

  if (phase === 'wake' || phase === 'listening' || phase === 'speaking') {
    for (let w = 0; w < 2; w++) {
      const p = (t * 0.85 + w * 0.5) % 1;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR + p * 46, 0, Math.PI * 2);
      ctx.strokeStyle = `${meta.color}${Math.round((1 - p) * 145).toString(16).padStart(2, '0')}`;
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }
  }

  // Center obsidian glass core
  ctx.beginPath();
  ctx.arc(cx, cy, coreR - 16, 0, Math.PI * 2);
  ctx.fillStyle = 'rgba(7, 9, 15, 0.94)';
  ctx.fill();
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.1)';
  ctx.lineWidth = 1.2;
  ctx.stroke();

  ctx.fillStyle = '#F8FAFC';
  ctx.textAlign = 'center';
  ctx.font = '700 17px Segoe UI';
  ctx.fillText(meta.core, cx, cy + 3);
  ctx.fillStyle = meta.color;
  ctx.font = '600 9.5px Segoe UI';
  ctx.fillText(svcState === 'stopped' ? 'OYUN MODU' : 'SESLİ ASİSTAN', cx, cy + 21);
  ctx.restore();
}

function drawHudFrame(nowMs) {
  if (appState.view === 'home') {
    drawHomeOrb(nowMs);
  }
  const canvas = document.getElementById('hud-canvas');
  if (canvas && appState.view === 'control' && appState.activeTab === 'system') {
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
    const cy = H / 2 + 2;

    // 1) Left CPU Sweep Gauge
    const cpuR = 96;
    const startA = Math.PI * 0.72;
    const endA = Math.PI * 1.48;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(leftX, cy, cpuR, startA, endA);
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 9;
    ctx.stroke();

    for (let i = 0; i <= 24; i++) {
      const frac = i / 24;
      const a = startA + frac * (endA - startA);
      ctx.beginPath();
      ctx.moveTo(leftX + Math.cos(a) * (cpuR - 16), cy + Math.sin(a) * (cpuR - 16));
      ctx.lineTo(leftX + Math.cos(a) * (cpuR - 9), cy + Math.sin(a) * (cpuR - 9));
      ctx.strokeStyle = i % 4 === 0 ? 'rgba(255,255,255,0.45)' : 'rgba(255,255,255,0.16)';
      ctx.lineWidth = i % 4 === 0 ? 1.8 : 1;
      ctx.stroke();
    }

    const cpuFrac = Math.max(0.03, Math.min(1, appState.cpuDisplay / 100));
    const grad = ctx.createLinearGradient(leftX - cpuR, cy + cpuR, leftX, cy - cpuR);
    grad.addColorStop(0, '#06B6D4');
    grad.addColorStop(0.5, '#6366F1');
    grad.addColorStop(1, '#EC4899');
    ctx.beginPath();
    ctx.arc(leftX, cy, cpuR, startA, startA + cpuFrac * (endA - startA));
    ctx.strokeStyle = grad;
    ctx.lineWidth = 10;
    ctx.stroke();

    ctx.fillStyle = '#98A2B3';
    ctx.font = '600 10px Segoe UI';
    ctx.textAlign = 'center';
    ctx.fillText('İŞLEMCİ HIZI', leftX - 16, cy - 36);
    ctx.fillStyle = '#F4F6FB';
    ctx.font = '700 25px Segoe UI';
    ctx.fillText(`${hw.cpu_freq_mhz || 0}`, leftX - 16, cy - 6);
    ctx.fillStyle = '#667085';
    ctx.font = '600 11px Segoe UI';
    ctx.fillText(`MHz  •  ${Math.round(appState.cpuDisplay)}%`, leftX - 16, cy + 14);

    // 2) Right Storage & RAM Amber Curved Arc
    const rightR = 96;
    const rStart = -Math.PI * 0.45;
    const rEnd = Math.PI * 0.45;
    ctx.beginPath();
    ctx.arc(rightX, cy, rightR, rStart, rEnd);
    ctx.strokeStyle = 'rgba(255,255,255,0.08)';
    ctx.lineWidth = 8;
    ctx.stroke();

    const ramFrac = Math.max(0.03, Math.min(1, appState.ramDisplay / 100));
    const amberGrad = ctx.createLinearGradient(rightX, cy - rightR, rightX, cy + rightR);
    amberGrad.addColorStop(0, '#FBBF24');
    amberGrad.addColorStop(0.5, '#F59E0B');
    amberGrad.addColorStop(1, '#D97706');
    ctx.beginPath();
    ctx.arc(rightX, cy, rightR, rStart, rStart + ramFrac * (rEnd - rStart));
    ctx.strokeStyle = amberGrad;
    ctx.lineWidth = 8;
    ctx.stroke();

    ctx.fillStyle = '#98A2B3';
    ctx.font = '600 10px Segoe UI';
    ctx.fillText(`DEPOLAMA ${hw.disk_total_gb || 0} GB`, rightX + 8, cy - 40);
    ctx.fillStyle = '#F4F6FB';
    ctx.font = '700 20px Segoe UI';
    ctx.fillText(`${Math.round(appState.diskDisplay)}%`, rightX + 8, cy - 18);

    ctx.fillStyle = '#98A2B3';
    ctx.font = '600 10px Segoe UI';
    ctx.fillText(`HAFIZA (${hw.ram_total_gb || 0} GB)`, rightX + 8, cy + 18);
    ctx.fillStyle = '#FDE68A';
    ctx.font = '700 20px Segoe UI';
    ctx.fillText(`${Math.round(appState.ramDisplay)}%`, rightX + 8, cy + 40);

    // 3) Center Interactive AI Voice Core Orb
    const orbBaseR = 64;
    const pulseBoost = phase === 'wake' ? 8 : phase === 'listening' ? 6 : phase === 'speaking' ? 5 : 2.5;
    const orbR = orbBaseR + Math.sin(t * 3.1) * pulseBoost + appState.smoothLevel * 10;

    const glow = ctx.createRadialGradient(centerX, cy, 10, centerX, cy, orbR + 42);
    glow.addColorStop(0, `${meta.color}44`);
    glow.addColorStop(0.6, `${meta.color}16`);
    glow.addColorStop(1, 'transparent');
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(centerX, cy, orbR + 42, 0, Math.PI * 2);
    ctx.fill();

    if (phase === 'wake' || phase === 'listening' || phase === 'speaking') {
      for (let w = 0; w < 2; w++) {
        const waveProg = ((t * 0.9 + w * 0.5) % 1);
        ctx.beginPath();
        ctx.arc(centerX, cy, orbBaseR + waveProg * 40, 0, Math.PI * 2);
        ctx.strokeStyle = `${meta.color}${Math.round((1 - waveProg) * 140).toString(16).padStart(2, '0')}`;
        ctx.lineWidth = 2;
        ctx.stroke();
      }
    }

    const barCount = 52;
    for (let i = 0; i < barCount; i++) {
      const ang = (i / barCount) * Math.PI * 2 + (phase === 'thinking' ? t * 2.4 : t * 0.25);
      const wave = 0.5 + 0.5 * Math.sin(i * 0.75 - t * 6.5);
      const barLen = 4 + appState.smoothLevel * 24 * wave + (phase === 'wake' ? 8 * wave : 0);
      const r1 = orbBaseR + 8;
      const r2 = r1 + barLen;
      ctx.beginPath();
      ctx.moveTo(centerX + Math.cos(ang) * r1, cy + Math.sin(ang) * r1);
      ctx.lineTo(centerX + Math.cos(ang) * r2, cy + Math.sin(ang) * r2);
      ctx.strokeStyle = i % 2 === 0 ? meta.color : '#6366F1';
      ctx.lineWidth = 2;
      ctx.stroke();
    }

    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 6, t * 1.1, t * 1.1 + Math.PI * 1.25);
    ctx.strokeStyle = meta.color;
    ctx.lineWidth = 2.4;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 13, -t * 1.4, -t * 1.4 + Math.PI * 0.9);
    ctx.strokeStyle = 'rgba(255,255,255,0.28)';
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(centerX, cy, orbBaseR - 17, 0, Math.PI * 2);
    ctx.fillStyle = 'rgba(6, 7, 11, 0.94)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(255,255,255,0.09)';
    ctx.lineWidth = 1;
    ctx.stroke();

    ctx.fillStyle = '#F4F6FB';
    ctx.font = '700 15px Segoe UI';
    ctx.textAlign = 'center';
    ctx.fillText(meta.core, centerX, cy + 2);
    ctx.fillStyle = meta.color;
    ctx.font = '600 9.5px Segoe UI';
    ctx.fillText(v.stt_device ? `STT: ${String(v.stt_device).toUpperCase()}` : 'VOICE CORE', centerX, cy + 20);
  }

  requestAnimationFrame(drawHudFrame);
}

window.addEventListener('resize', drawBackgroundContours);
drawBackgroundContours();
requestAnimationFrame(drawHudFrame);

pollSnapshot();
updateHomeClock();
refreshWeather(false);
setInterval(updateHomeClock, 1000);
setInterval(() => refreshWeather(false), 600000);
setInterval(pollSnapshot, 1800);
setInterval(pollVoiceFast, 220);
setInterval(() => {
  if (appState.view === 'control' && appState.activeTab === 'logs') refreshLogs();
}, 2500);
