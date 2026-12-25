'use strict';
const list=document.getElementById('requests'),status=document.getElementById('status');
const names={bigone:'BigONE API 驗證',router_ssh:'BE92U SSH／每小時日誌',nas_ssh:'NAS 部署 SSH 驗證',hostkey:'SSH 主機金鑰確認',stop_policy:'神經元停止條件'};
const shown=new Map();
const b64=bytes=>{let text='';for(const byte of new Uint8Array(bytes))text+=String.fromCharCode(byte);return btoa(text);};
function node(tag,text,parent){const n=document.createElement(tag);if(text)n.textContent=text;if(parent)parent.append(n);return n;}
function field(form,label,name,type='password',value=''){const l=node('label',label,form),input=node('input','',l);input.name=name;input.type=type;input.autocomplete='off';input.value=value;input.required=true;return input;}
async function encrypt(request,values){
 const publicKey=await crypto.subtle.importKey('jwk',request.public_key,{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']);
 const key=await crypto.subtle.generateKey({name:'AES-GCM',length:256},true,['encrypt']);const iv=crypto.getRandomValues(new Uint8Array(12)),encoder=new TextEncoder();
 const content=encoder.encode(JSON.stringify({id:request.id,kind:request.kind,expires:request.expires,values}));
 const ciphertext=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:encoder.encode(request.id)},key,content);
 const raw=await crypto.subtle.exportKey('raw',key),wrapped=await crypto.subtle.encrypt({name:'RSA-OAEP'},publicKey,raw);
 return {wrapped_key:b64(wrapped),iv:b64(iv),ciphertext:b64(ciphertext)};
}
function render(r){
 const box=node('section','',list);box.className='request';node('h2',names[r.kind],box);node('p','待辦 '+r.id.slice(0,10)+' · '+new Date(r.expires).toLocaleTimeString()+' 到期',box);
 const form=node('form','',box),target=r.target||{};
 if(r.kind==='bigone'){field(form,'API Key','key');field(form,'API Secret','secret');}
 else if(r.kind==='router_ssh'||r.kind==='nas_ssh'){node('p',`${target.host||'192.0.2.1'}:${target.port||22} · ${target.username||'routeradmin'}`,form);field(form,'SSH 密碼','password');}
 else if(r.kind==='hostkey'){node('p','請比對這是不是你的裝置主機金鑰；不符時不要核准。',form);const fp=node('p',target.fingerprint,form);fp.className='fingerprint';field(form,'我已核對主機金鑰','approve','checkbox');}
 else if(r.kind==='stop_policy'){for(const [key,label]of [['profit_target_usdt','淨獲利目標 USDT'],['max_loss_usdt','最大淨虧損 USDT'],['max_drawdown_pct','最大回撤 %'],['max_runtime_minutes','最長運行分鐘']])field(form,label+'（0 停用）',key,'number',target.policy?.[key]||'0');for(const [key,label]of [['profit_action','獲利觸發後'],['loss_action','其他條件觸發後']]){const l=node('label',label,form),select=node('select','',l);select.name=key;for(const [value,text]of [['hold_assets','保留資產停止'],['sell_to_usdt','嘗試賣為 USDT 再停止']]){const option=node('option',text,select);option.value=value;}select.value=target.policy?.[key]||'hold_assets';}field(form,'不足最低下單額即停止','below_minimum','checkbox').checked=target.policy?.below_minimum!==false;}
 const button=node('button',r.kind==='router_ssh'?'加密提交，驗證後啟用每小時採集':'加密提交驗證',form);button.type='submit';button.disabled=!!r.submitted;const result=node('p',r.submitted?'已提交，等待本機程式接收':'',form);
 form.addEventListener('submit',async event=>{event.preventDefault();button.disabled=true;try{const values=Object.fromEntries(new FormData(form));if(r.kind==='hostkey')values.approved_fingerprint=target.fingerprint;if(r.kind==='stop_policy')values.below_minimum=form.elements.below_minimum.checked;
 const cipher=await encrypt(r,values);for(const input of form.querySelectorAll('input[type=password]'))input.value='';const response=await fetch('/_taya/control/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:r.id,cipher})});if(!response.ok)throw Error('待辦已過期或登入失效，請重新整理');result.textContent='已加密提交，等待你的電腦驗證。';}catch(error){result.textContent=error.message||'無法加密提交';result.className='error';button.disabled=false;}});
 shown.set(r.id,box);
}
async function refresh(){try{const response=await fetch('/_taya/control/requests',{cache:'no-store'});if(!response.ok){status.textContent='請重新登入並完成二階段驗證';return;}const data=await response.json();for(const r of data.requests)if(!shown.has(r.id))render(r);const ids=new Set(data.requests.map(r=>r.id));for(const [id,box]of shown)if(!ids.has(id)){box.remove();shown.delete(id);}status.textContent=data.requests.length?`${data.requests.length} 項驗證待辦`:'目前沒有待辦；等待本機程式提出需求。';}catch{status.textContent='網路暫時中斷，恢復後自動更新';}}
setInterval(refresh,5000);refresh();
