(() => {
'use strict';
const $ = id => document.getElementById(id);
const mode = new URLSearchParams(location.search).get('mode') === 'paper' ? 'paper' : 'live';
const assets = ['PAXG','KAS'];
const names = ['視網膜','視覺中繼','KC','左 DNp20','右 DNp20','Gate','PAM11','PPL101'];
const phases = {starting:'啟動檢查',loading_brain:'載入神經圖',waiting:'等待下輪決策',waiting_order:'保留限價委託',computing:'神經推論中',ordering:'核對委託',profit_exit:'退出程序',reconciling:'核對狀態',halted:'程序已停止',stopped:'程序已停止',error:'程序異常',network_wait:'等待網路',reconnecting:'重新連線',decision_timeout:'決策逾時'};
const now = () => Date.now()/1000;
const recent = (ts, limit=90) => Number.isFinite(ts) && now()-ts >= -5 && now()-ts < limit;
function num(x, max=1e12) {
  if(typeof x!=='number' && !(typeof x==='string' && /^\d{1,13}(?:\.\d{1,24})?$/.test(x))) return null;
  return Number.isFinite(+x) && +x>=0 && +x<=max ? +x : null;
}
function fmt(x,d=1) {
  const n=num(x);
  return n===null?'—':n.toLocaleString('en-US',{maximumFractionDigits:d});
}
const taipei = new Intl.DateTimeFormat('zh-TW',{timeZone:'Asia/Taipei',hourCycle:'h23',hour:'2-digit',minute:'2-digit',second:'2-digit'});
const side = s => ['BUY','SELL','HOLD'].includes(s)?s:null;
const groups=names.map((name,i)=>{
  const box=document.createElement('div'), label=document.createElement('span'), value=document.createElement('b'), meter=document.createElement('meter');
  box.className='group'+(i===6?' reward':i===7?' punish':'');
  label.textContent=name;value.textContent='— Hz';meter.max=100;meter.value=0;
  box.append(label,value,meter);$('groups').append(box);
  return {value,meter};
});
$('mode').textContent=mode==='live'?'實盤模式':'模擬模式';
let stream=null,portfolio=null,lastFrame=null,lastReply=0,connected=false;

function draw(canvas,values,accent) {
  const ctx=canvas.getContext('2d'), w=canvas.width, h=canvas.height;
  ctx.clearRect(0,0,w,h);
  if(values.length<2 || values.some(v=>!(v>0)))return;
  const lo=Math.min(...values),hi=Math.max(...values);
  ctx.strokeStyle=accent;ctx.lineWidth=3;ctx.beginPath();
  values.forEach((v,i)=>ctx.lineTo(2+(w-4)*i/(values.length-1),hi===lo?h/2:h-4-(h-8)*(v-lo)/(hi-lo)));
  ctx.stroke();
}

// Older workers only expose dual quotes via loopback status. Discard all other fields.
function selectPortfolio(raw) {
  if(raw?.mode!==mode || raw.state?.live!==(mode==='live'))return null;
  const dual=raw.dual, out={at:num(dual?.time),focus:assets.find(a=>dual?.focus===a+'-USDT'),
    cash:num(raw.state.cash),interval:num(dual?.interval,3600),markets:{}};
  for(const a of assets){
    const pair=a+'-USDT', q=dual?.quotes?.[pair], bars=q?.series?.candles?.[1];
    const bid=num(q?.bid),ask=num(q?.ask);
    out.markets[a]={
      time:q?.unavailable || !bid || !ask || bid>ask ? null:num(q?.time),
      pending:raw.state.pending===true && dual?.order_pair===pair,
      bid,ask,amount:num(dual?.positions?.[a]),action:side(dual?.rows?.[pair]?.action),
      bars:Array.isArray(bars)?bars.slice(-40).map(x=>num(x)):[]
    };
  }
  return out;
}
function displayMarkets(alive) {
  const p=portfolio, current=alive && recent(p?.at);
  $('cash').textContent=current?fmt(p.cash,6):'—';
  $('cycle').textContent=current && num(p.interval,3600)?'每 '+fmt(p.interval,0)+' 秒判斷一次':'等候策略資料';
  const source=stream?.activity?.at(-1)?.asset;
  $('focus').textContent=assets.includes(source)?'· '+source:'· 最近實測';
  let complete=!!current;
  for(const a of assets){
    const el=s=>$(a).querySelector(s), q=p?.markets?.[a];
    const ready=alive && recent(q?.time,45) && num(q.bid)>0 && num(q.ask)>=num(q.bid);
    if(!ready)complete=false;
    el('time').textContent=ready?'報價 '+taipei.format(q.time*1000):'報價待更新';
    el('time').className=ready?'':'warn';
    for(const field of ['bid','ask'])el('.'+field).textContent=ready?fmt(q[field],a==='PAXG'?2:8):'—';
    el('.amount').textContent=current?fmt(q?.amount,8):'—';
    const action=current && q?.pending===true?'掛單核對中':(current && side(q?.action) || '—');
    el('.action').textContent=action;el('.action').dataset.side=action;
    draw(el('canvas'),ready && Array.isArray(q.bars)?q.bars.slice(-40).map(x=>num(x)):[],a==='PAXG'?'#f6cc76':'#6bdcc8');
  }
  return complete;
}
function renderActivity(frames) {
  const f=frames.at(-1);
  if(!f || lastFrame===f.observed_at)return;
  lastFrame=f.observed_at;
  groups.forEach(({value,meter},i)=>{
    const hz=num(f.groups_hz?.[names[i]],5000);
    value.textContent=fmt(hz)+' Hz';meter.max=Math.max(100,hz||0);meter.value=hz||0;
  });
  const ctx=$('raster').getContext('2d');
  ctx.clearRect(0,0,1120,288);
  const max=Math.max(1,...frames.flatMap(row=>row.sample_counts||[]).map(v=>num(v,1000)||0));
  frames.forEach((row,x)=>(row.sample_counts||[]).slice(0,96).forEach((v,y)=>{
    const count=num(v,1000);if(!count)return;
    ctx.fillStyle='rgba(177,163,255,'+(.15+.85*count/max)+')';
    ctx.fillRect(x*1120/frames.length,y*3,Math.max(1,1120/frames.length-1),2);
  }));
}
function clock(){
  $('clock').textContent=taipei.format(Date.now())+'  TAIPEI';
  const d=stream, online=connected && recent(lastReply,8), alive=online && recent(d?.heartbeat);
  const ok=displayMarkets(alive);
  $('health').textContent=!online?'監測連線中斷':!alive?'交易心跳已過期':!ok?'部分資料待更新':'雙幣資料已連線';
  $('health').className=ok?'':'warn';
  const latest=d?.activity?.at(-1);
  $('activity-age').textContent=latest?fmt(Math.max(0,now()-latest.observed_at),0)+' 秒前 · 實測':'暫無紀錄';
  $('neural-note').textContent=latest?'保留最近一次推論快照':'等待實測資料';
  const label=alive && side(d?.side) || 'WAIT';
  $('side').textContent=label;$('side').dataset.side=label;
  const focus=assets.includes(d?.decision_asset)?d.decision_asset:null;
  $('phase').textContent=alive && Object.hasOwn(phases,d?.phase)?(focus?focus+' · ':'')+phases[d.phase]:'等待交易程序';
  $('left').textContent=fmt(alive?d.left_hz:null)+' Hz';$('right').textContent=fmt(alive?d.right_hz:null)+' Hz';
  const reward=alive?d.reward_kind:null;
  $('reward').textContent=reward==='REWARD'?'獎勵刺激 → PAM11':reward==='PUNISHMENT'?'懲罰刺激 → PPL101':reward==='NEUTRAL'?'無刺激 · 建立基準':'等待刺激資料';
  const strength=alive?num(d.reward_strength,1):null;
  $('strength').value=strength||0;
  $('strength-label').textContent=reward && strength!==null?'刺激強度 '+fmt(strength*100)+'% · 人工獎懲訊號':'等待下一次神經推論';
}
async function request(path){
  const r=await fetch(path+'?mode='+mode,{cache:'no-store',credentials:'omit',redirect:'error',signal:AbortSignal.timeout(4000)});
  if(!r.ok)throw Error();
  return r;
}
async function update(){
  try{
    const d=await (await request('/api/broadcast')).json();
    if(d?.mode!==mode || d.schema!=='public-neural-stream-v1')throw Error();
    stream=d;connected=true;lastReply=now();
    if(Object.hasOwn(d,'portfolio'))portfolio=d.portfolio;
    const frames=d.activity||[], source=frames.at(-1)?.asset;
    renderActivity(assets.includes(source)?frames.filter(f=>f.asset===source):frames);
  }catch{connected=false;}
  setTimeout(update,1000);
}
async function marketUpdate(){
  if(stream && !Object.hasOwn(stream,'portfolio') && ['127.0.0.1','localhost'].includes(location.hostname)){
    try{
      const p=selectPortfolio(await (await request('/api/status')).json());
      if(!Object.hasOwn(stream,'portfolio'))portfolio=p;
    }catch{if(!Object.hasOwn(stream,'portfolio'))portfolio=null;}
  }
  setTimeout(marketUpdate,5000);
}
// A long-running OBS browser must pick up future layout changes without restarting OBS.
async function checkVersion(){
  try{
    const html=await (await request('/broadcast')).text();
    const rev=html.match(/<meta name="fly-broadcast" content="([\w.-]+)">/)?.[1];
    if(rev && rev!==document.querySelector('meta[name="fly-broadcast"]').content)location.reload();
  }catch{}
}
update().then(marketUpdate);setInterval(clock,1000);setInterval(checkVersion,60000);
})();
