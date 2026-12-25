(() => {
 const box=document.getElementById('mining-panel');if(!box)return;
 const el=(tag,text)=>{const v=document.createElement(tag);if(text)v.textContent=text;return v;};
 box.className='mining-panel';box.append(el('h2','筆電挖礦 · Pearl（PRL）'));
 const state=el('p','正在確認挖礦電腦端…'),metrics=el('p'),result=el('p');result.setAttribute('role','status');result.setAttribute('aria-live','polite');
 const controls=el('div');controls.className='mining-actions';
 const start=el('button','啟動挖礦'),stop=el('button','停止挖礦'),refresh=el('button','更新狀態');
 for(const b of [start,stop,refresh]){b.type='button';controls.append(b);}
 const powerRow=el('div');powerRow.className='mining-actions';const label=el('label','GPU 功率上限（W）'),power=el('input');power.type='number';power.min='65';power.max='115';power.step='1';power.value='65';power.id='mining-power';label.htmlFor=power.id;const apply=el('button','套用功率');apply.type='button';powerRow.append(label,power,apply);
 const note=el('small','功率調整依筆電驅動支援。執行中代表礦工程序存在，Shares 請由電腦端核對。'),pair=el('small');
 const scheduleRow=el('fieldset'),scheduleHelp=el('small');
 const scheduleEnabled=el('input'),hours=el('input'),minutes=el('input'),saveSchedule=el('button','儲存休息設定');
 scheduleRow.append(el('legend','定時休息'));
 scheduleEnabled.type='checkbox';
 hours.type=minutes.type='number';
 Object.assign(hours,{min:'0.1',max:'168',step:'0.1'});
 Object.assign(minutes,{min:'1',max:'1440',step:'1'});
 saveSchedule.type='button';
 for(const [input,title] of [[scheduleEnabled,'啟用定時休息'],[hours,'每次挖礦（小時）'],[minutes,'休息（分鐘）']]){
  const label=el('label',title+' ');label.append(input);scheduleRow.append(label);
 }
 scheduleRow.append(saveSchedule);
 box.append(state,metrics,controls,powerRow,scheduleRow,scheduleHelp,result,note,pair);
 const pool=el('section'),poolTitle=el('h3','PearlHash 礦池帳戶'),poolState=el('p','正在讀取礦池數據…'),poolMetrics=el('p'),poolRewards=el('p'),poolCredits=el('p'),poolLink=el('a','開啟 PearlHash 帳戶原頁');
 poolLink.hidden=true;poolLink.target='_blank';poolLink.rel='noopener noreferrer';
 pool.append(poolTitle,poolState,poolMetrics,poolRewards,poolCredits,poolLink,el('small','此區查詢你指定的礦池帳戶，不會變更筆電收款設定。算力為礦池連線礦工回報；待成熟獎勵尚未入帳。PRL 帳目淨額依 API 回傳交易計算。'));box.append(pool);
 let poolLoading=false;
 async function updatePool(){if(poolLoading)return;poolLoading=true;try{const d=await api('pool');poolLink.hidden=!d.url;if(d.url)poolLink.href=d.url;else poolLink.removeAttribute('href');if(d.unavailable)throw Error(d.error);poolState.textContent='Pearlhash.io · '+d.method.toUpperCase()+' · 更新 '+new Date(d.observedAt).toLocaleString();poolMetrics.textContent='在線礦工 '+d.workers_online+' · 5m 算力 '+(d.hashrate.avg_5m/1e12).toFixed(2)+' TH/s';poolRewards.textContent='可支付 '+d.balance+' · 待結算 '+d.pending+' · 已支付 '+d.paid+' PEARL';poolCredits.textContent='近 7 日收益 '+d.earnings_total+' PEARL（UTC）';}catch(e){poolState.textContent=e.message;poolMetrics.textContent='';poolRewards.textContent='';poolCredits.textContent='';}finally{poolLoading=false;}}
 updatePool();setInterval(()=>{if(!document.hidden)updatePool();},60000);
 let busy=false,loading=false,data=null;const n=(v,u)=>typeof v==='number'?v.toFixed(1)+u:'—';
 let scheduleDirty=false;
 function lock(){
  const s=data?.status,ready=data?.online&&!data.pending&&!busy;
  start.disabled=!ready||!s?.configured||s.running||s.resting||!s.onAC||typeof s.temperature!=='number'||s.temperature>=85;
  stop.disabled=!ready||!(s?.running||s?.resting);
  apply.disabled=!ready||!s?.powerSupported;power.disabled=apply.disabled;refresh.disabled=loading;
  scheduleRow.disabled=!ready||!s?.schedule||s.running||s.resting;
  if(s?.schedule&&!scheduleDirty){
   scheduleEnabled.checked=s.schedule.enabled;hours.value=s.schedule.hours;minutes.value=s.schedule.minutes;
  }
  scheduleHelp.textContent=!data?.online?'筆電連線後可同步設定。':!s?.schedule?'請更新筆電端以同步定時休息設定。':
   s.resting?'定時休息中 · 剩餘約 '+Math.ceil((s.restSeconds??0)/60)+' 分鐘。按「停止挖礦」可取消恢復。':
   s.running?'請先停止挖礦，再修改休息設定。':'設定會儲存到筆電，於下次啟動挖礦時生效。';
 }
 async function api(path,body){const r=await fetch('/_taya/mining/'+path,{method:body?'POST':'GET',credentials:'same-origin',headers:body?{'Content-Type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(12000)});if(r.status===401){location.assign('/_taya/login?next='+encodeURIComponent(location.pathname));throw Error('請重新登入');}const d=await r.json();if(!r.ok)throw Error(d.error||'挖礦服務暫時無法連線');return d;}
 async function update(){if(loading)return;loading=true;lock();try{data=await api('status');const s=data.status;state.textContent=!data.paired?'尚未配對筆電':!data.online?'筆電未連線；下方可能是上次回報資料':s.running?'礦工程序執行中':s.resting?'定時休息中':'挖礦已停止';metrics.textContent=s?`${s.gpu||'NVIDIA GPU'} · 溫度 ${n(s.temperature,'°C')} · 功耗 ${n(s.watts,' W')} · GPU ${n(s.usage,'%')} · 功率上限 ${n(s.powerLimit,' W')} · ${s.onAC?'已接電源':'未接電源'}`:'';pair.textContent=!data.paired?'請先在電腦端匯出配對公開金鑰，完成 NAS 配對後開啟同步。':!s?.configured?'請在電腦端儲存收款地址與礦工設定。':s?.powerSupported?'':'此筆電尚未提供可調整的 GPU 功率上限。';if(s?.powerSupported){power.min=String(Math.max(65,s.minPower??65));power.max=String(Math.min(115,s.maxPower??115));}if(data.pending)result.textContent='指令已排入，等待筆電確認…';else if(data.lastResult)result.textContent=data.lastResult.ok?'筆電已確認指令完成':'筆電未完成指令：'+(data.lastResult.error||'請確認電腦端狀態');}catch(e){data=null;state.textContent=e.message;metrics.textContent='';pair.textContent='';}finally{loading=false;lock();}}
 async function command(action){if(busy)return;const body={action};if(action==='power'){body.watts=Number(power.value);if(!Number.isInteger(body.watts)||body.watts<Number(power.min)||body.watts>Number(power.max)){result.textContent='請填入允許範圍內的整數功率。';return;}}busy=true;lock();try{await api('command',body);result.textContent='指令已排入，等待筆電確認…';await update();}catch(e){result.textContent=e.message;}finally{busy=false;lock();}}
 scheduleRow.oninput=()=>{scheduleDirty=true;};
 saveSchedule.onclick=async()=>{
  if(scheduleRow.disabled)return;
  if(!hours.value||!minutes.value||!hours.reportValidity()||!minutes.reportValidity()){
   result.textContent='請填入有效的挖礦時數和休息分鐘數。';return;
  }
  busy=true;lock();
  try{
   const queued=await api('command',{action:'schedule',settings:{enabled:scheduleEnabled.checked,hours:hours.valueAsNumber,minutes:minutes.valueAsNumber}});
   data={...data,pending:queued};
   scheduleDirty=false;result.textContent='指令已排入，等待筆電確認…';
   await update();
  }catch(e){result.textContent=e.message;}finally{busy=false;lock();}
 };
 start.onclick=()=>command('start');stop.onclick=()=>command('stop');apply.onclick=()=>command('power');refresh.onclick=update;lock();update();setInterval(()=>{if(!document.hidden)update();},5000);
})();
