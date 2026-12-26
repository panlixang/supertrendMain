import React,{useEffect,useRef,useState} from 'react';
import StructureChart from './StructureChart';
const coins={v14:'ETH',wave:'BTC'};
const blank={api_key:'',api_secret:'',passphrase:''};
const title=x=>x?.paper?'交易所模拟盘':'实盘';
const date=t=>t?new Date(t).toISOString().slice(0,19).replace('T',' '):'—';
const channel=x=>x?.exchange?.toUpperCase()+' · '+title(x);
export function Exchange({paper,children}){
 const [name,setName]=useState('v14'),[remote,setRemote]=useState(false);
 const [accounts,setAccounts]=useState({}),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [token,setToken]=useState(''),[form,edit]=useState(blank),[exchange,choose]=useState('okx'),[demo,setDemo]=useState(true);
 const [cap,setCap]=useState('100'),[focus,locate]=useState(null);
 const serial=useRef(0),chart=useRef(null);
 const x=accounts[name],coin=coins[name],active=!!coins[paper],locked=x?.connected;
 const selected=locked?x.exchange:exchange,sim=locked?x.paper:demo;
 useEffect(()=>{if(coins[paper])setName(paper);edit(blank);locate(null);setCap('100');setDemo(true)},[paper]);
 const unsafe=window.location.protocol==='http:'&&!window.isSecureContext;
 async function request(action,extra={}){
  const id=++serial.current;
  if(action)setBusy(true);
  try{
   const res=await fetch('/api/structure/account',{cache:'no-store',headers:{'Content-Type':'application/json','X-Structure-Token':token},
    ...(action?{method:'POST',body:JSON.stringify({name,action,exchange:selected,paper:sim,session:x?.session,...extra})}:{})});
   const data=await res.json();
   if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'请求失败');
   if(id===serial.current){setAccounts(data);setError('');if(action==='connect'){edit(blank);setRemote(true)}}
  }catch(e){if(id===serial.current)setError(e.message)}
  finally{if(action)setBusy(false)}
 }
 useEffect(()=>{
  if(busy||(unsafe&&(!remote||!accounts.v14)))return;
  const timer=setInterval(()=>request(),8000);
  return ()=>clearInterval(timer);
 },[busy,token,unsafe,remote,!!accounts.v14]);
 useEffect(()=>{if(!unsafe)request()},[]);
 function act(action){
  const confirm=(action==='clear'?'已核对空仓':sim?'模拟':'实盘')+coin;
  const msg=action==='start'?'启动策略，名义预算 '+cap+' USDT':action==='flat'?'立即市价平掉本策略仓位并停止':'确认已在交易所处理完所有委托和持仓，清除本地跟踪';
  if(!sim||action==='clear'){
   if(window.prompt(channel(x)+' · '+msg+'。输入「'+confirm+'」确认')!==confirm)return;
  }else if(!window.confirm(channel(x)+' · '+coin+' '+msg+'？'))return;
  request(action,{confirm,cap:Number(cap)});
 }
 const ready=x?.connected&&name===paper;
 return <>
  {paper==='SPY'||paper==='QQQ'?<section><header><h3>美股 ETF · 本地模拟</h3><strong>USD · 仅做多</strong></header><small>独立模拟资金，不连接加密交易所。切换视图不会停止 ETH / BTC 后台任务。</small></section>:<section className="ks-ex">
   <header><h3>交易所配置</h3><div className="ks-tools">
    <button aria-pressed={!remote} onClick={()=>setRemote(false)}>本地模拟</button>
    <button aria-pressed={remote} onClick={()=>setRemote(true)}>交易所执行</button>
   </div></header>
   <div className="ks-tools">{Object.entries(coins).map(([k,c])=>{
    const a=accounts[k];
    return <small key={k} className={a&&!a.paper&&a.exchange?'loss':''}>{c}　{a?.exchange?channel(a):'未连接'} · {a?.armed?a.enabled?'运行中':'仅管理持仓':a?.position||a?.pending?'待核对':'未运行'}</small>
   })}</div>
   <small>切换视图或策略不停止后台任务。两套策略分别配置，请使用专用子账户，避免和其他页面操作同一合约。</small>
   {remote&&unsafe&&<p className="warn">HTTP 不加密。管理口令、API 密钥和交易指令可能被截获或篡改。建议使用 HTTPS，尤其是实盘。填好管理口令后点「刷新状态」。</p>}
   {remote&&active&&name===paper&&<fieldset disabled={busy}>
    <div className="ks-tools">
     <b>{coin}USDT 永续</b>
     <select aria-label="交易所" disabled={locked} value={selected} onChange={e=>{choose(e.target.value);edit(blank)}}>
      <option value="okx">OKX</option><option value="bitget">Bitget</option>
     </select>
     <select aria-label="交易环境" className={sim?'':'loss'} disabled={locked} value={sim?'demo':'live'} onChange={e=>{setDemo(e.target.value==='demo');edit(blank)}}>
      <option value="demo">交易所模拟盘</option><option value="live">实盘 · 真实资金</option>
     </select>
     <input type="password" autoComplete="off" placeholder="管理口令（远程必填）" value={token} onChange={e=>{serial.current++;setToken(e.target.value);setAccounts({})}}/>
     <button onClick={()=>request()}>刷新状态</button>
    </div>
    {!sim&&<p className="loss">实盘使用真实资金，市价委托可能滑点。请只授权读取和合约交易，不要开启提币权限。</p>}
    {!locked?<div className="ks-tools">
     {Object.entries({api_key:'API Key',api_secret:'Secret',passphrase:'Passphrase'}).map(([k,v])=>
       <input key={k} type="password" placeholder={v} aria-label={v} autoComplete="new-password" value={form[k]} onChange={e=>edit({...form,[k]:e.target.value})}/>)}
     <button disabled={Object.values(form).some(v=>!v.trim())} onClick={()=>request('connect',form)}>验证并连接</button>
    </div>:<div className="ks-tools">
     <span>{x.hint}　权益 {x.balance?.equity} U　可用 {x.balance?.available} U</span>
     <button onClick={()=>request('ping')}>查账户</button>
     <button disabled={x.armed||!!x.position||!!x.pending} onClick={()=>{setDemo(true);request('disconnect')}}>断开并清除密钥</button>
    </div>}
    <small>密钥仅在后端内存中使用，重启后需重连原账户。模拟和实盘密钥不通用。更换账户会切换成交记录。</small>
   </fieldset>}
   {remote&&error&&<p role="alert" className="warn">{error}</p>}
   {!active&&<small>旧版和历史回测仅供本地使用。</small>}
  </section>}
  {children[0]}
  {remote&&active?<div className="ks-paper">
   <section><header><h3>{coin} · {name==='wave'?'浪形 V6-A':'V14-A'}　{ready?channel(x):'等待连接'}</h3>
    <strong>{x?.armed?x.enabled?'自动执行中':'仅管理持仓':'未运行'}</strong></header>
    <p>信号及退出依据币安永续报价账，使用所选交易所的单向全仓合约。开仓附初始止损，动态退出依赖后台在线。交易所自行触发的止损请在交易所核对。账户杠杆沿用交易所设置。</p>
    {ready&&<>
     <div className="ks-tools">
      <label>名义预算 USDT　<input type="number" min="10" max="1000000" disabled={busy||x.armed} value={cap} onChange={e=>setCap(e.target.value)}/></label>
      <button disabled={busy||x.armed||!!x.pending||!(+cap>=10)} onClick={()=>act('start')}>{x.paper?'启动交易所模拟':'确认启动实盘'}</button>
      <button disabled={busy||!x.armed||!x.enabled} onClick={()=>request('stop')}>停止新开仓</button>
      <button disabled={busy||!x.position||!!x.pending} onClick={()=>act('flat')}>平仓并停止</button>
     </div>
     <small>上次预算 {x.cap} U　信号行情 {date(x.tick?.at)} UTC　{x.position?(x.position.d>0?'多头':'空头')+' '+x.position.qty+' '+coin+' @ '+x.position.entry+' · 初始止损 '+x.position.stop:'本页无已确认持仓'}</small>
     {x.error&&<p className="warn">{x.error}</p>}
     {x.pending&&<p className="loss">待核对委托 {x.pending.client}　{x.pending.id}</p>}
     {!x.armed&&(x.pending||x.position||x.error)&&<div className="ks-tools">
      <button disabled={busy} onClick={()=>request('review')}>核对订单和持仓</button>
      <button disabled={busy} onClick={()=>act('clear')}>已在交易所清仓，解除跟踪</button>
     </div>}
    </>}
   </section>
   <div ref={chart}><StructureChart key={name+String(x?.session)} coin={coin} orders={x?.orders||[]} position={x?.position} label={x?.exchange?channel(x)+' · 已确认成交':'信号行情'} focus={focus}/></div>
   <section><h3>交易所已确认成交 · UTC</h3><div className="ks-scroll"><table>
    <thead><tr>{['时间','方向','均价','数量','原因','订单号'].map(t=><th key={t}>{t}</th>)}</tr></thead>
    <tbody>{x?.orders?.map(o=><tr key={o.id}><td><button onClick={()=>{locate({...o});chart.current?.scrollIntoView()}}>{date(o.time)}</button></td><td>{o.side}</td><td>{o.price}</td><td>{o.qty}</td><td>{o.reason}</td><td>{o.id}</td></tr>)}</tbody>
   </table></div></section>
  </div>:children[1]}
 </>;
}
