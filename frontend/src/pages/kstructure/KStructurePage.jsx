import {Exchange} from './Exchange';
import React, { useMemo, useState } from 'react';
import sample from './sample.json';
import { simulate, criteria, threshold } from './strategy.mjs';
import EthPaper from './EthPaper';
import StrategyStorage from '../../components/StrategyStorage';
import V6Paper from './V6Paper';
const EtfPaper=React.lazy(()=>import('./EtfPaper'));

const pct = n => (100*n).toFixed(2)+'%';
const stamp = t => new Date(t).toISOString().slice(0,16).replace('T',' ');
const tone = n => n < 0 ? 'loss' : n > 0 ? 'up' : '';
const plans = ['固定 1h','固定 2h','固定 3h','评分择时'];
const defaults = {plan:4, group:20, fraction:0.5, feeBp:5};

function Curve({daily}) {
  const [cursor,setCursor] = useState(null);
  const values = daily.map(d=>d.equity);
  const low = Math.floor(Math.min(...values)*10)/10;
  const high = Math.max(low+.1,Math.ceil(Math.max(...values)*10)/10);
  const end = daily.length-1;
  const point = daily[cursor ?? end];
  const y = v => 200*(high-v)/(high-low);
  const line = values.map((v,i)=>i*900/end+','+y(v)).join(' ');
  return <section>
    <header><h3>账户净值</h3><span>{point.date}　<b className="up">{point.equity.toFixed(4)}</b>　回撤 {pct(point.dd)}</span></header>
    <div className="ks-plot" onPointerLeave={()=>setCursor(null)} onPointerMove={e=>{
      const rect=e.currentTarget.getBoundingClientRect();
      setCursor(Math.min(end,Math.max(0,Math.round((e.clientX-rect.left)*end/rect.width))));
    }}>
      {[0,1,2,3,4].map(i=><div key={i} style={{top:i*25+'%'}}><span>{(high-i*(high-low)/4).toFixed(3)}</span></div>)}
      <svg viewBox="0 0 900 200" preserveAspectRatio="none" aria-label="每日 UTC 零点账户净值">
        <defs><linearGradient id="ks-fill" x2="0" y2="100%"><stop stopColor="#00c9a7" stopOpacity=".29"/><stop offset="1" stopColor="#00c9a7" stopOpacity=".01"/></linearGradient></defs>
        <polygon points={'0,200 '+line+' 900,200'} fill="url(#ks-fill)"/>
        <polyline points={line} fill="none" stroke="var(--bull)" strokeWidth="2" vectorEffect="non-scaling-stroke"/>
      </svg>
      {cursor!==null && <i style={{left:cursor*100/end+'%'}}><em style={{top:y(point.equity)/2+'%'}}/></i>}
    </div>
    <footer>{[0,.5,1].map(f=><span key={f}>{daily[Math.round(end*f)].date}</span>)}</footer>
    <small>每日 UTC 零点取样，最大回撤按 15 分钟开收盘及交易时点计算，未计柱内极值。</small>
  </section>;
}

function Ledger({trades,symbols}) {
  const [symbol,filter] = useState('');
  const [page,go] = useState(0);
  const [detail,show] = useState(null);
  const rows = trades.filter(t=>!symbol||t.symbol===symbol).reverse();
  const pages = Math.max(1,Math.ceil(rows.length/10));
  return <section>
    <header><h3>逐笔交易　<span>{rows.length} 笔 · 按平仓时间倒序</span></h3>
      <select aria-label="筛选品种" value={symbol} onChange={e=>{filter(e.target.value);go(0);show(null)}}>
        <option value="">全部品种</option>{symbols.map(s=><option key={s}>{s}</option>)}
      </select>
    </header>
    <div className="ks-scroll"><table>
      <thead><tr>{['品种','入场 UTC','出场 UTC','买入价','卖出价','开仓占比','评分','持仓','净收益率','信号'].map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{rows.slice(page*10,page*10+10).map(t=><React.Fragment key={t.symbol+t.entry}>
        <tr><td>{t.symbol}</td><td>{stamp(t.entry)}</td><td>{stamp(t.exit)}</td><td>{t.open}</td><td>{t.close}</td>
          <td>{pct(t.weight)}</td><td>{t.score}/6</td><td>{t.hours}h</td>
          <td className={tone(t.gain)}>{pct(t.gain/(t.qty*t.open+t.entryFee))}</td>
          <td><button aria-expanded={detail===t} onClick={()=>show(detail===t?null:t)}>{detail===t?'收起':'查看'}</button></td></tr>
        {detail===t && <tr><td colSpan={10} className="ks-detail">
          距前 1 / 3 小时收盘 {t.values[0].toFixed(2)} / {t.values[1].toFixed(2)} ATR　量比 {t.values[2].toFixed(2)}×　BTC 24h {pct(t.values[3])}　同步 {t.hits} 个
          <div>{criteria.map((label,i)=><span key={label} className={t.flags[i]?'up':''}>{t.flags[i]?'✓':'–'} {label}</span>)}</div>
        </td></tr>}
      </React.Fragment>)}</tbody>
    </table></div>
    <footer><small>单笔净收益率以开仓金额及入场成本为分母。</small>
      <div><button disabled={!page} onClick={()=>go(page-1)}>上一页</button>　{page+1} / {pages}　<button disabled={page+1>=pages} onClick={()=>go(page+1)}>下一页</button></div>
    </footer>
  </section>;
}

function Historical(){
  const [options,set] = useState(defaults);
  const {plan,group,feeBp,fraction}=options;
  const [r,stress,drop] = useMemo(()=>{
    const result=simulate(sample,options);
    return [result,simulate(sample,{...options,feeBp:feeBp*2}),simulate(sample,{...options,skip:result.top})];
  },[options]);
  const symbols=sample.symbols.filter((_,i)=>group===20||(group===12?i<12:i>=12));
  const positive=symbols.filter(s=>r.trades.reduce((sum,t)=>sum+(s===t.symbol?t.gain:0),0)>0).length;
  const select=(label,key,choices)=><label>{label}
    <select value={options[key]} onChange={e=>set({...options,[key]:Number(e.target.value)})}>
      {choices.map(([v,text])=><option key={v} value={v}>{text}</option>)}
    </select></label>;
  const metrics=[
    ['净年化收益',pct(r.cagr),'目标 ≥ 20%',r.cagr>=.2],
    ['最大回撤',pct(r.dd),'上限 20%',r.dd<=.2],
    ['Calmar',r.calmar.toFixed(2),'目标 ≥ 1.50',r.calmar>=1.5],
    ['累计净收益',pct(r.net),'扣费后 > 0%',r.net>0],
    ['完成交易',r.trades.length,'盈利品种 '+positive+' / '+group,null]
  ];
  return <>
    <header><h3>多币种历史回测</h3><span>2025-01-01 至 2026-11-30 00:00 UTC · 仅做多</span></header>
    <section className="ks-tools">
      <div className="ks-tabs">{plans.map((name,i)=><button key={name} aria-pressed={plan===i+1} onClick={()=>set({...options,plan:i+1})}>
        D{i+1}{fraction===.5?'-S':fraction===.25?'-S25':''} · {name}</button>)}</div>
      {select('品种池','group',[[20,'全部 20 币'],[12,'原有 12 币'],[8,'新增 8 币']])}
      {select('低同步仓位','fraction',[[.5,'50% · S'],[1,'100% · 原版'],[.25,'25% · S25']])}
      {select('单边成本','feeBp',[[5,'5 bp'],[10,'10 bp'],[20,'20 bp']])}
      <button onClick={()=>set(defaults)}>重置</button>
    </section>
    <div className="ks-metrics">{metrics.map(([label,value,hint,ok])=><section key={label}>{label}
      <b className={ok===null?'':ok?'up':'warn'}>{value}</b><small>{hint}</small></section>)}</div>
    <div className="ks-grid">
      <Curve daily={r.daily}/>
      <section><h3>跨年与压力测试</h3>
        {['2025 全年','2026 截至 11 月 30 日零点','成本翻倍 · 年化','剔除最佳 3 个入场日 · 年化'].map((label,i)=>{
          const value=[...r.annual,stress.cagr,drop.cagr][i];
          return <div className="ks-row" key={label}>{label}<b className={tone(value)}>{pct(value)}</b></div>
        })}
        <small>按净利润选出以下入场日，跳过当天新仓后重算</small>
        <small>{r.top.join(' / ')}</small>
        <p className="warn">默认 D4-S 对少数交易日敏感，新增 8 币在 2026 年样本内亏损。跨品种稳定性仍待验证。</p>
      </section>
    </div>
    <section><details><summary>策略规则与数据范围　·　{plan===4?'高分缩短持仓':'固定持仓 '+plan+'h'}　·　同步门槛 {threshold(group)} 个品种</summary>
      <p>入场　每小时在第 15、30、45 分钟取首次达标信号，整点独立检查。当前收盘相对前 1 或 3 个整点收盘上涨至少 3 或 5 倍小时 ATR(14)，排除另一周期反向达到阈值的情况。本小时累计量至少为前 20 个完整小时均量的 3 倍，BTC 最近完整小时的 24h 涨幅为正。下根 15 分钟开盘买入。</p>
      <p>仓位　同批新仓均分可用资金，每币上限为净值的 1/3，同币不叠仓。同步信号低于 {threshold(group)} 个时，使用上述仓位的 {fraction*100}%。</p>
      <p>持仓　D1 至 D3 分别持有 1、2、3 小时。D4 每满足一项加一分，0–2 分持有 3h，3–4 分持有 2h，5–6 分持有 1h。到期按开盘价卖出。</p>
      <p>{criteria.join('　·　')}。15m 放量指成交量至少为此前 20 根均量的 1.5 倍。</p>
      <p>品种　{symbols.join(' / ')}</p>
      <p>数据　使用本地 BTC 和币安永续历史数据预筛的 {sample.frames.length} 个信号时点及后续行情。开平仓各扣 {feeBp} bp，资金费按结算时开盘价估算。无实时行情或下单功能，历史表现不代表未来收益。</p>
    </details></section>
    <Ledger key={JSON.stringify(options)} trades={r.trades} symbols={symbols}/>
  </>;
}

export default function KStructurePage({standalone=false}){
  const legacyOnly=standalone && document.body.dataset.v6Only!=='v14';
  const [paper,show]=useState(legacyOnly?'v6':'v14');
  const Panel=standalone?React.Fragment:Exchange;
  return <div className="ks"><div className="ks-wrap">
    {!standalone&&paper&&<StrategyStorage/>}
    <Panel {...(standalone?{}:{paper})}>
    <header>
      <div className="ks-title"><h2>K线结构</h2><strong>{paper?'策略与成交':'历史回测'}</strong></div>
      <div className="ks-tabs">
        {!legacyOnly&&<button aria-pressed={paper==='v14'} onClick={()=>show('v14')}>ETH · V14-A 多空</button>}
        {!legacyOnly&&<button aria-pressed={paper==='wave'} onClick={()=>show('wave')}>BTC · 浪形结构 V6-A</button>}
        {!standalone&&['SPY','QQQ'].map(sym=><button key={sym} aria-pressed={paper===sym} onClick={()=>show(sym)}>{sym} · {sym==='SPY'?'V14-B':'V14-F'}</button>)}
        <button aria-pressed={paper==='v6'} onClick={()=>show('v6')}>V6-C 旧版模拟</button>
        {!standalone&&<button aria-pressed={paper===true} onClick={()=>show(true)}>ETH 旧版模拟盘</button>}
        <button aria-pressed={!paper} onClick={()=>show(false)}>D4-S 历史回测</button>
      </div>
    </header>
    <>
    {(paper==='v14'||paper==='v6'||paper==='wave')&&<V6Paper key={paper} wave={paper==='wave'} v14={paper==='v14'}/>}
    <EthPaper visible={paper===true}/>
    {['SPY','QQQ'].includes(paper)&&<React.Suspense fallback={<section>加载美股日线…</section>}><EtfPaper key={paper} sym={paper}/></React.Suspense>}
    {!paper&&<Historical/>}
    </>
    </Panel>
  </div></div>;
}
