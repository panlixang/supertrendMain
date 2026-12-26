import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {simulate,signals,localTime} from './etf.mjs';
const data=JSON.parse(readFileSync(new URL('./etf-history.json',import.meta.url)));
for(const [sym,nav,dd,count] of [['SPY',2669.986053040919,.1847944317353737,52],['QQQ',3225.081343532537,.19031511157246706,110]]){
 test(sym+' frozen replay and next-open fills',()=>{
  const rows=data[sym],r=simulate(sym,rows,1000);
  assert(Math.abs(r.nav-nav)<1e-8&&Math.abs(r.dd-dd)<1e-10);
  assert.equal(r.orders.length,count);
  const s=signals(sym,rows);
  for(const o of r.orders.slice(0,-1)){
   const i=rows.findIndex(row=>Date.parse(row[0])===o.time);
   assert.equal(o.price,rows[i][1]);
   assert.equal(o.qty>0,s[i-1].long);
   assert.deepEqual(signals(sym,rows.slice(0,i)).at(-1),s[i-1]);
  }
 });
 test(sym+' no retroactive paper fills',()=>{
  const rows=data[sym].slice(0,85);
  const i=signals(sym,rows).findIndex((s,j)=>j>60&&s?.long)+1;
  assert(i>60&&i<rows.length);
  const d=rows[i][0],a=rows.slice(0,i+1);
  const r=simulate(sym,a,100,d+' 09:29');
  assert.equal(r.orders.length,1);assert(r.q>0&&r.cash>=0);
  assert.equal(simulate(sym,a,100,d+' 09:30').orders.length,0);
 });
}
test('New York open across DST',()=>{
 assert.equal(localTime(Date.parse('2026-07-01T13:30Z')),'2026-07-01 09:30');
 assert.equal(localTime(Date.parse('2026-01-02T14:30Z')),'2026-01-02 09:30');
});
