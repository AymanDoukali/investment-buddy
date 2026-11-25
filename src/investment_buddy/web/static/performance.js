// Draws the Performance chart from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const c = JSON.parse(document.getElementById('performance-data').textContent); // the embedded JSON is the chart itself
  const {pts, money, fade, frame, timeAxis, valueAxis, axisTip, zoom, narrow} = Charts;
  const short = (symbol) => symbol.split(':').pop();

  const {chart} = Charts.mount('value-chart', (t, mode) => {
    const colors = c.colors[mode], f = frame(t);
    // The end labels name each line and give its last value; they push each other apart when two lines finish close together.
    const end = (name) => ({show: !narrow(), color: t.ink, fontWeight: 600, formatter: (p) => `${name} ${money(p.value[1], c.currency, 0)}`});
    const series = [
      {name: tr('Money in'), type: 'line', step: 'end', data: pts(c.money_in), showSymbol: false, lineStyle: {width: 2, type: 'dashed', color: colors.deposits},
       itemStyle: {color: colors.deposits}, endLabel: end(tr('In'))},
      {name: tr('Your portfolio'), type: 'line', data: pts(c.portfolio), showSymbol: false, lineStyle: {width: 3, color: colors.portfolio},
       itemStyle: {color: colors.portfolio}, areaStyle: {color: fade(colors.portfolio)}, endLabel: end(tr('You')), z: 3},
      ...c.shadows.map((s, i) => ({name: tr('Shadow') + ' ' + short(s.symbol), type: 'line', data: pts(s.chart), showSymbol: false,
        lineStyle: {width: 2, color: colors['shadow_' + (i + 1)]}, itemStyle: {color: colors['shadow_' + (i + 1)]}, endLabel: end(short(s.symbol))})),
    ].map((s) => ({...s, labelLayout: {moveOverlap: 'shiftY'}}));
    return {...f, grid: {top: narrow() ? 64 : 40, left: 4, right: narrow() ? 8 : 130, bottom: narrow() ? 4 : 44, containLabel: true},
            tooltip: {...f.tooltip, formatter: axisTip(c.currency)}, xAxis: timeAxis(t), yAxis: valueAxis(t), dataZoom: zoom(t), series};
  }, c.height);
  Charts.bindRange(chart, document.getElementById('value-range'), [...c.money_in, ...c.portfolio, ...c.shadows.flatMap((s) => s.chart)].map((p) => p.t));
})();
