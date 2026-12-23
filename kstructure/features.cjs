'use strict';
const fs = require('node:fs');
const assert = require('node:assert/strict');
const hour = 3600000;
const ratio = (a,b) => b>0 ? a/b : null;
function validate(rows,step) {
  rows.forEach(({ts,o,h,l,c,vol},i)=>{
    assert([ts,o,h,l,c,vol].every(Number.isFinite) && ts%step===0 &&
      (!i || ts-rows[i-1].ts===step) && h>=Math.max(o,c) && l<=Math.min(o,c) &&
      l>0 && vol>=0, 'Invalid candle or gap at '+i);
  });
}
function aggregate(rows) {
  const out=[];
  for(let i=0;i+3<rows.length;i++) {
    if(rows[i].ts%(4*hour)) continue;
    const a=rows.slice(i,i+4);
    out.push({ts:a[0].ts,o:a[0].o,h:Math.max(...a.map(x=>x.h)),l:Math.min(...a.map(x=>x.l)),
      c:a[3].c,vol:a.reduce((s,x)=>s+x.vol,0)});
  }
  return out;
}
function build(rows,step=hour) {
  validate(rows,step);
  let atr=null,hi,lo,dh=null,dl=null,bias=0,active=null;
  const history=[];
  return rows.map(({ts,o,h,l,c},i)=>{
    const p=rows[i-1],r=h-l,u=h-Math.max(o,c),w=Math.min(o,c)-l;
    const tr=p?Math.max(r,Math.abs(h-p.c),Math.abs(l-p.c)):r;
    const A=atr;
    atr=i?(13*atr+tr)/14:tr;
    history.push(atr);
    const prior=rows.slice(Math.max(0,i-20),i);
    const top=Math.max(...prior.map(x=>x.h)),bot=Math.min(...prior.map(x=>x.l));
    const ready=i>=20 && A>0;
    const swingReady=dh!==null && dl!==null && i>=14 && A>0;
    let bosUp=null,bosDn=null,chUp=null,chDn=null;
    if(swingReady){
      const up=!hi.used && c>hi.price+.1*A,down=!lo.used && c<lo.price-.1*A;
      if(up) hi.used=true;
      if(down) lo.used=true;
      const d=up===down?0:up?1:-1;
      bosUp=+(d===1 && bias===1); bosDn=+(d===-1 && bias===-1);
      chUp=+(d===1 && bias===-1); chDn=+(d===-1 && bias===1);
      if(d) bias=d;
    }
    let ret=null,fail=null;
    if(active && A>0){
      const {d,q,a,start}=active;
      const z=d*(c-q),touch=d===1?l<=q+.2*a:h>=q-.2*a;
      fail=z<-.1*a?d:0;
      ret=touch && z>=0?d:0;
      if(fail || ret || i-start>=8) active=null;
    }
    const br=ready?(c>top+.1*A?1:c<bot-.1*A?-1:0):null;
    if(br && (!active || active.d!==br)) active={d:br,q:br===1?top:bot,a:A,start:i};
    if(i>=6){
      const a=rows.slice(i-6,i+1),m=a[3];
      if(a.every((x,j)=>j===3 || x.h<m.h)){
        if(hi) dh=Math.sign(m.h-hi.price);
        hi={price:m.h,used:false};
      }
      if(a.every((x,j)=>j===3 || x.l>m.l)){
        if(lo) dl=Math.sign(m.l-lo.price);
        lo={price:m.l,used:false};
      }
    }
    if(!bias && dh && dh===dl) bias=dh;
    function efficiency(n){
      if(i<n) return null;
      let path=0;
      for(let j=i-n+1;j<=i;j++) path+=Math.abs(rows[j].c-rows[j-1].c);
      return ratio(Math.abs(c-rows[i-n].c),path);
    }
    return {close_ts:ts+step,body:ratio(Math.abs(c-o),r),clv:ratio(2*c-h-l,r),
      upper:ratio(u,r),lower:ratio(w,r),signed_body:i>=14?ratio(c-o,A):null,
      inside:p?+(h<=p.h && l>=p.l):null,outside:p?+(h>p.h && l<p.l):null,
      overlap:p?ratio(Math.max(0,Math.min(h,p.h)-Math.max(l,p.l)),Math.max(h,p.h)-Math.min(l,p.l)):null,
      hh:dh===null?null:+(dh>0),lh:dh===null?null:+(dh<0),
      hl:dl===null?null:+(dl>0),ll:dl===null?null:+(dl<0),
      bos_up:bosUp,bos_down:bosDn,choch_up:chUp,choch_down:chDn,
      breakout:br,failed:fail,retest:ret,
      atr_ratio:i>=33?ratio(atr,history.slice(i-20,i).reduce((s,x)=>s+x,0)/20):null,
      compression:ready?ratio(top-bot,20*A):null,expansion:i>=14?ratio(r,A):null,
      er5:efficiency(5),er10:efficiency(10),mom10:i>=14?ratio(c-rows[i-10].c,A):null};
  });
}
function compute(rows){
  const high=build(aggregate(rows),4*hour);
  let j=-1;
  return build(rows).map(x=>{
    while(high[j+1]?.close_ts<=x.close_ts) j++;
    const h=high[j];
    return {...x,htf_close_ts:h?.close_ts??null,htf_trend:h && h.hh!==null && h.hl!==null?
      h.hh*h.hl-h.lh*h.ll:null};
  });
}
module.exports={build,aggregate,compute};
if(require.main===module){
  const rows=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
  validate(rows,hour);
  const out=compute(rows);
  for(const n of [7,34,201,1003,4096,rows.length-1].filter(n=>n>0 && n<rows.length))
    assert.deepEqual(compute(rows.slice(0,n)),out.slice(0,n));
  for(const x of out){
    assert(Object.values(x).every(v=>v===null || Number.isFinite(v)));
    assert(x.htf_close_ts===null || x.htf_close_ts<=x.close_ts);
    assert(!(x.failed && x.retest));
    assert(x.bos_up+x.bos_down+x.choch_up+x.choch_down<=1);
    if(x.body!==null) assert(Math.abs(x.body+x.upper+x.lower-1)<1e-9);
  }
  console.log('rows',out.length,'4H',aggregate(rows).length);
  for(const k of ['bos_up','bos_down','choch_up','choch_down','breakout','failed','retest'])
    console.log(k,out.filter(x=>x[k]===1).length,out.filter(x=>x[k]===-1).length);
  if(process.argv[3]){
    const stream=fs.createWriteStream(process.argv[3],{flags:'wx'});
    stream.write(Object.keys(out[0]).join(',')+'\n');
    for(const x of out) stream.write(Object.values(x).join(',')+'\n');
    stream.end();
  }
}
