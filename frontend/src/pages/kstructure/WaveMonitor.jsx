import React from 'react';

const fmt=(n,d=2)=>Number.isFinite(n)?n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const pct=n=>Number.isFinite(n)?fmt(n*100)+'%':'—';
const date=t=>t?new Date(t).toISOString().slice(0,16).replace('T',' '):'—';
const duration=ms=>ms>=86400000?fmt(ms/86400000,1)+' 天':ms>=3600000?fmt(ms/3600000,1)+' 小时':fmt(ms/60000,0)+' 分钟';
const tone=v=>v>0?'up':v<0?'loss':'';
const rates=[['报价账','#00c9a7'],['理论账','#91afff']];

function Curve({days,initial,intraday}){
  if(!days?.length)return <p>启动模拟后，后台会记录两本账的权益。</p>;
  const values=days.flatMap(row=>row.slice(1));
  const high=Math.max(initial,...values),low=Math.min(initial,...values);
  const pad=Math.max((high-low)*.1,initial*.0001),min=low-pad,max=high+pad;
  const y=v=>106-(v-min)/(max-min)*100;
  const x=i=>days.length===1?500:5+990*(days[i][0]-days[0][0])/(days.at(-1)[0]-days[0][0]);
  return <>
    <div className="ks-row">
      <small>权益 USDT · {fmt(low)} 至 {fmt(high)}</small>
      <div>{rates.map(([name,color],i)=><span key={name} style={{color,marginLeft:14}}>● {name} {fmt(days.at(-1)[i+1])}</span>)}</div>
    </div>
    <svg width="100%" height="124" viewBox="0 0 1000 112" preserveAspectRatio="none" role="img" aria-label="双账本模拟权益曲线">
      <line x1="0" x2="1000" y1={y(initial)} y2={y(initial)} stroke="#67717d" strokeDasharray="4 6"/>
      {[1,0].map(i=><g key={i} stroke={rates[i][1]} fill="none">
        <polyline vectorEffect="non-scaling-stroke" strokeWidth="2" strokeDasharray={i?'6 4':undefined}
          points={days.map((p,j)=>x(j)+','+y(p[i+1])).join(' ')}/>
        <circle cx={x(days.length-1)} cy={y(days.at(-1)[i+1])} r={i?4:2}/>
      </g>)}
    </svg>
    <div className="ks-row"><small>{date(days[0][0])}</small><small>{days.length} 个{intraday?'五分钟采样点':'观测日'} · 显示最新权益</small><small>{date(days.at(-1)[0])}</small></div>
  </>;
}

export default function WaveMonitor({account:a,book}){
  const [intraday,setIntraday]=React.useState(true);
  const m=a.monitor,obs=a.observations;
  if(!m)return <section>等待浪形监控接口，请确认后端已更新。</section>;
  const s=m[book],peak=obs?.peaks[book],live=m.actual;
  const nav=k=>{
    const b=a[k],p=b.position;
    return p?b.cash+p.qty*p.d*(a.tick?.price-p.entry):b.cash;
  };
  const gap=nav('actual')-nav('theory');
  const miss=m.expected?m.unmatched/m.expected:null;
  const win=s.closed?s.wins/s.closed:null;
  const stage=live.closed<30?'执行质量':live.closed<60?'盈亏与连亏':live.closed<100?'回撤与行情覆盖':'持续观察';
  const dayCount=obs?(obs.last-obs.since)/86400000:0;
  const items=[
    ['报价账 − 理论账',fmt(gap)+' U',tone(gap)],
    ['报价账未跟单率',pct(miss),miss>=.05?'loss':''],
    ['报价账滑点',fmt(live.slipBp)+' bp'],
    ['报价账单边成本',fmt(live.costBp)+' bp',live.costBp>=8?'loss':''],
    ['最大观测回撤',pct(peak?.drawdown),peak?.drawdown>.2?'loss':''],
    ['最长连亏',s.worst+' 笔'],
    ['最长未回前高',peak?duration(peak.longest):'—'],
    ['连亏减仓',s.reduced+' 笔'],
  ];
  return <section aria-label="V6-A 可靠性监控">
    <header><h3>可靠性监控 · {book==='actual'?'报价账':'理论账'}</h3>
      <span>报价账已平 {live.closed} 笔 · {stage} · 观察节点 30 / 60 / 100</span>
    </header>
    <div className="ks-metrics">{items.map(([label,value,c])=>
      <div key={label}><small>{label}</small><b className={c}>{value}</b></div>)}</div>
    <small>理论开仓 {m.expected} 笔 · 同时同向匹配 {m.matched} · 报价账未跟 {m.unmatched} · 报价账独有 {m.extra} · 收益差 {fmt(gap/a.initial*100)} 个百分点</small>
    <p>成交费 {fmt(s.fees)}　资金费净支出 {fmt(s.funding)}　估算滑点成本 {fmt(s.slip)}　合计 {fmt(s.fees+s.funding+s.slip)} USDT</p>
    <div className="ks-tabs">
      <button aria-pressed={intraday} onClick={()=>setIntraday(true)}>近期 · 5 分钟</button>
      <button aria-pressed={!intraday} onClick={()=>setIntraday(false)}>长期 · 每日</button>
    </div>
    <Curve days={intraday?obs?.recent:obs?.days} initial={a.initial} intraday={intraday}/>
    <div className="ks-scroll"><table>
      <thead><tr><th>方向</th><th>已平仓</th><th>净胜率</th><th>净盈亏 USDT</th></tr></thead>
      <tbody>{Object.entries(s.side).map(([k,v])=><tr key={k}>
        <td>{k}头</td><td>{v.n}</td><td>{v.n?pct(v.wins/v.n):'—'}</td><td className={tone(v.net)}>{fmt(v.net)}</td>
      </tr>)}</tbody>
    </table></div>
    <details><summary>四连亏减仓记录 · {s.episodes.length} 段</summary>
      {!s.episodes.length&&<p>尚未触发四连亏减仓。</p>}
      {s.episodes.slice(0,20).map((e,i)=><div key={i} className="ks-row">
        <span>{date(e.start)} → {e.end?date(e.end):'尚未恢复'}</span>
        <span>{e.count} 笔减仓开单 · 已平净盈亏 {fmt(e.net)} USDT</span>
      </div>)}
      <small>最近 20 段。按各账本独立统计，减仓后第一笔净收益非负的平仓结束该段。</small>
    </details>
    <details><summary>历史基准与统计方法</summary>
      <p>BTC 回测 2020-07-01 至 2026-11-30 前，1,074 笔。净胜率 48.23%，当前偏差 {win==null?'—':fmt((win-.4823)*100)+' 个百分点'}。历史最大回撤 11.01%，年化 20.99%，单边 8 bp 时年化 14.72%。</p>
      <p>监控开始 {date(obs?.since)} · 观测跨度 {fmt(dayCount,1)} 天 · 最大采样间隔 {obs?duration(obs.maxGap):'—'}。成交统计覆盖本次重置后全部订单。权益按盘口中价采样，回撤含浮盈亏，停机期间不补造样本。近期保留 288 个五分钟采样点，长期保留 730 个观测日的最后一点。</p>
      <small>未跟单按理论开仓时间和方向匹配，含持仓分叉，区别于超时信号数。滑点以成交参考价加权，正值代表不利。单边成本为成交费加估算滑点除以参考成交额，资金费另列。滑点已体现在成交价中，无需重复扣减。模拟未计盘口深度，回撤口径与回测不同。</small>
    </details>
  </section>;
}

