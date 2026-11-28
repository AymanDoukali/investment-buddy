// Draws the daily-close chart of one watchlist instrument from the JSON embedded by the server. Display only.
(() => {
  const c = JSON.parse(document.getElementById('watch-data').textContent);
  const {pts, fade, frame, timeAxis, valueAxis, axisTip, zoom} = Charts;

  const {chart} = Charts.mount('close-chart', (t, mode) => {
    const color = c.colors[mode].price, f = frame(t);
    return {...f, legend: {show: false}, grid: {top: 16, left: 4, right: 16, bottom: 44, containLabel: true},
            tooltip: {...f.tooltip, formatter: axisTip(c.currency)}, xAxis: timeAxis(t), yAxis: valueAxis(t), dataZoom: zoom(t),
            series: [{name: c.name, type: 'line', data: pts(c.chart), showSymbol: false, lineStyle: {width: 2, color}, itemStyle: {color}, areaStyle: {color: fade(color)}}]};
  }, c.height);
  Charts.bindRange(chart, document.getElementById('close-range'), c.chart.map((p) => p.t));
})();
