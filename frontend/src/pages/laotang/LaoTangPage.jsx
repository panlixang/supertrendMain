import React, { useEffect, useMemo, useState } from 'react';
import archive from './archive.json';
import { DAY, HOUR, clock, dateOf, estimates, fourHours, loadLive, price, schedule, startOfDay } from './levels';
import warmup from './warmup.json';
import daily from './daily.json';
import { factors, models, project, quoteHistory, completedDays, supportLevels, supportPairs, supportAverages } from './models';
import { priceLevels, nearestSupport } from './priceLevels';
import ZoneChart from './ZoneChart';
import './laotang.css';
import './trade.css';
import LaoTangTrade from './LaoTangTrade';

const history = archive.hours.map(([time, open, high, low, close]) => ({ time, open, high, low, close }));
const historical = { hours: history, entries: archive.reports };
const prior = warmup.map(([time, open, high, low, close]) => ({ time, open, high, low, close }));
const offline = { hours: history, entries: estimates(history, prior, daily) };
const quotes = quoteHistory(archive.reports, offline.entries);
const visibleModels = ['市场状态', '趋势支撑'];

export default function LaoTangPage() {
  const [mode, setMode] = useState('live');
  const [model, setModel] = useState(visibleModels[0]);
  const [live, setLive] = useState(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [selection, select] = useState(null);
  const [step, setStep] = useState(HOUR);
  const [second, setSecond] = useState(true);
  const usesQuotes = ['原价反推', '短线基准', '市场状态', '日线支撑', '趋势支撑'].includes(model);
  const needsDaily = model === '长周期' || usesQuotes;

  useEffect(() => {
    if (mode !== 'live') return;
    const controller = new AbortController();
    let timer;
    let cached = [];
    let cachedDaily;
    async function refresh() {
      const timeout = AbortSignal.timeout(needsDaily ? 25000 : 15000);
      try {
        const snapshot = await loadLive(AbortSignal.any([controller.signal, timeout]), cached, needsDaily, cachedDaily);
        if (controller.signal.aborted) return;
        cached = snapshot.prior;
        cachedDaily = snapshot.daily;
        setLive(snapshot);
        setError('');
      } catch {
        if (controller.signal.aborted) return;
        setError('币安永续行情更新失败');
      }
      // 对齐整分钟，整点后给行情服务留出两秒发布新 K 线。
      const delay = 60000 - ((Date.now() - 2000) % 60000);
      timer = setTimeout(refresh, delay);
    }
    refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [mode, retry, needsDaily]);

  const isLive = mode === 'live' && !!live;
  const estimating = mode === 'live';
  const { hours, entries: source } = estimating ? (live ?? offline) : historical;
  const entries = useMemo(() => estimating ? source.map(day => project(day, model, quotes)) : source,
    [source, model, estimating]);
  const bars = useMemo(() => step === HOUR ? hours : fourHours(hours), [hours, step]);
  const selected = entries.find(e => e.time === selection) ?? entries.at(-1);
  const quoteTime = selected.zones.find(z => z[0] === '第二压力')?.[5];
  const quote = quoteTime && quotes.find(r => r.time === quoteTime);
  const support = selected.zones.find(z => z[0] === '第二支撑');
  const supportQuote = support?.[5] && quotes.find(r => r.time === support[5]);
  const nearby = useMemo(() => {
    if (!estimating || model !== '日线支撑' || !second || !support) return null;
    const origin = Math.ceil(hours[0].time / (4 * HOUR)) * 4 * HOUR;
    const history = (live?.prior ?? prior).filter(b => b.time < origin)
      .concat(fourHours(hours.filter(b => b.time >= origin && b.time < selected.time)));
    const days = completedDays(history, selected.time);
    const levels = supportLevels(history, selected.time, days);
    if (!levels) return null;
    const center = (support[1]+support[2])/2;
    const first = selected.zones.find(z => z[0] === '短线支撑');
    const nearest = ['周低','日线前低','突破位'].map(name => levels.filter(l => l.name === name &&
      l.price < first[1] && Math.abs(l.price-center) <= selected.base*.025)
      .sort((a,b) => Math.abs(a.price-center)-Math.abs(b.price-center))[0]).filter(Boolean);
    const pair = supportPairs(selected, levels, support, first[1])[0];
    const missing = supportAverages.filter(name => !Number.isFinite(selected.levels?.[name]));
    const prices = priceLevels(days, selected.time);
    const references = ['大阳起点','上涨回撤'].map(name=>nearestSupport(
      prices.filter(p=>p.name===name),center,(support[2]-support[1])/2,first[1],selected.base
    )).filter(Boolean);
    return { nearest, pair, missing, references };
  }, [estimating, model, second, support, hours, live, selected]);
  const index = entries.indexOf(selected);
  // 日线收盘版从北京时间 08:00 持续至次日 08:00，独立于下方六时段查询。
  const chartEntries = useMemo(() => estimating
    ? entries.filter(e => e.time === startOfDay(e.time) + 8 * HOUR)
      .map(e => ({ ...e, until: e.time + DAY }))
    : entries, [entries, estimating]);
  const chartSelected = chartEntries.findLast(e => e.time <= selected.time) ?? selected;
  const dayStart = startOfDay(selected.time);
  const dates = useMemo(() => {
    return [...new Set(entries.map(entry => startOfDay(entry.time)))].reverse();
  }, [entries]);
  const original = estimating ? Object.fromEntries(source[index].zones.map(([key, a, b]) =>
    [key, price(a) + ' – ' + price(b)])) : {};
  const zones = selected.zones.filter(([name]) => second || !name.startsWith('第二'));
  const stale = isLive && Date.now() / 1000 - hours.at(-1).time > HOUR + 300;
  function switchMode(next) {
    select(null);
    setMode(next);
  }

  return <div className="lt"><div className="lt-wrap">
    <header>
      <div className="lt-row"><h2>老唐技术</h2><b>BTC/USDT</b></div>
      <div className="lt-tabs">
        <button aria-pressed={mode === 'live'} onClick={() => switchMode('live')}>每日估算</button>
        <button aria-pressed={mode === 'history'} onClick={() => switchMode('history')}>解盘复盘</button>
      </div>
    </header>
    {mode === 'live' && (error || !live || stale) && <div className="lt-notice" role="status">
      {error || (stale ? '行情有延迟' : '正在获取币安永续行情…')}
      {live ? ' · 显示上次行情' : ' · 当前展示历史现货估算'}
      {error && <button onClick={() => { setError(''); setRetry(n => n + 1); }}>重试</button>}
    </div>}
    <section>
      <header className="lt-tools">
        <div className="lt-row">
          <strong>{isLive ? '币安永续' : '币安现货'} · {estimating ? '每日估算' : '解盘原价'}</strong>
          <small>北京时间{estimating && ' · 图中支撑压力每日 08:00 更新，延续至次日 08:00'}</small>
        </div>
        <div className="lt-row">
          {estimating && <label>模型
            <select value={model} onChange={e => setModel(e.target.value)} aria-label="估算模型">
              {visibleModels.map(key => <option key={key} value={key}>{models[key]}</option>)}
            </select>
          </label>}
          {[1, 4].map(n => <button key={n} aria-pressed={step === n * HOUR}
            onClick={() => setStep(n * HOUR)}>{n}小时</button>)}
          <label><input type="checkbox" checked={second} onChange={e => setSecond(e.target.checked)} /> 第二档</label>
        </div>
      </header>
      {estimating && model === '分档' && <div className="lt-notice">
        实验模型 · 发文前最近时段的第二档重叠 29/76，08:00 版为 22/76。旧版「区间内控盘线 + MA250」分别为 26/76 和 24/76。
      </div>}
      {estimating && ['日线支撑','趋势支撑'].includes(model) && <div className="lt-notice">
        短线和压力沿用市场状态模型。勾选「第二档」查看第二支撑，图上色带取 08:00 版。
        解盘归档截至 {dateOf(quotes.at(-1).time)}，实时行情不会自动补充新文章。
      </div>}
      {estimating && model === '市场状态' && <div className="lt-notice">
        K 线色带沿用 08:00 短线基准。下方选择其他时段，可查看按市场状态调整的短线区间。
      </div>}
      {estimating && model === '短线基准' && <div className="lt-notice">
        仅调整北京时间 08:00 的短线支撑。短线压力及其他时段沿用「区间内控盘线 + MA250」，第二档沿用「原价反推」。
      </div>}
      {estimating && model === '长周期' && <div className="lt-notice">
        实验模型 · 第二档重叠 31/76（发文前最近时段），25/76（08:00 版）。只调整第二支撑。
      </div>}
      {estimating && model === '原价反推' && <div className="lt-notice">
        仅修正第二压力 · 存档截至 {dateOf(quotes.at(-1).time)}。超过 48 小时或不符合条件时沿用日周线模型。
      </div>}
      {estimating && model !== '波幅' && !chartSelected.references &&
        <div className="lt-notice" role="status">所选日缺少 500 根完整的 4 小时 K 线，暂用原波幅。</div>}
      <ZoneChart bars={bars} prior={step === HOUR ? undefined : isLive ? live.prior : prior}
        entries={chartEntries} selected={chartSelected} step={step}
        showSecond={second} onPick={select} />
      <footer>
        <div className="lt-row"><span className="lt-support">━ 支撑</span><span className="lt-pressure">━ 压力</span>
          {second && <small>虚线为第二档</small>}
        </div>
        <small>点击色带查看当日区间 · 滚轮缩放，拖动平移</small>
      </footer>
    </section>
    <section className="lt-levels">
      <header>
        <div className="lt-row">
          <button aria-label="上一条" disabled={!index} onClick={() => select(entries[index - 1].time)}>‹</button>
          {estimating ? (
            <select aria-label="选择日期" value={dayStart} onChange={e => {
              const start = Number(e.target.value);
              const sameSlot = start + (selected.time - dayStart);
              const available = entries.filter(entry => startOfDay(entry.time) === start);
              select(available.find(entry => entry.time === sameSlot)?.time ?? available.at(-1).time);
            }}>
              {dates.map(date => <option value={date} key={date}>{dateOf(date)}</option>)}
            </select>
          ) : (
            <select aria-label="选择解盘" value={selected.time} onChange={e => select(Number(e.target.value))}>
              {[...entries].reverse().map(e => <option value={e.time} key={e.time}>
                {dateOf(e.time)} {clock(e.time)}</option>)}
            </select>
          )}
          <button aria-label="下一条" disabled={index === entries.length - 1} onClick={() => select(entries[index + 1].time)}>›</button>
          <button onClick={() => select(null)}>最新</button>
        </div>
        {estimating ? <small>基准价 {price(selected.base)}　4小时平均波幅 {price(selected.volatility)}</small>
          : <a href={'https://x.com/Xxoo3k5k/status/' + selected.id} target="_blank" rel="noreferrer">查看解盘原文 ↗</a>}
      </header>
      {estimating && ['市场状态', '日线支撑', '趋势支撑'].includes(model) && selected.regime && <div className="lt-row">
        <strong>4 小时状态 · {selected.regime}</strong>
        <small>{selected.time % DAY === 0 ? '08:00 沿用短线基准' : '与第二档交叉时保留短线基准'}</small>
      </div>}
      {estimating && needsDaily && selected.references && <div className="lt-row">
        {selected.levels?.周线MA250 != null
          ? ['日线MA250', '周线MA30', '周线MA250'].map(key =>
            <small key={key}>{key} {price(selected.levels[key])}</small>)
          : <small>长周期数据暂不可用，当前沿用第二档均线修正。</small>}
      </div>}
      {estimating && <div className="lt-row" role="group" aria-label="北京时间更新版本" style={{ marginTop: 14 }}>
        {schedule.map(({ hour, label }) => {
          const time = dayStart + hour * HOUR;
          return <button key={hour} aria-pressed={time === selected.time}
            disabled={!entries.some(entry => entry.time === time)} onClick={() => select(time)}>
            {clock(time)} {label}
          </button>;
        })}
      </div>}
      <div className="lt-grid">
        {zones.map(([name, low, high, method, anchor]) => <div key={name + low} className={name.endsWith('支撑') ? 'lt-support' : 'lt-pressure'}>
          <span>{name}</span>
          <strong>{price(low)} – {price(high)}</strong>
          {estimating && model !== '波幅' && <small>
            {method ? <>{method} {anchor != null && price(anchor)}<br />
              原波幅 {original[name]}</> : '沿用原波幅'}
          </small>}
        </div>)}
      </div>
      {estimating && ['日线支撑','趋势支撑'].includes(model) && second && <small>
        {model === '趋势支撑' && <>近 7 天内最近一条第二支撑，前后 4 小时状态相同且日线未收破才可沿用。</>}
        {model === '日线支撑' && selected.dailyBox && <>7 日箱体 {price(selected.dailyBox.low)} – {price(selected.dailyBox.high)}，
          自 {dateOf(selected.dailyBox.since)} 08:00 起未变。</>}
        {supportQuote ? <>第二支撑沿用 <a href={'https://x.com/Xxoo3k5k/status/' + supportQuote.id} target="_blank" rel="noreferrer">
          {dateOf(supportQuote.time)} {clock(supportQuote.time)} 解盘</a> 的区间中心。</>
          : support?.[3] === '历史距离上限 · 中心' ? '未沿用原文，已按历史距离上限调整。' : '未调整市场状态模型的第二支撑。'}
      </small>}
      {estimating && model === '日线支撑' && second && <small>
        近 70 日结构参考（不改变报价） · {nearby === null ? '完整日线不足' : !nearby.nearest.length ? '第二支撑附近无有效价位'
          : nearby.nearest.map(l => l.name + ' ' + price(l.price) + '（' + dateOf(l.time) +
            (l.retest ? '，已回踩' : '') + (l.price >= support[1] && l.price <= support[2] ? '，区间内' : '') + '）').join(' · ')}
      </small>}
      {nearby && <small>
        均线核对 · {nearby.pair ? <>{nearby.pair.name} {price(nearby.pair.ma)} 与
          {nearby.pair.level.name} {price(nearby.pair.level.price)} 相差基准价的
          {(nearby.pair.gap / selected.base * 100).toFixed(2)}%</> : '可用均线中没有符合条件的配对'}
        {nearby.missing.length > 0 && <>（缺少 {nearby.missing.join('、')}）</>}
      </small>}
      {nearby?.references.length > 0 && <small>
        价格参考 · {nearby.references.map(p => p.name + (p.ratio ? ' ' + +(p.ratio * 100).toFixed(1) + '%' : '') +
          ' ' + price(p.price) + '（' + p.anchors.map(dateOf).join(' 至 ') + '）').join(' · ')}
      </small>}
      {estimating && usesQuotes && second && <small>
        {quote ? <>第二压力参考 <a href={'https://x.com/Xxoo3k5k/status/' + quote.id} target="_blank" rel="noreferrer">
          {dateOf(quote.time)} {clock(quote.time)} 解盘</a>，原区间 {quote.zones.find(z => z[0] === '第二压力').slice(1,3).map(price).join(' – ')}。</>
          : '当前时段没有符合条件的历史第二压力，未做原价修正。'}
      </small>}
      <small>{estimating ? `${clock(selected.time)} ${selected.label} · 有效至${clock(selected.until)}（北京时间）。点击「最新」跟随更新。`
        : '仅显示归档中提取的报价，从发文时刻画到当天结束或下一篇更新。空白日期缺少匹配报价。'}</small>
    </section>
    <LaoTangTrade />
    <details>
      <summary>点位计算与挂单方法</summary>
      <p>短线按市场状态使用已收盘的 4 小时线。MA30 在 24 小时内变化不足半个平均波幅视为震荡。均线上行且收盘在线上为上涨，下行且收盘在线下为下跌，其他情况为转换。区间上下沿按各状态历史报价相对基准价的偏移估算，距离随 √(基准价 × 波幅) 缩放。08:00 沿用短线基准，第二档保持不变。</p>
      <p>第二支撑 · 同趋势沿用只调整第二支撑。近 7 天内最近一次报价时的 4 小时市场状态与当前相同，且此后日线未收破原下沿时，可沿用原文中心。无法沿用时，尝试将过远的中心收至基准价下方约 9.96%。两种调整均保留区间宽度，且不能碰到短线支撑。</p>
      {model === '日线支撑' && <>
      <p>结构参考取完整周低点、左右各两天确认的日线低点，以及日线收盘突破的前高。日期分别为周一、低点日、突破日。后续日线收盘跌破即失效。每类只展示短线支撑下方、距第二支撑中心不超过基准价 2.5% 的最近价位。</p>
      <p>均线核对将日线 MA30、MA250 和周线 MA30 与有效结构价配对。两价均须低于短线支撑，相差不超过基准价的 0.5%。取中点最靠近第二支撑中心且距离不超过基准价 2.5% 的一组，按当前宽度平移后也须低于短线支撑。仅供核对，不调整区间。</p>
      <p>价格参考取最近一根实体涨幅达到前 20 日平均高低差的阳线，以前收近似开盘。最近一段已确认上涨的回撤比例取 38.2%、50%、61.8%、78.6%。每类只展示距第二支撑中心不超过基准价 2.5%、按原宽度平移后仍低于短线支撑的最近价位，不参与报价。</p>
      </>}
      <p>08:00 短线支撑取前 107 个短线支撑上下沿相对发文前基准价的偏移中位数，约为基准价下方 3.814% 至 2.749%，若与第二档交叉则保留原估算。</p>
      <p>第二压力参考估算前 48 小时内最新一条第二压力，上下沿各加上两次基准价之差的 75%。若下沿不高于短线压力上沿，或中心偏离日周线估算超过 10 倍波幅，则放弃修正。</p>
      <p>糖哥参考箱体上下轨、颈线、支压互换、多周期 MA30 / MA250 和控盘线。75,180 在样本中有 14 次作为支撑边界、9 次作为压力边界。精确选线规则尚未公开。</p>
      <p>估算区间 = P + 系数 × V。P 取各更新时间前最后一根完整小时线的收盘价，V 取最近 14 根完整 4 小时线的真实波幅均值。每根真实波幅 = max(最高价, 前收) − min(最低价, 前收)。</p>
      {Object.entries(factors).map(([name, [a, b]]) => <div key={name}>{name}　{a.toFixed(5)} 至 {b.toFixed(5)}</div>)}
      <p>15:00 使用 14:00–15:00 的收盘价和截至 12:00 的四小时数据，16:00 主参考纳入刚收盘的四小时线。各版独立计算。背驰修正使用过去 250 根 4 小时线的归一化乖离（收盘价减均线，再除以 V）。短线取对应方向第 90 分位，第二档取第 95 分位。参考价在同侧且距原中心不超过 2V 时，区间向它移动一半距离。</p>
      {['控盘选档', '结构与乖离', '综合', '分档', '长周期'].includes(model) && <>
      <p>控盘线取同侧最近的 75,180、94,150，2026 年 6 月 17 日公布后加入 63,060。按档位中心、百分比或波幅距离选择一档，再按历史偏移重算。区间内控盘线模式要求该线位于原区间。</p>
      <p>箱体取最近 30 或 90 根 4 小时高低点。结构与乖离取 MA30、MA250 乖离、箱体和前摆点四项移动量的中位数。组合模式优先使用符合条件的控盘线。</p>
      <p>第二档均线修正沿用「区间内控盘线 + MA250」的短线区间。第二档从日线 MA30、4 小时 MA30 / MA250 及两种乖离参考价中，选距原中心最近、在 2V 内且不与短线重叠的价位。支撑中心移到参考价，压力中心移动一半，宽度不变。没有候选时沿用原波幅。</p>
      <p>日周线修正版为第二支撑增加日线 MA250、周线 MA30 和周线 MA250，第二压力沿用上面的规则。日线于北京时间 08:00 收盘，周线于周一 08:00 收盘。历史复核使用币安现货，实时估算使用永续合约。</p>
      <p>165 篇解盘共 508 个区间，前 335 个用于拟合，后 173 个用于历史现货复核。其中第二档 76 个，按发文前最近时段计算，上下沿相对误差均值的中位数由旧版 1.91% 变为实验版 1.98%。区间有交集即计作重叠，不能据此推断交易胜率。</p>
      </>}
      <p>原文标明 1∶2 时，指同一区间头仓与尾仓的投入金额比例。两笔成交价为 A、B 时，忽略费用的均价为 3 ÷ (1/A + 2/B)。缓跌可提前头仓，急跌可能跳过头仓，具体条件见当日原文。</p>
    </details>
  </div></div>;
}
