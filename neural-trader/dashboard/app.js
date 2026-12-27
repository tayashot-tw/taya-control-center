const liveObservation=null;
let mode='paper';
let lastMarket={},lastBrain={};
let marketScale='intraday';
const $=id=>document.getElementById(id);
const number=(n,d=2)=>Number(n).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
const escape=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const when=(s,short=false)=>s?new Intl.DateTimeFormat('zh-TW',{timeZone:'Asia/Taipei',month:short?undefined:'2-digit',day:short?undefined:'2-digit',hour:'2-digit',minute:'2-digit',second:short?undefined:'2-digit',hour12:false}).format(new Date(s)):'—';
const phases={starting:'啟動檢查',loading_brain:'載入神經圖',waiting:'等待新 K 線',computing:'GPU 推論中',ordering:'送單核對中',profit_exit:'獲利退出中',reconciling:'核對既有委託',halted:'已觸發停止',stopped:'程序已停止',error:'異常停止'};
Object.assign(phases,{funding:'核對換匯',waiting:'等待下輪決策',network_wait:'等待連線',clock_wait:'等待交易所校時',decision_timeout:'本輪逾時'});
phases.waiting_order='掛單保留中';
phases.reconnecting='連線恢復核對中';
const reasons={profit_target_exit_incomplete:'獲利退出未完成，請自行檢查剩餘持倉',profit_target_exit_complete_with_possible_dust:'已完成獲利退出嘗試，可能保留少量零頭',profit_target_exit_stopped_by_user:'獲利退出被使用者停止',capital_exhausted:'本金已耗盡',below_minimum_order_value:'餘額不足最低下單金額'};
reasons.exchange_assets_zero='交易所 策略資產皆為 0，已停止；原帳本保留供核對，不再顯示其估值。';
function selectMode(value){mode=value;for(const k of ['paper','live']){$(k+'-mode').classList.toggle('selected',k===mode);$(k+'-mode').classList.toggle('live',k===mode&&k==='live');$(k+'-mode').setAttribute('aria-pressed',k===mode?'true':'false');}render({state:null,runtime:null,mode,server_time:Date.now()/1000,market:{},brain:lastBrain,events:[],exits:[]});$('phase').textContent='讀取帳本中';update();}
$('paper-mode').addEventListener('click',()=>selectMode('paper'));
$('live-mode').addEventListener('click',()=>selectMode('live'));
function plot(candles,daily=false){
  const svg=$('market-chart');
  svg.setAttribute('aria-label',baseAsset+' USDT '+({intraday:'一分鐘分時走勢',m15:'15 分鐘收盤走勢',h1:'1 小時收盤走勢',daily:'已收盤日 K 線'})[marketScale]);
  if(!candles.length){svg.innerHTML='';$('chart-empty').hidden=false;return;}
  $('chart-empty').hidden=true;
  const bars=candles.slice(-100),W=900,H=280,L=8,R=70,T=18,B=30;
  let lo=Math.min(...bars.map(c=>daily?+c.low:+c.close)),hi=Math.max(...bars.map(c=>daily?+c.high:+c.close));
  const pad=Math.max((hi-lo)*.12,hi*.0005);lo-=pad;hi+=pad;
  const y=p=>T+(hi-p)/(hi-lo)*(H-T-B), step=(W-L-R)/bars.length;
  let html='';
  for(let i=0;i<=4;i++){const p=lo+(hi-lo)*i/4,yy=y(p);html+=`<line x1="${L}" y1="${yy}" x2="${W-R}" y2="${yy}" stroke="#25303e" stroke-dasharray="3 5"/><text x="${W-R+12}" y="${yy+4}" fill="#718198" font-family="monospace" font-size="10">${p.toFixed(4)}</text>`;}
  if(daily){bars.forEach((c,i)=>{const x=L+(i+.5)*step,col=+c.close>=+c.open?'#7ad5b4':'#ba8298';const top=Math.min(y(+c.open),y(+c.close));html+=`<line x1="${x}" y1="${y(+c.high)}" x2="${x}" y2="${y(+c.low)}" stroke="${col}"/><rect x="${x-step*.27}" y="${top}" width="${Math.max(1,step*.54)}" height="${Math.max(1,Math.abs(y(+c.open)-y(+c.close)))}" fill="${col}" rx=".6"/>`;});}
  else{const points=bars.map((c,i)=>`${L+(i+.5)*step},${y(+c.close)}`).join(' ');html+=`<polyline points="${points}" fill="none" stroke="#b3a3fc" stroke-width="2"/>`;}
  for(let i=0;i<5;i++){const n=Math.round(i*(bars.length-1)/4);const label=daily?new Intl.DateTimeFormat('zh-TW',{timeZone:'UTC',month:'2-digit',day:'2-digit'}).format(new Date(bars[n].time)):when(bars[n].time,marketScale==='intraday');html+=`<text x="${L+(n+.5)*step}" y="${H-6}" text-anchor="middle" fill="#718198" font-size="10" font-family="monospace">${escape(label)}</text>`;}
  svg.innerHTML=html;
}
function showOrder(data,stale){
  const s=data.state,p=s?.pending_order,phase=data.runtime?.phase;
  const orderPair=p?.asset_pair_name||data.dual?.order_pair||data.market?.ticker?.dual?.order_pair;
  const unit=orderPair==='KAS-USDT'?'KAS':orderPair==='PAXG-USDT'?'PAXG':baseAsset;
  const filledLabel=$('order-filled')?.previousElementSibling;
  if(filledLabel)filledLabel.textContent='已成交 · '+unit;
  const status=$('order-state'),details=$('order-detail');
  if(!status)return;
  const offline=stale||data.relay_stale||!phase||['error','halted','stopped','network_wait'].includes(phase);
  const pending=!!s?.pending;
  $('order-title').textContent=data.mode==='live'?'實盤掛單':'模擬掛單';
  $('order-grid').hidden=details.hidden=!pending;
  if(!pending){
    const note=!s?'等待帳本':offline?'上次帳本無掛單':'帳本無掛單';
    status.dataset.kind=offline&&s?'warning':'';
    status.textContent=$('pending').textContent=note;
    return;
  }
  const side=({ASK:'賣出',BID:'買入'})[p?.side];
  const val=v=>v!=null&&String(v).trim()!==''&&Number.isFinite(+v)&&+v>=0?+v:null;
  const fmt=v=>v==null?'—':v.toLocaleString('en-US',{maximumFractionDigits:8});
  const amount=val(p?.amount),price=val(p?.price),left=val(p?.remaining_amount);
  const fill=val(p?.filled_amount);
  const valid=side&&amount>0&&price>0&&!p.invalid;
  const balanced=valid&&left!=null&&left<=amount&&(fill==null||Math.abs(fill+left-amount)<1e-9);
  const checked=val(p?.last_checked),age=data.server_time-checked;
  const fresh=checked>0&&age>=-10&&age<=45;
  const verified=!!(balanced&&left>0&&fill!=null&&p.identity_verified===true&&p.last_state==='PENDING');
  const current=!offline&&verified&&fresh&&data.mode==='live';
  const original=valid?(val(p.original_quote_usdt)??price*amount):null;
  const remaining=balanced?(val(p.remaining_quote_usdt)??price*left):null;
  const note=offline?'上次紀錄，待重新核對':data.mode!=='live'?'模擬委託':current?'BigONE 已核對':
    checked&&!fresh?'核對已過期':'本機紀錄，尚未完整核對';
  status.textContent=note;
  status.dataset.kind=current?'checked':data.mode==='live'?'warning':'';
  $('order-title').textContent+=(valid?' · '+side+' @ '+fmt(price)+' USDT':' · 資料不完整');
  $('order-original').textContent=fmt(original);
  $('order-size').textContent=fmt(valid?amount:null)+' '+unit;
  $('order-left').textContent=fmt(remaining);
  $('order-remaining').textContent=fmt(balanced?left:null)+' '+unit;
  $('order-filled').textContent=fmt(balanced?(fill??(amount-left)):null);
  $('order-time').textContent=checked?'上次核對 '+when(checked*1000):'尚無核對時間';
  $('pending').textContent=(valid?side+' · 剩餘 '+fmt(remaining)+' USDT · ':'')+note;
  details.textContent='金額依委託限價計算，未扣手續費。'+
    (data.mode!=='live'?'模擬帳本不會送單。':current?'下一次決策再判斷是否保留。':'請在 BigONE 確認最新成交及掛單狀態。');
}
function showTarget(s){
  const target=$('target-value'),progress=$('target-progress');
  if(!target)return;
  const policy=s?.stop_policy;
  const raw=policy?.profit_target_usdt??s?.profit_target_usdt;
  const known=raw!=null&&Number.isFinite(+raw)&&+raw>=0;
  target.textContent=!known?'—':+raw===0?'停用':'+'+(+raw).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8});
  progress.hidden=!known||+raw===0;
  progress.max=known&&+raw>0?+raw:1;
  $('target-action').textContent=known&&+raw===0?'未設定淨獲利停止條件':
    ({sell_to_usdt:'達標後嘗試換為 USDT，再停止',hold_assets:'達標後保留資產並停止'})[policy?.profit_action]||'等待停止條件同步';
}

let baseAsset='KAS';
let orderHistoryMode='', orderHistoryKey='', orderHistoryExpanded=false;
function renderOrderHistory(data){
  const card=$('open-order');
  if(!card?.parentElement)return;
  let panel=$('order-history');
  if(!panel){
    panel=document.createElement('section');
    panel.id='order-history';
    panel.setAttribute('aria-label','掛單與撤單紀錄');
    panel.style.cssText='margin:14px 0 20px;color:#e5ebf6;background:#111722;border:1px solid #293342;border-radius:14px;padding:14px;line-height:1.55;font-variant-numeric:tabular-nums';
    card.after(panel);
  }
  const history=(data.dual||data.market?.ticker?.dual)?.order_history;
  const rows=Array.isArray(history?.rows)?history.rows:[];
  const mode=data.mode;
  const offline=!!data.relay_stale;
  if(orderHistoryMode!==mode){orderHistoryMode=mode;orderHistoryExpanded=false;}
  const started=Number(data.runtime?.started)*1000;
  const version=/^\d+\.\d+\.\d+-r\d+(?:-[a-z0-9-]+)?$/.test(data.runtime?.worker_revision||'')?data.runtime.worker_revision:'';
  const key=JSON.stringify([mode,offline,orderHistoryExpanded,history||null,started,version]);
  if(key===orderHistoryKey)return;
  orderHistoryKey=key;
  panel.replaceChildren();
  const add=(parent,tag,label,css)=>{
    const el=document.createElement(tag);el.textContent=label;el.style.cssText=css||'';
    parent.append(el);return el;
  };
  const header=add(panel,'div','','display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-bottom:6px');
  add(header,'strong',(mode==='live'?'實盤':'模擬')+'委託歷史','font-size:16px');
  add(header,'span',(offline?'上次同步 · ':'')+(history?rows.length+' 筆動作':'等待同步'),'color:#afc2d9;font-size:12px');
  if(!history||history.partial||!rows.length){
    add(panel,'div',!history?'等待委託歷史同步':history.partial?'部分紀錄無法讀取，以下僅列可核對的動作。':'尚無掛單或撤單紀錄。','font-size:13px;color:#dbbf98');
  }
  const counts=kind=>rows.filter(r=>r.action===kind).length;
  if(history && rows.length){
    add(panel,'div','近 '+rows.length+' 筆動作　新掛 '+counts('NEW')+'　保留 '+counts('KEEP')+'　撤單請求 '+counts('CANCEL'),
        'font-size:13px;margin:8px 0;color:#b9cde8');
  }
  if(history && !history.partial && Number.isFinite(started) && started>0){
    const since=rows.filter(r=>r.t>=started && r.action==='NEW').length;
    const incomplete=rows.length>=40 && rows.every(r=>r.t>=started);
    const label=[offline?'上次同步':'',version,when(started)+' 啟動後',incomplete?'至少':'','新掛 '+since+' 筆'].filter(Boolean).join(' · ');
    add(panel,'div',label,'font-size:13px;padding:8px 0;color:#8ae4ca');
  }
  const names={NEW:'新掛',KEEP:'保留原單',CANCEL:'撤單'};
  const whyCancel={TREND_LOST:'趨勢轉弱',ABOVE_NET_CEILING:'超過費後買價上限',BELOW_REACH_FLOOR:'低於回落範圍',
    RESIZE:'調整數量',REPRICE:'調整限價',SIDE_CHANGED:'買賣方向改變',ABOVE_POSITION_CAP:'達單幣倉位上限',
    RISK_REPRICE_DOWN:'風控降價貼盤',RISK_ESCALATE_MARKETABLE:'風控升格立即成交',
    TP_BELOW_THRESHOLD:'未達分批停利門檻',TRAILING_STOP_CLEARED:'移動止盈解除',STOP_LOSS_RECOVERED:'停損解除'};
  const colors={NEW:'#7dddd0',KEEP:'#a9bcd2',CANCEL:'#f6c089'};
  const fmt=n=>Number(n).toLocaleString('en-US',{maximumFractionDigits:10});
  for(const r of rows.slice(0,orderHistoryExpanded?40:6)){
    if(!['PAXG-USDT','KAS-USDT'].includes(r.pair)||!['NEW','KEEP','CANCEL'].includes(r.action)||!Number.isFinite(r.t))continue;
    const row=add(panel,'div','','padding:10px 0;border-top:1px solid #263141;font-size:13px;overflow-wrap:anywhere');
    const line=add(row,'div','','display:flex;justify-content:space-between;align-items:baseline;gap:4px 10px;flex-wrap:wrap');
    const symbol=r.pair.split('-')[0], side=({BID:'買入',ASK:'賣出'})[r.side]||'';
    const finalLabel=r.final_state==='FILLED'?'撤單時已全數成交':r.final_state==='REJECTED'?'原單遭拒':
      ['CANCELED','CANCELLED'].includes(r.final_state)?(+r.filled>0?'部分成交後撤餘單':'零成交撤單'):'撤單請求';
    add(line,'b',(r.action==='CANCEL'?finalLabel:names[r.action])+' · '+symbol+' '+side,'color:'+colors[r.action]);
    add(line,'time',when(r.t),'font-size:12px;color:#b3c0d2');
    if(+r.amount>0&&+r.price>0&&Number.isFinite(r.amount*r.price)){
      if(r.action==='CANCEL'){
        const label=Object.hasOwn(whyCancel,r.reason)?whyCancel[r.reason]:'未記錄撤單原因';
        const fill=r.filled!=null && Number.isFinite(+r.filled)?' · 已成交 '+fmt(r.filled)+' '+symbol:'';
        add(row,'div',label+fill,'font-size:12px;color:#efc28a');
      }
      add(row,'div','原委託 '+fmt(r.amount*r.price)+' USDT','font-size:14px;font-weight:600;margin-top:3px');
      add(row,'div',r.amount+' '+symbol+' × '+r.price+' USDT','font-size:12px;color:#9eafc5');
    }else add(row,'div','缺少可核對的原委託明細','font-size:12px;color:#9eafc5');
  }
  if(rows.length>6){
    const more=add(panel,'button',orderHistoryExpanded?'收合紀錄':'展開最近 '+rows.length+' 筆動作','width:100%;margin:3px 0 9px;border:1px solid #35465d;border-radius:8px;padding:9px;background:#192538;color:#cdddf4;font:inherit;font-size:13px;cursor:pointer');
    more.type='button';
    more.setAttribute('aria-expanded',String(orderHistoryExpanded));
    more.addEventListener('click',()=>{orderHistoryExpanded=!orderHistoryExpanded;renderOrderHistory(data);});
  }
  if(rows.length)add(panel,'div','台北時間 · 最多保留 40 筆動作。保留原單不計為新單，撤單不代表零成交。金額未含手續費。','color:#98acc3;font-size:11px;line-height:1.6');
}
let fixedSnapshot=null, fixedScale='candles';
function renderDual(data){
  const x=data.dual||data.market?.ticker?.dual;
  const anchor=$('alert');
  if(!anchor?.parentElement)return;
  const workspace=$('price')?.closest('.workspace'), baseCard=$('base')?.closest('.metric');
  let panel=$('dual-markets');
  if(workspace)workspace.style.display=x?'none':'';
  if(baseCard)baseCard.style.display=x?'none':'';
  if(baseCard?.parentElement)baseCard.parentElement.style.gridTemplateColumns=x?'repeat(auto-fit,minmax(min(205px,100%),1fr))':'';
  if(!x){if(panel)panel.hidden=true;fixedSnapshot=null;return;}
  fixedSnapshot=data;
  const cell=(parent,tag,text,style)=>{
    const el=document.createElement(tag);
    el.style.cssText=style||'';
    if(text!=null)el.textContent=text;
    parent.append(el);
    return el;
  };
  if(!panel){
    panel=document.createElement('section');
    panel.id='dual-markets';
    panel.setAttribute('aria-label','KAS 行情與決策');
    panel.style.cssText='margin:16px 0 22px;background:#111721;border:1px solid #293342;border-radius:15px;overflow:hidden;color:#e7edf5;font-variant-numeric:tabular-nums';
    anchor.after(panel);
    const header=cell(panel,'div',null,'display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:7px;padding:14px 13px');
    cell(header,'strong','KAS 行情與決策','font-size:16px;letter-spacing:.05em').id='dual-title';
    cell(header,'span',null,'color:#a9bbd2;font-size:12px').id='dual-timestamp';
    const bar=cell(panel,'div',null,'display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:9px;padding:0 13px 12px');
    cell(bar,'div',null,'color:#d5deee;font-size:13px').id='dual-cash';
    const controls=cell(bar,'div',null,'display:flex;flex-wrap:wrap;gap:5px');
    for(const [scale,label] of [['candles','1 分'],['m15','15 分'],['h1','1 小時'],['daily','日 K']]){
      const b=cell(controls,'button',label);
      b.type='button';b.dataset.scale=scale;
      b.addEventListener('click',()=>{fixedScale=scale;if(fixedSnapshot)renderDual(fixedSnapshot);});
    }
    cell(panel,'div',null,'display:grid;grid-template-columns:repeat(1,minmax(0,1fr));border-top:1px solid #293342').id='dual-prices';
    cell(panel,'div').id='dual-comparison';
    cell(panel,'div',null,'padding:10px 12px;font-size:11px;color:#9cacc1;line-height:1.6').id='dual-caption';
  }
  panel.hidden=false;
  const pairs=Array.isArray(x.active_pairs)&&x.active_pairs.length?x.active_pairs:['KAS-USDT'];
  const titleText=pairs.length===1?pairs[0].split('-')[0]+' 單幣行情與決策':'雙幣行情與決策';
  if($('dual-title'))$('dual-title').textContent=titleText;
  panel.setAttribute('aria-label',titleText);
  const stale=!x.time||data.server_time-x.time>90||data.relay_stale;
  const fmt=(v,n=4,unit='')=>v==null||v===''||!Number.isFinite(+v)?'—':number(v,n)+unit;
  const time=t=>t?when(+t*1000).split(' ').pop():'—';
  $('dual-timestamp').textContent=(stale?'上次紀錄 ':'決策 ')+time(x.time)+(x.interval?' · 每 '+x.interval+' 秒':'');
  $('dual-cash').textContent=(pairs.length===1?'可用 USDT  ':'共用 USDT  ')+fmt(data.state?.cash,6);
  for(const b of panel.querySelectorAll('button[data-scale]')){
    const active=b.dataset.scale===fixedScale;
    b.setAttribute('aria-pressed',String(active));
    b.style.cssText='font-size:12px;min-height:32px;padding:4px 10px;border:1px solid #354258;border-radius:7px;cursor:pointer;color:'+(active?'#081711;background:#85ddc8':'#bdcce0;background:#182132');
  }
  const cols=$('dual-prices'),body=$('dual-comparison');
  cols.style.gridTemplateColumns='repeat('+pairs.length+',minmax(0,1fr))';
  cols.replaceChildren();body.replaceChildren();
  const rows=pairs.map(p=>x.rows?.[p]||{});
  const colors=pairs.map(p=>p==='PAXG-USDT'?'#edc582':'#89cedf');
  const digits=i=>pairs[i]==='PAXG-USDT'?2:6;
  const posDigits=i=>pairs[i]==='PAXG-USDT'?8:4;
  const amtDigits=i=>pairs[i]==='PAXG-USDT'?4:2;
  const views=pairs.map((p,i)=>{
    const symbol=p.split('-')[0],row=rows[i],color=colors[i];
    const single=data.market?.ticker;
    const q=x.quotes?.[p]||(single?.pair===p?{...single,time:data.market.time,unavailable:!!data.market.error}:{});
    const ok=q.bid>0&&+q.ask>=+q.bid;
    const old=!ok||!q.time||data.server_time-q.time>45||data.relay_stale||q.unavailable;
    const card=cell(cols,'div',null,'padding:12px clamp(7px,1.3vw,18px);min-width:0;background:#0d141f;'+(i?'border-left:1px solid #293342':''));
    card.dataset.symbol=symbol;
    const head=cell(card,'div',null,'display:flex;justify-content:space-between;align-items:center;gap:4px;flex-wrap:wrap');
    cell(head,'b',symbol,'color:'+color+';font-size:16px');
    cell(head,'span','/ USDT','font-size:11px;color:#8496ae');
    cell(card,'div',ok?fmt((+q.bid+ +q.ask)/2,digits(i)):'—','font-size:clamp(16px,3.7vw,26px);margin:5px 0;font-weight:600;overflow-wrap:anywhere');
    cell(card,'div',!ok?'等待報價':(old?'報價已過期 ':'中間價 ')+time(q.time),'font-size:11px;color:'+(old?'#edb783':'#9cadc4'));
    const series=q.series?.[fixedScale];
    let chart=cell(card,'div',null,'height:clamp(60px,10vw,112px);margin:9px 0;display:grid;align-items:center');
    if(series?.[1]?.length){
      const daily=fixedScale==='daily',v=series[1].map(Number);
      const lo=Math.min(...v),hi=Math.max(...v),y=z=>hi===lo?46:86-80*(z-lo)/(hi-lo);
      const step=300/v.length;
      let shape='';
      if(daily){
        for(let j=0;j<v.length;j+=4){
          const [o,h,l,c]=v.slice(j,j+4),x=(j+2)*step,ink=c>=o?'#7ad5b4':'#f4929c';
          shape+='<path stroke="'+ink+'" d="M'+x+' '+y(h)+'V'+y(l)+'"/><rect fill="'+ink+'" x="'+(x-step)+'" y="'+Math.min(y(o),y(c))+'" width="'+2*step+'" height="'+Math.max(1,Math.abs(y(o)-y(c)))+'"/>';
        }
      }else{
        const pts=v.map((z,j)=>[(j+.5)*step,y(z)].join(',')).join(' ');
        shape='<polyline fill="none" stroke="'+color+'" stroke-width="2" points="'+pts+'"/>';
      }
      chart.innerHTML='<svg role="img" aria-label="'+symbol+' 走勢" viewBox="0 0 300 92" preserveAspectRatio="none" width="100%" height="100%"><path d="M0 46H300" stroke="#303c4d" stroke-dasharray="4 5"/>'+shape+'</svg>';
      cell(card,'div',fmt(lo,digits(i))+' – '+fmt(hi,digits(i)),'color:#a6b6cc;font-size:11px;overflow-wrap:anywhere');
    }else chart.textContent='等待 K 線';
    return {q,row,symbol};
  });
  const item=(label,values,accent=false)=>{
    const line=cell(body,'div',null,'display:grid;grid-template-columns:minmax(72px,24%) repeat('+pairs.length+',minmax(0,1fr));border-top:1px solid #222e3c;font-size:clamp(11px,2.5vw,13px);line-height:1.5;align-items:stretch');
    cell(line,'div',label,'padding:8px 6px 8px 10px;color:#9aacc4;align-self:center');
    values.forEach((v,i)=>cell(line,'div',v??'—','padding:8px 6px;border-left:1px solid #222e3c;overflow-wrap:anywhere;white-space:pre-line;color:'+(accent?colors[i]:'#dae4f1')+';font-weight:'+(accent?'600':'400')));
  };
  item('市場',pairs.map(p=>p.split('-')[0]),true);
  item('買一 / 賣一',views.map(({q},i)=>fmt(q.bid,digits(i))+' / '+fmt(q.ask,digits(i))));
  item('持倉',views.map(({symbol},i)=>data.state?fmt(x.positions?.[symbol],posDigits(i)):'—'));
  item('原始訊號',rows.map(r=>r.skipped?'已略過':r.raw_side||r.side||'—'));
  item('本輪操作',views.map(({row:r,symbol})=>stale?'上次 · '+(r.action||'—'):x.order_pair===symbol+'-USDT'?'掛單核對中':r.submitted?'已送 '+r.action:r.action||(r.eligible===false?'HOLD':'待核對')),true);
  item('判斷原因',rows.map(r=>r.reason||(r.submitted?'已送出，依成交回報為準':r.eligible?'通過初篩':'等待評估')));
  if(rows.some(r=>r.window_gap_ticks!=null)){
    item('費後最高買價',rows.map((r,i)=>fmt(r.fee_bid_max,digits(i))));
    item('回落範圍下緣',rows.map((r,i)=>fmt(r.reach_bid_min,digits(i))));
    item('兩條件交集',rows.map(r=>r.window_gap_ticks==null?'—':+r.window_gap_ticks===0?'有交集':'差 '+fmt(r.window_gap_ticks,0)+' 檔'));
  }
  item('候選限價',rows.map((r,i)=>fmt(r.proposed_price,digits(i))));
  item('候選數量',rows.map((r,i)=>fmt(r.proposed_amount,amtDigits(i))));
  item('候選 USDT',rows.map(r=>fmt(r.proposed_quote_usdt)));
  item('5 分 / 15 分',rows.map(r=>fmt(r.short_return_pct,3,'%')+' / '+fmt(r.quarter_return_pct,3,'%')));
  item('扣費後空間',rows.map(r=>fmt(r.net_room_pct,4,'%')));
  item('價差',rows.map(r=>fmt(r.spread_pct,4,'%')));
  item('估計來回成本',rows.map(r=>fmt(r.cost_pct,4,'%')));
  item('最低 USDT',rows.map(r=>fmt(r.minimum,2)));
  item('一檔 USDT',rows.map(r=>fmt(r.depth_usdt,2)));
  item('左 / 右 Hz',rows.map(r=>fmt(r.left_hz,1)+' / '+fmt(r.right_hz,1)));
  item('Gate / 脈衝',rows.map(r=>fmt(r.gate_spikes,0)+' / '+fmt(r.total_spikes,0)));
  item('K 線時間',rows.map(r=>r.candle?when(r.candle,true):'—'));
  $('dual-caption').textContent='台北時間 · 提議金額未必送單。扣費後空間為短線情境估算，成交與損益以實際回報為準。';
}
function render(data){
  renderDual(data);
  renderOrderHistory(data);
  baseAsset=data.pair==='PAXG-USDT'?'PAXG':'KAS';
  const title=$('base')?.previousElementSibling;
  if(title){ title.firstChild.textContent=baseAsset+' 持倉 ';title.querySelector('span').textContent=baseAsset; }
  const filled=$('order-filled')?.previousElementSibling;
  if(filled)filled.textContent='已成交 · '+baseAsset;
  const heading=$('price')?.parentElement;
  if(heading)heading.firstChild.textContent=baseAsset+' ';
  renderMining(data.mining);
  lastMarket=data.market;lastBrain=data.brain;
  const s=data.state,r=data.runtime,market=data.market,t=market.ticker;
  const age=r?data.server_time-r.time:Infinity;
  let phase=r?.phase||'none';
  const stale=r&&age>90&&!['stopped','halted','error'].includes(phase);
  const stopping=data.stop_requested && !['none','stopped','halted','error'].includes(phase);
  $('phase').textContent=stale?'心跳已過期':stopping?'停止處理中':(phases[phase]||'尚未啟動');
  $('phase').className='status-pill '+(['error','halted'].includes(phase)?'error':['starting','loading_brain','computing','ordering','profit_exit'].includes(phase)?'busy':['waiting'].includes(phase)&&!stale?'':'idle');
  $('phase-detail').textContent=stale?'最近狀態已超過 90 秒，請查看本機主控台':(r?.detail||'此帳本尚未收到執行狀態；切換模式不會啟動交易');
  if(phase==='stopped' && /^\d+\.\d+\.\d+-r\d+$/.test(data.dashboard_revision||'')){
    $('phase-detail').textContent+=' · 監控版本 '+data.dashboard_revision;
  }
  $('updated').textContent='畫面更新 '+when(new Date(data.server_time*1000).toISOString(),true);
  const messages=[];
  if(mode==='live'&&!s)messages.push('實盤尚未建立帳本。請在統一控制中心驗證連線；只有你按「啟動實盤」才會啟動真實交易。');
  if(s?.halt_reason)messages.push(reasons[s.halt_reason]||s.halt_reason);
  if(stopping)messages.push(s?.pending||s?.conversion_pending?'停止指令已收到，仍有委託或換匯待核對。':'停止指令已收到，等待交易程序結束。');
  if(phase==='stopped' && data.stop_requested)messages.push('已停止。連線恢復後仍會保持停止，需由你按下啟動。');
  const last=s?.last_decision,limits=last?.trade_constraints;
  const minimum=limits?.minimum_order_usdt??last?.minimum_order_usdt;
  const maker=limits?.maker_fee_rate??last?.maker_fee_rate,taker=limits?.taker_fee_rate??last?.taker_fee_rate;
  const validRate=value=>value!=null&&String(value).trim()!==''&&Number.isFinite(+value)&&+value<1;
  const verifiedCosts=Number.isFinite(+minimum)&&+minimum>0&&validRate(maker)&&validRate(taker);
  if(last&&!verifiedCosts)messages.push('本次監控資料缺少有效的最低交易額或費率，等待完整決策紀錄。');
  if(market.error)messages.push('公開行情讀取失敗：'+market.error);
  if(market.daily_error)messages.push('日 K 讀取失敗：'+market.daily_error);
  for(const [key,label] of [['m15','15 分鐘'],['h1','1 小時']])if(market[key+'_error'])messages.push(label+'讀取失敗：'+market[key+'_error']);
  if(market.time&&data.server_time-market.time>45)messages.push('行情快取已過期，資產估值可能不是最新價格。');
  $('alert').hidden=!messages.length;$('alert').textContent=messages.join('　');
  showTarget(s);
  if(s){
    $('equity').textContent=s.estimated_equity!=null?number(s.estimated_equity):'—';
    // Older relays can omit both funding fields. Net P&L already excludes top-ups.
    const equity=s.estimated_equity,net=s.estimated_pnl;
    const observing=data.mode==='live'&&liveObservation!=null;
    const validEpoch=!observing||s.capital_epoch==null||Number(s.capital_epoch)>=liveObservation.capital_epoch;
    const hasMark=equity!=null&&Number.isFinite(+equity);
    const hasNet=net!=null&&Number.isFinite(+net);
    const capital=s.capital_basis_usdt!=null?+s.capital_basis_usdt:
      hasMark&&hasNet?+equity-Number(net):observing?NaN:Number(s.initial_equity);
    const basis=observing?Number(liveObservation.equity_usdt)+(capital-Number(liveObservation.capital_basis_usdt)):capital;
    const validBasis=validEpoch&&Number.isFinite(basis)&&basis>0;
    $('initial').textContent=validBasis?(observing?'本期觀察基準 ':'累計投入估值 ')+number(basis)+' USDT':'等待完整本金資料';
    const pnl=observing?(validBasis&&hasMark?Number(equity)-basis:null):(hasNet?Number(net):null);
    const title=$('pnl').previousElementSibling;
    if(title)title.textContent=observing?'本期淨損益 · 含持倉市值':'累計淨損益 · 含持倉市值';
    $('pnl').textContent=pnl==null?'—':(pnl>=0?'+':'−')+number(Math.abs(pnl));
    $('pnl').className='metric-value '+(pnl==null?'':pnl>=0?'positive':'negative');
    const pct=observing?(pnl==null||basis<=0?null:pnl/basis*100):s.estimated_return_pct;
    $('return').textContent=pct!=null?(+pct>=0?'+':'')+number(pct)+'% · '+(observing?'自 '+when(liveObservation.time*1000):'含持倉市值'):'等待公開買一報價';
    $('base').textContent=number(s.base,8);$('cash').textContent='USDT '+number(s.cash,4);
    $('target-progress').value=Math.max(0,Number(s.estimated_pnl)||0);
  }else{for(const k of ['equity','pnl','base'])$(k).textContent='—';$('pnl').className='metric-value';$('initial').textContent='手動登記策略資金';$('return').textContent='此模式尚無帳本';$('cash').textContent='USDT —';$('target-progress').value=0;}
  const d=s?.last_decision;
  $('decision').textContent=d?.side||'—';$('decision').className='decision '+(d?.side||'').toLowerCase();
  $('decision-note').textContent=s?.last_execution_note||(d?'方向來自神經放電；不代表已成交':'等待實際神經推論');
  const holdReasons={MOTOR_SILENT:'買賣輸出未放電',GATE_SILENT:'Gate 未放電',WEAK_RATE_DIFFERENCE:'方向放電差不足',NO_FEASIBLE_ORDER:'可用餘額不足交易所最低單額'};if(d?.hold_reason)$('decision-note').textContent+=' · '+(holdReasons[d.hold_reason]||d.hold_reason);
  const reward=d?.reward_signal;
  $('reward-kind').textContent=reward?({REWARD:'獎勵 → PAM11',PUNISHMENT:'懲罰 → PPL101',NEUTRAL:reward.baseline_reset?'建立基準，不刺激':'無刺激'})[reward.kind]:'等待新推論';
  $('reward-strength').textContent=reward?number(Math.abs(reward.value)*100,1)+'% / '+number(reward.delta_usdt,6)+' USDT（含浮動損益）':'—';
  $('raw-decision').textContent=d?.raw_side||'—';
  $('action-constraint').textContent=d?.action_constraint==='SELL_OR_HOLD'?'零 USDT：賣出／等待':d?.action_constraint?'買入／賣出／等待':'—';
  $('allocation').textContent=d?.allocation_fraction!=null?number(d.allocation_fraction*100,2)+'%（可用部位）':'—';
  $('fee-rates').textContent=validRate(maker)&&validRate(taker)?number(+maker*100,4)+'% / '+number(+taker*100,4)+'%':'等待費率';
  $('fee-cost').textContent=d?.estimated_entry_fee_usdt!=null?number(d.estimated_entry_fee_usdt,6)+' / '+number(d.estimated_round_trip_fee_usdt,6)+' USDT':'—';
  $('fee-breakeven').textContent=d?.breakeven_exit_price!=null?number(d.breakeven_exit_price,6)+' USDT':'—';
  $('minimum-order').textContent=Number.isFinite(+minimum)&&+minimum>0?number(minimum,4)+' USDT':'—';
  $('minimum-status').textContent=d?.minimum_order_veto?'可用餘額不足最低單額，等待':verifiedCosts?'決策已記錄交易限制與費率':'等待完整決策紀錄';
  $('neural-price').textContent=d?.proposed_price!=null?number(d.proposed_price,baseAsset==='KAS'?6:4)+' USDT':'—';
  $('proposed-amount').textContent=d?.proposed_amount!=null?number(d.proposed_amount,8)+' '+baseAsset:'—';
  $('neural-order-style').textContent=d?.order_lifetime==='UNTIL_NEXT_DECISION'?'限價掛單 · 下次決策再判斷':d?.order_style?'舊版委託方式，需重啟':'—';
  $('pending-action').textContent=d?.pending_order_action==='NEW'&&!d?.planned_amount?'本輪無新單':
    ({NEW:'新委託提議',KEEP:'保留原掛單',CANCEL:d?.planned_amount?'撤銷後重新提議':'已撤單，本輪無新單',NONE:d?.watch_only?'僅觀察，未送單':'本輪無新單'})[d?.pending_order_action]||'—';
  $('sensory-input').textContent=d?.m15_bars!=null?`1m ${d.intraday_bars}｜15m ${d.m15_bars}｜1h ${d.h1_bars}｜日 K ${d.daily_bars}`:d?.sensory_format?'舊版時間尺度':'—';
  if(d?.external_trends){const refs=Object.entries(d.external_trends.sources||{}).map(([v,p])=>v+' '+(Object.entries(p).filter(([,x])=>x.status==='ok').map(([k])=>k).join('/')||'暫時無資料'));$('sensory-input').textContent+='｜BigONE 主導，外部 '+refs.join('、');}
  if(d?.recent_execution_context)$('sensory-input').textContent+='｜近期實操 '+d.recent_execution_context.samples+' 筆';
  if(d?.retina_coverage){
    const c=d.retina_coverage;
    $('sensory-input').textContent+='｜已編碼 '+c.channels_active+'/'+c.channels_total+' 項，使用 '+c.receptors_used+' 個配對感受器';
  }
  if(d?.learning?.pending_evaluations!=null){
    const m=d.learning;
    $('reward-strength').textContent+='｜成交 5 分鐘後評估，待評 '+m.pending_evaluations+' 筆，本輪配對 '+m.matched_fills+' 筆，更新 '+m.updated_synapses+' 個突觸';
    if(m.expired_fills||m.missing_traces)$('reward-strength').textContent+='，略過 '+(m.expired_fills+m.missing_traces)+' 筆';
  }
  $('m15-time').textContent=d?.m15_last_time?when(d.m15_last_time):'—';
  $('h1-time').textContent=d?.h1_last_time?when(d.h1_last_time):'—';
  $('daily-time').textContent=d?.daily_last_time?when(d.daily_last_time):'—';
  $('planned-amount').textContent=d?.planned_amount!=null?number(d.planned_amount,8)+' '+baseAsset:
    d?.pending_order_action==='KEEP'?'保留原掛單，無新單':d?'本輪無新單':'—';
  const maximum=Math.max(100,d?.left_hz||0,d?.right_hz||0);
  for(const side of ['left','right']){$(side+'-meter').max=maximum;$(side+'-meter').value=d?.[side+'_hz']||0;$(side+'-rate').textContent=d?number(d[side+'_hz'],1)+' Hz':'— Hz';}
  $('gate').textContent=d?number(d.gate_spikes,0):'—';$('spikes').textContent=d?number(d.total_spikes,0):'—';$('compute').textContent=d?.compute_seconds!=null?number(d.compute_seconds,2)+' s':'—';
  $('brain-ready').textContent=data.brain.prepared?'完整圖已備妥':'尚未準備資料';
  $('neurons').textContent=data.brain.neurons?number(data.brain.neurons,0):'—';$('connections').textContent=data.brain.connections?number(data.brain.connections,0):'—';
  $('gpu').textContent=d?.gpu||'等待本次推論回報';$('gpu-memory').textContent=d?.gpu_memory_mb!=null?number(d.gpu_memory_mb,1)+' MB（上次推論）':'—';
  const utcDay=new Date(data.server_time*1000).toISOString().slice(0,10);
  $('orders').textContent=(s?.daily_orders?.[utcDay]||0)+' 次';
  showOrder(data,stale);
  $('last-candle').textContent=when(s?.last_candle);
  $('neural-time').textContent=s?.last_candle?'訊號來源 K 線：'+when(s.last_candle)+'（開盤時間）':'顯示最近一次完整推論，並非即時逐脈衝畫面。';
  if(t?.bid!=null&&t?.ask!=null){$('price').textContent=number((+t.bid+ +t.ask)/2,baseAsset==='KAS'?6:4);$('spread').textContent='買一 '+number(t.bid,baseAsset==='KAS'?6:4)+' / 賣一 '+number(t.ask,baseAsset==='KAS'?6:4)+' · 價差 '+number((+t.ask/+t.bid-1)*100,3)+'%';}
  $('market-time').textContent=market.time?'行情更新 '+when(new Date(market.time*1000).toISOString(),true)+'（台北）':'等待公開行情';
  plot(market[({intraday:'candles',m15:'m15',h1:'h1',daily:'daily'})[marketScale]]||[],marketScale==='daily');
  const epoch=e=>typeof e.time==='number'?e.time*1000:new Date(e.time).getTime();
  const list=[...data.events.map(e=>({...e,kind:'neural'})),...data.exits.map(e=>({...e,kind:'exit'}))].sort((a,b)=>epoch(b)-epoch(a)).slice(0,35);
  $('log-count').textContent=list.length+' 筆';
  $('logs').innerHTML=list.length?list.map(e=>{
    const exit=e.kind==='exit',side=exit?'EXIT':e.decision?.side||'HOLD';
    const timestamp=typeof e.time==='number'?new Date(e.time*1000).toISOString():e.time;
    const note=exit?'獲利政策：嘗試賣出換 USDT':e.execution_note||(e.order?(mode==='live'?'實盤委託':'模擬成交'):'未送出委託');
    return `<tr><td>${escape(when(timestamp))}</td><td><span class="action-badge ${side.toLowerCase()}">${escape(side)}</span></td><td>${escape(note)}</td><td class="align-right">${e.equity_usdt!=null?number(e.equity_usdt):'—'}</td></tr>`;
  }).join(''):'<tr><td colspan="4" class="empty">此帳本尚無決策或委託紀錄</td></tr>';
}
let fetching=false;
const scales=[['intraday-scale','intraday','candles'],['m15-scale','m15','m15'],['h1-scale','h1','h1'],['daily-scale','daily','daily']];
for(const [id,scale,key] of scales)$(id).addEventListener('click',()=>{marketScale=scale;for(const [other,s] of scales)$(other).classList.toggle('selected',s===scale);plot(lastMarket[key]||[],scale==='daily');});
async function update(){
  if(fetching)return;
  fetching=true;
  const requestedMode=mode;
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),8000);
  try{
    const response=await fetch('/api/status?mode='+requestedMode,{cache:'no-store',signal:controller.signal});
    if(!response.ok)throw Error('HTTP '+response.status);
    const data=await response.json();
    if(requestedMode===mode)render(data);
  }catch(error){
    if(requestedMode!==mode)return;
    if(fixedSnapshot){
      const stale={...fixedSnapshot,relay_stale:true};
      renderDual(stale);
      renderOrderHistory(stale);
    }
    if($('order-state')){
      $('order-state').dataset.kind='warning';
      $('order-state').textContent=$('pending').textContent='連線中斷，掛單狀態待核對';
      $('order-detail').hidden=true;
    }
    $('phase').textContent=controller.signal.aborted?'監測查詢逾時':'監測連線中斷';
    $('phase').className='status-pill error';
    $('phase-detail').textContent='暫時無法取得最新狀態，會自動重試。實盤狀態待核對。';
  }finally{
    clearTimeout(timer);
    fetching=false;
    if(requestedMode!==mode)update();
  }
}
setInterval(()=>{$('clock').textContent=new Intl.DateTimeFormat('zh-TW',{timeZone:'Asia/Taipei',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(new Date())+' TAIPEI';},1000);
setInterval(update,2000);update();

function hashrate(value){if(value==null||!Number.isFinite(+value))return '—';let n=+value;const u=['H/s','kH/s','MH/s','GH/s','TH/s','PH/s','EH/s'];let i=0;while(n>=1000&&i<u.length-1){n/=1000;i++;}return number(n,2)+' '+u[i];}
function renderMining(cache){
 const d=cache?.data,source=$('pool-source'),url=cache?.url||d?.url;
 source.hidden=!url;if(url)source.href=url;else source.removeAttribute('href');
 $('pool-health').textContent=cache?.error||(d?(cache.stale?'資料已過期 · ':'')+'更新 '+when(cache.time*1000)+' · '+d.workers_online+' 個礦工在線':'等待礦池資料');
 $('pool-summary').replaceChildren();$('pool-workers').replaceChildren();if(!d)return;
 for(const [title,value] of [['5m 算力',hashrate(d.hashrate.avg_5m)],['30m 算力',hashrate(d.hashrate.avg_30m)],['3h 算力',hashrate(d.hashrate.avg_3h)],['24h 算力',hashrate(d.hashrate.avg_24h)],['可支付餘額',d.balance+' PEARL'],['待結算',d.pending+' PEARL'],['累計已支付',d.paid+' PEARL'],['收益方式',d.method.toUpperCase()]]){const box=document.createElement('div'),label=document.createElement('span'),v=document.createElement('b');label.textContent=title;v.textContent=value;box.append(label,v);$('pool-summary').append(box);}
 for(const w of d.workers){const row=document.createElement('tr');for(const value of [w.name,(w.online?'在線':'離線')+' / '+w.software,hashrate(w.hashrate.avg_5m),[w.shares_24h.accepted,w.shares_24h.stale,w.shares_24h.rejected].join(' / '),w.last_share_at?when(w.last_share_at*1000):'—']){const td=document.createElement('td');td.textContent=value;row.append(td);}$('pool-workers').append(row);}
 $('pool-earnings').textContent='近 7 日收益（UTC）：'+(d.earnings.map(x=>x.day+' '+x.amount).join(' · ')||'尚無入帳')+' PEARL';
 $('pool-payments').textContent='最近付款：'+(d.payments.map(x=>when(x.created_at*1000)+' '+x.amount+' PEARL').join(' · ')||'尚無付款');
}
