import React,{useState,useEffect,useRef} from 'react';
import './arbitrage.css';
import Radar from './Radar';
import Combo from './Combo';
import StrategyStorage from '../components/StrategyStorage';
import SpreadPaper from './SpreadPaper';
import RadarExecution from './RadarExecution';
import PairLocal from './PairLocal';

const names=['A1','A2'];
const defaults={exchange:'okx',coin:'BTC',period:'15m',cap:500,fee:6,slip:2,edge:2,loss:2};
const fields={cap:'双腿总名义预算 · U',fee:'单边手续费 · bp',slip:'单边滑点 · bp',edge:'最低净优势 · bp',loss:'组合止损 · %'};
const label={okx:'OKX',bitget:'Bitget'};
const fmt=(v,d=2)=>v==null?'—':Number(v).toFixed(d);
const date=t=>t?new Date(t).toLocaleString('zh-CN',{hour12:false}):'—';
const pct=v=>v==null?'—':fmt(v*100,4)+'%';
const mode=p=>p?'官方模拟盘':'实盘';
const status=x=>x?.running?x.enabled?'自动执行':'只管理持仓':x?.pending?.length||x?.position?.length?'待核对':x?.connected?'已连接':'未连接';
const secure=window.isSecureContext;
async function json(path,options={}){
 const r=await fetch('/api/arb/'+path,{cache:'no-store',...options});
 const data=await r.json();
 if(!r.ok)throw Error(data.detail||'请求失败');
 return data;
}

function Metric({title,children,tone}){
 return <div className="ab-stat"><small>{title}</small><strong className={tone}>{children}</strong></div>
}

function Curve({values}){
 if(!values?.length)return null;
 const h=Math.max(4,...values.map(Math.abs)),y=v=>64-56*v/h;
 return <svg role="img" aria-label="价差 Z 值及正负两倍标准差" viewBox="0 0 640 128" width="100%">
  {[2,0,-2].map(v=><g key={v}><path stroke={v?'#614837':'#394453'} strokeDasharray="5 5" d={'M0 '+y(v)+'H602'}/><text x="608" y={y(v)+4} fill="#aab4c0" fontSize="12">{v}</text></g>)}
  <polyline fill="none" stroke="#28d9bf" strokeWidth="2" points={values.map((v,i)=>i*596/(values.length-1)+','+y(v)).join(' ')}/>
  <circle cx="596" cy={y(values.at(-1))} r="4" fill="#e5fff9"/>
 </svg>
}

function Signal({s,pair,config,live}){
 if(!s)return <p>等待行情…</p>;
 const cost=s.spreadCost+2*(+config.fee + +config.slip);
 const edge=s.gross-cost;
 const ok=live?s.direction:edge>+config.edge&&s.eligible;
 const stale=Date.now()-s.at>45000;
 return <>
  <div className="ab-row"><b>{live?'执行账户行情':'公开行情预览'} · {date(s.at)}</b>
   <span className={stale?'ab-red':ok?'ab-green':''}>{stale?'行情过期':ok?'达到信号门槛':s.direction?'净优势不足':s.reason}</span></div>
  <div className="ab-grid">
   {pair?<><Metric title="价差 Z">{fmt(s.z,3)}</Metric><Metric title="滚动 β">{fmt(s.beta,3)}</Metric></>:
   <><Metric title="OKX 资金费率">{pct(s.rates[0])}</Metric><Metric title="Bitget 资金费率">{pct(s.rates[1])}</Metric></>}
   <Metric title="预计往返成本 · U">{fmt((live?s.cost:cost)*config.cap/10000,3)}</Metric>
   <Metric title={pair?'回归情景净收益 · U':'单次结算预计净收益 · U'} tone={(live?s.edge:edge)>0?'ab-green':'ab-red'}>{fmt((live?s.edge:edge)*config.cap/10000,3)}</Metric>
  </div>
  {pair&&<Curve values={s.series}/>}
  <div className="ab-legs">{s.quotes.map((q,i)=><div className="ab-leg" key={i}>
   <b className={s.side*(1-2*i)>0?'ab-green':'ab-red'}>{s.side*(1-2*i)>0?'候选多':'候选空'}</b>　{label[q.exchange]} · {q.coin}USDT
   <p>买一 {q.bid}　卖一 {q.ask}</p>{!pair&&<small>下次结算 {date(s.times[i])}</small>}
  </div>)}</div>
  <small>{pair?'前 120 根收盘拟合，最新收盘确认。|Z| 达 2 入场，回到 0.3 或穿越均值退出，达 3.5 止损。情景收益按价差回归估算，未计资金费。':'仅同一结算时间前 1–30 分钟考虑入场，费率反转退出，结算后 30 秒起尝试平仓。未计基差变化，费率可能变化。'} 成本含两腿开平手续费、滑点和盘口价差。1 bp = 0.01%。</small>
 </>
}

function Panel({n,x,token,refresh,authorized,visible}){
 const pair=n==='A1';
 const [cfg,edit]=useState(defaults),[demo,setDemo]=useState(true),[keys,setKeys]=useState({});
 const [signal,setSignal]=useState(null),[err,fail]=useState(''),[feedError,feedFail]=useState(''),[busy,wait]=useState(false);
 const locked=x?.connected,tracked=x?.position?.length||x?.pending?.length;
 const c=locked||tracked?x.config:cfg,paper=locked||tracked?x.paper:demo;
 const exchanges=pair?[c.exchange]:['okx','bitget'];
 const [nonce,reload]=useState(0);
 const update=(k,v)=>{edit({...cfg,[k]:v});if(k==='exchange')setKeys({})};
 useEffect(()=>{
  if(!visible||x?.running)return;
  let active=true,timer;
  setSignal(null);
  async function poll(){
   try{
    const q=new URLSearchParams({name:n,coin:c.coin,period:c.period,exchange:c.exchange});
    const data=await json('preview?'+q);
    if(active){setSignal(data);feedFail('')}
   }catch(e){if(active)feedFail(e.message)}
   if(active)timer=setTimeout(poll,20000);
  }
  poll();
  return ()=>{active=false;clearTimeout(timer)};
 },[n,c.exchange,c.coin,c.period,nonce,x?.running,visible]);
 async function act(action){
  const confirm=(action==='clear'?'已核对空仓':paper?'模拟':'实盘')+n;
  if(['start','flat','clear'].includes(action)){
   const msg={start:'启动自动开平仓，双腿总预算 '+c.cap+' U',flat:'立即按市价平双腿并停止',clear:'已在两边确认空仓并清理所有委托，解除本地跟踪'}[action];
   if(window.prompt(mode(paper)+' '+exchanges.map(e=>label[e]).join(' / ')+' '+(pair?'ETH + BTC':c.coin)+' · '+msg+'，输入「'+confirm+'」确认')!==confirm)return;
  }
  wait(true);fail('');
  try{
   await json('account',{method:'POST',headers:{'Content-Type':'application/json','X-Structure-Token':token},
    body:JSON.stringify({name:n,action,paper,session:x?.session,confirm,...c,...(action==='connect'?{keys}:{})})});
   setKeys({});setDemo(true);
  }catch(e){fail(e.message)}
  finally{await refresh();wait(false)}
 }
 const running=x?.running;
 return <>
  <section>
   <div className="ab-row"><h3>{pair?'BTC / ETH 配对统计套利':'OKX / Bitget 资金费率套利'}</h3>
    {!running&&<button onClick={()=>reload(nonce+1)}>刷新行情</button>}</div>
   <fieldset disabled={busy||locked||!!tracked}>
    <div className="ab-row">
    {pair?<><select aria-label="交易所" value={c.exchange} onChange={e=>update('exchange',e.target.value)}><option value="okx">OKX</option><option value="bitget">Bitget</option></select>
    <select aria-label="周期" value={c.period} onChange={e=>update('period',e.target.value)}>{['5m','15m','1h'].map(v=><option key={v}>{v}</option>)}</select></>:
    <select aria-label="币种" value={c.coin} onChange={e=>update('coin',e.target.value)}><option>BTC</option><option>ETH</option></select>}
    </div>
   </fieldset>
   {!running&&feedError&&<p className="ab-red">{feedError}</p>}
   <Signal s={running?x.signal:signal} live={running} pair={pair} config={c}/>
  </section>
  <section>
   <div className="ab-row"><h3>账户与执行</h3><b className={paper?'ab-green':'ab-red'}>{authorized?mode(paper)+' · '+status(x):'交易所状态未读取'}</b></div>
   <fieldset disabled={busy||locked||!!tracked}>
    <div className="ab-grid">{Object.entries(fields).map(([k,v])=><label key={k}>{v}<input type="number" step="any" value={c[k]} onChange={e=>update(k,e.target.value)}/></label>)}</div>
    <select aria-label="执行环境" value={paper?'demo':'live'} onChange={e=>{setDemo(e.target.value==='demo');setKeys({})}}>
     <option value="demo">官方模拟盘</option><option value="live">实盘 · 真实资金</option>
    </select>
   </fieldset>
   <small>USDT 永续 · 单向全仓 · 使用专用子账户，策略间不要共用账户。交易所杠杆沿用原设置。开仓附 8% 单腿应急止损，双腿无法保证同时成交。停止开仓后继续管理已有仓位。</small>
   {!paper&&<p className="ab-red">实盘会动用真实资金。请先完成官方模拟验证，仅授权读取和交易。全仓保证金和单腿风险可能使亏损超过预设止损。</p>}
   <fieldset disabled={busy||!authorized}>
   {!locked?<>{exchanges.map(e=><div key={e} className="ab-keys">
    <b>{label[e]}</b>{['key','secret','passphrase'].map(k=><input key={k} type="password" autoComplete="new-password" placeholder={k==='key'?'API Key':k} value={keys[e]?.[k]||''}
      onChange={ev=>setKeys({...keys,[e]:{...keys[e],[k]:ev.target.value}})}/>)}
   </div>)}<button onClick={()=>act('connect')}>验证并连接{mode(paper)}</button></>:
   <>
    {x.balances.map((a,i)=>{const e=pair?c.exchange:exchanges[i];return <p key={i}>{label[e]} · {pair?['ETH','BTC'][i]:c.coin}　{x.hints[e]}　可用 {fmt(a.available)} U　权益 {fmt(a.equity)} U</p>})}
    <div className="ab-actions">
     <button onClick={()=>act('balance')}>查余额</button>
     <button className={paper?'ab-go':'ab-red'} disabled={running||!!x.pending.length} onClick={()=>act('start')}>启动{mode(paper)}</button>
     <button disabled={!running||!x.enabled} onClick={()=>act('stop')}>停止新开仓</button>
     <button disabled={!x.position.length||!!x.pending.length} onClick={()=>act('flat')}>平双腿并停止</button>
     <button disabled={running||!!tracked} onClick={()=>act('disconnect')}>断开并清除密钥</button>
     {!running&&!!tracked&&<button onClick={()=>act('clear')}>已在交易所清仓，解除跟踪</button>}
    </div>
   </>}
   </fieldset>
   {busy&&<p>正在核对账户，请勿重复操作…</p>}
   {(err||x?.error)&&<p role="alert" className="ab-red">{err||x.error}</p>}
  </section>
  <section><h3>双腿持仓与成交 {x?.config?' · '+mode(x.paper):''}</h3>
   {x?.pending?.map(p=><p className="ab-red" key={p.client}>待核对 {p.exchange} {p.coin} {p.client} {p.rescue}</p>)}
   {!authorized?<p>未读取交易所持仓，请在交易所核对。</p>:x?.position?.length?x.position.map(p=><p key={p.coin+p.exchange}>{label[p.exchange]} {p.coin} · {p.d>0?'多':'空'} {p.qty} @ {p.entry}　保护价 {p.stop}</p>):<p>当前无本页确认的双腿持仓</p>}
   {(x?.mark||x?.lastResult)&&<p>{x.mark?'持仓':'上次平仓'}价差损益（扣估算手续费，不含资金费） {fmt((x.mark||x.lastResult).net,4)} U · 实际资金费及总盈亏以交易所账单为准</p>}
   <div className="ab-scroll"><table><thead><tr>{['本地时间','交易所','币种','方向','数量','均价','原因','订单号'].map(v=><th key={v}>{v}</th>)}</tr></thead>
   <tbody>{x?.orders?.map(o=><tr key={o.client}><td>{date(o.time)}</td><td>{label[o.exchange]}</td><td>{o.coin}</td><td>{o.side}</td><td>{o.qty}</td><td>{o.price}</td><td>{o.reason}</td><td>{o.id}</td></tr>)}</tbody></table></div>
  </section>
 </>
}

export default function Arbitrage(){
 const [expanded,expand]=useState('');
 const [draft,setDraft]=useState('');
 const [n,select]=useState('A11'),[token,setToken]=useState(''),[books,setBooks]=useState({}),[error,setError]=useState('');
 const serial=useRef(0);
 async function refresh(){
  if(!token&&(!secure||draft))return;
  const id=++serial.current;
  try{
   const data=await json('account',{headers:{'X-Structure-Token':token}});
   if(id===serial.current){setBooks(data);setError('')}
  }catch(e){if(id===serial.current)setError(e.message)}
 }
 useEffect(()=>{if(n==='A11')return;refresh();const t=setInterval(refresh,15000);return ()=>{clearInterval(t);serial.current++}},[token,!!draft,n]);
 return <div className="ab"><div className="ab-wrap">
  <div className="ab-row"><h2>对冲套利</h2><small>双腿执行 · USDT 永续</small></div>
  <StrategyStorage arb/>
  <div className="ab-legs ab-tabs">
   <button aria-pressed={n==='A11'} onClick={()=>select('A11')}><b>A11　跨所套利</b><small>价差 + 资金费 · 模拟</small></button>
   <button aria-pressed={n==='A5'} onClick={()=>select('A5')}><b>A5　全市场雷达</b><small>{!books.A5||error?'交易所状态未读取':books.A5?.connected||books.A5?.position?.length||books.A5?.pending?.length?mode(books.A5.paper)+' · '+status(books.A5):'本地模拟 · 独立扫描'}</small></button><button aria-pressed={n==='A10'} onClick={()=>select('A10')}><b>A10　价差回归</b><small>实时盘口 · 本地模拟</small></button>{names.map(k=><button key={k} aria-pressed={n===k} onClick={()=>select(k)}><b>{k}　{k==='A1'?'配对价差':'资金费率'}</b>
   <small>{books[k]?.connected||books[k]?.position?.length||books[k]?.pending?.length?mode(books[k].paper)+' · '+status(books[k]):'本地模拟 · 独立运行'}</small></button>)}</div>
  {n==='A11'?<Combo/>:n==='A10'?<SpreadPaper/>:<>
  <section>
   {!secure&&<small className="ab-red">HTTP 会明文传输管理口令和 API 密钥。即使关闭提现，密钥泄露仍可能导致交易损失。建议使用 HTTPS 或可信加密隧道。本地模拟无需口令。</small>}
   <form className="ab-actions" onSubmit={e=>{e.preventDefault();if(draft===token)refresh();else setToken(draft)}}>
    <input type="password" autoComplete="off" value={draft} placeholder="管理口令 · 远程必填" onChange={e=>{serial.current++;setBooks({});setError('');setToken('');setDraft(e.target.value)}}/>
    <button disabled={!secure&&!draft}>{token?'刷新账户状态':'验证并刷新账户'}</button>
   </form>
   {error&&<p className="ab-red">{error}</p>}
   <small>切换页面不会停止后台。凭据仅在服务内存，重启后需重连并恢复管理。异常暂停时请立即到交易所检查两腿和挂单。</small>
  </section>
  {n==='A5'?<><RadarExecution x={books.A5} token={token} refresh={refresh} request={json} authorized={!!books.A5&&!error}/><Radar/></>:
   <>
    <details key={'account'+n} onToggle={e=>expand(e.currentTarget.open?n:'')} open={!!(expanded===n||books[n]?.connected||books[n]?.position?.length||books[n]?.pending?.length)}>
     <summary>{n} 自定义行情预览及交易所官方模拟盘与实盘配置 · 不影响本地模拟</summary>
     <Panel key={n} n={n} x={books[n]} token={token} refresh={refresh} authorized={!!books[n]&&!error} visible={expanded===n}/>
    </details>
    <PairLocal key={n} n={n} request={json} Signal={Signal}/>
   </>}
  </>}
 </div></div>
}




