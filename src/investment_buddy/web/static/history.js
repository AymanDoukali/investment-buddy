// Draws the price of one position (History page) from the JSON embedded by the server. No value is computed here, only displayed.
(() => {
  const data = JSON.parse(document.getElementById('history-data').textContent);
  const cur = data.currency;
  const {pts, money, ms, fade, frame, timeAxis, valueAxis, axisTip, narrow} = Charts;
  const select = document.getElementById('position-select'); // absent on the page of one stock: its only instrument is the default
  const instruments = data.positions.instruments;
  const current = () => (select ? select.value : data.positions.default);
  if (select) {
    for (const item of instruments) {
      const option = document.createElement('option');
      option.value = item.id;
      option.textContent = item.label;
      select.appendChild(option);
    }
    select.value = data.positions.default;
  }

  // beside the list: the page of the stock, which has the same chart with the advice and the position (instruments with no ISIN have none)
  const link = document.getElementById('stock-link');
  const syncLink = () => {
    const item = instruments.find((i) => i.id === current());
    if (!link) return;
    link.hidden = !(item && item.isin);
    if (item && item.isin) link.href = '/stock/' + item.isin;
  };
  syncLink();
  if (select) select.addEventListener('change', syncLink);

  const {redraw} = Charts.mount('price-chart', (t, mode) => {
    const colors = data.colors[mode], f = frame(t);
    const item = instruments.find((i) => i.id === current());
    const priced = item ? item.points.filter((p) => p.price !== null) : [];
    if (!item || (!priced.length && !item.steps.length)) {
      return {textStyle: f.textStyle, title: {text: tr('No snapshot and no order for this instrument.'), left: 'center', top: 'middle', textStyle: {color: t.muted, fontSize: 14, fontWeight: 'normal'}}};
    }
    // Both panels share one time range, or the two axes would not line up.
    const times = [...item.points, ...item.steps, ...item.orders].map((p) => ms(p.t));
    const range = {min: Math.min(...times), max: Math.max(...times)};
    const upper = {xAxisIndex: 0, yAxisIndex: 0}, lower = {xAxisIndex: 1, yAxisIndex: 1};
    const series = [];
    // The price exists only where we have snapshots: without any, the chart keeps the average cost and the quantity.
    if (priced.length) {
      series.push({...upper, name: tr('Price (our snapshots)'), type: 'line', data: pts(item.points, 'price'), symbolSize: 6, lineStyle: {width: 2.5, color: colors.price},
                   itemStyle: {color: colors.price}, areaStyle: {color: fade(colors.price, 0.15)}});
      series.push({...upper, name: tr('Average price (IG, tax not included)'), type: 'line', data: pts(item.points, 'avg'), showSymbol: false,
                   lineStyle: {width: 2, type: 'dashed', color: colors.average_price}, itemStyle: {color: colors.average_price}});
    }
    if (item.steps.length) {
      series.push({...upper, name: tr('Average cost (rebuilt, tax included)'), type: 'line', step: 'end', data: pts(item.steps, 'avg'), showSymbol: false,
                   lineStyle: {width: 3, color: colors.average_cost}, itemStyle: {color: colors.average_cost}});
    }
    // The price derived from your movements: what you paid (or received) per unit at each order, joined in time order.
    const unit = item.orders.filter((o) => o.unit !== null);
    if (unit.length) {
      series.push({...upper, name: tr('Price at your orders (derived)'), type: 'line', data: unit.map((o) => [o.t, o.unit]), showSymbol: false, silent: true,
                   lineStyle: {width: 1, color: colors.price, opacity: 0.6}, itemStyle: {color: colors.price}, tooltip: {show: false}});
      // Triangles up for buys, down for sells: the shape says it, the colour only repeats it.
      for (const [side, rotate, color, name] of [['BUY', 0, colors.buy, tr('Buy (price paid)')], ['SELL', 180, colors.sell, tr('Sell (price received)')]]) {
        const orders = unit.filter((o) => o.side === side);
        if (orders.length) {
          series.push({...upper, name, type: 'scatter', data: orders.map((o) => [o.t, o.unit, `${o.size} ${tr('units')}`]), symbol: 'triangle', symbolRotate: rotate,
                       symbolSize: 11, itemStyle: {color, borderColor: t.surface, borderWidth: 1.5}, z: 4});
        }
      }
    }
    // The quantity gets its own panel under the price: one axis per chart, never two scales on one.
    if (item.steps.length) {
      series.push({...lower, name: tr('Quantity held'), type: 'line', step: 'end', data: pts(item.steps, 'qty'), showSymbol: false,
                   lineStyle: {width: 2, color: colors.quantity}, itemStyle: {color: colors.quantity}, areaStyle: {color: fade(colors.quantity, 0.25)}});
    }
    const small = narrow();
    return {...f, legend: small ? {...f.legend, type: 'scroll'} : f.legend, grid: [{top: small ? 40 : 76, left: 4, right: 12, height: small ? '42%' : '50%', containLabel: true},
                         {top: small ? '72%' : '75%', left: 4, right: 12, bottom: 4, containLabel: true}],
            tooltip: {...f.tooltip, formatter: axisTip(cur, 2, [tr('Quantity held')]), axisPointer: {...f.tooltip.axisPointer, link: [{xAxisIndex: 'all'}]}},
            axisPointer: {link: [{xAxisIndex: 'all'}]},
            xAxis: [timeAxis(t, {...range, gridIndex: 0, axisLabel: {show: false}}), timeAxis(t, {...range, gridIndex: 1})],
            yAxis: [valueAxis(t, {gridIndex: 0}), valueAxis(t, {gridIndex: 1, scale: false, min: 0, splitNumber: 2, name: tr('Quantity'), nameTextStyle: {color: t.muted, align: 'left'}})],
            series};
  }, Math.round(data.height * 1.35));
  if (select) select.addEventListener('change', redraw);
})();
