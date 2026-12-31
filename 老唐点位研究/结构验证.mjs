// 本模块只读取估算时点之前的成交与公开信息，不回填未来图示。
import assert from 'node:assert/strict';

const published = {
  id: '1986094997578625229', time: 1762356921,
  prices: [75180, 94150, 103824, 108620, 112975],
};

function vwap(volume, end, days) {
  let btc = 0, usd = 0;
  for (let i=end-days*24; i<end; i++) {
    btc += volume[i][0];
    usd += volume[i][1];
  }
  return usd/btc;
}

// 价格分箱只按小时均价归属，不把小时线误当成逐笔成交。
function volumeNode(volume, end, days) {
  const bins = new Map();
  for (const [btc,usd] of volume.slice(end-days*24,end)) {
    const k = Math.round(usd/btc/100);
    bins.set(k,(bins.get(k)??0)+btc);
  }
  return 100 * [...bins].sort((a,b)=>b[1]-a[1])[0][0];
}

function neckline(bars, end, side) {
  const recent = bars.slice(Math.max(0,end-60),end);
  // 以形态低点之间的反弹高点作为底颈线，顶颈线对称。
  const turns=[];
  const price=b=>side<0?b.low:b.high;
  for(let i=2;i<recent.length-2;i++){
    const p=price(recent[i]);
    if(recent.slice(i-2,i+3).every(b=>side*(p-price(b))>=0))turns.push(i);
  }
  const points=[];
  for(let j=1;j<turns.length;j++){
    const a=turns[j-1], b=turns[j];
    if(b-a<3 || Math.abs(price(recent[a])-price(recent[b]))>recent[b].v)continue;
    const between=recent.slice(a+1,b);
    const level=side<0?Math.max(...between.map(k=>k.high)):Math.min(...between.map(k=>k.low));
    if(recent.slice(b+1).some(k=>side*(level-k.close)>0))points.push(level);
  }
  return points;
}

function impulse(h,volume,end,side,requireVolume,segment=false) {
  const points=[];
  // 突破前 24 小时高低，实体至少一倍前 20 小时平均振幅。连续突破归入一段。
  let last=-Infinity;
  for(let i=end-7*24;i<end;i++){
    const before=h.slice(i-24,i);
    const boundary=side<0?Math.max(...before.map(b=>b[0])):Math.min(...before.map(b=>b[1]));
    const close=h[i][2];
    if(side*(boundary-close)<=0)continue;
    if(side*(h[i-1][2]-close)<before.slice(-20).reduce((s,b)=>s+b[0]-b[1],0)/20)continue;
    if(requireVolume && volume[i][0]<1.5*volume.slice(i-20,i).reduce((s,b)=>s+b[0],0)/20)continue;
    if(segment && i+3>=end)continue;
    if(i-last<=3)points.pop();
    const next=h.slice(i,i+4);
    points.push(!segment?close:side<0?Math.max(...next.map(b=>b[0])):Math.min(...next.map(b=>b[1])));
    last=i;
  }
  return points;
}

export function review({h,volume,reports,series,start,hour,mean,median,date,round,link,csv,error,overlap,samples}){
  assert.equal(h.length,volume.length);
  assert(volume.every(([btc,usd],i)=>btc>0&&usd/btc>=h[i][1]&&usd/btc<=h[i][0]));
  const windows=[7,14,30,60];
  const keys=windows.flatMap(n=>[n+'日VWAP',n+'日成交密集价',n+'日收盘均价']);
  const levels=[],seen=new Set();
  // 2024-08-17 同帖对同一条线写了两个不同值，不推断哪一个正确。
  reports=reports.filter(p=>p.id!=='1824820820532945004');
  for(const p of [...reports.map(r=>({...r,prices:r.lines})),published].sort((a,b)=>a.time-b.time)){
    for(const x of p.prices){
      if(seen.has(x))continue;
      seen.add(x);
      const i=Math.floor((p.time-start)/hour);
      const values=windows.flatMap(n=>[vwap(volume,i,n),volumeNode(volume,i,n),
        mean(h.slice(i-n*24,i).map(b=>b[2]))]);
      levels.push({x,p,values});
    }
  }
  csv('控盘线来源',[['本样本首次提及','原帖','控盘价',...keys],...levels.map(({x,p,values})=>
    [date(p.time),link(p),x,...values.map(round)])]);
  for(const [i,k] of keys.entries()){
    const errors=levels.map(l=>Math.abs(l.values[i]/l.x-1)*100);
    console.log(k,round(median(errors)),errors.filter(x=>x<=.5).length,'/',errors.length);
  }
  const methods=['反推','前文控盘线','12H颈线','突破不筛量','放量突破','放量段极值','三项合并'];
  const details=[['发文时间','估算时间','原帖','档位','原下沿','原上沿','反推下沿','反推上沿',
    ...methods.slice(1).flatMap(k=>[k+'参考价',k+'下沿',k+'上沿',k+'误差%'])]];
  const summary=[['年份','时段','档位','方法','区间数','实际移动','误差降低','误差增加','相交数','相交率%','中位误差%','平均误差%','两端均在0.5%内']];
  for(const {year,mode,sample} of samples){
    const results=[];
    for(const r of sample){
      const [a,b]=r.反推, center=(a+b)/2;
      const end=Math.floor((r.slot-start)/hour);
      const prev=reports.findLast(p=>p.time<r.slot&&p.lines.length);
      const lines=r.slot>published.time?published.prices:prev?.lines??[];
      const neck=neckline(series[2][1],Math.floor(end/12),r.side);
      const plain=impulse(h,volume,end,r.side,false);
      const heavy=impulse(h,volume,end,r.side,true);
      const segment=impulse(h,volume,end,r.side,true,true);
      const candidates=[[],lines,neck,plain,heavy,segment,[...lines,...neck,...segment]];
      const record=[date(r.time),date(r.slot),link(r),r.name,r.lo,r.hi,round(a),round(b)];
      for(const [j,method] of methods.entries()){
        const anchor=candidates[j].filter(x=>(x-r.base)*r.side>(b-a)/2&&Math.abs(x-center)<=2*r.v)
          .sort((x,y)=>Math.abs(x-center)-Math.abs(y-center))[0];
        const shift=anchor==null?0:(anchor-center)/2;
        const zone=[a+shift,b+shift];
        assert(zone[1]>zone[0] && (r.side<0?zone[1]<r.base:zone[0]>r.base));
        const e=error(r,zone);
        results.push({method,name:r.name,e,change:e-error(r,r.反推),shift,hit:overlap(r,zone),
          tight:Math.max(Math.abs(zone[0]/r.lo-1),Math.abs(zone[1]/r.hi-1))<=.005});
        if(j)record.push(anchor==null?'':round(anchor),...zone.map(round),round(e));
      }
      if(mode==='页面最近时段')details.push(record);
    }
    for(const name of ['短线支撑','短线压力','短线'])for(const method of methods){
      const a=results.filter(r=>r.method===method&&r.name.startsWith(name));
      const hit=a.filter(r=>r.hit).length;
      summary.push([year,mode,name,method,a.length,a.filter(r=>r.shift).length,
        a.filter(r=>r.change<0).length,a.filter(r=>r.change>0).length,hit,round(100*hit/a.length),
        round(median(a.map(r=>r.e))),round(mean(a.map(r=>r.e))),a.filter(r=>r.tight).length]);
    }
  }
  csv('结构逐条',details);
  csv('结构复核',summary);
}
