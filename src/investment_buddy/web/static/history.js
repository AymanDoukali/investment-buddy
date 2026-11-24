// Draws the History page from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const data = JSON.parse(document.getElementById('history-data').textContent);
  const colors = data.colors;
  const options = {responsive: true, displaylogo: false, showSendToCloud: false};
  const narrow = window.innerWidth < 700;
  const layout = (yTitle) => ({
    height: narrow ? 320 : data.height, margin: {t: 8, r: 8, b: 48, l: narrow ? 56 : 70}, hovermode: 'x unified',
    font: {family: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif', size: 13, color: '#1f2933'},
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    legend: {orientation: 'h', y: -0.2}, xaxis: {type: 'date', gridcolor: '#eef1f5', nticks: narrow ? 4 : 8},
    yaxis: {title: narrow ? undefined : yTitle, gridcolor: '#eef1f5'},
  });
  const xs = (points) => points.map((p) => p.t);
  const ys = (points, key) => points.map((p) => p[key]);

  // Total value (Portfolio page): IG's daily series, our snapshots, cumulative deposits. A null breaks the line (a day without data).
  if (data.total) {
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
  }
  if (!data.positions) return;

  // Price of one position, at each snapshot (History page).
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
    const priced = item ? item.points.filter((p) => p.price !== null) : [];
    if (!item || (!priced.length && !item.steps.length)) {
      Plotly.purge(target);
      target.textContent = 'No snapshot and no order for this instrument.';
      return;
    }
    target.textContent = '';
    const traces = [];
    // The price exists only where we have snapshots: without any, the chart keeps the average cost and the quantity.
    if (priced.length) {
      traces.push({name: 'Price (our snapshots)', x: xs(item.points), y: ys(item.points, 'price'), mode: 'lines+markers',
                   line: {color: colors.price}, marker: {color: colors.price}, connectgaps: false});
      traces.push({name: 'Average price (IG, tax not included)', x: xs(item.points), y: ys(item.points, 'avg'), mode: 'lines',
                   line: {color: colors.average_price, dash: 'dash'}, connectgaps: false});
    }
    if (item.steps.length) {
      traces.push({name: 'Average cost (rebuilt, tax included)', x: xs(item.steps), y: ys(item.steps, 'avg'), mode: 'lines',
                   line: {color: colors.average_cost, shape: 'hv', width: 3}, connectgaps: false});
      traces.push({name: 'Quantity held', x: xs(item.steps), y: ys(item.steps, 'qty'), mode: 'lines', yaxis: 'y2',
                   line: {color: colors.quantity, shape: 'hv'}, connectgaps: false});
    }
    // The price derived from your movements: what you paid (or received) per unit at each order, joined in time order.
    const priced_orders = item.orders.filter((o) => o.unit !== null);
    if (priced_orders.length) {
      traces.push({name: 'Price at your orders (derived)', x: xs(priced_orders), y: ys(priced_orders, 'unit'), mode: 'lines',
                   line: {color: colors.price, width: 1}, hoverinfo: 'skip'});
    }
    for (const [side, symbol, color] of [['BUY', 'triangle-up', colors.buy], ['SELL', 'triangle-down', colors.sell]]) {
      const orders = item.orders.filter((o) => o.side === side && o.unit !== null);
      if (orders.length) {
        traces.push({name: side === 'BUY' ? 'Buys (price paid)' : 'Sells (price received)', x: xs(orders), y: ys(orders, 'unit'),
                     mode: 'markers', marker: {symbol, color, size: 9}, text: orders.map((o) => `${o.size} units`), hoverinfo: 'text+y'});
      }
    }
    const base = layout(data.currency);
    base.yaxis2 = {title: 'Quantity', overlaying: 'y', side: 'right', showgrid: false, rangemode: 'tozero'};
    Plotly.newPlot(target, traces, base, options);
  };
  select.value = data.positions.default;
  select.addEventListener('change', drawPrice);
  drawPrice();
})();
