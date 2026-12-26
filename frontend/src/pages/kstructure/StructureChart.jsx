import React,{useEffect,useMemo,useRef,useState} from 'react';
import {createChart,CrosshairMode} from 'lightweight-charts';

const periods={'5m':300,'15m':900,'1h':3600,'4h':14400,'1d':86400};
const stamp=t=>new Date(t).toISOString().slice(0,16).replace('T',' ');
const buy=s=>['买入','开多','平空'].includes(s);
const color=s=>buy(s)?'#24d6ac':'#ff7380';
export default function StructureChart({coin,orders,position,label,focus,archive,etf=false}){
 const host=useRef(null),api=useRef(null);
 const [period,select]=useState(etf?'1d':archive?'1h':'15m'),[message,note]=useState(''),[hover,setHover]=useState('');
 const [range,setRange]=useState([]),[pick,setPick]=useState(null);
 useEffect(()=>setPick(focus||null),[focus]);
 const step=periods[period],target=pick?.time;
 useEffect(()=>{
  if(etf&&target)host.current?.scrollIntoView({block:'center',behavior:'smooth'});
 },[etf,pick,target]);
 const bucket=t=>Math.floor(t/1000/step)*step;
 const marks=useMemo(()=>orders.filter(o=>o.time&&o.price).map(o=>({
   time:bucket(o.time),position:buy(o.side)?'belowBar':'aboveBar',
   shape:buy(o.side)?'arrowUp':'arrowDown',color:color(o.side),text:o.side+' '+Number(o.price).toFixed(2)
 })).sort((a,b)=>a.time-b.time),[orders,step]);
 useEffect(()=>{
   const chart=createChart(host.current,{autoSize:true,layout:{background:{color:'#10161c'},textColor:'#abb8c4'},
    grid:{vertLines:{color:'#202a31'},horzLines:{color:'#202a31'}},crosshair:{mode:CrosshairMode.Normal},
    timeScale:{timeVisible:true,secondsVisible:false,rightOffset:6},localization:{locale:'zh-CN'}});
   const series=chart.addCandlestickSeries({upColor:'#20b99b',downColor:'#ed6376',borderVisible:false,
    wickUpColor:'#20b99b',wickDownColor:'#ed6376'});
   chart.subscribeCrosshairMove(p=>{
    const b=p.seriesData.get(series);
    setHover(b?(etf?stamp(b.time*1000).slice(0,10):stamp(b.time*1000)+' UTC')+'　开 '+b.open+'　高 '+b.high+'　低 '+b.low+'　收 '+b.close:'');
   });
   api.current={series,chart};
   return ()=>{api.current=null;chart.remove()};
 },[]);
 useEffect(()=>{
   let active=true,timer,first=true;
   const {series,chart}=api.current;
   series.setData([]);setRange([]);setHover('');
   async function refresh(){
    try{
     note(first?'加载 K 线…':'');
     const end=target?Math.min(Date.now(),target+60*step*1000):0;
     let rows;
     if(archive){
      rows=archive.filter(r=>!end||r[0]<=end).slice(etf?0:-500).map(([t,open,high,low,close])=>({time:t/1000,open,high,low,close}));
     }else{
      const res=await fetch('/api/structure/candles?symbol='+coin+'USDT&interval='+period+'&end='+end,{signal:AbortSignal.timeout(13000)});
      if(!res.ok)throw Error();
      rows=await res.json();
     }
     if(!active)return;
     if(!rows.length)throw Error();
     series.setData(rows);
     const lo=rows[0].time,hi=rows.at(-1).time;
     setRange([lo,hi]);
     if(first)chart.timeScale().setVisibleLogicalRange({from:Math.max(0,rows.length-116),to:rows.length+4});
     first=false;note(target&&(bucket(target)<lo||bucket(target)>hi)?'该笔成交不在可用行情范围':'');
    }catch{if(active)note('K 线暂不可用，请检查行情服务。')}
    if(active&&!archive&&!target)timer=setTimeout(refresh,20000);
   }
   refresh();return ()=>{active=false;clearTimeout(timer)};
 },[coin,period,target,archive]);
 useEffect(()=>{
  api.current.series.setMarkers(marks.filter(m=>m.time>=range[0]&&m.time<=range[1]));
 },[marks,range]);
 useEffect(()=>{
  const series=api.current.series;
  const lines=[['入场',position?.entry,'#63a8ff'],['止损',position?.stop,'#ff7380'],['目标',position?.target,'#24d6ac']]
   .filter(([,v])=>Number(v)>0&&!target).map(([title,v,c])=>series.createPriceLine({price:+v,color:c,title,lineWidth:1,lineStyle:2}));
  return ()=>{if(api.current?.series===series)lines.forEach(l=>series.removePriceLine(l))};
 },[position?.entry,position?.stop,position?.target,target]);
 return <section className="ks-chart">
   <header><h3>{coin}{etf?'':'USDT'} · {label}</h3><div className="ks-tools">
    {!archive&&Object.keys(periods).map(k=><button key={k} aria-pressed={k===period} onClick={()=>select(k)}>{k}</button>)}
    <button onClick={()=>api.current.chart.timeScale().fitContent()}>全览</button>
    <button onClick={()=>{setPick(null);api.current.chart.timeScale().scrollToRealTime()}}>最新</button>
   </div></header>
   <small>{message||hover||(etf?'纽约交易日 · 复权日线':archive?'演练行情':'币安永续信号行情 · UTC')+'　↑ 买入 / 平空　↓ 卖出 / 平多'}</small>
   <div ref={host} style={{height:'clamp(290px,43vh,540px)'}}/>
   <footer><small>{pick?(etf?stamp(pick.time).slice(0,10):stamp(pick.time)+' UTC')+'　'+pick.side+' @ '+(etf?pick.price.toFixed(2):pick.price)+'　'+(pick.reason||''):'从成交记录定位买卖点'}</small>
    <select value="" aria-label="定位成交" onChange={e=>{if(e.target.value!=='')setPick(orders[+e.target.value])}}>
     <option value="">{orders.length?'选择成交 · '+orders.length+' 笔':'暂无成交'}</option>
     {orders.map((o,i)=><option value={i} key={i}>{etf?stamp(o.time).slice(0,10):stamp(o.time)} {o.side} {etf?o.price.toFixed(2):o.price}</option>)}
    </select>
   </footer>
 </section>;
}
