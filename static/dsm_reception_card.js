(() => {
  const count = document.getElementById('dsm-reception-card-count');
  const detail = document.getElementById('dsm-reception-card-detail');
  if (!count || !detail) return;
  async function load() {
    try {
      const response = await fetch('/api/dashboard/dsm-reception-review', {cache: 'no-store'});
      if (!response.ok) throw new Error('read');
      const data = await response.json();
      if (data.counts) {
        count.textContent = data.counts.missing + data.counts.review;
        detail.textContent = `${data.counts.missing} cu lipsuri · ${data.counts.review} de verificat`;
        if (data.refresh_error) detail.textContent += ' · actualizare indisponibilă';
        else if (data.refreshing) detail.textContent += ' · se actualizează';
      } else {
        count.textContent = '—';
        detail.textContent = data.refresh_error ? 'Verificarea DSM este indisponibilă · deschide lista' : 'Se verifică documentele și fotografiile în DSM…';
      }
      if (data.refreshing) setTimeout(load, 3500);
    } catch (_) {
      detail.textContent = 'Nu pot actualiza starea DSM · deschide lista';
    }
  }
  load();
  setInterval(() => { if (!document.hidden) load(); }, 60000);
})();
