const assert = require('node:assert/strict');
const fs = require('node:fs'), vm=require('node:vm');
const js=fs.readFileSync('dashboard/app.js','utf8');
const ui=js.slice(js.indexOf('const phases='),js.indexOf('const reasons='))+
 js.slice(js.indexOf('  const s=data.state,r=data.runtime,market=data.market,t=market.ticker;'),js.indexOf('  showTarget(s);'));
function render(phase,stop_requested,pending=false,age=3){
 const nodes={};const $=id=>(nodes[id]??={});
 const data={mode:'live',runtime:{phase,time:1,detail:'已處理'},server_time:1+age,stop_requested,market:{},state:{pending},dashboard_revision:'2.5.0-r10'};
 vm.runInNewContext(ui,{data,mode:'live',when:()=>'', $});
 return nodes;
}
assert.match(render('stopped',true,false,200).phase.textContent,/程序已停止/);
assert.match(render('stopped',true)['phase-detail'].textContent,/監控版本 2.5.0-r10/);
assert.match(render('network_wait',true).phase.textContent,/停止處理中/);
assert.match(render('network_wait',true,true).alert.textContent,/待核對/);
assert.match(render('network_wait',false).phase.textContent,/等待連線/);
assert.match(render('reconnecting',false).phase.textContent,/連線恢復核對中/);
assert.match(render('network_wait',true,false,100).phase.textContent,/心跳已過期/);
console.log('PASS dashboard stop, pending, offline, stale and reconnect states');

async function testHungResponse(){
  let expire,attempts=0,rendered=0;
  const nodes={};
  const ctx={mode:'live',fixedSnapshot:null,AbortController,
    $:id=>(nodes[id]??={dataset:{}}),
    setTimeout:(task,ms)=>{assert.equal(ms,8000);expire=task;return 1},
    clearTimeout:()=>{},render:()=>rendered++,
    fetch:(url,{signal})=>{
      attempts++;
      if(attempts===1)return new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(new Error('stalled'))));
      return Promise.resolve({ok:true,json:async()=>({})});
    }};
  vm.runInNewContext('let fetching=false;'+js.slice(js.indexOf('async function update(){'),js.indexOf('setInterval(()=>')),ctx);
  const first=ctx.update();
  await ctx.update();
  assert.equal(attempts,1);
  expire();
  await first;
  assert.equal(nodes.phase.textContent,'監測查詢逾時');
  await ctx.update();
  assert.equal(attempts,2);
  assert.equal(rendered,1);
  console.log('PASS dashboard polling unblocks and retries after timeout');
}
testHungResponse().catch(error=>{console.error(error);process.exitCode=1;});
