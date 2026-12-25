import test from 'node:test';
import assert from 'node:assert/strict';
import {compactStatus,createFlyStore,compactActivity} from './fly-bridge.mjs';
import {createGateway} from './server.mjs';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const sample=()=>({mode:'live',server_time:Date.now()/1000,state:{base:'13',cash:'0',key_fingerprint:'PRIVATE',expected_account:{secret:'PRIVATE'},last_decision:{side:'SELL',api_key:'PRIVATE'}},market:{candles:[],daily:[],m15:[],h1:[]},brain:{prepared:true},events:[]});
const order=()=>({side:'ASK',amount:'3.3291',price:'1.5825',remaining_amount:'2.3291',last_state:'PENDING',created:123});
test('closed orders remain in the mobile ledger after many unrelated decisions',()=>{
 const d=sample(),store=createFlyStore();
 d.state.pending=false;
 d.events=Array.from({length:50},()=>({decision:{side:'HOLD'}}));
 const rows=['CANCEL','KEEP','NEW'].map((action,i)=>({t:Date.now()-i*20000,pair:'PAXG-USDT',action,side:'BID',price:'3624.68',amount:'0.0020'}));
 d.market.ticker={dual:{order_history:{rows,partial:false}}};
 store.put(compactStatus(d));
 const data=store.get('live');
 assert.equal(data.events.length,8);
 assert.equal(data.state.pending_order,null);
 assert.deepEqual(data.market.ticker.dual.order_history.rows,rows);
 assert.equal(store.get('paper'),null);
 for(const [file,expectedLabels] of [['fly.js',['掛單 · PAXG','保留 · PAXG','撤單 · PAXG','7.24936 USDT']],['../neural-trader/dashboard/app.js',['新掛 · PAXG','保留原單 · PAXG','撤單請求 · PAXG','7.24936 USDT']]]){
  const js=readFileSync(new URL(file,import.meta.url),'utf8');
  const nodes={'open-order':{parentElement:{},after(el){nodes[el.id]=el;}}};
  const document={createElement(){return {style:{},items:[],setAttribute(){},replaceChildren(){this.items=[];},append(el){this.items.push(el);}};}};
  const ctx={document,$:key=>nodes[key],when:String};
  vm.runInNewContext(js.slice(js.indexOf('let orderHistoryMode='),js.indexOf('let fixedSnapshot=')),ctx);
  ctx.renderOrderHistory(data);
  const text=JSON.stringify(nodes['order-history']);
  for(const label of expectedLabels)assert.ok(text.includes(label));
  ctx.renderOrderHistory({mode:'paper'});
  assert.ok(!JSON.stringify(nodes['order-history']).includes('PAXG'));
 }
});
function pending(){
 const d=sample();
 d.exits=[];
 d.runtime={phase:'waiting_order',time:d.server_time};
 d.state.stop_policy={profit_target_usdt:'200',profit_action:'hold_assets',private:'PRIVATE'};
 d.state.pending=true;
 d.state.pending_order={...order(),filled_amount:'1',original_quote_usdt:'5.26830075',remaining_quote_usdt:'3.68580075',
  client_order_id:'PRIVATE',exchange_id:'PRIVATE',identity_verified:true,last_checked:d.server_time-3};
 return d;
}
test('only public order fields and applicable profit settings survive both relays',()=>{
 const d=pending(),store=createFlyStore();
 store.put(compactStatus(d));
 const s=store.get('live').state;
 assert.ok(!JSON.stringify(s).includes('PRIVATE'));
 assert.equal(s.pending_order.remaining_quote_usdt,'3.68580075');
 assert.equal(s.stop_policy.profit_action,'hold_assets');
 const old={...d,state:{pending:true,pending_order:order()}};
 store.put(old);
 assert.equal(store.get('live').state.pending_order.last_checked,d.state.pending_order.last_checked);
 old.state.pending_order.remaining_amount='1';
 store.put(old);
 assert.equal(store.get('live').state.pending_order.identity_verified,undefined);
 store.put({...d,state:{pending:false},server_time:d.server_time+2});
 store.put(d);
 assert.equal(store.get('live').state.pending_order,null);
});
for(const [source,html] of [['fly.js','fly.html'],['../neural-trader/dashboard/app.js','../neural-trader/dashboard/index.html']]){
 test(source+' shows original and unfilled quote separately, never verifies a stale or legacy order',()=>{
  const read=name=>readFileSync(new URL(name,import.meta.url),'utf8');
  const ui=Object.fromEntries([...read(html).matchAll(/\bid="([^"]+)"/g)].map(m=>[m[1],{dataset:{},classList:{toggle(){}},setAttribute(){},removeAttribute(key){delete this[key];},addEventListener(){},replaceChildren(){}}]));
  const context={document:{getElementById:id=>ui[id]},window:{},setInterval(){},setTimeout(){},clearTimeout(){},AbortController,fetch:()=>new Promise(()=>{})};
  const marker={time:1797721907.5994,equity_usdt:'21.921968985149120',capital_basis_usdt:'29.24325',capital_epoch:1};
  vm.runInNewContext(read(source).replace('const liveObservation=null;', 'const liveObservation='+JSON.stringify(marker)+';'),context);
  const live=pending();
  Object.assign(live.state,{initial_equity:'21.1848',estimated_equity:'21.746584377026240',estimated_pnl:'-7.496665622973760'});
  live.state.last_decision={side:'HOLD',decoder:'confidence-weighted-size-v8',
    trade_constraints:{minimum_order_usdt:'2',maker_fee_rate:'0.002',taker_fee_rate:'0.002'}};
  context.render(live);
  assert.equal(ui.alert.hidden,true);
  assert.equal(ui.pnl.textContent,'−0.18');
  assert.match(ui.initial.textContent,/21\.92/);
  if(source==='fly.js'){
    const btc=JSON.parse(JSON.stringify(live));
    btc.runtime={detail:'BTC/USDT · 等待下輪決策'};
    Object.assign(btc.state,{base:'0.00021703',capital_basis_usdt:'21.15',estimated_equity:'21.65',estimated_pnl:'.50'});
    context.render(btc);
    assert.equal(ui.base.textContent,'0.00021703');
    assert.match(ui['order-size'].textContent,/ BTC$/);
    assert.match(ui.initial.textContent,/21\.15/);
    assert.equal(ui.pnl.textContent,'+0.50');
    context.render(live);
    assert.match(ui['order-size'].textContent,/ PEARL$/);
  }
  const dual=pending();
  dual.pair='KAS-USDT';
  dual.market.ticker={pair:dual.pair,bid:'.02125',ask:'.02130',dual:{positions:{PAXG:'.002',KAS:'120'},
   focus:'KAS-USDT',time:dual.server_time,rows:{'KAS-USDT':{side:'HOLD',cost_pct:0.66,reason:'觀望'}}}};
  dual.state.base='120';
  const relayed=compactStatus(compactStatus(dual));
  assert.equal(relayed.market.ticker.dual.positions.PAXG,'.002');
  context.render(source==='fly.js'?relayed:dual);
  assert.match(ui['order-size'].textContent,/ KAS$/);
  assert.match(ui['spread'].textContent,/0\.021250/);
  context.render(live);
  assert.match(ui['minimum-order'].textContent,/2\.0000/);
  live.state.capital_epoch=2;
  live.state.capital_basis_usdt='39.24325';
  live.state.estimated_equity='31.746584377026240';
  context.render(live);
  assert.equal(ui.pnl.textContent,'−0.18');
  assert.match(ui.initial.textContent,/31\.92/);
  delete live.state.last_decision.trade_constraints;
  context.render(live);
  assert.equal(ui.alert.hidden,false);
  assert.doesNotMatch(ui.alert.textContent,/重啟|重新啟動/);
  live.mode='paper';
  context.render(live);
  assert.equal(ui.pnl.textContent,'−7.50');
  const d=pending();
  d.state.last_decision={side:'HOLD',pending_order_action:'KEEP'};
  context.render(d);
  assert.equal(ui['order-state'].textContent,'BigONE 已核對');
  assert.equal(ui['order-original'].textContent,'5.26830075');
  assert.equal(ui['order-left'].textContent,'3.68580075');
  assert.equal(ui['order-filled'].textContent,'1');
  assert.match(ui['planned-amount'].textContent,/保留原掛單/);
  assert.match(ui['target-action'].textContent,/保留資產/);
  assert.equal(ui['target-progress'].max,200);
  d.server_time+=46;
  context.render(d);
  assert.match(ui['order-state'].textContent,/過期/);
  d.state.pending_order=order();
  context.render(d);
  assert.match(ui['order-state'].textContent,/尚未完整核對/);
  assert.equal(ui['order-left'].textContent,'3.68580075');
  delete d.state.pending_order.remaining_amount;
  context.render(d);
  assert.equal(ui['order-left'].textContent,'—');
  assert.equal(ui['order-filled'].textContent,'—');
  d.state.pending=false;
  d.state.last_decision.pending_order_action='NEW';
  context.render(d);
  assert.equal(ui['order-grid'].hidden,true);
  assert.equal(ui['pending-action'].textContent,'本輪無新單');
 });
}
test('remote neural activity is measured, bounded and does not forward arbitrary fields',()=>{assert.equal(compactActivity({source:'synthetic'}),null);const a=compactActivity({source:'measured_gpu_lif',session:'test',frames:Array.from({length:30},()=>({total_spikes:9,groups_hz:{KC:2,secret:'PRIVATE'},sample_counts:Array(150).fill(1),sample_indices:Array(150).fill(5),secret:'PRIVATE'}))});assert.equal(a.frames.length,6);assert.equal(a.frames[0].sample_counts.length,96);assert.ok(!JSON.stringify(a).includes('PRIVATE'));});
test('relay excludes credentials/account snapshots and preserves fee output',()=>{const d=sample();d.state.last_decision.estimated_entry_fee_usdt='0.02';const clean=compactStatus(d);assert.ok(!JSON.stringify(clean).includes('PRIVATE'));assert.equal(clean.state.last_decision.estimated_entry_fee_usdt,'0.02');});
test('store has separate modes and bounded chart history',()=>{const store=createFlyStore(),d=sample();d.market.candles=Array.from({length:100},()=>({time:'x',close:'1'}));store.put(d);assert.equal(store.get('live').market.candles.length,50);assert.equal(store.get('paper'),null);assert.equal(store.get('live').relay_stale,false);});
test('dashboard requires login and rejects unsigned relay updates',async()=>{const server=createGateway({PUBLIC_ORIGIN:'https://monitor.example'});await new Promise(r=>server.listen(0,'127.0.0.1',r));const base='http://127.0.0.1:'+server.address().port;try{assert.equal((await fetch(base+'/_taya/fly/status')).status,401);assert.equal((await fetch(base+'/_taya/edgeai/connector/dashboard',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(sample())})).status,401);}finally{server.closeAllConnections();await new Promise(r=>server.close(r));}});
