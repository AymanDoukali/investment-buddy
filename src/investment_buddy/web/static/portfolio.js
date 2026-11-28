// Portfolio page: the total value chart and the positions heatmap, from the JSON embedded by the server.
// No amount is computed here; the heatmap only sizes and colours tiles from the P&L % the server already derived.
(() => {
  const data = JSON.parse(document.getElementById('portfolio-data').textContent);
  const {total, currency: cur, heat, cap} = data;
  const {pts, money, num, esc, fade, frame, timeAxis, valueAxis, axisTip, zoom, narrow} = Charts;

  // Total value: IG's daily series, our snapshots, cumulative deposits. A null breaks the line (a day without data).
  const totalChart = Charts.mount('total-chart', (t, mode) => {
    const c = data.colors[mode], f = frame(t);
    const end = (color) => ({show: !narrow(), color, fontWeight: 600, formatter: (p) => money(p.value[1], cur, 0)});
    const series = [];
    if (total.ig_daily.length) {
      series.push({name: tr('IG daily value'), type: 'line', data: pts(total.ig_daily), showSymbol: false, lineStyle: {width: 2.5, color: c.ig_daily},
                   itemStyle: {color: c.ig_daily}, areaStyle: {color: fade(c.ig_daily)}, endLabel: end(t.ink)});
    }
    if (total.snapshots.length) {
      series.push({name: tr('Our snapshots'), type: 'line', data: pts(total.snapshots), symbolSize: 6, lineStyle: {width: 1.5, color: c.snapshots},
                   itemStyle: {color: c.snapshots}});
    }
    if (total.deposits.length) {
      series.push({name: tr('Money in (deposits)'), type: 'line', step: 'end', data: pts(total.deposits), showSymbol: false,
                   lineStyle: {width: 2, type: 'dashed', color: c.deposits}, itemStyle: {color: c.deposits}, endLabel: end(t.ink)});
    }
    series.forEach((s) => { s.labelLayout = {moveOverlap: 'shiftY'}; });
    return {...f, grid: {top: narrow() ? 64 : 40, left: 4, right: narrow() ? 8 : 84, bottom: narrow() ? 4 : 44, containLabel: true},
            tooltip: {...f.tooltip, formatter: axisTip(cur)}, xAxis: timeAxis(t), yAxis: valueAxis(t), dataZoom: zoom(t), series};
  }, data.height);
  Charts.bindRange(totalChart.chart, document.getElementById('total-range'),
                   [...total.ig_daily, ...total.snapshots, ...total.deposits].map((p) => p.t));

  // Heatmap: tile size = position value, tile colour = P&L % (loss - neutral - gain, full colour at +/- cap %). Colour is never alone: sign and arrow.
  const heatEl = document.getElementById('heatmap');
  if (!heat.length) { heatEl.classList.add('empty'); heatEl.textContent = tr('No position in this snapshot.'); return; }
  const rgb = (hex) => { const n = parseInt(hex.slice(1), 16); return [n >> 16, (n >> 8) & 255, (n & 255)]; };
  const lum = (v) => { const [r, g, b] = v.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const contrast = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
  const sum = heat.reduce((s, h) => s + h.value, 0);
  const pctText = (p) => (p > 0 ? '▲ +' : p < 0 ? '▼ −' : '') + num(Math.abs(p), 1) + ' %';
  const tileText = (p) => (p > 0 ? '+' : p < 0 ? '−' : '') + num(Math.abs(p), Math.abs(p) >= 10 ? 0 : 1) + '%';
  const line = (k, v) => `<div style="display:flex;justify-content:space-between;gap:20px"><span style="opacity:.7">${k}</span><b style="font-variant-numeric:tabular-nums">${esc(v)}</b></div>`;

  Charts.mount('heatmap', (t, mode) => {
    const c = data.colors[mode], f = frame(t);
    document.getElementById('heat-ramp').style.background = `linear-gradient(90deg, ${c.loss}, ${c.neutral}, ${c.gain})`;
    const neutral = rgb(c.neutral);
    const tiles = heat.map((h) => {
      const target = rgb(h.pct >= 0 ? c.gain : c.loss), k = Math.min(Math.abs(h.pct) / cap, 1);
      const fill = neutral.map((x, i) => Math.round(x + (target[i] - x) * k));
      const ink = contrast(fill, [255, 255, 255]) >= contrast(fill, rgb('#0f1b2d')) ? '#ffffff' : '#0f1b2d';
      return {name: h.ticker || h.name, value: h.value, h, itemStyle: {color: `rgb(${fill})`},
              label: {formatter: `{b|${h.ticker || h.name}}\n{p|${tileText(h.pct)}}`, rich: {b: {color: ink, fontSize: 14, fontWeight: 700, lineHeight: 20}, p: {color: ink, fontSize: 12, lineHeight: 18}}}};
    });
    return {textStyle: f.textStyle, animation: f.animation, aria: f.aria,
            tooltip: {...f.tooltip, trigger: 'item', formatter: (p) => { const h = p.data.h; return `<div style="margin-bottom:6px"><b>${esc(h.ticker)}</b> · ${esc(h.name)}</div>`
              + line(tr('Value'), `${money(h.value, cur)} (${num(h.value / sum * 100, 1)} % ${tr('of positions')})`) + line(tr('P&L'), `${num(h.pnl, 2, true)} ${cur} · ${pctText(h.pct)}`)
              + line(tr('Quantity'), num(h.quantity, 4)) + line(tr('Avg price'), num(h.average_price, 2)) + line(tr('Last price'), num(h.last_price, 2)) + (h.isin ? line('ISIN', h.isin) : ''); }},
            series: [{type: 'treemap', left: 0, right: 0, top: 0, bottom: 0, roam: false, nodeClick: false, breadcrumb: {show: false}, squareRatio: 1,
                      itemStyle: {borderColor: t.surface, borderWidth: 2, gapWidth: 2, borderRadius: 8},
                      label: {show: true, position: 'insideTopLeft', padding: [7, 8], overflow: 'truncate'}, data: tiles}]};
  }, Math.max(data.height - 40, 340));

  // Heatmap / table switch
  const views = document.querySelectorAll('[data-view]');
  document.getElementById('view-switch').addEventListener('click', (e) => {
    const b = e.target.closest('[data-view]');
    if (!b) return;
    views.forEach((x) => {
      const on = x === b;
      x.setAttribute('aria-pressed', String(on));
      x.classList.toggle('off', !on);
      document.getElementById('view-' + x.dataset.view).hidden = !on;
    });
  });
})();
