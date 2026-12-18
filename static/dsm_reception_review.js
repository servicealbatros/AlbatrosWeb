(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const paths = {
    car: 'M5 17H3v-6l2-6h14l2 6v6h-2M5 17h14M5 11h14M7 17v3M17 17v3M6 14h2m8 0h2',
    shield: 'M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6l-8-3Zm-4 9 3 3 5-6',
    file: 'M14 2H5v20h14V7l-5-5Zm0 0v5h5M8 12h8m-8 4h6',
    camera: 'M4 7h3l2-3h6l2 3h3v14H4V7Zm12 6a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    check: 'm5 12 4 4L19 6',
    refresh: 'M20 7a9 9 0 0 0-15-1L3 9m0-6v6h6m-5 8a9 9 0 0 0 15 1l2-3m0 6v-6h-6',
    search: 'M21 21l-5-5m2-6a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
    clock: 'M12 8v5l3 2M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
    open: 'M14 3h7v7m0-7L10 14M10 3H3v18h18v-7'
  };
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    for (const [key, value] of Object.entries({viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': '1.7', 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true'})) svg.setAttribute(key, value);
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', paths[name] || paths.file); svg.append(path); return svg;
  }
  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }
  function withIcon(el, name) { el.prepend(icon(name)); return el; }
  document.querySelectorAll('[data-icon]').forEach(el => el.append(icon(el.dataset.icon)));
  const labels = {missing: 'Lipsuri confirmate', review: 'De verificat în DSM', complete: 'Fișă completă', ok: 'Confirmat', registered: 'Semnătură de verificat'};
  const expanded = new Set(), photoKeys = new Set(['km', 'front', 'rear']);
  let report = null, filter = 'attention', timer = null, requestRunning = false;
  const normalized = value => String(value || '').toLocaleUpperCase('ro-RO').replace(/\s/g, '');
  function badge(state, text) {
    const known = ['missing', 'review', 'complete', 'ok', 'registered'].includes(state) ? state : 'review';
    return node('span', text || labels[known], 'badge ' + known);
  }
  function gapBlock(title, items, cls, symbol) {
    const block = node('section', '', 'gap-block ' + (cls || ''));
    block.append(withIcon(node('h3', title), symbol));
    const list = node('ul'); items.forEach(item => list.append(node('li', item)));
    block.append(list); return block;
  }
  function checksGroup(title, checks, symbol) {
    const group = node('section', '', 'check-group');
    group.append(withIcon(node('p', title, 'panel-title'), symbol));
    const list = node('div', '', 'checks');
    if (!checks.length) list.append(node('p', 'Nu sunt verificări disponibile în raport.', 'check-placeholder'));
    for (const check of checks) {
      const card = node('div', '', 'check');
      card.append(node('strong', check.label), badge(check.state), node('small', check.detail)); list.append(card);
    }
    group.append(list); return group;
  }
  function renderCounts() {
    const counts = report?.checked_at ? report.counts : null;
    for (const key of ['missing', 'review', 'complete', 'total']) $('count-' + key).textContent = counts ? counts[key] : '—';
    $('count-attention').textContent = counts ? counts.missing + counts.review : '—';
    $('statMissing').textContent = counts ? counts.missing : '—';
    $('statReview').textContent = counts ? counts.review : '—';
    $('statComplete').textContent = counts ? counts.complete : '—';
  }
  function render() {
    const root = $('list'); root.replaceChildren(); renderCounts();
    if (!report?.checked_at) { $('visible').textContent = ''; return; }
    const query = normalized($('search').value);
    const rows = report.rows.filter(row => (filter === 'all' || filter === 'attention' && row.status !== 'complete' || row.status === filter) &&
      [row.registration, row.code].some(value => normalized(value).includes(query)));
    $('visible').textContent = rows.length === 1 ? '1 mașină afișată' : rows.length + ' mașini afișate';
    if (!rows.length) {
      const empty = node('div', '', 'empty');
      empty.append(withIcon(node('div', '', 'empty-icon'), 'car'), node('h3', query ? 'Nicio mașină pentru această căutare' : filter === 'attention' ? 'Nu sunt fișe de rezolvat în raport' : 'Nicio mașină pentru filtrul ales'),
        node('p', query ? 'Verifică numărul de înmatriculare sau codul comenzii.' : 'Poți consulta celelalte filtre sau actualiza datele din DSM.'));
      root.append(empty);
    }
    for (const row of rows) {
      const box = node('article', '', 'vehicle-card'), head = node('div', '', 'card-head');
      box.setAttribute('aria-label', `Fișa ${row.registration || 'fără număr'} · ${row.code || ''}`);
      const identity = node('div', '', 'vehicle-identity'), info = node('div'), title = node('div', '', 'identity-state');
      title.append(node('h3', row.registration || 'Fără număr'), badge(row.status));
      info.append(title, node('p', row.code || 'Fără cod DSM', 'job'));
      identity.append(withIcon(node('span', '', 'car-icon'), 'car'), info);
      const checks = row.checks || [], confirmed = checks.filter(check => check.state === 'ok').length;
      const actions = node('div', '', 'card-actions'), progress = node('div', '', 'progress-info');
      progress.append(node('span', `${confirmed} din ${checks.length} verificări confirmate`));
      if (checks.length) {
        const track = node('div', '', 'progress-track'), fill = node('div', '', 'progress-fill');
        track.setAttribute('aria-hidden', 'true'); fill.style.width = (confirmed / checks.length * 100) + '%'; track.append(fill); progress.append(track);
      }
      const link = withIcon(node('a', 'Deschide în DSM', 'dsm-link'), 'open');
      link.href = 'https://s.servicemanager.q-service.ro/special/transaction/index/' + encodeURIComponent(row.id); link.target = '_blank'; link.rel = 'noopener noreferrer';
      actions.append(progress, link); head.append(identity, actions); box.append(head);
      const summary = node('div', '', 'reception-summary');
      if (row.missing?.length) summary.append(gapBlock('Lipsuri confirmate', row.missing, '', 'file'));
      if (row.review?.length) summary.append(gapBlock('Necesită verificare în DSM', row.review, 'review-block', 'search'));
      if (!row.missing?.length && !row.review?.length) {
        const complete = node('section', '', 'gap-block ' + (row.status === 'complete' ? 'complete-block' : 'review-block'));
        complete.append(withIcon(node('h3', row.status === 'complete' ? 'Recepție documentată complet' : 'Verifică fișa în DSM'), row.status === 'complete' ? 'check' : 'search'),
          node('p', row.status === 'complete' ? 'Documentele și fotografiile de recepție sunt confirmate în raport.' : 'Raportul nu oferă suficiente detalii pentru confirmare.'));
        summary.append(complete);
      }
      box.append(summary);
      const details = node('details', '', 'check-details'); details.open = expanded.has(String(row.id));
      details.addEventListener('toggle', () => {
        if (!details.isConnected) return;
        if (details.open) expanded.add(String(row.id)); else expanded.delete(String(row.id));
      });
      const groups = node('div', '', 'check-groups');
      groups.append(checksGroup('Documente și semnături', checks.filter(check => !photoKeys.has(check.key) && check.key !== 'itp'), 'file'), checksGroup('Fotografii de recepție', checks.filter(check => photoKeys.has(check.key)), 'camera'), checksGroup('Date mașină', checks.filter(check => check.key === 'itp'), 'car'));
      details.append(node('summary', 'Vezi toate verificările fișei'), groups); box.append(details); root.append(box);
    }
  }
  function checkedDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? 'dată indisponibilă' : date.toLocaleString('ro-RO', {timeZone: 'Europe/Bucharest', day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'});
  }
  async function load(force = false) {
    if (requestRunning) return;
    requestRunning = true; clearTimeout(timer); $('refresh').disabled = true; $('list').setAttribute('aria-busy', 'true');
    try {
      const response = await fetch('/api/dashboard/dsm-reception-review' + (force ? '/refresh' : ''), {method: force ? 'POST' : 'GET', cache: 'no-store'});
      if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'Autentificarea în Dashboard este necesară.' : 'Raportul DSM nu este disponibil momentan.');
      report = await response.json();
      $('loading').hidden = Boolean(report.checked_at) || Boolean(report.refresh_error);
      $('refresh').disabled = Boolean(report.refreshing);
      $('refreshLabel').textContent = report.refreshing ? 'Se verifică în DSM…' : 'Actualizează din DSM';
      $('status').textContent = report.checked_at ? 'Ultima verificare: ' + checkedDate(report.checked_at) + (report.refreshing ? ' · se actualizează' : '') + (report.refresh_error ? ' · raport anterior păstrat' : '') : report.refresh_error ? 'Raportul DSM nu este încă disponibil.' : 'Prima verificare a devizelor în curs…';
      $('error').hidden = !report.refresh_error; $('error').textContent = report.refresh_error || '';
      render();
      if (report.refreshing) timer = setTimeout(() => load(), 3000);
    } catch (error) {
      $('error').hidden = false;
      $('error').textContent = error.message + (report?.checked_at ? ' Ultimul raport afișat este păstrat; datele pot fi neactualizate.' : '');
      if (!report?.checked_at) $('status').textContent = 'Raportul DSM nu este disponibil.';
      $('loading').hidden = true; $('refresh').disabled = false; $('refreshLabel').textContent = 'Actualizează din DSM';
    } finally { requestRunning = false; $('list').setAttribute('aria-busy', 'false'); }
  }
  document.querySelectorAll('button[data-filter]').forEach(button => button.onclick = () => {
    filter = button.dataset.filter;
    document.querySelectorAll('button[data-filter]').forEach(other => other.setAttribute('aria-pressed', String(other === button)));
    render();
  });
  $('search').oninput = () => {
    const position = $('search').selectionStart;
    $('search').value = $('search').value.toLocaleUpperCase('ro-RO');
    if (position !== null) $('search').setSelectionRange(position, position);
    render();
  };
  $('refresh').onclick = () => load(true);
  setInterval(() => { if (!document.hidden) load(); }, 60000);
  load();
})();
