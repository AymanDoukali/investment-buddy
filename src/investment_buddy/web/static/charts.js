// Shared by the pages with charts (ECharts, served locally): theme tokens, formats, one mount helper, the period buttons.
// Display only: no value is computed here beyond the date bounds of a period button.
window.Charts = (() => {
  const root = document.documentElement;
  const css = (name) => getComputedStyle(root).getPropertyValue(name).trim();
  const theme = () => (root.dataset.theme === 'dark' ? 'dark' : 'light');
  const narrow = () => window.innerWidth < 700;
  const tokens = () => ({ink: css('--ink'), muted: css('--muted'), line: css('--line'), surface: css('--surface')});
  const locale = document.documentElement.lang === 'fr' ? 'fr-FR' : 'en-GB'; // numbers and dates as in the tables of the page (formats.py)
  const nf = (d) => new Intl.NumberFormat(locale, {minimumFractionDigits: d, maximumFractionDigits: d});
  const compact = new Intl.NumberFormat(locale, {notation: 'compact', maximumFractionDigits: 1});
  const num = (v, d = 1, sign = false) => (v == null || v === '' ? 'n/a' : (sign && Number(v) > 0 ? '+' : '') + nf(d).format(Number(v)));
  const money = (v, cur, d = 2) => (v == null ? '–' : nf(d).format(Number(v)) + (cur ? ' ' + cur : ''));
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const ms = (t) => Date.parse(String(t).replace(' ', 'T'));
  const pts = (arr, key = 'y') => arr.map((p) => [p.t, p[key]]); // a null value breaks the line: a day without data
  const rgba = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`; };
  const fade = (hex, a = 0.22) => ({type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{offset: 0, color: rgba(hex, a)}, {offset: 1, color: rgba(hex, 0)}]});
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;

  // Axes, legend, tooltip frame and fonts that follow the page theme.
  const frame = (t) => ({
    animation: !reduce, animationDuration: 500, aria: {enabled: true},
    textStyle: {fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', fontSize: 13, color: t.ink},
    legend: {top: 0, left: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 4, itemGap: 18, textStyle: {color: t.muted}, inactiveColor: t.line},
    tooltip: {trigger: 'axis', confine: true, backgroundColor: t.surface, borderColor: t.line, borderWidth: 1, padding: [10, 12],
              textStyle: {color: t.ink, fontSize: 13}, extraCssText: 'border-radius:10px;box-shadow:0 8px 24px rgba(0,0,0,.18)',
              axisPointer: {type: 'line', lineStyle: {color: t.muted, type: 'dashed'}}},
  });
  const timeAxis = (t, extra = {}) => ({type: 'time', axisLine: {lineStyle: {color: t.line}}, axisTick: {show: false}, splitLine: {show: false},
                                         axisLabel: {color: t.muted, hideOverlap: true}, ...extra});
  const valueAxis = (t, extra = {}) => ({type: 'value', scale: true, axisLine: {show: false}, axisTick: {show: false},
                                          axisLabel: {color: t.muted, formatter: (v) => compact.format(v)}, splitLine: {lineStyle: {color: t.line}}, ...extra});

  // One row per series at the hovered date: name and value, the date as a header (with the time when the points have one).
  const plainNumber = new Intl.NumberFormat(locale, {maximumFractionDigits: 6});
  const axisTip = (cur, d = 2, plain = []) => (params) => {
    const list = (Array.isArray(params) ? params : [params]).filter((p) => p.value && p.value[1] != null);
    if (!list.length) return '';
    const when = new Date(list[0].axisValue);
    const timed = String(list[0].value[0]).length > 10;
    const head = when.toLocaleDateString(locale, {day: 'numeric', month: 'short', year: 'numeric'})
      + (timed ? ' ' + when.toLocaleTimeString(locale, {hour: '2-digit', minute: '2-digit'}) : '');
    const rows = list.map((p) => `<div style="display:flex;justify-content:space-between;gap:20px"><span>${p.marker}${esc(p.seriesName)}</span>`
      + `<b style="font-variant-numeric:tabular-nums">${plain.includes(p.seriesName) ? plainNumber.format(p.value[1]) : money(p.value[1], cur, d)}${p.value[2] != null ? ' · ' + esc(p.value[2]) : ''}</b></div>`).join('');
    return `<div style="margin-bottom:6px;opacity:.7">${head}</div>${rows}`;
  };

  // Draws `build(tokens, 'light'|'dark')` in the element and redraws on a theme change or when the screen crosses the narrow mark.
  const mount = (id, build, height) => {
    const el = document.getElementById(id);
    let wasNarrow = narrow();
    el.style.height = (wasNarrow ? Math.min(height, 340) : height) + 'px';
    const chart = echarts.init(el);
    const draw = () => chart.setOption(build(tokens(), theme()), true);
    draw();
    new ResizeObserver(() => chart.resize()).observe(el);
    document.addEventListener('themechange', draw);
    window.addEventListener('resize', () => {
      if (narrow() === wasNarrow) return;
      wasNarrow = narrow();
      el.style.height = (wasNarrow ? Math.min(height, 340) : height) + 'px';
      chart.resize();
      draw();
    });
    return {chart, redraw: draw};
  };

  // Period buttons (1M, 3M, 6M, YTD, All): they zoom the chart on the last date of `times`; the pressed button follows the real zoom.
  const bindRange = (chart, group, times) => {
    const stamps = times.map(ms).filter(Number.isFinite);
    if (!group || !stamps.length) return;
    const first = Math.min(...stamps), last = Math.max(...stamps);
    const buttons = [...group.querySelectorAll('[data-range]')];
    const fromOf = (key) => {
      const end = new Date(last);
      if (key === 'ytd') return new Date(end.getFullYear(), 0, 1).getTime();
      if (key === 'all') return first;
      end.setMonth(end.getMonth() - parseInt(key, 10));
      return end.getTime();
    };
    const press = (button) => buttons.forEach((b) => { b.setAttribute('aria-pressed', String(b === button)); b.classList.toggle('off', b !== button); });
    let current = null;
    group.addEventListener('click', (e) => {
      const b = e.target.closest('[data-range]');
      if (!b) return;
      current = {type: 'dataZoom', startValue: Math.max(fromOf(b.dataset.range), first), endValue: last};
      chart.dispatchAction(current);
      press(b);
    });
    chart.on('datazoom', () => {
      const z = chart.getOption().dataZoom[0];
      current = {type: 'dataZoom', startValue: z.startValue, endValue: z.endValue};
      press(buttons.find((b) => Math.abs(Math.max(fromOf(b.dataset.range), first) - z.startValue) < 864e5 && Math.abs(last - z.endValue) < 864e5));
    });
    // a theme redraw resets the zoom: put it back
    document.addEventListener('themechange', () => { if (current) chart.dispatchAction(current); });
  };

  // The dataZoom the period buttons drive; the slider is only drawn on wide screens.
  const zoom = (t) => [{type: 'slider', show: !narrow(), height: 22, bottom: 4, brushSelect: false, borderColor: t.line, fillerColor: 'rgba(120,140,170,.18)',
                        textStyle: {color: t.muted}, dataBackground: {lineStyle: {color: t.line}, areaStyle: {color: t.line}}, handleSize: '90%'}];

  return {theme, narrow, tokens, money, num, esc, ms, pts, rgba, fade, frame, timeAxis, valueAxis, axisTip, mount, bindRange, zoom};
})();
