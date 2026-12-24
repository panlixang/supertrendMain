// node --test eth-paper.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {account,advance,validate,sync,H,closePosition} from './eth-paper.mjs';
const load=name=>JSON.parse(fs.readFileSync(new URL(name,import.meta.url)));
const rows=load('eth-demo.json'),model=load('eth-model.json');
const t=Date.UTC(2026,9,2,5),i=rows.findIndex(x=>x[0]===t);
const feed=(j)=>rows.slice(0,j+1);
test('Frozen ETH replay agrees with independent Oct–Nov research ledger',()=>{
  validate(rows);
  let a=account();
  for(let j=2400;j<rows.length;j++)a=advance(a,rows,j,model);
  assert.equal(a.orders.length,24);
  assert.equal(a.position,null);
  assert(Math.abs(a.cash-9576.684851495553)<1e-6);
});
test('Closed bars only, no retroactive or duplicate orders, stop entries still exits',()=>{
  const armed={...account(),enabled:true};
  const prev=sync(armed,feed(i-1),model,t-H);
  assert.equal(sync(armed,feed(i),model,t).position,null);
  assert.equal(sync(prev,feed(i),model,t+130000).position,null);
  const a=sync(prev,feed(i),model,t);
  assert.equal(a.position.entry,2741.81);
  assert.equal(a.orders.length,1);
  assert.deepEqual(sync(a,feed(i),model,t+30000),a);
  const copy=feed(i);copy[i]=[t,2741.81,5000,1800,4100,20,0];
  assert.deepEqual(sync(prev,copy,model,t),a);
  const flat=sync({...a,enabled:false},feed(i+10),model,t+10*H);
  assert.equal(flat.orders.length,2);assert.equal(flat.position,null);
  assert(Math.abs(flat.cash/10000-1+.013345345519602203)<1e-9);
  assert.equal(closePosition(a,t+1000,2700,'test').position,null);
  assert.throws(()=>sync(prev,feed(i),model,t+H));
  assert.throws(()=>validate(feed(i).filter((_,n)=>n!==88)));
  assert.throws(()=>account(-1));
});