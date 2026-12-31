import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createChart, CrosshairMode } from 'lightweight-charts';
import { sma } from '../../utils/indicators';
import { BJ, DAY, clock, dateOf, price, startOfDay } from './levels';

const averages = [
  { period: 30, color: '#ffc857' },
  { period: 250, color: '#b59aff' },
];

class DailyBands {
  constructor() {
    this.spans = [];
    this.views = [{ zOrder: () => 'bottom', renderer: () => this }];
  }

  paneViews() { return this.views; }
  updateAllViews() {}

  setData(entries, bars, step, showSecond, selected) {
    this.spans = entries.map((entry, index) => ({
      from: (entry.time - bars[0].time) / step - 0.5,
      to: (Math.min(entry.until ?? startOfDay(entry.time) + DAY, entries[index + 1]?.time ?? Infinity) - bars[0].time) / step - 0.5,
      active: entry.time === selected,
      zones: entry.zones.filter(([name]) => showSecond || !name.startsWith('第二')),
    }));
    this.requestUpdate();
  }

  attached({ chart, series, requestUpdate }) {
    this.chart = chart;
    this.series = series;
    this.requestUpdate = requestUpdate;
  }

  autoscaleInfo(start, end) {
    const prices = this.spans.filter(s => s.to >= start && s.from <= end)
      .flatMap(s => s.zones.flatMap(([, low, high]) => [low, high]));
    if (!prices.length) return null;
    return { priceRange: { minValue: Math.min(...prices), maxValue: Math.max(...prices) } };
  }

  draw(target) {
    const scale = this.chart.timeScale();
    const visible = scale.getVisibleLogicalRange();
    if (!visible) return;
    target.useMediaCoordinateSpace(({ context: ctx }) => {
      // lightweight-charts v4 only converts integer indices. Interpolate intrabar publication times.
      const origin = scale.logicalToCoordinate(0);
      const spacing = scale.logicalToCoordinate(1) - origin;
      for (const span of this.spans) {
        if (span.to < visible.from || span.from > visible.to) continue;
        const x = origin + span.from * spacing;
        const width = (span.to - span.from) * spacing;
        if (width <= 0) continue;
        for (const [name, low, high] of span.zones) {
          const color = name.endsWith('压力') ? '#ff7184' : '#20d7ab';
          const top = this.series.priceToCoordinate(high);
          const bottom = this.series.priceToCoordinate(low);
          ctx.fillStyle = color + (span.active ? '40' : '1f');
          ctx.fillRect(x, top, width, bottom - top);
          ctx.strokeStyle = color + (span.active ? 'ee' : '89');
          ctx.setLineDash(name.startsWith('第二') ? [4, 3] : []);
          ctx.beginPath();
          for (const y of [top, bottom]) {
            ctx.moveTo(x, y);
            ctx.lineTo(x + width, y);
          }
          ctx.stroke();
          if (span.active && width > 110) {
            ctx.fillStyle = color;
            ctx.font = '12px sans-serif';
            ctx.fillText(name + ' ' + price(high), x + 4, top - 5);
          }
        }
      }
    });
  }
}

export default function ZoneChart({ bars, prior, entries, selected, step, showSecond, onPick }) {
  const host = useRef(null);
  const api = useRef(null);
  const [hover, setHover] = useState(null);
  const values = useMemo(() => {
    // 只用更早的同周期收盘价预热均线，保持图中 K 线索引不变。
    const earlier = prior?.filter(b => b.time < bars[0].time).slice(-249) ?? [];
    const closes = earlier.concat(bars).map(b => b.close);
    return averages.map(({ period }) => sma(closes, period).slice(earlier.length));
  }, [bars, prior]);

  useEffect(() => {
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { background: { color: '#101419' }, textColor: '#9daab9' },
      grid: { vertLines: { color: '#1b232c' }, horzLines: { color: '#20272f' } },
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: { timeVisible: true, secondsVisible: false, minBarSpacing: 0.1 },
      localization: { locale: 'zh-CN' },
    });
    const series = chart.addCandlestickSeries({
      upColor: '#21c39f', downColor: '#ef6476', borderVisible: false,
      wickUpColor: '#21c39f', wickDownColor: '#ef6476', priceLineVisible: false,
      lastValueVisible: false,
    });
    const bands = new DailyBands();
    series.attachPrimitive(bands);
    const lines = averages.map(({ color }) => chart.addLineSeries({
      color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
    }));
    chart.subscribeCrosshairMove(p => setHover(p.seriesData.has(series) ? p.logical : null));
    api.current = { chart, series, bands, lines };
    return () => chart.remove();
  }, []);

  useEffect(() => {
    const candles = bars.map(b => ({ ...b, time: b.time + BJ }));
    api.current.series.setData(candles);
    api.current.lines.forEach((line, i) => {
      line.setData(candles.map(({ time }, j) => {
        const value = values[i][j];
        return value == null ? { time } : { time, value };
      }));
    });
    setHover(null);
  }, [bars, values]);

  useEffect(() => {
    const { bands, chart } = api.current;
    bands.setData(entries, bars, step, showSecond, selected.time);
    const pick = p => {
      if (!p.point) return;
      const scale = chart.timeScale();
      const origin = scale.logicalToCoordinate(0);
      const position = (p.point.x - origin) / (scale.logicalToCoordinate(1) - origin);
      const time = bars[0].time + (position + 0.5) * step;
      const entry = entries.findLast(e => e.time <= time && time < (e.until ?? startOfDay(e.time) + DAY));
      if (entry) onPick(entry.time);
    };
    chart.subscribeClick(pick);
    return () => chart.unsubscribeClick(pick);
  }, [bars, entries, selected, step, showSecond, onPick]);

  const origin = bars[0].time;
  function focusDay() {
    const center = ((selected.until === selected.time + DAY ? selected.time : startOfDay(selected.time)) - origin) / step;
    const size = DAY / step;
    api.current.chart.timeScale().setVisibleLogicalRange({
      from: center - size * 4, to: center + size * 1.35,
    });
  }
  useEffect(focusDay, [origin, selected.time, step]);

  const index = bars[hover] ? hover : bars.length - 1;
  const bar = bars[index];
  return <>
    <div className="lt-ohlc">
      <button onClick={focusDay}>定位所选日</button>
      <span>{hover == null ? '末根 ' : ''}{dateOf(bar.time)} {clock(bar.time)}</span>
      <span>开 {price(bar.open)}</span><span>高 {price(bar.high)}</span>
      <span>低 {price(bar.low)}</span><span>收 {price(bar.close)}</span>
      {averages.map(({ period, color }, i) => <span key={period} style={{ color }}>
        MA{period} {values[i][index] == null ? '—' : price(values[i][index])}
      </span>)}
    </div>
    <div className="lt-chart" ref={host} />
  </>;
}
