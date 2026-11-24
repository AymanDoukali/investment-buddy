// Draws the Performance chart from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const c = JSON.parse(document.getElementById('performance-data').textContent); // the embedded JSON is the chart itself
  const colors = c.colors;
  const narrow = window.innerWidth < 700;
  const xs = (points) => points.map((p) => p.t), ys = (points) => points.map((p) => p.y);
  const short = (symbol) => symbol.split(':').pop();
  const traces = [
    {name: 'Money in', x: xs(c.money_in), y: ys(c.money_in), mode: 'lines', line: {color: colors.deposits, shape: 'hv', dash: 'dash', width: 2}},
    {name: 'Your portfolio', x: xs(c.portfolio), y: ys(c.portfolio), mode: 'lines', line: {color: colors.portfolio, width: 3}},
  ];
  c.shadows.forEach((s, i) => {
    traces.push({name: 'Shadow ' + short(s.symbol), x: xs(s.chart), y: ys(s.chart), mode: 'lines', line: {color: colors['shadow_' + (i + 1)], width: 2}});
  });
  Plotly.newPlot('value-chart', traces, {
    height: narrow ? 320 : c.height, margin: {t: 8, r: 8, b: 48, l: narrow ? 48 : 64}, hovermode: 'x unified',
    font: {family: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', size: 13, color: '#1f2933'},
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    legend: {orientation: 'h', y: -0.18},
    xaxis: {type: 'date', tickformat: '%b %Y', nticks: narrow ? 4 : 8, gridcolor: '#eef1f5', hoverformat: '%d %b %Y'},
    yaxis: {tickformat: ',.0f', ticksuffix: narrow ? '' : ' ' + c.currency, hoverformat: ',.2f', gridcolor: '#eef1f5', rangemode: 'tozero'},
  }, {responsive: true, displaylogo: false, showSendToCloud: false});
})();
