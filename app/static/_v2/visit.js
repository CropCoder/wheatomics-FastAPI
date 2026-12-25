/* Shared visit counter for pages that do not load the V2 shell.
   Load it once per page: <script src="/api/v2shell/visit.js"></script>
   Posts one page view and fills optional [data-visit-total] /
   [data-visit-today] / [data-visit-online] elements. */
(function () {
  'use strict';
  if (window.__wheatomicsVisitTrackerLoaded) return;
  window.__wheatomicsVisitTrackerLoaded = true;

  try {
    fetch('/api/track/visit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ page: location.pathname || 'outsitelink.html' })
    }).catch(function () {});
  } catch (e) {}

  if (!document.querySelector(
    '[data-visit-total], [data-visit-today], [data-visit-online]'
  )) return;
  function fmt(n) { n = Number(n) || 0; return n.toLocaleString('en-US'); }
  fetch('/api/track/stats', { cache: 'no-store' })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (resp) {
      if (!resp || !resp.success || !resp.data) return;
      var d = resp.data;
      var total = document.querySelector('[data-visit-total]');
      var today = document.querySelector('[data-visit-today]');
      var online = document.querySelector('[data-visit-online]');
      if (total) total.textContent = d.total && d.total.pv != null ? fmt(d.total.pv) : '—';
      if (today) today.textContent = d.today && d.today.pv != null ? fmt(d.today.pv) : '—';
      if (online) online.textContent = d.online != null ? fmt(d.online) : '—';
    }).catch(function () {});
})();
