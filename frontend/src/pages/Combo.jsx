import React, {useEffect, useState} from 'react';

const venues = {bn:'Binance', ok:'OKX', bg:'Bitget'};
const fmt = (x, d=2) => x == null ? '—' : Number(x).toFixed(d);
const pct = bp => bp == null ? '—' : fmt(bp/100, 3)+'%';
const time = t => t ? new Date(t).toLocaleString('zh-CN',{hour12:false}) : '—';
const route = r => r.coin+' · '+venues[r.long]+' 多 / '+venues[r.short]+' 空';
const money = v => <span className={v>0?'ab-green':v<0?'ab-red':''}>{fmt(v,4)} U</span>;

function Stats({items}) {
 return <div className="ab-grid">{items.map(([title,value])=>
  <div className="ab-stat" key={title}><small>{title}</small><strong>{value}</strong></div>
 )}</div>
}

function Review({r}) {
 return <div className="ab-leg">
  <div className="ab-row"><b>{route(r)}　·　每腿 {r.qty} {r.coin}</b><small>最近结算 {time(r.settle)}</small></div>
  <p>{venues[r.long]} 买入 {r.buy} ／ 可卖 {r.closeLong}　费率 {pct(r.longBp)}　{r.longTime} 北京时间</p>
  <p>{venues[r.short]} 卖空 {r.sell} ／ 可买 {r.closeShort}　费率 {pct(r.shortBp)}　{r.shortTime} 北京时间</p>
  <p>双边盘口往返损耗 {pct(r.widthBp)}　压力后空间 {pct(r.stress)}　收敛情景损益 {money(r.expected)}</p>
  <p>近 30 日最大日内振幅 {fmt(r.swing)}%　最大收盘价差 {fmt(r.gap)}%　昨日较低成交额 {r.volume==null?'—':fmt(r.volume/10000)+' 万 U'}</p>
  <p>四侧最小深度 {fmt(r.depth/10000)} 万 U（0.5% 内，最多 20 档）</p>
  <p className="combo-note">每所模拟保证金 250 U。空腿价格翻倍并预留冲击后名义的 5%，剩余 {fmt(r.residual)} U。
   单腿不利偏离 20% 约损失 {fmt(r.shockLoss)} U。未模拟真实强平档位、标记价插针或自动减仓。</p>
 </div>
}

export default function Combo(){
 const [data,setData] = useState(null), [error,setError] = useState('');
 const [search,filter] = useState(''), [selected,select] = useState('');
 useEffect(()=>{
  let active=true,timer;
  async function load(){
   try {
    const res=await fetch('/api/arb/combo',{cache:'no-store',signal:AbortSignal.timeout(10000)});
    if(!res.ok)throw Error();
    const result=await res.json();
    if(active){setData(result);setError('')}
   } catch {
    if(active)setError('无法获取 A11 数据，请检查后端连接。')
   }
   if(active)timer=setTimeout(load,8000);
  }
  load();
  return ()=>{active=false;clearTimeout(timer)}
 },[]);
 if(!data?.at)return <section><h3>A11 跨所套利</h3><p>{error||data?.warning||'等待 Binance、OKX、Bitget 公开行情…'}</p></section>;
 const a=data.account, p=a.position;
 const stale=!!error||Date.now()-data.at>60000||!!data.warning;
 const list=data.checked.filter(r=>r.coin.includes(search.trim().toUpperCase()));
 const focus=list.find(r=>route(r)===selected)||list[0];
 return <>
  <section>
   <div className="ab-row"><h3>跨所价差 + 资金费</h3><small>仅本地模拟　·　上次扫描 {time(data.at)}</small></div>
   <div className="ab-actions">{Object.entries(venues).map(([e,name])=>
    <b key={e} className={!data.sources[e]||stale?'ab-red':'ab-green'}>{name}　{data.sources[e]||'无有效报价'}</b>
   )}</div>
   {stale&&<p className="ab-red">{error||data.warning||'超过一分钟未更新，以下为上次快照。'}</p>}
   <Stats items={[[ '双向报价',data.directions],['价差、费差同为正',data.both],['深度复核',data.checked.length],['通过筛选',stale?'—':data.checked.filter(x=>x.status==='通过').length]]}/>
   <small>同币种 USDT 永续，每腿最多 100 U，等币量，最多一组。只读取公开行情，后台持续模拟。切换标签不会停止其他策略。</small>
  </section>
  <section>
   <div className="ab-row"><h3>候选方向</h3><input className="combo-filter" placeholder="筛选已复核币种" value={search} onChange={e=>filter(e.target.value)}/></div>
   {list.length ? <>
    <div className="ab-scroll"><table><thead><tr>{['选择方向查看风险','开仓价差','预计费差','收敛净收益率','距结算','风险分','筛选结果'].map(k=><th key={k}>{k}</th>)}</tr></thead>
     <tbody>{list.map(r=><tr key={route(r)}>
      <td><button className="combo-route" aria-pressed={r===focus} onClick={()=>select(route(r))}>{route(r)}</button></td>
      <td>{pct(r.entryBp)}</td><td>{pct(r.fundBp)}</td><td>{pct(r.edge)}</td>
      <td>{fmt(r.minutes,1)} 分</td><td className={r.risk>50?'ab-red':''}>{r.risk??'—'}</td>
      <td className={!stale&&r.count?'ab-green':''}>{stale?'暂停展示信号':r.count?'通过 '+Math.min(3,r.count)+'/3':r.status}</td>
     </tr>)}</tbody></table></div>
    <Review r={focus}/>
   </> : <p>{search?'无匹配方向':data.directions?'暂无通过盘口和数量校验的组合':'等待至少两家交易所提供同步报价'}</p>}
   <small>优先复核结算窗口内的双正方向，最多 8 组，另跟踪持仓。盘口或数量校验跳过 {data.skipped} 组。预测按单腿名义计算，假设价差完全收敛，只计最近一次结算，费率可能变化。</small>
   <details><summary>入场规则与风险分</summary>
    <p>距结算 2–30 分钟，价差和预计费差均为正。收敛净收益率扣盘口、每笔 0.06% 手续费与 0.02% 滑点后至少 0.2%。再扣预计费差的 25% 和历史价差冲击后仍为正，连续三轮通过才模拟开仓。</p>
    <p>风险满分 100，越高越危险。日内振幅占 30，跨所收盘偏离 25，盘口深度 20，绝对费率 15，成交额 10。超过 50 分、缺 90 个完整日线、昨日成交额不足 3000 万 U、深度不足 10 万 U 或极端波动均拦截。</p>
    <p>组合亏损 1% 或单腿亏损 4% 时尝试退出。结算后、费差反转、风险上升或价差反向且净盈利时也会退出。断网期间无法平仓。风险分为经验指标，无法预测爆仓概率。</p>
   </details>
  </section>
  <section>
   <div className="ab-row"><h3>模拟账本</h3><small>累计 {a.total} 组　盈利 {a.won} 组　最近 100 组明细</small></div>
   <div className="ab-row">
    <small>上次写入 {time(data.at)}　最近有效样本 {time(data.sampleMinute*60000)}　已归档 {data.savedTrades} 组</small>
    <a className="ab-green" href="/api/arb/combo/trades.csv" download>导出全部平仓 CSV</a>
   </div>
   <small className={data.backupError?'ab-red':''}>{data.backupError?'本地备份失败，请检查磁盘空间和目录权限':'本地备份 '+time(data.backupAt)+'　·　每 12 小时轮换，保留两份'}</small>
   {data.savedTrades<a.total&&<p className="ab-red">部分旧版平仓记录未保留，累计统计包含这些交易。</p>}
   <Stats items={[[ '已平净损益',money(a.pnl)],['持仓净估值',p?money(p.net):'无持仓'],['已平手续费',fmt(a.fees,4)+' U'],['最大回撤',fmt(a.dd,4)+' U']]}/>
   {p&&<div className="ab-leg"><b>{route(p)}　{p.qty} {p.coin}</b><p>开仓 {time(p.entry)}　结算 {time(p.settle)}　估值 {time(p.markAt)}</p></div>}
   {a.closed.length>0&&<div className="ab-scroll"><table><thead><tr>{['平仓时间','方向','价差损益','资金费','手续费 + 滑点','净损益','原因'].map(k=><th key={k}>{k}</th>)}</tr></thead>
    <tbody>{a.closed.map(x=><tr key={x.entry}><td>{time(x.exit)}</td><td>{route(x)}</td><td>{money(x.gross)}</td><td>{x.uncertain?'缺失按零':money(x.funding)}</td><td>{fmt(x.fee+x.slippage,4)}</td><td>{money(x.net)}</td><td>{x.reason}</td></tr>)}</tbody>
   </table></div>}
   <small>资金费按结算前最后一次有效预测估算，超过 60 秒无更新按零暂记，结果可能高估或低估。</small>
  </section>
 </>
}
