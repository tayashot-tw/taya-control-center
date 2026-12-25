const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const code=fs.readFileSync(__dirname+'/dashboard/broadcast.js','utf8');
const html=fs.readFileSync(__dirname+'/dashboard/broadcast.html','utf8');
class Element {
  constructor(){this.dataset={};this.children={};this.textContent=''}
  append(){}
  querySelector(k){return this.children[k]??=new Element()}
  getContext(){return {fillRect(){},clearRect(){},beginPath(){},lineTo(){},stroke(){}}}
}
const nodes=Object.fromEntries([...html.matchAll(/ id="([^"]+)"/g)].map(m=>[m[1],new Element()]));
const document={getElementById:k=>nodes[k],createElement:()=>new Element()};
vm.runInNewContext(code.replace('update().then(marketUpdate);setInterval(clock,1000);setInterval(checkVersion,60000);',
  'globalThis.run=(d,s)=>{connected=true;lastReply=now();stream=d;portfolio=d.portfolio||selectPortfolio(s);renderActivity(d.activity);clock()};globalThis.off=()=>{connected=false;clock()}'),
  global.ctx={document,location:{search:'?mode=live'},URLSearchParams});
const get=async url=>(await fetch('http://127.0.0.1:8765/api/'+url+'?mode=live')).json();
(async()=>{
  const d=await get('broadcast'),s=await get('status');
  ctx.run(d,s);
  const getText=(a,f)=>nodes[a].querySelector('.'+f).textContent;
  for (const a of ['PAXG','KAS']){
    const pair=a+'-USDT';
    assert.equal(Number(getText(a,'bid').replaceAll(',','')),Number(s.dual.quotes[pair].bid));
    assert.equal(Number(getText(a,'ask').replaceAll(',','')),Number(s.dual.quotes[pair].ask));
    assert.equal(getText(a,'action'),s.state.pending && s.dual.order_pair===pair?'掛單核對中':s.dual.rows[pair].action);
    assert.equal(Number(getText(a,'amount').replaceAll(',','')),Number(s.dual.positions[a]));
    console.log(a,getText(a,'bid'),getText(a,'ask'),getText(a,'action'),getText(a,'amount'));
  }
  console.log(nodes.cash.textContent,nodes.health.textContent,nodes.mode.textContent,nodes.cycle.textContent);
  assert.ok(Math.abs(+nodes.cash.textContent.replaceAll(',','')-s.state.cash)<=0.000001);
  const previous=s.state.pending;
  delete d.portfolio;
  s.state.pending=true;s.dual.order_pair='KAS-USDT';s.dual.rows['KAS-USDT'].action='HOLD';
  ctx.run(d,s);assert.equal(getText('KAS','action'),'掛單核對中');
  assert.notEqual(getText('PAXG','action'),'掛單核對中');
  s.state.pending=false;ctx.run(d,s);assert.equal(getText('KAS','action'),'HOLD');
  const secret='PRIVATE_SENTINEL';s.state.cash=secret;s.dual.positions.PAXG=secret;
  s.dual.rows['KAS-USDT'].action=secret;s.dual.quotes['PAXG-USDT'].time=1;
  d.side=secret;d.phase=secret;d.reward_kind=secret;
  ctx.run(d,s);assert.ok(!JSON.stringify(nodes).includes(secret));
  assert.equal(getText('PAXG','bid'),'—');assert.notEqual(getText('KAS','bid'),'—');
  ctx.off();assert.equal(getText('KAS','bid'),'—');assert.equal(nodes.cash.textContent,'—');
  console.log('OK: quote isolation, masking, stale and offline');
})().catch(err=>{console.error(err.message.slice(0,180));process.exitCode=1});
