(() => {
  const $ = id => document.getElementById(id);
  const labels = {missing: 'Lipsuri confirmate', review: 'De verificat', complete: 'Completă', ok: 'Confirmat', registered: 'Înregistrat DSM'};
  let report = null, filter = 'attention', timer = null, requestRunning = false;
  function node(tag, text, cls) { const el = document.createElement(tag); if (text) el.textContent = text; if (cls) el.className = cls; return el; }
  function render() {
    const root = $('list'); root.replaceChildren();
    if (!report || !report.checked_at) return;
    const query = $('search').value.toUpperCase().replace(/\s/g, '');
    const rows = report.rows.filter(r => (filter === 'all' || filter === 'attention' && r.status !== 'complete' || r.status === filter) &&
      (r.registration + r.code).toUpperCase().replace(/\s/g, '').includes(query));
    $('visible').textContent = rows.length === 1 ? '1 mașină afișată' : rows.length + ' mașini afișate';
    if (!rows.length) root.append(node('div', 'Nu există mașini pentru filtrul ales.', 'empty'));
    for (const row of rows) {
      const box = node('article', '', 'row'), head = node('div', '', 'row-head');
      head.append(node('span', row.registration, 'plate'), node('span', row.code, 'code'), node('span', labels[row.status], 'state ' + row.status));
      const link = node('a', 'Deschide în DSM ↗', 'open');
      link.href = 'https://s.servicemanager.q-service.ro/special/transaction/index/' + encodeURIComponent(row.id); link.target = '_blank'; link.rel = 'noopener'; head.append(link); box.append(head);
      const texts = [];
      if (row.missing.length) texts.push('Lipsesc: ' + row.missing.join(', '));
      if (row.review.length) texts.push('De verificat: ' + row.review.join(', '));
      box.append(node('p', texts.join(' · ') || 'Documentele și fotografiile sunt confirmate.', 'summary'));
      const details = node('details'), summary = node('summary', 'Vezi verificările'), checks = node('div', '', 'checks');
      for (const check of row.checks) {
        const card = node('div', '', 'check'); card.append(node('b', check.label), node('span', labels[check.state] || 'De verificat', 'state ' + check.state), node('small', check.detail)); checks.append(card);
      }
      details.append(summary, checks); box.append(details); root.append(box);
    }
  }
  async function load(force = false) {
    if (requestRunning) return;
    requestRunning = true;
    clearTimeout(timer);
    try {
      const response = await fetch('/api/dashboard/dsm-reception-review' + (force ? '/refresh' : ''), {method: force ? 'POST' : 'GET', cache: 'no-store'});
      if (!response.ok) throw new Error(response.status === 401 || response.status === 403 ? 'Autentificarea în Dashboard este necesară.' : 'Raportul DSM nu este disponibil momentan.');
      report = await response.json();
      $('loading').hidden = Boolean(report.checked_at) || Boolean(report.refresh_error);
      $('refresh').disabled = report.refreshing;
      $('refresh').textContent = report.refreshing ? 'Se verifică în DSM…' : 'Actualizează din DSM';
      $('status').textContent = report.checked_at ? 'Ultima verificare: ' + new Date(report.checked_at).toLocaleString('ro-RO') + (report.refreshing ? ' · se actualizează' : '') : 'Prima verificare a devizelor în curs…';
      $('error').hidden = !report.refresh_error; $('error').textContent = report.refresh_error || '';
      if (report.counts) {
        for (const key of ['missing', 'review', 'complete', 'total']) $('count-' + key).textContent = '(' + report.counts[key] + ')';
        $('count-attention').textContent = '(' + (report.counts.missing + report.counts.review) + ')';
      }
      render();
      if (report.refreshing) timer = setTimeout(() => load(), 3000);
    } catch (error) {
      $('error').hidden = false; $('error').textContent = error.message; $('loading').hidden = true; $('refresh').disabled = false;
    } finally { requestRunning = false; }
  }
  document.querySelectorAll('button[data-filter]').forEach(button => button.onclick = () => {
    filter = button.dataset.filter; document.querySelectorAll('button[data-filter]').forEach(b => b.classList.toggle('active', b === button)); render();
  });
  $('search').oninput = () => { const position = $('search').selectionStart; $('search').value = $('search').value.toUpperCase(); $('search').setSelectionRange(position, position); render(); };
  $('refresh').onclick = () => load(true);
  setInterval(() => { if (!document.hidden) load(); }, 60000);
  load();
})();
