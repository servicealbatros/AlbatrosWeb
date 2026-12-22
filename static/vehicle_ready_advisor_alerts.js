/* Advisor attention is read-only. Verification and delivery keep their explicit confirmations. */
(() => {
  'use strict';
  const host = document.querySelector('[data-ready-advisor-alert]');
  if (!host || window.AlbatrosReadyAlerts) return;
  const seenKey = 'albatros_ready_advisor_seen_v1';
  const soundKey = 'albatros_ready_advisor_sound';
  const changeKey = 'albatros_vehicle_ready_changed';
  const memorySeen = new Set();
  const baseTitle = document.title;
  let running = false, queued = false, stopped = false, controller, audio, toast, toastTimer, toastKeys = [];
  let panelSignature = '', soundEnabled = false;
  let pendingInspectionIds = new Set();
  const originalNavigation = new WeakMap(), originalReadyLabels = new WeakMap();
  try { soundEnabled = localStorage.getItem(soundKey) === 'true'; } catch (_) {}

  const style = document.createElement('style');
  style.textContent = `
    .adv-ready{margin:0 0 16px;font:12px/1.5 "Segoe UI",system-ui,sans-serif;color:#285642}
    .adv-ready-controls{display:flex;justify-content:flex-end;align-items:center;gap:8px;margin:0 0 6px;min-height:23px}
    .adv-ready-sound{display:inline-flex;align-items:center;gap:5px;border:1px solid #e0e7e2;border-radius:6px;padding:4px 8px;background:#fff;color:#718278;font:10px/1.4 "Segoe UI",system-ui,sans-serif;cursor:pointer}
    .adv-ready-sound[aria-pressed=true]{color:#26704f;border-color:#bcd9c6;background:#f2faf4}
    .adv-ready-sound-help{font-size:10px;color:#526b5b;line-height:1.4}
    .adv-ready-sound svg{width:13px;height:13px;fill:none;stroke:currentColor;stroke-width:1.6}
    .adv-ready-error{font-size:10px;color:#987b43}
    .adv-ready-panel{display:flex;align-items:center;justify-content:space-between;gap:15px;border:1px solid #c8dfcf;border-left:3px solid #45876a;border-radius:9px;padding:13px 15px;background:#f2f9f4}
    .adv-ready-panel[hidden]{display:none!important}
    .adv-ready-heading{display:block;font-size:12px;font-weight:650;line-height:1.5;color:#2d654a}
    .adv-ready-detail{color:#738778;font-size:11px;margin:3px 0 7px}
    .adv-ready-cars{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
    .adv-ready-car{display:inline-block;background:#fff;border:1px solid #d5e5d9;border-radius:5px;padding:3px 7px;color:#3a7252;font-size:10px;font-weight:600;text-decoration:none}
    .adv-ready-action{display:inline-block;flex-shrink:0;border:1px solid #347757;border-radius:7px;padding:8px 11px;background:#347757;color:#fff;text-decoration:none;font-size:11px;font-weight:600;white-space:nowrap}
    .adv-ready-action:hover{background:#286246;color:#fff;text-decoration:none}
    .adv-ready-car:hover{border-color:#85b397;text-decoration:underline}
    .adv-ready-sound:focus-visible,.adv-ready-action:focus-visible,.adv-ready-car:focus-visible,.adv-ready-close:focus-visible{outline:3px solid #a0bfa8;outline-offset:3px}
    .ready-stat.is-ready-attention{background:#edf8f0;box-shadow:inset 0 -3px #4d9269}
    @keyframes inspectionReadyPulse{0%,100%{box-shadow:0 0 0 2px #27955b55}50%{box-shadow:0 0 0 6px #27955ba0,0 0 15px #27955b44}}
    .appointment.vehicle-ready.inspection-attention{animation:inspectionReadyPulse 1.8s ease-in-out infinite!important;background:#d9f5e5!important;border-color:#238454!important}
    .ready-inspection-attention{animation:inspectionReadyPulse 1.8s ease-in-out infinite!important}
    .ready-inspection-count{display:inline-flex;align-items:center;justify-content:center;min-width:20px;padding:1px 5px;border-radius:5px;background:#ffe6ad;color:#71490b;font-size:12px;font-weight:800}
    .ready-flag.inspection-pending-flag{color:#78500d}
    @media(prefers-reduced-motion:reduce){.appointment.vehicle-ready.inspection-attention,.ready-inspection-attention{animation:none!important;box-shadow:0 0 0 2px #27955b88}}
    .adv-ready-toast{position:fixed;right:22px;bottom:22px;z-index:90;max-width:min(370px,calc(100vw - 32px));padding:16px 42px 16px 17px;border:1px solid #bad6c4;border-left:4px solid #347757;border-radius:11px;background:#fff;box-shadow:0 10px 40px #17372b26;font:12px/1.6 "Segoe UI",system-ui,sans-serif;color:#2b5741}
    .adv-ready-toast a{display:block;color:#31734e;margin-top:8px;font-size:11px;font-weight:650;text-decoration:underline}
    .adv-ready-close{position:absolute;right:8px;top:7px;padding:3px 8px;border:0;background:transparent;color:#7a8a80;font-size:18px;cursor:pointer}
    .adv-ready-compact .adv-ready-panel{display:block;padding:12px}
    .adv-ready-compact .adv-ready-action{margin-top:11px;font-size:10px}
    .adv-ready-compact .adv-ready-heading{font-size:11px}
    .adv-ready-compact .adv-ready-detail{font-size:10px}
    @media(max-width:700px){.adv-ready-panel{align-items:flex-start;flex-direction:column;gap:10px}.adv-ready-action{font-size:10px}.adv-ready-heading{font-size:11px}.adv-ready-toast{right:16px;bottom:16px}}
  `;
  document.head.append(style);
  host.classList.add('adv-ready');
  if (host.closest('.panel')) host.classList.add('adv-ready-compact');
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const controls = el('div', null, 'adv-ready-controls');
  const error = el('span', null, 'adv-ready-error');
  const sound = el('button', null, 'adv-ready-sound');
  sound.type = 'button';
  const panel = el('section', null, 'adv-ready-panel');
  panel.hidden = true;
  panel.setAttribute('aria-label', 'Mașini verificate de inginer, cu clientul de anunțat');
  controls.append(error, sound);
  const controlsTarget = document.getElementById(host.dataset.readySoundTarget || '');
  const soundHelp = el('span', 'Semnal când inginerul confirmă o mașină, cât pagina este deschisă.', 'adv-ready-sound-help');
  controls.append(soundHelp);
  if (controlsTarget) { controlsTarget.append(controls); host.hidden = true; host.append(panel); }
  else host.append(controls, panel);
  const pending = row => row.notification_status !== 'cancelled' && (row.notification_status !== 'sent' || row.delivery_status === 'failed');
  const actionable = row => row.inspected === true && !row.notification_status && /^[1-9]\d*$/.test(String(row.id));
  const awaitingInspection = row => row.inspected === false && (!row.notification_status || row.notification_status === 'cancelled') && /^[1-9]\d*$/.test(String(row.id));
  const vehicleUrl = row => '/cereri/masini-gata?appointment_id=' + encodeURIComponent(row.id);
  const groupUrl = rows => rows.length === 1 ? vehicleUrl(rows[0]) : '/cereri/masini-gata?filter=ready';
  const eventKey = row => String(row.id) + ':' + String(row.inspection_at || 'verified');

  function applyInspectionAttention() {
    const count = pendingInspectionIds.size;
    document.querySelectorAll('.appointment[data-id]').forEach(card => {
      const needsInspection = card.classList.contains('vehicle-ready') && pendingInspectionIds.has(String(card.dataset.id));
      card.classList.toggle('inspection-attention', needsInspection);
      const flag = card.querySelector('.ready-flag');
      if (flag) {
        if (!originalReadyLabels.has(flag)) originalReadyLabels.set(flag, flag.textContent);
        flag.textContent = needsInspection ? '✓ GATA · DE VERIFICAT' : originalReadyLabels.get(flag);
        flag.classList.toggle('inspection-pending-flag', needsInspection);
      }
    });
    document.querySelectorAll('.nav-ready, #readyVehiclesTile').forEach(link => {
      if (!originalNavigation.has(link)) originalNavigation.set(link, {href: link.getAttribute('href'), title: link.getAttribute('title'), label: link.getAttribute('aria-label')});
      const original = originalNavigation.get(link);
      link.classList.toggle('ready-inspection-attention', count > 0);
      if (count) {
        link.setAttribute('href', '/cereri/masini-gata?filter=inspection');
        link.setAttribute('aria-label', `Mașini gata: ${count} de verificat`);
      } else {
        link.setAttribute('href', original.href || '/cereri/masini-gata');
        if (original.label === null) link.removeAttribute('aria-label'); else link.setAttribute('aria-label', original.label);
      }
      if (link.classList.contains('nav-ready')) {
        if (count) link.title = `${count} mașini gata la mecanic, în așteptarea controlului final.`;
        else if (original.title === null) link.removeAttribute('title'); else link.setAttribute('title', original.title);
        let badge = link.querySelector('[data-inspection-count]');
        if (count) {
          if (!badge) { badge = el('span', null, 'ready-inspection-count'); badge.dataset.inspectionCount = ''; badge.setAttribute('aria-hidden', 'true'); link.append(badge); }
          badge.textContent = String(count);
        } else badge?.remove();
      }
    });
  }

  function soundLabel() {
    sound.textContent = soundEnabled ? 'Alerte sonore: pornite' : 'Alerte sonore: oprite';
    sound.setAttribute('aria-pressed', String(soundEnabled));
    sound.title = 'Un semnal scurt pentru o verificare nouă a inginerului, când această pagină este deschisă.';
  }
  soundLabel();
  async function unlockAudio() {
    try {
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio) return false;
      audio ||= new Audio();
      if (audio.state === 'suspended') await audio.resume();
      return audio.state === 'running';
    } catch (_) { return false; }
  }
  async function chime() {
    if (!soundEnabled || !(await unlockAudio())) return;
    const now = audio.currentTime;
    [880, 1175].forEach((frequency, index) => {
      const tone = audio.createOscillator(), gain = audio.createGain(), start = now + index * .15;
      tone.type = 'sine'; tone.frequency.value = frequency;
      gain.gain.setValueAtTime(.0001, start);
      gain.gain.exponentialRampToValueAtTime(.05, start + .025);
      gain.gain.exponentialRampToValueAtTime(.0001, start + .18);
      tone.connect(gain); gain.connect(audio.destination);
      tone.onended = () => { tone.disconnect(); gain.disconnect(); };
      tone.start(start); tone.stop(start + .19);
    });
  }
  sound.onclick = async () => {
    if (soundEnabled) soundEnabled = false;
    else {
      if (!(await unlockAudio())) { sound.textContent = 'Sunet indisponibil'; return; }
      soundEnabled = true;
    }
    try { localStorage.setItem(soundKey, String(soundEnabled)); } catch (_) {}
    soundLabel();
    if (soundEnabled) void chime();
  };
  document.addEventListener('pointerdown', () => { if (soundEnabled) void unlockAudio(); }, {once: true});

  function claimNew(rows) {
    let saved = [];
    try { const data = JSON.parse(localStorage.getItem(seenKey) || '[]'); if (Array.isArray(data)) saved = data.filter(x => typeof x === 'string'); } catch (_) {}
    saved.forEach(key => memorySeen.add(key));
    const fresh = rows.filter(row => !memorySeen.has(eventKey(row)));
    fresh.forEach(row => memorySeen.add(eventKey(row)));
    const kept = [...memorySeen].slice(-256);
    memorySeen.clear(); kept.forEach(key => memorySeen.add(key));
    if (fresh.length) { try { localStorage.setItem(seenKey, JSON.stringify(kept)); } catch (_) {} }
    return fresh;
  }
  function showToast(rows) {
    toast?.remove(); clearTimeout(toastTimer);
    toastKeys = rows.map(eventKey);
    toast = el('aside', null, 'adv-ready-toast');
    toast.setAttribute('role', 'status');
    toast.append(el('strong', rows.length === 1 ? (rows[0].registration || 'Mașina') + ' · verificată de inginer' : rows.length + ' mașini noi verificate de inginer'));
    toast.append(el('div', 'Consilier: pregătește mesajul către client.'));
    const link = el('a', rows.length === 1 ? 'Deschide mesajul către client →' : 'Vezi mașinile de anunțat →');
    link.href = groupUrl(rows);
    const close = el('button', '×', 'adv-ready-close');
    close.type = 'button'; close.setAttribute('aria-label', 'Închide atenționarea');
    close.onclick = () => toast?.remove();
    toast.append(link, close); document.body.append(toast);
    toastTimer = setTimeout(() => toast?.remove(), 9000);
  }
  async function render(data) {
    const rows = data.rows.filter(actionable);
    const inspections = data.rows.filter(awaitingInspection);
    pendingInspectionIds = new Set(inspections.map(row => String(row.id)));
    if (controlsTarget) host.hidden = rows.length === 0;
    const count = document.getElementById('readyVehicleCount'), tile = document.getElementById('readyVehiclesTile');
    if (count) count.textContent = data.rows.filter(row => pending(row) || awaitingInspection(row)).length;
    if (tile) {
      tile.classList.toggle('is-ready-attention', rows.length > 0);
      tile.title = inspections.length ? `${inspections.length} mașini gata la mecanic, în așteptarea controlului final.` : rows.length ? `${rows.length} mașini verificate de inginer. Consilierul trebuie să anunțe clientul.` : 'Mașini gata astăzi care mai trebuie anunțate — verificarea inginerului și mesaj către client';
    }
    document.title = inspections.length ? `(${inspections.length}) De verificat · ${baseTitle}` : rows.length ? `(${rows.length}) Verificate · ${baseTitle}` : baseTitle;
    applyInspectionAttention();
    const signature = JSON.stringify(rows.map(row => [eventKey(row), row.registration, row.job_number]));
    if (signature !== panelSignature) {
      panelSignature = signature; panel.replaceChildren(); panel.hidden = rows.length === 0;
      if (rows.length) {
        const content = el('div');
        content.append(el('strong', rows.length === 1 ? 'Mașină verificată de inginer · Client de anunțat' : `${rows.length} mașini verificate de inginer · Clienți de anunțat`, 'adv-ready-heading'));
        content.append(el('p', 'Controlul final este confirmat. Pregătește mesajul către client.', 'adv-ready-detail'));
        const cars = el('div', null, 'adv-ready-cars');
        rows.slice(0, 3).forEach(row => {
          const link = el('a', [row.registration || 'Fără număr', row.job_number].filter(Boolean).join(' · '), 'adv-ready-car');
          link.href = vehicleUrl(row); cars.append(link);
        });
        if (rows.length > 3) cars.append(el('span', '+' + (rows.length - 3), 'adv-ready-detail'));
        content.append(cars);
        const action = el('a', rows.length === 1 ? 'Pregătește mesajul →' : 'Pregătește mesajele →', 'adv-ready-action');
        action.href = groupUrl(rows); panel.append(content, action);
      }
    }
    if (!rows.length || toastKeys.some(key => !rows.some(row => eventKey(row) === key))) toast?.remove();
    if (document.hidden || !rows.length) return;
    let fresh;
    if (navigator.locks?.request) fresh = await navigator.locks.request('albatros-ready-advisor', () => claimNew(rows));
    else fresh = claimNew(rows);
    if (fresh.length) { showToast(fresh); void chime(); }
  }
  async function refresh() {
    if (stopped) return;
    if (running) { queued = true; return; }
    running = true; controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch('/api/dashboard/vehicle-ready', {cache: 'no-store', signal: controller.signal});
      if (!response.ok) throw Error('read');
      const data = await response.json();
      if (!Array.isArray(data.rows)) throw Error('shape');
      error.textContent = ''; host.dataset.state = 'connected';
      await render(data);
    } catch (_) {
      if (!stopped) {
        error.textContent = 'Actualizare indisponibilă'; host.dataset.state = 'reconnecting';
        const count = document.getElementById('readyVehicleCount'); if (count) count.textContent = '—';
      }
    } finally {
      clearTimeout(deadline); running = false;
      if (queued && !stopped) { queued = false; void refresh(); }
    }
  }
  window.AlbatrosReadyAlerts = {refresh};
  window.AlbatrosReadyAlerts.applyInspectionAttention = applyInspectionAttention;
  const interval = setInterval(refresh, 10000);
  window.addEventListener('focus', refresh);
  window.addEventListener('pageshow', refresh);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
  window.addEventListener('storage', event => {
    if (event.key === changeKey) void refresh();
    if (event.key === soundKey) { soundEnabled = event.newValue === 'true'; soundLabel(); }
  });
  window.addEventListener('pagehide', event => {
    if (event.persisted) return;
    stopped = true; clearInterval(interval); clearTimeout(toastTimer); controller?.abort();
    if (audio) void audio.close().catch(() => {});
  });
  void refresh();
})();
