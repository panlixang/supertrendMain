import React, { useEffect, useRef, useState } from "react";
import { createChart, CrosshairMode } from "lightweight-charts";
import "./MarketResearch.css";

const states = {
  tight: ["窄幅震荡", "#7b92ac"],
  wide: ["宽幅震荡", "#a08ade"],
  start: ["趋势启动", "#51c5fa"],
  run: ["趋势运行", "#29d2ac"],
  fade: ["趋势衰减", "#f5b75d"],
  shock: ["极端波动", "#ff7187"],
};
const labels = {
  all: "全部", near: "＜ 3 ATR", mid: "3 至 ＜ 4 ATR", far: "≥ 4 ATR",
  up: "向上突破", down: "向下突破", inside: "仍在区间内",
};
const time = ts => ts / 1000 + 8 * 3600;
const date = ts => new Date(time(ts) * 1000).toISOString().slice(0, 16).replace("T", " ");
const number = value => value == null ? "—" : value.toFixed(2);
const pct = value => value == null ? "—" : number(value) + "%";
const rate = value => value == null ? "—" : (value * 100).toFixed(1) + "%";
const firstHit = { up: "先涨 2%", down: "先跌 2%", both: "同根双触", none: "均未触及" };

function PriceChart({ rows, current, onSelect, span, focus, signals }) {
  const host = useRef(null);
  const chartRef = useRef(null);
  const candleRef = useRef(null);
  useEffect(() => {
    const chart = createChart(host.current, {
      autoSize: true,
      layout: { background: { color: "#101419" }, textColor: "#98a6b8", fontSize: 11 },
      grid: { vertLines: { color: "#1c242d" }, horzLines: { color: "#1c242d" } },
      crosshair: { mode: CrosshairMode.Normal },
      timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 3 },
      rightPriceScale: { scaleMargins: { top: .12, bottom: .18 } },
      localization: { locale: "zh-CN" },
    });
    chartRef.current = chart;
    const colors = { upColor: "#23c6a5", downColor: "#ef657b" };
    const candles = chart.addCandlestickSeries({
      ...colors, wickUpColor: colors.upColor, wickDownColor: colors.downColor,
      borderVisible: false, priceLineVisible: false,
    });
    const prices = current ? [...rows, current] : rows;
    candles.setData(prices.map(r => ({
      time: time(r.ts), open: r.o, high: r.h, low: r.l, close: r.c,
    })));
    const line = chart.addLineSeries({
      lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
    });
    line.setData(rows.map((r, i) => ({
      time: time(r.ts), value: r.line,
      color: rows[i + 1]?.flip ? "transparent" : r.side > 0 ? colors.upColor : colors.downColor,
    })));
    candleRef.current = candles;
    const strip = chart.addHistogramSeries({
      priceScaleId: "states", priceLineVisible: false, lastValueVisible: false,
    });
    strip.priceScale().applyOptions({ scaleMargins: { top: .945, bottom: 0 } });
    strip.setData(rows.map(r => ({ time: time(r.ts), value: 1, color: states[r.state][1] })));
    const lookup = new Map(prices.map(r => [time(r.ts), r]));
    chart.subscribeCrosshairMove(event => {
      if (lookup.has(event.time)) onSelect(lookup.get(event.time));
    });
    return () => chart.remove();
  }, [rows, current, onSelect]);

  useEffect(() => {
    const markers = [];
    for (const row of rows) {
      if (signals.st && row.flip) {
        const up = row.flip > 0;
        const action = signals.filtered ? row.reverseAction : null;
        const label = action === "skip" ? "跳过" : action === "close" ? (up ? "平空" : "平多")
          : action === "open" ? (up ? "开多" : "开空") : (up ? "多" : "空");
        markers.push({
          time: time(row.ts), position: up ? "belowBar" : "aboveBar",
          shape: action === "skip" ? "circle" : action === "close" ? "square" : up ? "arrowUp" : "arrowDown",
          size: .85, text: label,
          color: action === "skip" ? "#98a6b8" : action === "close" ? "#f5b75d" : up ? "#23c6a5" : "#ef657b",
        });
      }
      if (signals.breaks && row.boxBreak) {
        const up = row.boxBreak > 0;
        markers.push({
          time: time(row.ts), position: up ? "aboveBar" : "belowBar",
          shape: "circle", color: up ? "#51c5fa" : "#f5b75d", size: .55,
        });
      }
    }
    candleRef.current.setMarkers(markers);
  }, [rows, current, onSelect, signals]);

  useEffect(() => {
    const end = focus && focus.ts !== current?.ts ? rows.findIndex(r => r.ts === focus.ts) + 36 : rows.length;
    const to = Math.min(rows.length + 3, end + 3);
    chartRef.current.timeScale().setVisibleLogicalRange({ from: Math.max(0, to - span), to });
  }, [rows, current, span, focus]);
  return <div className="mr-chart" ref={host} />;
}

const frameViews = {
  pullback: ["震荡与回调", { range: "1H 震荡翻转", resume: "4H 趋势 · 顺势翻转", counter: "4H 趋势 · 逆势翻转", other: "4H 其余状态" },
    "仅统计 1H 震荡中的 ST 翻转。4H 处于启动或运行时，按翻转方向是否与 4H ST 一致分组。顺势翻转是回调结束的候选。"],
  higher: ["大周期方向", { flips: "全部翻转", both: "4H、日线均同向", mixed: "4H 与日线分歧", against: "4H、日线均反向" },
    "按翻转时最后一根已收盘的 4H 和日线 ST 方向分组。"],
  scores: ["趋势评分", { 0: "0 分", 1: "1 分", 2: "2 分", 3: "3 分", 4: "4 分" },
    "只看 1H 翻转。15m、4H、日线 ST 各与 1H 同向得 1 分，1H ER24 ≥ 0.30 再得 1 分。延续率取该分组的历史频率。"],
  fade: ["衰减与反转", { running: "6h 后仍运行", decay: "6h 后衰减" },
    "6 小时前为启动或运行，按当前状态分组。延续和反转以 6 小时前的 1H ST 方向为准，从当前收盘价验证后续走势。"],
  change: ["状态转换", { rangeUp: "震荡 · ER 上升", rangeDown: "震荡 · ER 持平或下降", trendUp: "趋势 · ER 上升", trendDown: "趋势 · ER 持平或下降" },
    "按 ER24 较 6 小时前的变化分组。观察震荡后转为趋势、趋势后回到震荡的频率。"],
  states: ["六类验证", Object.fromEntries(Object.entries(states).map(([key, v]) => [key, v[0]])),
    "每根 1H 收盘按当时状态分组，验证后续价格路径和期末状态。"],
};

const momentumLabels = { strengthening: "ER、ADX 同升", weakening: "ER、ADX 同降", mixed: "其余组合" };
const lifecycleViews = {
  duration: ["翻转前用时", { early: "1–6h", middle: "7–12h", old: "13–24h" }],
  distance: ["已走距离", { near: "＜ 3 ATR", mid: "3 至 ＜ 4 ATR", far: "≥ 4 ATR" }],
  gap: ["均线偏离", { behind: "逆向一侧", normal: "顺向 0 至 ＜ 2 ATR", extended: "顺向 ≥ 2 ATR" }],
  momentum: ["动能变化", momentumLabels],
  combined: ["时间与距离", { oldFar: "超过 12h 且 ≥ 4 ATR", rest: "其他翻转" }],
};

function LifecycleStudy({ groups, hours }) {
  const [view, setView] = useState("duration");
  return <section>
    <div className="mr-line">
      <h2>趋势生命周期 <small>ST 翻转后 {hours}h</small></h2>
      <div className="mr-actions">{Object.entries(lifecycleViews).map(([id, [name]]) =>
        <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{name}</button>)}</div>
    </div>
    <p>以翻转收盘价为起点。翻多从此前 24h 最近一次最低点计时，翻空从最高点计时。顺向距离和 EMA24 偏离按翻转时 ATR14 折算。动能比较 ER24、ADX14 与 6h 前的变化。</p>
    <div className="mr-scroll"><table>
      <thead><tr><th>全部翻转分组</th><th>样本数</th><th>最大有利中位数</th><th>最大不利中位数</th><th>有利不足 1 ATR</th><th>顺向趋势率</th><th>期末均值</th></tr></thead>
      <tbody>{Object.entries({ all: "全部", ...lifecycleViews[view][1] }).map(([key, name]) => {
        const g = groups[key];
        return <tr key={key}><td>{name}</td><td>{g?.count ?? 0}</td>
          <td>{g ? number(g.favorable) + " ATR" : "—"}</td><td>{g ? number(g.adverse) + " ATR" : "—"}</td>
          <td>{rate(g?.noRoom)}</td><td>{rate(g?.aligned)}</td><td>{pct(g?.gain)}</td>
        </tr>;
      })}</tbody>
    </table></div>
    <p>包含全部有完整验证窗口的翻转，多空按信号方向统一。期末均值为价格变动，未扣交易费用。顺向趋势要求后续 ER ≥ 0.30 且方向一致。</p>
  </section>;
}

function FrameStudy({ data, hours }) {
  const [view, setView] = useState("pullback");
  const [, labels, note] = frameViews[view];
  const [spaced, setSpaced] = useState(false);
  return <section>
    <div className="mr-line">
      <h2>多周期行情验证 <small>后续 {hours}h</small></h2>
      <div className="mr-actions">{Object.entries(frameViews).map(([id, [title]]) =>
        <button key={id} aria-pressed={view === id} onClick={() => setView(id)}>{title}</button>)}</div>
    </div>
    {data.frameWarning && <p role="alert">{data.frameWarning}</p>}
    <p>{note}</p>
    {view === "change" && <label><input type="checkbox" checked={spaced}
      onChange={e => setSpaced(e.target.checked)} />趋势和震荡分别取样，同类观察至少间隔 {hours}h</label>}
    <div className="mr-scroll"><table>
      <thead><tr><th>观察组</th><th>样本数</th><th>延续率</th><th>反转率</th><th>顺向期末均值</th><th>期末为趋势</th><th>期末为震荡</th></tr></thead>
      <tbody>{Object.entries(labels).map(([key, title]) => {
        const g = data.frames[view === "change" && spaced ? key + "Spaced" : key];
        return <tr key={key}><td>{title}</td><td>{g?.count ?? 0}</td>
          <td>{rate(g?.aligned)}</td><td>{rate(g?.reverse)}</td><td>{pct(g?.gain)}</td>
          <td>{rate(g?.trending)}</td><td>{rate(g?.ranging)}</td></tr>;
      })}</tbody>
    </table></div>
    <p>延续或反转要求后续 ER ≥ 0.30，按净位移与参考方向比较，默认参考当前 1H ST。期末状态按届时的六类规则统计，趋势含启动和运行，震荡含窄幅和宽幅。收益未计费用，观察窗口可重叠，缺少对应周期时排除该样本。4H 和日线按 UTC 零点分段。</p>
  </section>;
}

function FrameStrip({ context, side }) {
  const frames = [["15m", context.short], ["1H", side], ["4H", context.swing], ["1D", context.day]];
  return <>
    <div className="mr-line" style={{ marginTop: 12 }}>
      {frames.map(([name, trend]) => <span key={name} className={!trend ? "" : trend > 0 ? "mr-gain" : "mr-loss"}>
        {name} {trend ? trend > 0 ? "↑" : "↓" : "—"}</span>)}
    </div>
    <p>4H {states[context.regime]?.[0] ?? "预热中"} · 方向评分 {context.score ?? "—"} / 4</p>
  </>;
}

function Inspector({ row, hours }) {
  if (!row.state) return <aside>
    <div className="mr-line"><strong>正在形成</strong><span>OKX · 1h</span></div>
    <div className="mr-date">{date(row.ts)} · 未收盘</div>
    <dl><dt>开盘</dt><dd>{number(row.o)}</dd><dt>最高</dt><dd>{number(row.h)}</dd>
      <dt>最低</dt><dd>{number(row.l)}</dd><dt>最新</dt><dd>{number(row.c)}</dd></dl>
    <p>收盘确认后计算信号。</p>
  </aside>;
  const v = row.outcome;
  const [name, color] = states[row.state];
  return <aside>
    <div className="mr-line"><strong style={{ color }}>{name}</strong>
      <span>{row.flip ? "ST 翻" : "ST 偏"}{row.side > 0 ? "多" : "空"}</span></div>
    <div className="mr-date">{date(row.ts)} · 收盘 {number(row.c)}</div>
    <FrameStrip context={row.mtf} side={row.side} />
    {!!row.flip && row.priorFlips != null && <p>此前 24h 翻转 {row.priorFlips} 次 · 命中过滤条件 {[
      row.legHours > 12 && row.distance === "far" && "晚入场",
      !row.breakout && "区间内",
      row.priorFlips >= 2 && "频繁翻转",
    ].filter(Boolean).join("、") || "无"}</p>}
    {!!row.boxBreak && <p>{row.boxBreak > 0 ? "向上突破震荡区间" : "向下突破震荡区间"}</p>}
    <dl>
      <dt>效率比 ER24 / 6h 变化</dt><dd>{row.er} / {row.delta > 0 ? "+" : ""}{row.delta}</dd>
      <dt>ADX14 / 6h 变化</dt><dd>{number(row.adx)} / {number(row.adxDelta)}</dd>
      <dt>动能</dt><dd>{momentumLabels[row.momentum]}</dd>
      <dt>距前 24h 顺向起点</dt><dd>{row.legHours}h</dd>
      <dt>顺向偏离 EMA24</dt><dd>{number(row.emaGap)} ATR</dd>
      <dt>震荡指数 CHOP24</dt><dd>{row.chop}</dd>
      <dt>ATR14 / ATR100</dt><dd>{row.ratio}</dd>
      <dt>相邻 24h 区间重叠</dt><dd>{row.overlap}%</dd>
      <dt>前 24h 区间位置{row.breakout ? row.breakout > 0 ? " ↑" : " ↓" : ""}</dt><dd>{pct(row.location)}</dd>
      <dt>顺向已走距离</dt><dd>{number(row.extension)} ATR</dd>
    </dl>
    <h3>后续 {hours}h 验证</h3>
    {v ? <dl>
      <dt>价格路径</dt><dd>{v.trend ? v.aligned ? "顺向趋势" : "反向趋势" : "震荡"}</dd>
      <dt>最大有利 / 不利</dt><dd>{pct(v.favorable)} / {pct(v.adverse)}</dd>
      <dt>上下 2% 触及顺序</dt><dd>{firstHit[v.first]}</dd>
    </dl> : <p>后续数据不足，待验证</p>}
  </aside>;
}

function Summary({ groups, mode }) {
  const transitions = mode === "transitions";
  const all = mode === "all" || transitions;
  return <div className="mr-scroll"><table>
    <thead><tr>
      <th>{transitions ? "震荡后收盘位置" : mode === "distances" ? "翻转前已走距离" : "行情状态"}</th><th>样本数</th>
      <th>后续趋势率</th><th>顺 ST 趋势率</th>
      <th>{all ? "平均最大上涨" : "平均最大有利"}</th>
      <th>{all ? "平均最大下跌" : "平均最大不利"}</th>
      {transitions ? <><th>上涨趋势率</th><th>下跌趋势率</th></>
        : <><th>顺向先达 2%</th><th>顺向期末均值</th></>}
    </tr></thead>
    <tbody>{groups.map(g => <tr key={g.state}>
      <td><span style={{ color: states[g.state]?.[1] }}>{states[g.state]?.[0] ?? labels[g.state]}</span></td>
      <td>{g.count.toLocaleString()}</td>
      <td><div className="mr-bar"><i style={{ width: rate(g.trend) }} />{rate(g.trend)}</div></td>
      <td>{rate(g.aligned)}</td><td>{pct(all ? g.up : g.favorable)}</td>
      <td>{pct(all ? g.down : g.adverse)}</td>
      {transitions ? <><td>{rate(g.rising)}</td><td>{rate(g.falling)}</td></>
        : <><td>{rate(g.target)}</td><td className={g.gain < 0 ? "mr-loss" : "mr-gain"}>{pct(g.gain)}</td></>}
    </tr>)}</tbody>
  </table></div>;
}

const setupLabels = {
  all: "全部震荡", compressed: "ATR 比 ＜ 0.9", normal: "ATR 比 ≥ 0.9",
  rising: "ER 较 6h 前上升", flat: "ER 持平或回落",
  overlap: "区间重叠 ≥ 65%", shift: "区间重叠 ＜ 65%",
  choppy: "CHOP ≥ 50", smooth: "CHOP ＜ 50",
};

function BreakoutStudy({ groups, hours }) {
  const [factor, setFactor] = useState("atr");
  const [spaced, setSpaced] = useState(false);
  const pairs = {
    atr: ["波动收缩", "compressed", "normal"],
    er: ["价格效率", "rising", "flat"],
    overlap: ["区间重叠", "overlap", "shift"],
    chop: ["震荡指数", "choppy", "smooth"],
  };
  const visible = (spaced ? groups.spaced : groups.hourly).filter(g => g.name === "all" || pairs[factor].includes(g.name));
  return <section>
    <div className="mr-line">
      <h2>震荡结束前的信号</h2>
      <label><input type="checkbox" checked={spaced} onChange={e => setSpaced(e.target.checked)} />仅看不重叠窗口</label>
      <div className="mr-actions">{Object.entries(pairs).map(([key, [label]]) =>
        <button key={key} aria-pressed={factor === key} onClick={() => setFactor(key)}>{label}</button>)}</div>
    </div>
    <p>在震荡时冻结最近 24 根 K 线的高低点。观察接下来 6h 是否首次收盘突破，再看突破后 {hours}h 的结果。按观察时点分组，多空合并。</p>
    <div className="mr-scroll"><table>
      <thead><tr><th>观察时特征</th><th>震荡样本</th><th>突破数</th><th>6h 突破率</th>
        <th>突破后延续</th><th>突破后失败</th><th>整体延续率</th></tr></thead>
      <tbody>{visible.map(g => <tr key={g.name}>
        <td>{setupLabels[g.name]}</td><td>{g.count.toLocaleString()}</td><td>{g.breaks.toLocaleString()}</td>
        <td>{rate(g.count ? g.breaks / g.count : null)}</td>
        <td>{rate(g.breaks ? g.continued / g.breaks : null)}</td>
        <td>{rate(g.breaks ? g.failed / g.breaks : null)}</td>
        <td><div className="mr-bar">{g.count > 0 && <i style={{ width: rate(g.continued / g.count) }} />}
          {rate(g.count ? g.continued / g.count : null)}</div></td>
      </tr>)}</tbody>
    </table></div>
    <p>期末沿突破方向比突破收盘价多走至少 1 个观察时的 ATR14 算延续，退回突破边界或越过边界算失败。其余为弱延续。中间两列以突破数为分母，整体延续率以震荡样本为分母。{spaced ? `每次观察后至少间隔 ${hours + 6}h 再取样。` : "每小时观察一次，同一次突破可能被多次观察。"}</p>
  </section>;
}

const qualityFactors = {
  volume: ["成交量", "量比 ≥ 1.5", "量比 ＜ 1.5"],
  body: ["实体占比", "实体 ≥ 60%", "实体 ＜ 60%"],
  location: ["收盘位置", "靠近突破端 20%", "其余位置"],
  distance: ["突破距离", "≥ 0.5 ATR", "＜ 0.5 ATR"],
  retest: ["3h 回踩", "守住边界", "回到边界内不足 0.5 ATR", "退回 ≥ 0.5 ATR"],
};
const timingLabels = { before: "已同向", same: "同根翻转", late: "晚 1–3h 翻转", absent: "3h 内未同向" };

function BreakoutQuality({ details, hours }) {
  const [direction, setDirection] = useState("both");
  const [factor, setFactor] = useState("volume");
  const data = details[direction];
  const groups = [data.all, ...data[factor]];
  return <section>
    <div className="mr-line">
      <h2>突破质量与 ST 时差</h2>
      <div className="mr-actions">{[["both", "双向"], ["up", "向上"], ["down", "向下"]].map(([id, label]) =>
        <button key={id} aria-pressed={direction === id} onClick={() => setDirection(id)}>{label}</button>)}</div>
    </div>
    <p>同一根突破 K 线只计一次，取最早观察到的区间。按突破后 {hours}h 的收盘价判定延续或失败，剩余为弱延续。</p>
    <div className="mr-actions" style={{ marginTop: 12 }}>{Object.entries(qualityFactors).map(([id, [label]]) =>
      <button key={id} aria-pressed={factor === id} onClick={() => setFactor(id)}>{label}</button>)}</div>
    <div className="mr-scroll"><table>
      <thead><tr><th>分组</th><th>突破数</th><th>延续率</th><th>弱延续率</th><th>失败率</th>
        {factor === "retest" && <><th>确认后顺向率</th><th>确认后均值 (ATR)</th></>}</tr></thead>
      <tbody>{groups.map((g, i) => <tr key={i}>
        <td>{i ? qualityFactors[factor][i] : "全部突破"}</td><td>{g.count}</td>
        <td>{rate(g.count ? g.continued / g.count : null)}</td>
        <td>{rate(g.count ? (g.count - g.continued - g.failed) / g.count : null)}</td>
        <td>{rate(g.count ? g.failed / g.count : null)}</td>
        {factor === "retest" && <><td>{rate(g.after_up)}</td><td>{number(g.after)}</td></>}
      </tr>)}</tbody>
    </table></div>
    <p>{factor === "retest" ? "回踩深度取突破后 3 根收盘价相对边界的最大退回距离。前 3 列比例从突破算起。最后两列从第 3h 收盘重新起算，统计至原窗口末的顺向占比和平均位移，未扣费用。" :
      "量比按此前 20 根均量计算，均量为零时不分组。实体和收盘位置按突破 K 线振幅计算，突破距离从区间边界算起。"}</p>
    <h3 style={{ marginTop: 16 }}>等到 ST 同向，还剩多少空间？</h3>
    <div className="mr-scroll"><table>
      <thead><tr><th>ST 相对突破</th><th>样本</th><th>平均时差 (h)</th><th>等待已走</th><th>最大有利</th><th>最大不利</th><th>期末位移</th></tr></thead>
      <tbody>{Object.entries(timingLabels).map(([key, label]) => {
        const g = data[key];
        return <tr key={key}><td>{label}</td><td>{g.count}</td><td>{number(g.delay)}</td>
          <td>{number(g.moved)}</td><td>{number(g.remaining)}</td><td>{number(g.adverse)}</td><td>{number(g.net)}</td></tr>;
      })}</tbody>
    </table></div>
    <p>负时差表示此前已翻转，未知起点不计入均值。已同向以突破收盘为起点，晚翻转以翻转收盘为起点，统一截止到突破后 {hours}h。距离按观察时 ATR14 折算，沿突破方向为正，最大不利显示幅度。分组含事后信息，仅用于复盘。</p>
  </section>;
}

const scenarioNames = {
  base: "全部状态 · 原止盈止损",
  trend: "仅启动 / 运行 · 原止盈止损",
  outside: "震荡禁开 · 原止盈止损",
  reverse: "全部状态 · 只反向平仓",
  filtered: "震荡禁开 · 只反向平仓",
};

const filterLabels = {
  A: "全部翻转", B: "排除震荡", C: "排除动能同降", D: "排除晚入场",
  E: "震荡 + 动能", F: "震荡 + 晚入场", G: "震荡 + 动能 + 晚入场",
  H: "区间内", I: "频繁翻转", J: "晚入场 + 区间内", K: "晚入场 + 频繁翻转",
  L: "区间内 + 频繁翻转", M: "晚入场 + 区间内 + 频繁翻转",
};

const gridModes = { close: "反向只平仓", reopen: "允许反手", long: "只做多", short: "只做空" };

function GridStudy({ study }) {
  const [mode, setMode] = useState("close");
  const [windowHours, setWindowHours] = useState(24);
  const { windows, ages, distances, modes, active } = study;
  const result = modes[mode];
  const offset = windows.indexOf(windowHours) * ages.length;
  const wins = key => result.folds.filter(f => f[key] > f.base).length;
  return <section>
    <div className="mr-line">
      <h2>D 方案 · 晚入场过滤稳定性</h2>
      <div className="mr-actions">{Object.entries(gridModes).map(([key, title]) =>
        <button key={key} aria-pressed={mode === key} onClick={() => setMode(key)}>{title}</button>)}</div>
    </div>
    <p>原始收益 {pct(result.base)}，默认参数 24h / 12h / 4 ATR 收益 {pct(result.preset)}。
      默认点相邻的 {result.nearCount} 组中，{result.nearBetter} 组优于原始收益，相邻收益中位数 {pct(result.nearMedian)}。
      全部 {active} 组有效参数中有 {result.better} 组优于原始收益。</p>
    <div className="mr-line mr-tools">
      <label>回看窗口<select value={windowHours} onChange={e => setWindowHours(Number(e.target.value))}>
        {windows.map(w => <option key={w} value={w}>{w}h</option>)}
      </select></label>
      <small>单元格为区间净收益 · 绿色优于原始策略，红色低于原始策略</small>
    </div>
    <div className="mr-scroll"><table>
      <thead><tr><th>用时超过</th>{distances.map(d => <th key={d}>≥ {d} ATR</th>)}</tr></thead>
      <tbody>{ages.map((age, i) => <tr key={age}>
        <td>{age}h</td>{distances.map((d, j) => {
          const value = result.grid[(offset + i) * distances.length + j];
          const difference = value - Number(result.base.toFixed(2));
          const preset = windowHours === 24 && age === 12 && d === 4;
          const color = difference > 0 ? "35,198,165" : "239,101,123";
          return <td key={d} style={{
            background: age < windowHours ? `rgba(${color},${Math.min(.45, Math.abs(difference)/100)})` : undefined,
            outline: preset ? "1px solid #5de0cd" : undefined, outlineOffset: -2,
          }}>{age < windowHours ? pct(value) : "—"}</td>;
        })}
      </tr>)}</tbody>
    </table></div>
    <p>同时超过用时门槛且达到距离门槛才跳过开仓。横线表示门槛无法触发。邻域仅改变一个参数一档，剔除无效组合。矩阵采用所选区间连续回测，与上表 A、D 同口径。</p>
    <h3>滚动验证 · 训练 180 天，测试 60 天</h3>
    {result.totals ? <>
      <div className="mr-scroll"><table>
        <thead><tr><th>测试方式</th><th>累计净收益</th><th>优于原始的窗口数</th></tr></thead>
        <tbody>{[["base", "原始 ST"], ["preset", "固定默认参数"], ["selected", "滚动选参"]].map(([key, title]) =>
          <tr key={key}><td>{title}</td><td>{pct(result.totals[key])}</td>
            <td>{key === "base" ? "—" : wins(key) + " / " + result.folds.length}</td></tr>)}</tbody>
      </table></div>
      <details><summary>查看 {result.folds.length} 个测试窗口</summary>
        <div className="mr-scroll"><table>
          <thead><tr><th>起止时间（北京）</th><th>回看 / 用时 / ATR</th><th>原始</th><th>固定</th><th>滚动</th><th>滚动开仓</th></tr></thead>
          <tbody>{result.folds.map(f => <tr key={f.start}>
            <td>{date(f.start)} — {date(f.end)}</td><td>{f.chosen.join(" / ")}</td>
            <td>{pct(f.base)}</td><td>{pct(f.preset)}</td><td>{pct(f.selected)}</td><td>{f.count}</td>
          </tr>)}</tbody>
        </table></div>
      </details>
      <p>从区间末端向前取完整窗口。每轮只用此前 180 天，按参数自身及有效邻居的净收益中位数选第一名。之后 60 天独立空仓起步，期末平仓扣费，各测试段不重叠并复利拼接。反向只平仓模式下，重启可能改变首单方向。</p>
    </> : <p>所选样本不足 240 天，请扩大范围或切换至全区间。</p>}
  </section>;
}

const structureLabels = {
  A: "ST 直接翻转",
  B: "ST + 1H 回踩",
  C: "ST + 15m 回踩",
  D: "唐奇安 20h 突破",
  E: "震荡突破 + ST 止损",
  F: "4H 顺势回踩 + ATR 止损",
};

function EnvironmentTest({ study }) {
  const test = study?.environment;
  if (!test) return <section><h2>4H 方向能帮助选择入场方式吗？</h2>
    <p>共同样本不足或收益无法复利，请扩大时间范围并检查 15m 数据覆盖。</p></section>;
  const { periods, interval, sameGap, oppositeGap, weight } = test;
  const wins = periods.filter(p => p.dynamic > p.base).length;
  const supported = sameGap > 0 && oppositeGap < 0 && interval?.[0] > 0 && wins >= 2;
  return <section className="mr-environment">
    <h2>4H 方向能帮助选择入场方式吗？</h2>
    <p>1H ST 翻转与最近已收盘 4H ST 同向就直接入场，逆向就等 15m 回踩。双向交易，不过滤晚入场，反向平仓。回踩未成交记零收益。</p>
    <p><strong>{supported ? "本区间支持继续验证" : "证据不足，暂不采用"}</strong> · 后三段跑赢固定配比 {wins}/3 段，累计收益 {pct(test.dynamic)}，固定配比 {pct(test.base)}。</p>
    <p>直接入场减去等回踩的每信号平均净收益差，同向 {test.aligned} 次为 {number(sameGap)} 个百分点，逆向 {test.against} 次为 {number(oppositeGap)} 个百分点。假设成立应当同向为正、逆向为负。</p>
    <div className="mr-scroll"><table>
      <thead><tr><th>验证段</th><th>信号</th><th>按 4H 切换</th><th>固定底仓 {rate(weight)}</th><th>全直接</th><th>全回踩</th></tr></thead>
      <tbody>{periods.map((p,i) => <tr key={i}><td>{40+20*i}–{60+20*i}%</td><td>{p.count}</td>
        <td>{pct(p.dynamic)}</td><td>{pct(p.base)}</td><td>{pct(p.direct)}</td><td>{pct(p.wait)}</td></tr>)}</tbody>
    </table></div>
    <p>{interval ? "相对固定配比，每信号对数收益差的 95% 估计区间为 " + interval.map(number).join(" 至 ") + " 个基点。" : "有交易的 28 天分组不足 10 个，暂不估计区间。"}仅当方向符合假设、至少两段跑赢且区间下限为正时支持继续验证。</p>
    <details><summary>检验方法与限制</summary>
      <p>在 {date(study.start)} 至 {date(study.end)} 内重新分段。前 40% 用 {test.train} 个已结束信号从六组配比中按复合净收益选一组，锁定后测试余下 60%。跨训练边界的交易剔除，验证段按翻转时间归属，只计已结束信号。</p>
      <p>按连续 28 天分组配对重采样 2000 次，区间仅供估计。单边费用 0.05%，未计滑点和资金费。历史数据曾用于研究，仍需新数据验证。</p>
    </details>
  </section>;
}

function SplitStudy({ groups }) {
  const [filter, setFilter] = useState("all");
  if (!groups) return null;
  const rows = groups[filter];
  return <div className="mr-split">
    <div className="mr-line">
      <h3>底仓与 15m 回踩加仓</h3>
      <div className="mr-actions">{[["all", "不过滤"], ["early", "跳过晚入场"]].map(([key, title]) =>
        <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{title}</button>)}</div>
    </div>
    <p>沿用上方方向与区间。按翻转时权益分配两笔预算，底仓立即成交，预留资金按 C 组规则等回踩，未成交则留现金。每笔单独计费，1H ST 反向统一平仓。</p>
    {filter === "early" && <p>若距前 24h 顺向起点超过 12h 且已走 ≥ 4 ATR，跳过整组开仓，仍执行平仓。</p>}
    <div className="mr-scroll"><table>
      <thead><tr><th>底仓 / 回踩</th><th>已平仓</th><th>仅底仓</th><th>回踩成交</th><th>胜率</th><th>复合净收益</th><th>最大回撤</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.base}>
        <td>{Math.round(100*r.base)}% / {Math.round(100*(1-r.base))}%</td>
        <td>{r.closed}</td><td>{r.closed-r.filled}</td><td>{r.filled}</td><td>{rate(r.win)}</td>
        <td className={r.net < 0 ? "mr-loss" : "mr-gain"}>{pct(r.net)}</td><td>{pct(r.dd)}</td>
      </tr>)}</tbody>
    </table></div>
    <p>按已平仓信号计数，两笔合并为一单。底仓为零且回踩未成交时不计单。期末浮盈亏计入收益和回撤，未计滑点和资金费。</p>
  </div>;
}

function StructureStudy({ study, sampleEnd }) {
  const [mode, setMode] = useState("both");
  if (!study) return <section><h2>交易结构对照</h2>
    <p>缺少共同的 15m、1H、4H 已收盘样本。请选用历史文件或历史 + OKX，并扩大时间范围。</p></section>;
  const rows = study.modes[mode];
  return <section>
    <div className="mr-line">
      <h2>交易结构对照 <small>1H ST (10, 3)</small></h2>
      <div className="mr-actions">{[["both", "双向"], ["long", "只做多"], ["short", "只做空"]].map(([key, title]) =>
        <button key={key} aria-pressed={mode === key} onClick={() => setMode(key)}>{title}</button>)}</div>
    </div>
    {study.end < sampleEnd && <p role="alert">15m 数据只覆盖到 {date(study.end)}，以下六组统一截到此处。刷新可重试。</p>}
    <p>共同区间 {date(study.start)} — {date(study.end)} · 逐小时盯市 · 1 倍 · 单边费率 0.05%。允许平仓后当根重新入场，期末持仓按收盘价计入权益，胜率仅统计已平仓。</p>
    <div className="mr-scroll"><table>
      <thead><tr><th>方案</th><th>开多 / 开空</th><th>已平仓</th><th>胜率</th><th>复合净收益</th><th>最大回撤</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.key}>
        <td>{r.key}　{structureLabels[r.key]}</td><td>{r.longs} / {r.shorts}</td>
        <td>{r.closed}</td><td>{rate(r.win)}</td><td className={r.net < 0 ? "mr-loss" : "mr-gain"}>{pct(r.net)}</td><td>{pct(r.dd)}</td>
      </tr>)}</tbody>
    </table></div>
    <h3>等待回踩，成交价改善了多少？</h3>
    <div className="mr-scroll"><table>
      <thead><tr><th>回踩周期</th><th>配对笔数</th><th>等待中位数</th><th>价格更优</th><th>平均改善</th><th>同批直接入场</th><th>同批回踩入场</th></tr></thead>
      <tbody>{rows.slice(1, 3).map(r => <tr key={r.key}>
        <td>{r.key === "B" ? "1H" : "15m"}</td><td>{r.matched}</td>
        <td>{r.delay == null ? "—" : r.delay + "h"}</td><td>{rate(r.better)}</td><td>{r.improvement == null ? "—" : r.improvement.toFixed(3) + "%"}</td>
        <td>{pct(r.directNet)}</td><td>{pct(r.waitNet)}</td>
      </tr>)}</tbody>
    </table></div>
    <p>与 A 组按原始翻转时间配对，末两列仅对双方均已平仓的信号复利。价格改善为买得更低或卖得更高的百分比。配对结果用于事后归因。</p>
    <div className="mr-scroll"><table>
      <thead><tr><th>回踩周期</th><th>未成交</th><th>避开亏损</th><th>错过盈利</th><th>其中 ≥ 3%</th><th>未成交信号的原始复合收益</th></tr></thead>
      <tbody>{rows.slice(1, 3).map(r => <tr key={r.key}>
        <td>{r.key === "B" ? "1H" : "15m"}</td><td>{r.missed}</td><td>{r.avoided}</td>
        <td>{r.missedWinners}</td><td>{r.missedBig}</td><td>{pct(r.missedNet)}</td>
      </tr>)}</tbody>
    </table></div>
    <SplitStudy groups={study.splits?.[mode]} />
    <details><summary>六组开平仓规则</summary>
      <p>A 至 D 遇 1H ST 反向收盘平仓。A 翻转即入场。B、C 从翻转后下一根起，等待逆向触及 0.5 个信号时 ATR14 并收回该线，按对应周期收盘成交，最长等 6h，反向即取消。</p>
      <p>D 收盘突破此前 20h 高低点且顺 1H ST。E 使用图中震荡突破信号，顺 1H ST 入场，跟踪 ST 线，ST 反向也退出。F 顺最近已收盘 4H ST，1H 触及 EMA24 后收回，按收盘入场，初始和跟踪距离均为 3 倍 1H ATR14。</p>
      <p>E、F 移动止损在每小时收盘后更新，下一根生效，跳空按更差开盘价退出。各组均未计资金费和滑点。共同区间剔除缺少 15m 或 4H 预热的时段。</p>
    </details>
  </section>;
}

function EntryStudy({ entries }) {
  const [mode, setMode] = useState("reopen");
  const [legacy, setLegacy] = useState(false);
  const results = entries[mode].filter(g => (legacy ? "ABCDEFG" : "ADHIJKLM").includes(g.name));
  return <section>
    <div className="mr-line">
      <h2>入场过滤对照 <small>ST 反向平仓</small></h2>
      <div className="mr-actions">
        {[["close", "反向只平仓"], ["reopen", "允许反手"], ["long", "只做多"], ["short", "只做空"]].map(([id, name]) =>
          <button key={id} aria-pressed={mode === id} onClick={() => setMode(id)}>{name}</button>)}
      </div>
    </div>
    <div className="mr-actions">
      <button aria-pressed={!legacy} onClick={() => setLegacy(false)}>晚入场、区间、翻转</button>
      <button aria-pressed={legacy} onClick={() => setLegacy(true)}>震荡、动能、晚入场</button>
    </div>
    <p>每次反向必平仓。{mode === "close" ? "平仓当根不开新仓，跳过信号可能改变后续方向。" :
      mode === "reopen" ? "平仓当根符合开仓条件即可反手。" : "只允许所选方向开仓。"}
      1 倍仓位，收盘成交，单边手续费 0.05%，不含滑点和资金费。</p>
    {results.length ? <div className="mr-scroll"><table>
      <thead><tr><th>方案</th><th>开多 / 开空</th><th>已平仓</th><th>每 30 天开仓</th>
        <th>胜率</th><th>盈亏比</th><th>净收益</th><th>最大回撤</th>
        <th>避开亏损</th><th>错过盈利</th><th>其中 ≥ 3%</th><th>新增已平仓</th></tr></thead>
      <tbody>{results.map(g => <tr key={g.name}>
        <td>{g.name}　{filterLabels[g.name]}</td><td>{g.longs} / {g.shorts}</td>
        <td>{g.closed}</td><td>{number(g.monthly)}</td><td>{rate(g.win)}</td><td>{number(g.payoff)}</td>
        <td className={g.net < 0 ? "mr-loss" : "mr-gain"}>{pct(g.net)}</td><td>{pct(g.dd)}</td>
        <td>{g.avoided}</td><td>{g.missedWins}</td><td>{g.missed}</td><td>{g.added}</td>
      </tr>)}</tbody>
    </table></div> : <p>所选区间内没有翻转信号。</p>}
    <p>{legacy ? "震荡含窄幅与宽幅。动能同降指 ER24、ADX14 均低于 6h 前。" :
      "区间内指收盘未突破此前 24h 最高价或最低价。频繁翻转指此前 24h 已翻转至少两次，两项回看均不含当前 K 线。"}晚入场指距前 24h 顺向起点超过 12h 且已走 ≥ 4 ATR。组合中任一条件命中即跳过开仓。</p>
    <p>净收益和回撤按账户权益统计，包含期末浮盈亏。盈亏比为平均盈利率除以平均亏损率绝对值。末四列按开仓时间对比同模式 A 组，只统计已平仓交易，3% 为单笔扣费后的收益门槛。</p>
  </section>;
}

function Backtest({ results, symbol }) {
  return <section>
    <h2>ST 开仓过滤对照</h2>
    <p>允许多空 · 1 倍 · 单边手续费 0.05% · 翻转收盘成交，开仓后下一次翻转只平仓。
      {symbol === "BTC" ? "BTC 固定止损 2%，涨跌顺向 2% 平 30%。" : "ETH 跟踪 ST 止损，涨跌顺向 1.5% 平 20%。"}
      止盈后移至保本。按账户权益统计，未计滑点与资金费。</p>
    <p>震荡禁开仅排除窄幅和宽幅震荡，衰减、极端波动仍可开仓。只反向平仓关闭全部价格止盈止损，震荡中也执行反向平仓，同根不反手。图表勾选「震荡禁开 · 反向平仓」查看最后一组信号。</p>
    {results.length ? <div className="mr-scroll"><table>
      <thead><tr><th>回测方案</th><th>开多 / 开空</th><th>反向平仓</th><th>其中震荡内平仓</th><th>期末未平</th><th>普通止损</th><th>保本止损</th><th>净收益</th><th>最大回撤</th></tr></thead>
      <tbody>{results.map(test => <tr key={test.name}>
        <td>{scenarioNames[test.name]}</td><td>{test.longs} / {test.count - test.longs}</td>
        <td>{test.reverse}</td><td>{test.inRange}</td><td>{test.pending}</td><td>{test.stop}</td><td>{test.protected}</td>
        <td className={test.net < 0 ? "mr-loss" : "mr-gain"}>{pct(test.net)}</td><td>{pct(test.dd)}</td>
      </tr>)}</tbody>
    </table></div> : <p>区间内没有可回测的信号。</p>}
  </section>;
}

const exitNames = {
  base: "原始退出",
  time6: "6h 未达 1 ATR",
  time12: "12h 未达 1 ATR",
  flat: "达 2 ATR 后回到入场价",
  trail: "达 2 ATR 后回撤 1 ATR",
  frozen: "按入场状态固定回撤距离",
  dynamic: "按每小时状态调整回撤距离",
  decay: "ER、ADX 同降退出",
  decay2: "曾达 2 ATR 且 ER、ADX 同降退出",
};

function DynamicExits({ group }) {
  const frozen = group.rules.find(r => r.rule === "frozen");
  const dynamic = group.rules.find(r => r.rule === "dynamic");
  const changed = group.effects.reduce((sum, g) => sum + g.count, 0);
  return <>
    <h3>持仓中调整退出条件有用吗？</h3>
    <p>两组都在顺向达到 2 ATR 后启用。固定组使用入场状态，动态组每小时按收盘状态重算允许回撤。
      启动与运行允许 2 ATR，宽幅震荡 1 ATR，窄幅震荡 0.75 ATR，衰减与极端波动 0.5 ATR。
      距离以入场 ATR14 为单位，状态变化时允许放宽或收紧。</p>
    <p>对比入场状态固定组，动态组改变了 {changed} / {group.count} 笔退出时间。
      复合净收益差 {number(dynamic.net - frozen.net)} 个百分点，最大回撤差 {number(dynamic.dd - frozen.dd)} 个百分点。</p>
    {changed > 0 && <div className="mr-scroll"><table>
      <thead><tr><th>动态组相对固定组</th><th>交易数</th><th>平均时差</th><th>收益改善笔数</th><th>单笔净收益差（百分点）</th></tr></thead>
      <tbody>{group.effects.map(g => <tr key={g.timing}>
        <td>{g.timing === "earlier" ? "更早平仓" : "更晚平仓"}</td>
        <td>{g.count}</td><td>{number(g.hours)}h</td><td>{g.better}</td>
        <td className={g.delta < 0 ? "mr-loss" : "mr-gain"}>{number(g.delta)}</td>
      </tr>)}</tbody>
    </table></div>}
    {group.triggers.length > 0 && <>
      <h3>动态组在哪种状态下提前退出？</h3>
      <div className="mr-scroll"><table>
        <thead><tr><th>触发状态</th><th>提前退出</th><th>当根切换状态</th><th>持仓中位数</th><th>优于原始退出</th><th>单笔净收益差（百分点）</th></tr></thead>
        <tbody>{group.triggers.map(g => <tr key={g.state}>
          <td style={{ color: states[g.state][1] }}>{states[g.state][0]}</td><td>{g.count}</td>
          <td>{g.switched}</td><td>{g.hours}h</td><td>{g.better}</td>
          <td className={g.delta < 0 ? "mr-loss" : "mr-gain"}>{number(g.delta)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>上方筛选按入场状态分组。本表按动态退出时的状态分组，逐笔与原始退出比较。当根切换表示与上一小时状态不同。</p>
    </>}
  </>;
}

function ExitStudy({ paths }) {
  const [regime, setRegime] = useState("all");
  const [side, setSide] = useState("base");
  const group = (side === "base" ? paths : paths[side])[regime];
  return <section>
    <div className="mr-line">
      <h2>入场路径与利润回吐</h2>
      <label>开仓方向<select value={side} onChange={e => setSide(e.target.value)}>
        <option value="base">原始顺序</option><option value="long">固定做多</option><option value="short">固定做空</option>
      </select></label>
      <div className="mr-actions">
        {[["all", "全部"], ["range", "震荡"], ["trend", "启动 / 运行"], ["other", "衰减 / 极端"]].map(([key, name]) =>
          <button key={key} aria-pressed={regime === key} onClick={() => setRegime(key)}>{name}</button>)}
      </div>
    </div>
    {!group ? <p>该分组暂无完整交易。</p> : <>
      <p>已平仓 {group.count} 笔（多 {group.longs} / 空 {group.count - group.longs}）。原始顺序每次开仓后跳过下一次翻转，首个信号可能决定整段方向。固定方向分别独立回测。
        {group.positive > 0 && <>其中 {group.positive} 笔出现顺向波动，首次达到本笔最大顺向距离的时间中位数为 {group.peakHour}h。</>}</p>
      <div className="mr-scroll"><table>
        <thead><tr><th>入场后</th><th>仍持仓</th><th>盈利占比</th><th>净收益中位数</th><th>平均净收益</th></tr></thead>
        <tbody>{group.checkpoints.map(g => <tr key={g.hour}>
          <td>{g.hour}h</td><td>{g.active}</td><td>{rate(g.wins / group.count)}</td>
          <td>{pct(g.median)}</td><td className={g.average < 0 ? "mr-loss" : "mr-gain"}>{pct(g.average)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>各时点使用同一批交易。持仓按当时收盘价假设平仓，已退出沿用最终收益，计入分批止盈及双边手续费。</p>
      <h3>曾出现浮盈的交易，最终表现如何？</h3>
      <div className="mr-scroll"><table>
        <thead><tr><th>最大顺向距离</th><th>达到笔数</th><th>最终亏损</th><th>转亏比例</th><th>平均回吐（百分点）</th></tr></thead>
        <tbody>{group.levels.map(g => <tr key={g.level}>
          <td>≥ {g.level} ATR</td><td>{g.count}</td><td>{g.losses}</td>
          <td>{rate(g.count ? g.losses / g.count : null)}</td><td>{number(g.giveback)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>按入场时 ATR14 衡量，各档包含更高档。回吐为本笔最高可平仓净收益与最终净收益之差，峰值最低取零。止损当根按引擎先止损处理，排除离场后的高低点。</p>
      <h3>同一批开仓的退出对照</h3>
      <div className="mr-scroll"><table>
        <thead><tr><th>附加退出条件</th><th>提前平仓</th><th>胜率</th><th>单笔均值</th><th>复合净收益</th><th>最大回撤</th></tr></thead>
        <tbody>{group.rules.map(g => <tr key={g.rule}>
          <td>{exitNames[g.rule]}</td><td>{g.changed}</td><td>{rate(g.wins / group.count)}</td>
          <td>{pct(g.average)}</td><td className={g.net < 0 ? "mr-loss" : "mr-gain"}>{pct(g.net)}</td><td>{pct(g.dd)}</td>
        </tr>)}</tbody>
      </table></div>
      <p>保持原开仓时间及盘中止损止盈。动能退出从入场后第一根起逐小时检查 ER24 和 ADX14 是否均低于 6 小时前。时间条件仅在指定时点检查，回撤按持仓期最有利价格计算，均在小时收盘确认并按收盘价退出余仓。分组独立复利，按小时收盘权益计算回撤，剔除区间末未平仓和入场 ATR 无效的交易。</p>
      <DynamicExits group={group} />
    </>}
  </section>;
}

const dayMs = 86400000;

function Study({ data, hours, symbol, source, onPage }) {
  const [signals, setSignals] = useState({ st: true, breaks: true, filtered: false });
  const first = data.chart[0].ts;
  const last = data.chart.at(-1).ts;
  const pageLength = 90 * dayMs;
  const feed = source === "cache" ? "服务缓存" : data.okx_start && last >= data.okx_start
    ? first < data.okx_start ? "历史文件 + OKX" : "OKX" : "历史文件";
  const [mode, setMode] = useState("all");
  const [span, setSpan] = useState(168);
  const [focus, setFocus] = useState(null);
  const [row, setRow] = useState(data.chart.at(-1));
  const flips = data.chart.filter(r => r.flip);
  function jump(target) {
    setRow(target);
    setFocus({ ts: target.ts });
  }
  return <>
    <div className="mr-meta">{date(data.start)} — {date(data.end)} · 北京时间，按 K 线起始时间标记 · {data.count.toLocaleString()} 根</div>
    {data.warning && <p role="alert">{data.warning}</p>}
    <section>
      <div className="mr-line">
        <h2>{symbol} / USDT {source !== "cache" && "永续"} <small>1h · ST (10, 3) · {feed}</small></h2>
        {data.current && <span>未收盘　{number(data.current.c)}</span>}
        <div className="mr-actions">
          {[72, 168, 720].map(value => <button key={value} aria-pressed={span === value}
            onClick={() => setSpan(value)}>{value / 24}天</button>)}
          <button disabled={!flips.length} onClick={() => jump(flips.at(-1))}>最近翻转</button>
          <button onClick={() => jump(data.current ?? data.chart.at(-1))}>回到末根</button>
        </div>
      </div>
      <div className="mr-line mr-tools">
        <div className="mr-actions">
          <button disabled={first <= data.start} onClick={() => onPage(first - 3600000)}>上一段</button>
          <label>截至<input type="date" min={date(data.start).slice(0, 10)} max={date(data.end).slice(0, 10)}
            value={date(last).slice(0, 10)} onChange={e => {
              if (e.target.value && e.target.validity.valid) {
                onPage(Date.parse(e.target.value + "T23:00:00+08:00"));
              }
            }} /></label>
          <button disabled={last >= data.end} onClick={() => onPage(Math.min(last + pageLength, data.end))}>下一段</button>
          <button disabled={last >= data.end} onClick={() => onPage(0)}>最新</button>
        </div>
        <label><input type="checkbox" checked={signals.st}
          onChange={e => setSignals({ ...signals, st: e.target.checked })} />ST 信号</label>
        <label><input type="checkbox" checked={signals.filtered} disabled={!signals.st}
          onChange={e => setSignals({ ...signals, filtered: e.target.checked })} />震荡禁开 · 反向平仓</label>
        <label><input type="checkbox" checked={signals.breaks}
          onChange={e => setSignals({ ...signals, breaks: e.target.checked })} />震荡突破
          <span style={{ color: "#51c5fa" }}>● 上破</span><span style={{ color: "#f5b75d" }}>● 下破</span></label>
      </div>
      <div className="mr-work">
        <PriceChart rows={data.chart} current={data.current} signals={signals} span={span} onSelect={setRow} focus={focus} />
        <Inspector row={row} hours={hours} />
      </div>
      <div className="mr-legend">{Object.values(states).map(([name, color]) =>
        <span key={name}><i style={{ background: color }} />{name}</span>)}
        <small>本段 {date(first)} — {date(last)} · 每段最多 90 天，统计覆盖所选样本</small>
      </div>
    </section>
    <FrameStudy data={data} hours={hours} />
    <LifecycleStudy groups={data.lifecycle} hours={hours} />
    <section>
      <div className="mr-line"><h2>后续 {hours}h 表现</h2>
        <div className="mr-actions">{[["all", "全部 K 线"], ["transitions", "震荡后突破"], ["flips", "ST 翻转"], ["distances", "追涨追跌距离"]].map(([id, name]) =>
          <button key={id} aria-pressed={mode === id} onClick={() => setMode(id)}>{name}</button>)}</div>
      </div>
      {mode === "transitions" && <p>仅看 6 小时前处于窄幅或宽幅震荡的 K 线，按当前收盘价是否突破前 24 小时高低点分组。</p>}
      <Summary groups={data[mode]} mode={mode} />
      <p>后续效率比 ≥ 0.30 记为趋势，方向与当时 ST 相同记为顺向趋势。比例均以本行完整窗口为分母，窗口可重叠。翻转样本含所有信号，交易数按下方规则另算。</p>
    </section>
    <BreakoutStudy groups={data.setups} hours={Number(hours)} />
    <BreakoutQuality details={data.setups.details} hours={hours} />
    <EnvironmentTest study={data.structures} />
    <StructureStudy study={data.structures} sampleEnd={data.end} />
    <EntryStudy entries={data.entries} />
    <GridStudy study={data.grid} />
    <Backtest results={data.tests} symbol={symbol} />
    <ExitStudy paths={data.paths} />
    <details><summary>分类规则与统计口径</summary>
      <p>按顺序匹配，阈值为研究假设。ATR14 / ATR100 ≥ 1.8 为极端波动。收盘突破前 24h 高低点、ER24 ≥ 0.25 且较 6h 前上升、ATR 比 ≥ 1 为趋势启动。</p>
      <p>6h 前 ER24 ≥ 0.35 且下降超过 0.15 为衰减。ER24 ≥ 0.35、CHOP24 ＜ 50、相邻两段 24h 价格区间交并比 ＜ 65% 为运行。其余按 ATR 比 ＜ 0.9 划为窄幅，否则为宽幅。</p>
      <p>ER 为净位移除以逐小时收盘变动绝对值之和。CHOP 为 100 × log₂₄(24h 真实波幅之和 / 高低差)。区间位置允许越界。多头从前 24h 最低点算起，空头从最高点算起，已走距离以 ATR14 表示。</p>
      <p>以信号收盘价为基准，从下一根起验证。顺向先达 2% 排除同根双触和未触及，分母含两者。期末均值为方向调整后的裸价格变化。前 70% 与后 30% 按时间切分，各自独立起仓，预热使用历史数据。</p>
    </details>
  </>;
}

const controls = [
  ["symbol", "品种", [["BTC", "BTC"], ["ETH", "ETH"]]],
  ["source", "数据源", [["auto", "历史 + OKX"], ["archive", "历史文件"], ["cache", "服务缓存"]]],
  ["days", "范围", [["90", "近 90 天"], ["365", "近 365 天"], ["730", "近 730 天"], ["0", "全部历史"]]],
  ["sample", "样本", [["all", "全区间"], ["early", "前 70%"], ["late", "后 30%"]]],
  ["hours", "验证窗口", [6, 12, 24, 48, 72].map(h => [String(h), h + "h"])],
];

export default function MarketResearch() {
  const [params, setParams] = useState({ symbol: "BTC", source: "auto", days: "365", sample: "all", hours: "24" });
  const [chartEnd, setChartEnd] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch("/api/market-research?" + new URLSearchParams({ ...params, chart_end: chartEnd }), { signal: controller.signal });
        const body = await response.json();
        if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "研究接口返回异常");
        if (!controller.signal.aborted) setData(body);
      } catch (e) {
        if (!controller.signal.aborted) setError(e.message);
      }
    }
    load();
    return () => controller.abort();
  }, [params, refresh, chartEnd]);
  function reload(next) {
    setData(null);
    setError("");
    if (next) {
      setChartEnd(0);
      setParams(next);
    } else setRefresh(n => n + 1);
  }
  return <div className="mr">
    <header><h1>行情研究</h1>
      {controls.map(([key, name, options]) => <label key={key}>{name}
        <select value={params[key]} onChange={e => reload({ ...params, [key]: e.target.value })}>
          {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
        </select>
      </label>)}
      <button onClick={() => reload()}>刷新</button>
    </header>
    {error ? <p role="alert">{error}</p> : data
      ? <Study key={params.symbol + params.source} data={data} hours={params.hours} symbol={params.symbol}
          source={params.source} onPage={ts => { setChartEnd(ts); reload(); }} />
      : <p role="status">正在计算行情状态与历史表现…</p>}
  </div>;
}
