// Draws the History page from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const data = JSON.parse(document.getElementById('history-data').textContent);
  const colors = data.colors;
  const options = {responsive: true, displaylogo: false, showSendToCloud: false};
  const layout = (yTitle) => ({
    height: data.height, margin: {t: 20, r: 20, b: 40, l: 70}, hovermode: 'x unified',
    legend: {orientation: 'h', y: -0.15}, xaxis: {type: 'date'}, yaxis: {title: yTitle},
  });
  const xs = (points) => points.map((p) => p.t);
  const ys = (points, key) => points.map((p) => p[key]);

  // Total value: IG's daily series, our snapshots, cumulative deposits. A null breaks the line (a day without data).
  const total = data.total;
  const traces = [];
  if (total.ig_daily.length) {
    traces.push({name: 'IG daily total value', x: xs(total.ig_daily), y: ys(total.ig_daily, 'y'), mode: 'lines',
                 line: {color: colors.ig_daily}, connectgaps: false});
  }
  if (total.snapshots.length) {
    traces.push({name: 'Our snapshots', x: xs(total.snapshots), y: ys(total.snapshots, 'y'), mode: 'lines+markers',
                 line: {color: colors.snapshots}, marker: {color: colors.snapshots}, connectgaps: false});
  }
  if (total.deposits.length) {
    traces.push({name: 'Deposits (cumulative, as you classified them)', x: xs(total.deposits), y: ys(total.deposits, 'y'),
                 mode: 'lines', line: {color: colors.deposits, shape: 'hv'}});
  }
  Plotly.newPlot('total-chart', traces, layout(data.currency), options);

  // Price of one position, at each snapshot.
  const select = document.getElementById('position-select');
  const instruments = data.positions.instruments;
  for (const item of instruments) {
    const option = document.createElement('option');
    option.value = item.id;
    option.textContent = item.label;
    select.appendChild(option);
  }
  const drawPrice = () => {
    const item = instruments.find((i) => i.id === select.value);
    const target = document.getElementById('price-chart');
    if (!item || item.points.filter((p) => p.price !== null).length < 2) {
      Plotly.purge(target);
      target.textContent = 'At least 2 snapshots are needed to draw a price.';
      return;
    }
    target.textContent = '';
    Plotly.newPlot(target, [
      {name: 'Price', x: xs(item.points), y: ys(item.points, 'price'), mode: 'lines+markers',
       line: {color: colors.price}, marker: {color: colors.price}, connectgaps: false},
      {name: 'Average purchase price', x: xs(item.points), y: ys(item.points, 'avg'), mode: 'lines',
       line: {color: colors.average_price, dash: 'dash'}, connectgaps: false},
    ], layout(data.currency), options);
  };
  select.value = data.positions.default;
  select.addEventListener('change', drawPrice);
  drawPrice();
})();
