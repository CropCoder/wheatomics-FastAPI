/* Subcellular-localization result card (shared by the GeneHub gene page and
 * the /sublocalization module).  Vanilla JS, no dependencies beyond jQuery
 * being present elsewhere on the page.
 *
 *   window.WOLoc.render(record, {open: false, showGenome: true})  -> HTML string
 *   window.WOLoc.mount(container, records, options)               -> renders a list
 *
 * Record shape = one item of /api/sublocalization/{protein,search}.data.records
 */
(function () {
  'use strict';

  var COLORS = {
    Nucleus: '#3f6fb5',
    Cytoplasm: '#118653',
    Plastid: '#5fa02f',
    Mitochondrion: '#d9a521',
    'Cell membrane': '#2f8f8f',
    Extracellular: '#b4663a',
    'Endoplasmic reticulum': '#7b5ea7',
    Golgi: '#c0557f',
    'Lysosome/Vacuole': '#8c6d3f',
    Peroxisome: '#5b7c8d'
  };

  var INK = { Nucleus: 'nucleus', Cytoplasm: 'cytoplasm', Plastid: 'plastid',
    Mitochondrion: 'mitochondrion', 'Cell membrane': 'cell_membrane',
    Extracellular: 'extracellular', 'Endoplasmic reticulum': 'endoplasmic_reticulum',
    Golgi: 'golgi', 'Lysosome/Vacuole': 'lysosome_vacuole', Peroxisome: 'peroxisome' };

  var CONSISTENCY = {
    agree: { icon: '✓', cls: 'woloc-note--agree', text: 'Tools agree' },
    conflict: { icon: '⚠', cls: 'woloc-note--warn', text: 'Tools disagree' },
    no_signal: { icon: 'i', cls: 'woloc-note--mute', text: 'No targeting peptide' },
    too_short: { icon: 'i', cls: 'woloc-note--mute', text: 'Sequence too short' }
  };

  function esc(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fmt(num) {
    return Number(num || 0).toFixed(3);
  }

  function labelColor(label) { return COLORS[label] || '#9aa8a0'; }

  function ensureStyle() {
    if (document.getElementById('woloc-style')) { return; }
    var css = [
      '.woloc-card{border:1px solid var(--line,#dfe9e2);border-radius:14px;background:#fff;margin:0 0 16px;overflow:hidden}',
      '.woloc-head{padding:14px 18px 8px;border-bottom:1px solid var(--line,#dfe9e2)}',
      '.woloc-title{display:flex;flex-wrap:wrap;align-items:center;gap:8px}',
      '.woloc-pid{font-family:var(--utility,monospace);font-size:12.5px;color:var(--ink,#163128);font-weight:700;word-break:break-all}',
      '.woloc-genome{font-family:var(--utility,monospace);font-size:10.5px;color:var(--muted,#66766e);margin-left:auto;word-break:break-all}',
      '.woloc-verdict{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}',
      '.woloc-badge{display:inline-flex;align-items:center;gap:7px;padding:6px 13px;border-radius:999px;font:700 12.5px/1 var(--display,"Avenir Next",Arial,sans-serif);color:#fff}',
      '.woloc-badge .dot{width:7px;height:7px;border-radius:50%;background:rgba(255,255,255,.85)}',
      '.woloc-signal{display:inline-flex;align-items:center;padding:5px 12px;border-radius:999px;border:1px solid var(--line,#dfe9e2);background:var(--mist,#f3f8f4);color:var(--forest,#07583d);font:600 11.5px/1.5 var(--body,Arial,sans-serif)}',
      '.woloc-conf{font-family:var(--utility,monospace);font-size:11px;color:var(--muted,#66766e);margin-left:auto}',
      '.woloc-conf b{font-size:13px;color:var(--forest,#07583d)}',
      '.woloc-chips{display:flex;flex-wrap:wrap;gap:6px;padding:10px 18px 0}',
      '.woloc-chip{display:inline-flex;align-items:center;padding:3px 9px;border-radius:999px;background:var(--mist,#f3f8f4);border:1px solid var(--line,#dfe9e2);font:600 10.5px/1.6 var(--body,Arial,sans-serif);color:var(--forest,#07583d)}',
      '.woloc-chip.warn{background:#fdf6e3;border-color:#f0dfae;color:#7a5b12}',
      '.woloc-details{padding:0 18px 14px}',
      '.woloc-details>summary{cursor:pointer;font:700 11px/1.6 var(--display,"Avenir Next",Arial,sans-serif);letter-spacing:.04em;text-transform:uppercase;color:var(--leaf,#118653);outline:none;margin-top:8px}',
      '.woloc-bars{display:grid;grid-template-columns:1fr 1fr;gap:2px 26px;margin-top:10px}',
      '@media(max-width:860px){.woloc-bars{grid-template-columns:1fr}}',
      '.woloc-bar{display:grid;grid-template-columns:118px 1fr 42px;align-items:center;gap:8px;padding:1px 0}',
      '.woloc-bar .name{font-size:11.5px;color:var(--muted,#66766e);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}',
      '.woloc-bar .track{display:block;height:8px;border-radius:6px;background:var(--mist,#f3f8f4);overflow:hidden}',
      '.woloc-bar .fill{display:block;height:100%;border-radius:6px;opacity:.35}',
      '.woloc-bar.hit .name{color:var(--ink,#163128);font-weight:700}',
      '.woloc-bar.hit .fill{opacity:1}',
      '.woloc-bar .val{font:10.5px/1 var(--utility,monospace);color:var(--muted,#66766e);text-align:right}',
      '.woloc-bar.hit .val{color:var(--ink,#163128);font-weight:700}',
      '.woloc-evidence{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}',
      '@media(max-width:860px){.woloc-evidence{grid-template-columns:1fr}}',
      '.woloc-ev{background:var(--mist,#f3f8f4);border:1px solid var(--line,#dfe9e2);border-radius:10px;padding:10px 13px}',
      '.woloc-ev .t{font:700 10px/1 var(--display,"Avenir Next",Arial,sans-serif);letter-spacing:.06em;text-transform:uppercase;color:var(--muted,#66766e);margin-bottom:6px}',
      '.woloc-ev .main{display:flex;align-items:baseline;gap:8px}',
      '.woloc-ev .main b{font:700 14px/1 var(--display,"Avenir Next",Arial,sans-serif);color:var(--forest-deep,#033f2d)}',
      '.woloc-ev .main span{font:10.5px/1 var(--utility,monospace);color:var(--muted,#66766e)}',
      '.woloc-ev .cs{font:11px/1.5 var(--utility,monospace);color:var(--ink,#163128);word-break:break-word;margin-top:4px}',
      '.woloc-ev .mini{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}',
      '.woloc-ev .mini i{font:10px/1.6 var(--utility,monospace);font-style:normal;background:#fff;border:1px solid var(--line,#dfe9e2);border-radius:4px;padding:1px 5px;color:var(--muted,#66766e)}',
      '.woloc-note{display:flex;gap:8px;align-items:flex-start;margin-top:12px;padding:9px 12px;border-radius:9px;font-size:12px;line-height:1.5}',
      '.woloc-note--agree{background:#eef7f0;border-left:4px solid var(--leaf,#118653);color:#2c4a39}',
      '.woloc-note--warn{background:#fdf6e3;border-left:4px solid var(--wheat,#e6b94a);color:#6b5210}',
      '.woloc-note--mute{background:#f4f5f4;border-left:4px solid #b9c2bb;color:#5a6660}',
      '.woloc-empty{padding:16px 18px;color:var(--muted,#66766e);font-size:12.5px}'
    ].join('');
    var style = document.createElement('style');
    style.id = 'woloc-style';
    style.textContent = css;
    document.head.appendChild(style);
  }

  function bars(record) {
    var probs = record.probabilities || {};
    var hits = {};
    (record.localizations || []).forEach(function (l) { hits[l] = true; });
    var rows = Object.keys(probs).map(function (key) {
      var label = null;
      Object.keys(INK).forEach(function (k) { if (INK[k] === key) { label = k; } });
      return { key: key, label: label || key, value: Number(probs[key] || 0) };
    }).sort(function (a, b) { return b.value - a.value; });

    return rows.map(function (row) {
      var isHit = row.label && hits[row.label];
      var pct = Math.max(0, Math.min(100, row.value * 100));
      return '<div class="woloc-bar' + (isHit ? ' hit' : '') + '">' +
        '<span class="name" title="' + esc(row.label) + '">' + esc(row.label) + '</span>' +
        '<span class="track"><span class="fill" style="width:' + pct.toFixed(1) + '%;background:' + labelColor(row.label) + '"></span></span>' +
        '<span class="val">' + fmt(row.value) + '</span></div>';
    }).join('');
  }

  function chips(record) {
    var out = [];
    var mem = (record.membrane_types || []).join(' · ');
    if (mem) { out.push('<span class="woloc-chip">Membrane: ' + esc(mem) + '</span>'); }
    var tp = record.targetp || {};
    var tpProb = (tp.probabilities || {});
    var tpKey = { SP: 'sp', MT: 'mt', CH: 'ch', TH: 'th', OTHER: 'other' }[tp.prediction];
    var tpText = 'TargetP: ' + (tp.prediction || '—');
    if (tpKey && tpProb[tpKey] != null) { tpText += ' ' + fmt(tpProb[tpKey]); }
    var tpWarn = (record.consistency || {}).status === 'conflict';
    out.push('<span class="woloc-chip' + (tpWarn ? ' warn' : '') + '">' + esc(tpText) + '</span>');
    if (tp.cleavage_site) {
      out.push('<span class="woloc-chip' + (tpWarn ? ' warn' : '') + '">' + esc(tp.cleavage_site) + '</span>');
    }
    var sp = record.signalp || {};
    var spProb = (sp.probabilities || {});
    var spText = 'SignalP: ' + (sp.prediction || '—');
    if (sp.prediction === 'SP' && spProb.sp != null) { spText += ' ' + fmt(spProb.sp); }
    out.push('<span class="woloc-chip">' + esc(spText) + '</span>');
    return out.join('');
  }

  function render(record, options) {
    options = options || {};
    ensureStyle();
    var open = options.open ? ' open' : '';
    var showGenome = options.showGenome !== false;

    var locs = record.localizations || [];
    var badges = locs.length ? locs.map(function (label) {
      return '<span class="woloc-badge" style="background:' + labelColor(label) + '"><span class="dot"></span>' + esc(label) + '</span>';
    }).join('') : '<span class="woloc-signal">No localization above threshold</span>';

    var signals = (record.signals || []).map(function (s) {
      return '<span class="woloc-signal">' + esc(s) + '</span>';
    }).join('');

    var probs = record.probabilities || {};
    var best = 0;
    Object.keys(probs).forEach(function (k) { best = Math.max(best, Number(probs[k] || 0)); });

    var con = record.consistency || { status: 'agree', note: '' };
    var meta = CONSISTENCY[con.status] || CONSISTENCY.agree;

    var tp = record.targetp || {};
    var sp = record.signalp || {};
    var tpMini = Object.keys(tp.probabilities || {}).map(function (k) {
      return '<i>' + esc(k.toUpperCase()) + ' ' + fmt(tp.probabilities[k]) + '</i>';
    }).join('');

    return '<div class="woloc-card">' +
      '<div class="woloc-head">' +
        '<div class="woloc-title">' +
          '<span class="woloc-pid">' + esc(record.protein_id) + '</span>' +
          (showGenome ? '<span class="woloc-genome">' + esc(record.genome) + '</span>' : '') +
        '</div>' +
        '<div class="woloc-verdict">' + badges + signals +
          '<span class="woloc-conf">DeepLoc max <b>' + fmt(best) + '</b></span>' +
        '</div>' +
      '</div>' +
      '<div class="woloc-chips">' + chips(record) + '</div>' +
      '<details class="woloc-details"' + open + '>' +
        '<summary>Probabilities &amp; evidence</summary>' +
        '<div class="woloc-bars">' + bars(record) + '</div>' +
        '<div class="woloc-evidence">' +
          '<div class="woloc-ev"><div class="t">TargetP 2.0 · N-terminal targeting peptide</div>' +
            '<div class="main"><b>' + esc(tp.prediction || '—') + '</b></div>' +
            (tp.cleavage_site ? '<div class="cs">' + esc(tp.cleavage_site) + '</div>' : '') +
            '<div class="mini">' + tpMini + '</div></div>' +
          '<div class="woloc-ev"><div class="t">SignalP 6.0 · Sec/SPI</div>' +
            '<div class="main"><b>' + esc(sp.prediction || '—') + '</b></div>' +
            (sp.cleavage_site ? '<div class="cs">' + esc(sp.cleavage_site) + '</div>' : '<div class="cs">no signal peptide</div>') +
            '</div>' +
        '</div>' +
        '<div class="woloc-note ' + meta.cls + '">' + meta.icon + '<div><b>' + esc(meta.text) + '</b> — ' + esc(con.note) + '</div></div>' +
      '</details>' +
    '</div>';
  }

  function mount(container, records, options) {
    var el = container;
    if (typeof container === 'string') {
      el = document.querySelector(container);
    } else if (container && container.jquery) {
      el = container[0];            // accept a jQuery object as well as a DOM node
    }
    if (!el) { return; }
    if (!records || !records.length) {
      el.innerHTML = '<div class="woloc-card"><div class="woloc-empty">No subcellular-localization record found.</div></div>';
      return;
    }
    el.innerHTML = records.map(function (record) { return render(record, options); }).join('');
  }

  window.WOLoc = { render: render, mount: mount, labelColor: labelColor, esc: esc };
})();
