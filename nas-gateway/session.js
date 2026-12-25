(()=> {
 let leaving=false;
 async function logout(button){
  if(leaving)return;leaving=true;
  const canDisable=button&&'disabled'in button;if(canDisable)button.disabled=true;
  try{
   const response=await fetch('/_taya/auth/logout',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:'{}',redirect:'error',signal:AbortSignal.timeout(8000)});
   if(!response.ok)throw Error('Logout failed');
   try{localStorage.removeItem('pocketbase_auth');sessionStorage.removeItem('lo');}catch{}
   location.replace('/_taya/login');
  }catch{leaving=false;if(canDisable)button.disabled=false;window.alert('登出未完成，請確認連線後重試。');}
 }
 function handle(event){
  if(event.type==='keydown'&&!['Enter',' '].includes(event.key))return;
  const target=event.target;if(!target?.closest)return;
  const explicit=target.closest('[data-taya-logout], #logout');
  const item=target.closest('[role="menuitem"]');
  if(!explicit&&(!item||!/^(登出|登出帳號|Log\s?out|Sign\s?out|ログアウト)$/i.test(item.textContent.trim())))return;
  event.preventDefault();event.stopImmediatePropagation();void logout(explicit||item);
 }
 document.addEventListener('click',handle,true);document.addEventListener('keydown',handle,true);
 window.addEventListener('pageshow',async event=>{if(!event.persisted)return;try{const r=await fetch('/_taya/me',{cache:'no-store',credentials:'same-origin'});if(r.status===401)location.replace('/_taya/login');}catch{}});
})();