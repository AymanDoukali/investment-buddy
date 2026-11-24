// Draws the Performance chart from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const data = JSON.parse(document.getElementById('performance-data').textContent);
  const c = data, colors = c.colors; // the embedded JSON is the chart itself
  const xs = (points) => points.map((p) => p.t), ys = (points) => points.map((p) => p.y);
  const traces = [
    {name: 'Money in (cumulative)', x: xs(c.money_in), y: ys(c.money_in), mode: 'lines', line: {color: colors.deposits, shape: 'hv', dash: 'dash'}},
    {name: 'Your portfolio (IG daily value)', x: xs(c.portfolio), y: ys(c.portfolio), mode: 'lines', line: {color: colors.portfolio, width: 3}},
  ];
  c.shadows.forEach((s, i) => {
    traces.push({name: 'Shadow ' + s.symbol, x: xs(s.chart), y: ys(s.chart), mode: 'lines', line: {color: colors['shadow_' + (i + 1)]}});
  });
  Plotly.newPlot('value-chart', traces, {
    height: c.height, margin: {t: 20, r: 20, b: 40, l: 70}, hovermode: 'x unified',
    legend: {orientation: 'h', y: -0.15}, xaxis: {type: 'date'}, yaxis: {title: c.currency},
  }, {responsive: true, displaylogo: false, showSendToCloud: false});
})();
