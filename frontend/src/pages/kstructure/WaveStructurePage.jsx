import React, { useEffect, useRef, useState } from 'react';
import { createChart, LineStyle } from 'lightweight-charts';
import WavePaperAccount from './WavePaperAccount';

const palette = { impulse: '#56a8ff', correction: '#ffbd69', buy: '#24d6ac', sell: '#ff7380' };
const labels = ['起点', '主浪终点', 'A', 'B', 'C', 'D', 'E'];
const price = n => n.toFixed(2);
const stamp = ms => new Date(ms).toISOString().slice(0, 16).replace('T', ' ');

function orderMarkers(trade, active) {
  const long = trade.side > 0;
  return [[trade.entryTime, long ? '开多' : '开空', trade.entry, long],
    [trade.exitTime, long ? '平多' : '平空', trade.exit, !long]].map(([time, label, value, buy]) => ({
    time: time / 1000, position: buy ? 'belowBar' : 'aboveBar', shape: buy ? 'arrowUp' : 'arrowDown',
    color: buy ? palette.buy : palette.sell, size: active ? 1 : .65,
    text: active ? `${label} ${price(value)}` : undefined,
  }));
}

function WaveChart({ data, selected }) {
  const host = useRef(null);
  const api = useRef(null);
  const [hover, setHover] = useState('');
  const reset = () => api.current?.timeScale().fitContent();
  const showExit = () => {
    const index = data.candles.findIndex(bar => bar.time === selected.exitTime / 1000);
    api.current?.timeScale().setVisibleLogicalRange({ from: Math.max(0, index - 45), to: index + 15 });
  };

  useEffect(() => {
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { background: { color: '#10161c' }, textColor: '#abb8c4' },
      grid: { vertLines: { color: '#202a31' }, horzLines: { color: '#202a31' } },
      timeScale: { timeVisible: true, secondsVisible: false },
      localization: { locale: 'zh-CN' },
    });
    api.current = chart;
    const candles = chart.addCandlestickSeries({ upColor: '#20b99b', downColor: '#ed6376',
      borderVisible: false, wickUpColor: '#20b99b', wickDownColor: '#ed6376' });
    candles.setData(data.candles);
    chart.subscribeCrosshairMove(event => {
      const bar = event.seriesData.get(candles);
      setHover(bar ? `${stamp(bar.time * 1000)} UTC　开 ${price(bar.open)}　高 ${price(bar.high)}　低 ${price(bar.low)}　收 ${price(bar.close)}` : '');
    });

    const lo = data.candles[0].time;
    const hi = data.candles.at(-1).time;
    const markers = data.trades.flatMap(trade => orderMarkers(trade, trade === selected));
    if (selected) {
      const points = selected.points.map(point => ({ time: point.time / 1000, value: point.price }));
      for (const [line, color] of [[points.slice(0, 2), palette.impulse], [points.slice(1), palette.correction]]) {
        chart.addLineSeries({ color, lineWidth: 2, pointMarkersVisible: true, pointMarkersRadius: 3,
          lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false }).setData(line);
      }
      const long = selected.side > 0;
      markers.push(...points.map(({ time }, index) => ({
        time, shape: 'circle', position: (index % 2 === 1) === long ? 'aboveBar' : 'belowBar',
        text: labels[index], color: index < 2 ? palette.impulse : palette.correction, size: .6,
      })));
      markers.push({ time: selected.confirmBar / 1000, shape: 'square',
        position: long ? 'aboveBar' : 'belowBar', text: 'E 确认', color: palette.correction, size: .7 });
      for (const [title, value, color] of [['止损', selected.stop, palette.sell], ['目标', selected.target, palette.buy]]) {
        candles.createPriceLine({ price: value, title, color, lineWidth: 1, lineStyle: LineStyle.Dashed });
      }
      const visible = data.candles.findIndex(bar => bar.time === points[0].time);
      const entry = data.candles.findIndex(bar => bar.time === selected.entryTime / 1000);
      const exit = data.candles.findIndex(bar => bar.time === selected.exitTime / 1000);
      const last = exit - visible <= 160 ? exit : entry;
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, visible - 14), to: last + 15 });
    } else {
      chart.timeScale().fitContent();
    }
    candles.setMarkers(markers.filter(marker => marker.time >= lo && marker.time <= hi)
      .sort((a, b) => a.time - b.time));
    return () => { api.current = null; chart.remove(); };
  }, [data, selected]);

  return <section className="ks-chart">
    <header><h3>{data.symbol} · 15 分钟</h3><div className="ks-tools">
      {selected && <button onClick={showExit}>定位平仓</button>}
      <button onClick={reset}>全览当前区间</button>
    </div></header>
    <small>{hover || 'UTC　蓝线 主浪　橙线 A–E 调整　↑ 买入 / 平空　↓ 卖出 / 平多'}</small>
    <div ref={host} style={{ height: 'clamp(340px, 53vh, 620px)' }} aria-label={`${data.symbol} 十五分钟浪形和模拟成交 K 线图`} />
    {selected && <footer>
      <small>E 点确认 {stamp(selected.entryTime)} UTC · 同一时刻进入下一根 K 线，按开盘价模拟成交。</small>
      <small>仓位权重 {(selected.weight * 100).toFixed(2)}%{selected.flags.length > 0 && ` · ${selected.flags.join('、')}`}</small>
    </footer>}
  </section>;
}

export default function WaveStructurePage() {
  const [symbol, setSymbol] = useState('ETHUSDT');
  const [draft, setDraft] = useState('ETHUSDT');
  const [data, setData] = useState(null);
  const [requested, setRequested] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [status, setStatus] = useState({ busy: true, error: '' });
  const chooseSymbol = value => {
    const code = value.trim().toUpperCase();
    const next = code.endsWith('USDT') ? code : `${code}USDT`;
    setDraft(next);
    setRequested(null);
    setSymbol(next);
    setAttempt(n => n + 1);
  };

  useEffect(() => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort('timeout'), 12000);
    setStatus({ busy: true, error: '' });
    const query = new URLSearchParams({ symbol });
    if (requested) {
      query.set('trade', requested.trade);
      if (requested.snapshot !== null) query.set('snapshot', requested.snapshot);
    }
    fetch(`/api/eth-wave/history?${query}`, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) {
          const body = await response.json().catch(() => null);
          throw new Error(typeof body?.detail === 'string' ? body.detail : '历史行情请求失败');
        }
        return response.json();
      })
      .then(payload => {
        if (!controller.signal.aborted) {
          setData(payload);
          setStatus({ busy: false, error: '' });
        }
      })
      .catch(error => {
        if (!controller.signal.aborted || controller.signal.reason === 'timeout') {
          setStatus({ busy: false, error: controller.signal.aborted ? '行情请求超时，请重试。' : error.message });
        }
      })
      .finally(() => clearTimeout(timeout));
    return () => { clearTimeout(timeout); controller.abort(); };
  }, [symbol, requested, attempt]);

  const index = data?.trades.findIndex(trade => trade.entryTime === data.selected) ?? -1;
  const selected = index >= 0 ? data.trades[index] : null;
  const locate = trade => setRequested({ trade, snapshot: data.snapshot });
  const visible = data?.symbol === symbol;

  return <div className="ks"><div className="ks-wrap">
    <header><div className="ks-title"><h2>浪形结构</h2><strong>历史回放</strong></div>
      {visible && <span>{data.source} · {stamp(data.start)} 至 {stamp(data.end)} UTC</span>}
    </header>
    <section>
      <form className="ks-tools" onSubmit={event => { event.preventDefault(); chooseSymbol(draft); }}>
        <label htmlFor="wave-symbol">交易对</label>
        <input id="wave-symbol" value={draft} onChange={event => setDraft(event.target.value)}
          required pattern="[A-Za-z0-9]+" maxLength={24} placeholder="例如 SOLUSDT" autoComplete="off"
          style={{ maxWidth: '100%', width: 145, padding: '7px 11px', color: 'var(--text)', background: '#191b1e', border: '1px solid #303338', borderRadius: 6 }} />
        <button type="submit">查看</button>
        {['ETHUSDT', 'BTCUSDT'].map(code => <button type="button" key={code} aria-pressed={symbol === code}
          onClick={() => chooseSymbol(code)}>{code}</button>)}
      </form>
    </section>
    <WavePaperAccount key={symbol} symbol={symbol} />
    {status.busy && <small role="status">加载 {symbol} 浪形与成交…</small>}
    {status.error && <section role="alert">{status.error} <button onClick={() => chooseSymbol(symbol)}>重新加载</button></section>}
    {visible && <>
      <section className="ks-tools">
        <label>定位成交<select aria-label="定位模拟成交" value={data.selected ?? ''} disabled={status.busy || !data.trades.length}
          onChange={event => locate(Number(event.target.value))}>
          {!data.trades.length && <option value="">暂无成交</option>}
          {data.trades.map(trade => <option value={trade.entryTime} key={trade.entryTime}>
            {stamp(trade.entryTime)} · {trade.side > 0 ? '开多' : '开空'}
          </option>)}
        </select></label>
        <button disabled={status.busy || index < 0 || index + 1 >= data.trades.length} onClick={() => locate(data.trades[index + 1].entryTime)}>更早</button>
        <button disabled={status.busy || index <= 0} onClick={() => locate(data.trades[index - 1].entryTime)}>较新一笔</button>
      </section>
      <WaveChart key={`${data.symbol}-${data.selected}`} data={data} selected={selected} />
      {selected && <section>
        <header><h3>所选模拟成交</h3><span>单边手续费 5 bp、滑点 2 bp · 未计资金费</span></header>
        <div className="ks-scroll"><table>
          <thead><tr>{['方向', '开仓 UTC', '开仓价', '平仓 K 线 UTC', '平仓价', '平仓原因', '账户净变动'].map(label => <th key={label}>{label}</th>)}</tr></thead>
          <tbody><tr><td>{selected.side > 0 ? '多' : '空'}</td><td>{stamp(selected.entryTime)}</td><td>{price(selected.entry)}</td>
            <td>{stamp(selected.exitTime)}</td><td>{price(selected.exit)}</td><td>{selected.reason}</td>
            <td className={selected.gain < 0 ? 'loss' : 'up'}>{(selected.gain * 100).toFixed(2)}%</td></tr></tbody>
        </table></div>
      </section>}
    </>}
  </div></div>;
}
